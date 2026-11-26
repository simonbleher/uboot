"""
uboot_server.py - läuft auf dem Raspberry Pi (uboot, 192.168.222.109).

Lauscht auf TCP-Port 8765, empfängt JSON-Steuerkommandos vom Laptop,
sendet zyklisch Telemetrie zurück. Sicherheits-Watchdog: 1s ohne
Kommando -> Motoren aus.

Pinout (40-pol I/O Connector):
    Frontlicht          GPIO23     active high
    Kamera-Lüfter       GPIO24     active high
    Motor rechts IN1    GPIO13     PWM (vorwärts)
    Motor rechts IN2    GPIO19     PWM (rückwärts)
    Motor links  IN3    GPIO18     PWM (vorwärts)
    Motor links  IN4    GPIO12     PWM (rückwärts)
    Pumpe hoch          GPIO05     active high
    Pumpe runter        GPIO06     active high
    LED rot             GPIO16     active LOW  (LED an wenn GPIO=0)
    LED grün            GPIO20     active LOW
    LED blau            GPIO21     active LOW
    I2C SDA             GPIO02
    I2C SCL             GPIO03

Hinweis: V/R der Motoren ggf. in Software über INVERT_MOTOR_* spiegeln,
falls die Verdrahtung anders herum ist.

H-Brücken: 2x XY-MC10 (einzeln pro Motor, statt früherer Dual-Bridge).
Steuerung pro Motor:
    vorwärts  IN1=PWM  IN2=0
    rückwärts IN1=0    IN2=PWM
    Stopp     IN1=0    IN2=0    (Coasting, Motor läuft aus)
    Bremse    IN1=1    IN2=1    (aktives Bremsen via Back-EMF dump)

PWM: 1000 Hz via pigpio (DMA-Hardware-PWM, Voraussetzung pigpiod läuft).
Fallback auf RPi.GPIO Software-PWM wenn pigpio nicht erreichbar.

Analog: 2x ADS1115 (16-bit, 4 Kanäle, gain=1 -> +-4.096 V FS)

  0x48 (ADDR=open), VCC=3.3V:
    A0  I_ctrl   ACS712-5A   2.5V Mitte, -185 mV/A
    A1  I_motor  ACS712-5A
    A2  I_pumpe  ACS712-5A
    A3  U_12V    Teiler 12k/3k3  -> V_adc = U * 3.3/15.3 = U * 0.2156
                 d.h. U = V_adc * 15.3/3.3

  0x49 (ADDR=VCC), VCC=3.3V (von Pwr-Board):
    A0  Drucksensor (0.5-4.5V ratiometrisch) über 1k5/3k3 Teiler
         Teilerfaktor 0.6875 -> ADC liest 0.34V..3.09V (FS bei 3.3V)
         V_sensor = V_adc / 0.6875
         depth_m   = (V_sensor - 0.5) * 1.725
         press_bar = (V_sensor - 0.5) * 0.1725
         Native Tiefen-Auflösung (gain=1, 16 bit): ~0.31 mm / LSB.
         Für ~0.1 mm-Ziel später Oversampling/Mitteln (z.B. 10x).
    A1  Wassersensor vorn   (3V3, >1V -> Wasser)
    A2  Wassersensor hinten (3V3, >1V -> Wasser)
    A3  N.C.

Kamera läuft SEPARAT über MediaMTX. Setup auf dem Pi:

    wget https://github.com/bluenviron/mediamtx/releases/latest/download/mediamtx_linux_arm64.tar.gz
    tar xzf mediamtx_linux_arm64.tar.gz

    # mediamtx.yml minimal:
    #   paths:
    #     cam:
    #       source: rpiCamera

    ./mediamtx
    # -> WebRTC:  http://uboot:8889/cam   (niedrigste Latenz)
    # -> RTSP:    rtsp://uboot:8554/cam   (für VLC/OBS)

Autostart via systemd: zwei Units, eine für mediamtx, eine für dieses Script.

Abhängigkeiten:
    pip install adafruit-circuitpython-ads1x15 gpiozero --break-system-packages
"""

import json
import queue
import socket
import threading
import time

import board # type: ignore
import busio # type: ignore
from adafruit_ads1x15.ads1115 import ADS1115 # type: ignore
from adafruit_ads1x15.analog_in import AnalogIn # type: ignore
from gpiozero import LED, OutputDevice, PWMOutputDevice, RGBLED, Device # type: ignore

# Pin-Backend auf pigpio: hardware-getimete PWM via DMA (vs. RPi.GPIO
# Software-PWM, die bei höheren Frequenzen oder mehreren Kanälen jitter).
# Voraussetzung auf der Pi:
#   sudo apt install pigpio python3-pigpio
#   sudo systemctl enable --now pigpiod
# Fallback auf Software-PWM wenn pigpiod nicht erreichbar.
# Pin-Backend für Raspberry Pi 5 (lgpio)
try:
    from gpiozero.pins.lgpio import LGPIOFactory # type: ignore
    Device.pin_factory = LGPIOFactory()
    PWM_BACKEND = "lgpio (Raspberry Pi 5 kompatibel)"
except Exception as _e:
    try:
        from gpiozero.pins.rpigpio import RPiGPIOFactory # type: ignore
        Device.pin_factory = RPiGPIOFactory()
        PWM_BACKEND = f"RPi.GPIO Software-PWM (Fallback: {_e})"
    except Exception as _e2:
        PWM_BACKEND = f"Standard-Backend (Fehler: {_e} / {_e2})"

HOST = "0.0.0.0"
PORT = 8765
TELEMETRY_HZ = 5
WATCHDOG_TIMEOUT = 1.0           # s ohne Kommando -> Motoren aus

# --- Hardware-Konstanten ----------------------------------------------

PWM_FREQ_MOTOR = 1000            # Hz, XY-MC10 via pigpio-DMA-PWM
REVERSE_PAUSE  = 1.0             # s, Stopp-Zeit bei Richtungswechsel (H-Brücken-Schutz)

# Wenn ein Motor verkehrt herum dreht: hier flippen statt umverdrahten
INVERT_MOTOR_LINKS  = False
INVERT_MOTOR_RECHTS = False

# ACS712-5A: V_out = 2.5 V - 0.185 V/A * I
#  -> I = (2.5 - V_out) / 0.185
# Falls Vorzeichen falsch (Stromrichtung verdrahtet) -> ACS_NEGATE=True
ACS_MITTE  = 2.5                 # V bei 0 A
ACS_SENS   = 0.185               # V / A
ACS_NEGATE = False
# Messung 07.09.2026: Pumpe unter Last zog mit ACS_NEGATE=True -0.90 A,
# also war die Zaehlrichtung invertiert. Mit False ergibt Stromaufnahme
# ein positives Vorzeichen. Die Nullpunkt-Offsets aus kalibriere_strom()
# sind Spannungen und davon unberuehrt.

# Spannungsteiler 12V-Schiene (12k oben, 3k3 unten)
U12_FAKTOR = 15.3 / 3.3          # ~4.636
U12_KORREKTUR = 11.89/12.05      # Korrekturfaktor für ungenauen Teiler
# 5V-Schiene (ACS712-Versorgung), gemessen über 0x49 A3 für ratiometrische
# Stromkorrektur. Teiler: 3k3 oben, 4k7 nach GND.
#   V_adc = V_5V * 4.7/(3.3+4.7) = V_5V * 0.5875
#   V_5V  = V_adc * 8.0/4.7 ~= V_adc * 1.702
U5V_FAKTOR = 8.0 / 4.7           # ~1.702
U5V_KORREKTUR = 5.16/5.14         # Korrekturfaktor für ungenauen Teiler
U5V_FALLBACK = 5.0               # falls Messung offensichtlich kaputt

# Drucksensor (0.5-4.5V ratiometrisch) hinter 1k5/3k3 Teiler
PRESS_TEILER = 0.6875            # V_adc = PRESS_TEILER * V_sensor
PRESS_OFFSET = 0.5               # V_sensor bei 0 bar
DEPTH_PER_V  = 1.725             # m/V (V_sensor oberhalb Offset)
BAR_PER_V    = 0.1725            # bar/V (V_sensor oberhalb Offset)

# Wasser-/Lecksensoren
LEAK_SCHWELLE = 1.5              # V; darüber gilt "Wasser detektiert"

# Autonome Tauchoperationen (tauchen_auf / auftauchen)
TIEFE_TOLERANZ    = 0.05         # m, "nah genug" an Zieltiefe
DIVE_TIMEOUT      = 60.0         # s, max Dauer einer autonomen Operation
DIVE_LOOP_PERIOD  = 0.1          # s, Regelschleifen-Takt


# ---------------------------------------------------------------- Hardware

class Analog:
    """7 Analogkanäle über 2x ADS1115."""

    def __init__(self):
        i2c = busio.I2C(board.SCL, board.SDA)
        a = ADS1115(i2c, address=0x48); a.gain = 1
        b = ADS1115(i2c, address=0x49); b.gain = 1

        # ADS #1 (0x48)
        self._i_ctrl  = AnalogIn(a, 0)
        self._i_motor = AnalogIn(a, 1)
        self._i_pumpe = AnalogIn(a, 2)
        self._u12     = AnalogIn(a, 3)

        # ADS #2 (0x49)
        self._druck    = AnalogIn(b, 0)
        self._wasser_v = AnalogIn(b, 1)
        self._wasser_h = AnalogIn(b, 2)
        self._u5v      = AnalogIn(b, 3)   # 5V-Rail der ACS712-Versorgung

        # Tiefen-Offset (per kalibriere_tiefe() gesetzt). Default 0 = absolute Tiefe.
        self.tiefe_offset = 0.0

        # Alle ADS1115-Zugriffe serialisieren: AnalogIn.voltage setzt den
        # Mux, startet die Wandlung und liest sie - laufen zwei Threads
        # gleichzeitig hier durch, lesen sie sich gegenseitig den falschen
        # Kanal. RLock, weil _acs() ueber spannung_5v erneut zugreift.
        self._adc_lock = threading.RLock()

        # Nullpunkt-Offsets der drei ACS712 in Volt, relativ zum idealen
        # Mittelpunkt VCC/2. Jedes Exemplar hat einen eigenen Offset
        # (Datenblatt: bis ca. +-1.5% von VCC), der sich NICHT durch die
        # ratiometrische Korrektur wegrechnen laesst. Per
        # kalibriere_strom() einmessen. Default 0 = unkalibriert.
        self.strom_offset = {"ctrl": 0.0, "motor": 0.0, "pumpe": 0.0}

    def _v(self, ch):
        """Eine ADS1115-Wandlung, atomar gegen andere Threads."""
        with self._adc_lock:
            return ch.voltage

    # ---- 12V-Schiene
    @property
    def spannung_12v(self):
        return self._v(self._u12) * U12_FAKTOR * U12_KORREKTUR

    # ---- 5V-Schiene (ACS712-Versorgung)
    @property
    def spannung_5v(self):
        """Tatsächliche Versorgungsspannung der ACS712-Stromsensoren.

        Wird für ratiometrische Korrektur des Nullstrom-Mittelpunkts UND
        der Sensitivität gebraucht (ACS712 ist ratiometrisch zu VCC).
        """
        v = self._v(self._u5v) * U5V_FAKTOR * U5V_KORREKTUR
        # Sanity: bei < 4V oder > 6V ist offensichtlich was kaputt -> Fallback
        if v < 4.0 or v > 6.0:
            return U5V_FALLBACK
        return v

    # ---- Ströme (ACS712-5A, VCC/2 Mitte, -185 mV/A bei VCC=5V)
    def _acs(self, ch, offset_v=0.0):
        vcc = self.spannung_5v
        # Idealer Mittelpunkt VCC/2 plus eingemessener Exemplar-Offset.
        midpoint = vcc / 2.0 + offset_v
        # Sensitivität ist ratiometrisch: bei VCC=4.8V -> 185 mV/A * 4.8/5.0
        sens = ACS_SENS * (vcc / 5.0)
        i = (midpoint - self._v(ch)) / sens
        return -i if ACS_NEGATE else i

    @property
    def strom_ctrl(self):
        return self._acs(self._i_ctrl,  self.strom_offset["ctrl"])
    @property
    def strom_motor(self):
        return self._acs(self._i_motor, self.strom_offset["motor"])
    @property
    def strom_pumpe(self):
        return self._acs(self._i_pumpe, self.strom_offset["pumpe"])

    # ---- Druck / Tiefe
    @property
    def druck_v_sensor(self):
        """Rohe Sensorspannung vor dem 1k5/3k3-Teiler."""
        return self._v(self._druck) / PRESS_TEILER

    @property
    def druck_bar(self):
        return max(0.0, (self.druck_v_sensor - PRESS_OFFSET) * BAR_PER_V)

    @property
    def tiefe_m(self):
        return max(0.0, (self.druck_v_sensor - PRESS_OFFSET) * DEPTH_PER_V)

    @property
    def _tiefe_roh(self):
        """Tiefe ohne Clamping (kann theoretisch negativ werden)."""
        return (self.druck_v_sensor - PRESS_OFFSET) * DEPTH_PER_V

    @property
    def tiefe_kalibriert(self):
        """Tiefe relativ zur Kalibrierung. 0 = Kal-Höhe, positiv = darunter."""
        return self._tiefe_roh - self.tiefe_offset

    def kalibriere_tiefe(self, samples=20, intervall=0.05):
        """Mittelt mehrere Tiefenmessungen und speichert das als Offset.

        An der Stelle aufrufen, wo das U-Boot "Höhe Null" haben soll
        (typisch: an der Wasseroberfläche beim Start). Nach dem Aufruf
        gilt tiefe_kalibriert ~ 0 an dieser Stelle.
        """
        s = 0.0
        for _ in range(samples):
            s += self._tiefe_roh
            time.sleep(intervall)
        self.tiefe_offset = s / samples
        return self.tiefe_offset

    def kalibriere_strom(self, samples=20, intervall=0.05):
        """Misst den Nullpunkt der drei ACS712 ein.

        WICHTIG: Motoren und Pumpen muessen dabei AUS sein, sonst wird
        der laufende Strom als Nullpunkt eingelernt.

        Gemessen wird die Abweichung der Sensorspannung vom idealen
        Mittelpunkt VCC/2. Ergebnis in Volt je Kanal.
        """
        acc = {"ctrl": 0.0, "motor": 0.0, "pumpe": 0.0}
        mid = 0.0
        for _ in range(samples):
            # Ein Durchlauf = ein zusammenhaengender Bus-Block, damit
            # Mittelpunkt und Kanaele zum selben Zeitpunkt passen.
            with self._adc_lock:
                mid += self.spannung_5v / 2.0
                acc["ctrl"]  += self._v(self._i_ctrl)
                acc["motor"] += self._v(self._i_motor)
                acc["pumpe"] += self._v(self._i_pumpe)
            time.sleep(intervall)
        mid /= samples
        self.strom_offset = {k: v / samples - mid
                             for k, v in acc.items()}

        # Plausibilitaet: >0.2 V sind ~1 A und damit kein Nullpunkt mehr,
        # sondern ein Verbraucher, der beim Kalibrieren mitlief.
        for k, v in self.strom_offset.items():
            if abs(v) > 0.2:
                print(f"[analog] WARNUNG: Offset {k} = {v*1000:.0f} mV "
                      f"unplausibel gross - lief beim Kalibrieren was?")
        return self.strom_offset

    # ---- Wasser-/Lecksensoren
    @property
    def wasser_vorn(self):   return self._v(self._wasser_v)
    @property
    def wasser_hinten(self): return self._v(self._wasser_h)

    @property
    def leck(self):
        return (self.wasser_vorn   > LEAK_SCHWELLE
             or self.wasser_hinten > LEAK_SCHWELLE)


class Motor:
    """Ein Motor mit 2 PWM-Pins (V/R getrennt, z.B. DRV8871 / L298N)."""

    def __init__(self, pin_vor, pin_rueck, freq=PWM_FREQ_MOTOR, invert=False):
        self._vor    = PWMOutputDevice(pin_vor,   frequency=freq)
        self._rueck  = PWMOutputDevice(pin_rueck, frequency=freq)
        self._invert = invert
        self._last_dir = 0    # +1 vorwärts, -1 rückwärts, 0 stop

    @staticmethod
    def _sign(x):
        if abs(x) < 1e-3:
            return 0
        return 1 if x > 0 else -1

    def _effective(self, speed):
        return -speed if self._invert else speed

    def needs_reverse_pause(self, new_speed):
        """True wenn der Motor gerade läuft und in Gegenrichtung soll."""
        new_dir = self._sign(self._effective(new_speed))
        return (new_dir != 0
                and self._last_dir != 0
                and new_dir != self._last_dir)

    def set(self, speed):
        eff = max(-1.0, min(1.0, self._effective(speed)))
        new_dir = self._sign(eff)
        
        if new_dir == 0:
            # Bei kurzem Joystick-Nulldurchgang auslaufen lassen (schont Getriebe)
            self._vor.value   = 0.0
            self._rueck.value = 0.0
        elif eff > 0:
            self._rueck.value = 0
            self._vor.value   = eff
            self._last_dir = 1
        else:  # eff < 0
            self._vor.value   = 0
            self._rueck.value = -eff
            self._last_dir = -1

    def stop(self):
        """Aktives Bremsen (XY-MC10: beide IN HIGH) bei Richtungswechsel."""
        self._vor.value   = 1.0
        self._rueck.value = 1.0

    def coast(self):
        """Freilauf - XY-MC10 Stopp-Modus, beide IN LOW. Motor läuft aus."""
        self._vor.value   = 0.0
        self._rueck.value = 0.0
        self._last_dir = 0

class UBoot:
    def __init__(self):
        self.analog = Analog()

        # Motoren (HW-PWM-Pins: 12/18 = PWM0, 13/19 = PWM1)
        # rechts: IN1=13 (vor), IN2=19 (rück)
        # links:  IN3=18 (vor), IN4=12 (rück)
        self.motor_rechts = Motor(pin_vor=13, pin_rueck=19,
                                  invert=INVERT_MOTOR_RECHTS)
        self.motor_links  = Motor(pin_vor=18, pin_rueck=12,
                                  invert=INVERT_MOTOR_LINKS)

        # Schalter (active high)
        self.front        = LED(23)            # Frontlicht
        self.luefter      = OutputDevice(24)   # Kamera-Lüfter
        self.pumpe_hoch   = OutputDevice(5)
        self.pumpe_runter = OutputDevice(6)

        # Status-RGB (active LOW: LED an, wenn GPIO=0)
        self.status = RGBLED(red=16, green=20, blue=21, active_high=False)
        self.status.color = (0, 0, 1)          # blau = idle

        # Autonomer Modus (während tauchen_auf / auftauchen). Watchdog
        # respektiert dieses Flag, damit er die Pumpen nicht abschaltet.
        self.autonomous = False
        self._abort     = False

        # fahren() schlaeft bei Richtungswechsel REVERSE_PAUSE Sekunden.
        # In der Zeit kann der Watchdog-Thread parallel fahren(0,0)
        # rufen. Ohne Lock schreiben dann zwei Threads gleichzeitig die
        # PWM-Register.
        self._fahren_lock = threading.Lock()

    def fahren(self, links, rechts):
        with self._fahren_lock:
            # Pruefen, ob ein Richtungswechsel vorliegt
            need_l = self.motor_links.needs_reverse_pause(links)
            need_r = self.motor_rechts.needs_reverse_pause(rechts)

            if need_l or need_r:
                # Richtungswechsel: aktiv bremsen (XY-MC10: beide IN HIGH)
                if need_l:
                    self.motor_links.stop()
                if need_r:
                    self.motor_rechts.stop()

                # Sicherheits-Pause, waehrend die Motoren stehen
                time.sleep(REVERSE_PAUSE)

            # Erst nach der Pause neue Werte setzen
            self.motor_links.set(links)
            self.motor_rechts.set(rechts)

    def pumpe_hoch_an(self, an):
        """Pumpe hoch schalten. Mutex: schaltet runter-Pumpe zwangsweise aus."""
        if an:
            self.pumpe_runter.off()
            self.pumpe_hoch.on()
        else:
            self.pumpe_hoch.off()

    def pumpe_runter_an(self, an):
        """Pumpe runter schalten. Mutex: schaltet hoch-Pumpe zwangsweise aus."""
        if an:
            self.pumpe_hoch.off()
            self.pumpe_runter.on()
        else:
            self.pumpe_runter.off()

    def alle_pumpen_aus(self):
        self.pumpe_hoch.off()
        self.pumpe_runter.off()

    def abort_autonomous(self):
        """Bricht eine laufende tauchen_auf / auftauchen Operation ab."""
        self._abort = True

    def tauchen_auf(self, ziel_m, timeout=DIVE_TIMEOUT):
        """Regelt Pumpen, bis tiefe_kalibriert ~ ziel_m erreicht ist.

        ziel_m wird gegen Negativwerte geclampt (0 = Kalibrierungs-Höhe).
        Bei Leckage wird sofort und permanent hochgepumpt.
        Rückgabe: 'ok' | 'timeout' | 'abort' | 'leak'.
        Blockiert bis fertig -> am besten in eigenem Thread aufrufen.
        """
        ziel_m = max(0.0, float(ziel_m))
        self._abort = False
        self.autonomous = True
        self.status.color = (1, 1, 0)              # gelb = autonom
        t_start = time.time()
        result = "ok"
        try:
            while True:
                if self._abort:
                    result = "abort"; break
                if time.time() - t_start > timeout:
                    result = "timeout"; break

                # Leck -> Pumpe hoch dauerhaft an, anderes egal
                if self.analog.leck:
                    self.pumpe_hoch_an(True)
                    result = "leak"
                    # nicht break: weiter hochpumpen bis Timeout
                    time.sleep(DIVE_LOOP_PERIOD)
                    continue

                diff = self.analog.tiefe_kalibriert - ziel_m
                if abs(diff) < TIEFE_TOLERANZ:
                    result = "ok"; break
                if diff > 0:                       # zu tief -> hoch
                    self.pumpe_hoch_an(True)
                else:                              # zu flach -> runter
                    self.pumpe_runter_an(True)
                time.sleep(DIVE_LOOP_PERIOD)
        finally:
            self.alle_pumpen_aus()
            self.autonomous = False
            self._abort = False
            self.status.color = (0, 1, 0)          # zurück auf grün (Client da)
        return result

    def auftauchen(self, timeout=DIVE_TIMEOUT):
        """Auftauchen bis zur kalibrierten Höhe (Toleranz: TIEFE_TOLERANZ)."""
        return self.tauchen_auf(0.0, timeout=timeout)

    def notaus(self):
        # NOTAUS heisst wirklich stromlos: coast() statt stop(). stop()
        # waere aktives Bremsen (beide IN HIGH) und wuerde die Motoren
        # dauerhaft blockiert halten - schlecht, wenn das Boot von Hand
        # rausgeholt werden muss.
        self._abort = True                         # autonome Op abbrechen
        self.motor_links.coast()
        self.motor_rechts.coast()
        self.alle_pumpen_aus()
        self.status.color = (1, 0, 0)


# ---------------------------------------------------------------- Server

class Server:
    def __init__(self, boot, logger=None):
        self.boot = boot
        self.logger = logger
        self.client_sock = None
        self.last_cmd_time = 0.0
        self.running = True

    def watchdog(self):
        while self.running:
            time.sleep(0.1)
            if not self.client_sock:
                continue
            if (time.time() - self.last_cmd_time) > WATCHDOG_TIMEOUT:
                # Motoren immer aus -> manuelles Fahren während autonomer Op
                # bleibt sicher (kein Dauerlauf bei Verbindungsabriss).
                self.boot.fahren(0, 0)
                # Pumpen NICHT abschalten wenn gerade tauchen_auf läuft,
                # sonst kämpft Watchdog gegen die Tiefenregelung.
                if not self.boot.autonomous:
                    self.boot.alle_pumpen_aus()

    def telemetry_loop(self):
        # Fester Takt: die ~150 ms fuer die 7 ADS1115-Wandlungen zaehlen
        # in die Periode hinein statt oben drauf. Vorher ergab sleep(0.2)
        # plus Messdauer effektiv 2.9 Hz statt der eingestellten 5 Hz.
        period = 1.0 / TELEMETRY_HZ
        next_t = time.monotonic()
        while self.running:
            next_t += period
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                # Messung dauert laenger als die Periode -> Takt neu
                # aufsetzen, statt die Verspaetung als Burst nachzuholen.
                next_t = time.monotonic()
            try:
                a = self.boot.analog
                msg = {
                    "type": "telemetry",
                    "t": time.time(),
                    "voltage":       round(a.spannung_12v, 2),
                    "voltage_5v":    round(a.spannung_5v, 3),
                    "current_ctrl":  round(a.strom_ctrl, 2),
                    "current_motor": round(a.strom_motor, 2),
                    "current_pump":  round(a.strom_pumpe, 2),
                    "pressure_bar":  round(a.druck_bar, 4),
                    "depth_m":       round(a.tiefe_m, 4),
                    "depth_cal":     round(a.tiefe_kalibriert, 4),
                    "depth_offset":  round(a.tiefe_offset, 4),
                    "water_front":   round(a.wasser_vorn, 3),
                    "water_back":    round(a.wasser_hinten, 3),
                    "leak":          a.leck,
                    "autonomous":    self.boot.autonomous,
                }
            except Exception as e:
                print(f"[telemetry] sample error: {e}")
                continue

            # Loggen passiert IMMER - auch ohne Client (deswegen ja der DB).
            if self.logger is not None:
                self.logger.log(msg)

            # Senden nur wenn Client da.
            sock = self.client_sock
            if sock is None:
                continue
            try:
                sock.sendall((json.dumps(msg) + "\n").encode())
            except OSError:
                pass    # Client weg, _handle_client wird's merken
            except Exception as e:
                print(f"[telemetry] send: {e}")

    # Schwelle ab der eine Drive-Achse als "User steuert aktiv" gilt.
    # Werte darunter sind Rauschen oder Gamepad-Restdeflektion.
    OVERRIDE_DRIVE_THRESH = 0.05

    @staticmethod
    def _is_manual_override(cmd):
        """True wenn der Command klare manuelle Steuer-Intention zeigt.

        Trigger: drive mit |left| oder |right| > Schwelle, oder pump_*:on=True.
        NICHT-Trigger: drive(0,0), pump_*:off, light/fan/led/ping/calibrate.
        """
        c = cmd.get("cmd")
        if c == "drive":
            try:
                l = float(cmd.get("left", 0))
                r = float(cmd.get("right", 0))
            except (TypeError, ValueError):
                return False
            return (abs(l) > Server.OVERRIDE_DRIVE_THRESH
                    or abs(r) > Server.OVERRIDE_DRIVE_THRESH)
        if c in ("pump_up", "pump_down"):
            return bool(cmd.get("on", False))
        return False

    def _maybe_take_over(self, cmd):
        """Wenn autonome Op läuft und cmd manuelle Übernahme ist:
        Auto abbrechen und blockieren bis aufgeräumt (max 0.5 s)."""
        if not self.boot.autonomous:
            return
        if not self._is_manual_override(cmd):
            return
        print(f"[server] manuelle Übernahme via {cmd.get('cmd')} -> Auto-Abbruch")
        self.boot.abort_autonomous()
        # Warten bis die tauchen_auf-Schleife in ihren finally-Block durch ist
        # und autonomous=False gesetzt hat. Sonst würde alle_pumpen_aus() im
        # finally die gleich folgende User-Pumpe wieder ausschalten.
        deadline = time.time() + 0.5
        while self.boot.autonomous and time.time() < deadline:
            time.sleep(0.02)

    def handle_command(self, cmd):
        # Manuelle Steuer-Eingabe killt eine laufende Auto-Op SOFORT.
        # Erst danach läuft der Command normal durch.
        self._maybe_take_over(cmd)

        c = cmd.get("cmd")
        if c == "drive":
            self.boot.fahren(float(cmd.get("left", 0)),
                             float(cmd.get("right", 0)))
        elif c == "light":
            (self.boot.front.on if cmd.get("on") else self.boot.front.off)()
        elif c == "fan":
            (self.boot.luefter.on if cmd.get("on") else self.boot.luefter.off)()
        elif c == "pump_up":
            if not self.boot.autonomous:
                self.boot.pumpe_hoch_an(bool(cmd.get("on")))
        elif c == "pump_down":
            if not self.boot.autonomous:
                self.boot.pumpe_runter_an(bool(cmd.get("on")))
        elif c == "led":
            self.boot.status.color = (float(cmd.get("r", 0)),
                                      float(cmd.get("g", 0)),
                                      float(cmd.get("b", 0)))
        elif c == "calibrate":
            offset = self.boot.analog.kalibriere_tiefe()
            print(f"[server] Tiefe rekalibriert: offset={offset:.3f} m")
        elif c == "calibrate_current":
            # Nur sinnvoll, wenn gerade nichts laeuft.
            self.boot.fahren(0, 0)
            self.boot.alle_pumpen_aus()
            so = self.boot.analog.kalibriere_strom()
            print("[server] Strom-Nullpunkt rekalibriert: "
                  + ", ".join(f"{k}={v*1000:+.1f} mV"
                              for k, v in so.items()))
        elif c == "surface":
            if not self.boot.autonomous:
                threading.Thread(target=self._run_dive,
                                 args=(self.boot.auftauchen, ()),
                                 daemon=True).start()
        elif c == "dive_to":
            if not self.boot.autonomous:
                depth = float(cmd.get("depth", 0.0))
                threading.Thread(target=self._run_dive,
                                 args=(self.boot.tauchen_auf, (depth,)),
                                 daemon=True).start()
        elif c == "abort":
            self.boot.abort_autonomous()
        elif c == "estop":
            self.boot.notaus()
        elif c == "ping":
            pass

    def _run_dive(self, fn, args):
        try:
            result = fn(*args)
            print(f"[server] {fn.__name__}{args} -> {result}")
        except Exception as e:
            print(f"[server] dive error: {e}")
            self.boot.alle_pumpen_aus()

    def serve(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((HOST, PORT))
        srv.listen(1)
        print(f"[server] listening on {HOST}:{PORT}")

        threading.Thread(target=self.watchdog,       daemon=True).start()
        threading.Thread(target=self.telemetry_loop, daemon=True).start()

        while self.running:
            try:
                sock, addr = srv.accept()
            except OSError:
                break
            print(f"[server] client connected: {addr}")
            self.boot.status.color = (0, 1, 0)
            self.client_sock = sock
            self.last_cmd_time = time.time()

            try:
                self._handle_client(sock)
            except Exception as e:
                print(f"[server] client error: {e}")
            finally:
                print("[server] client disconnected -> motors + pumps off")
                self.boot.fahren(0, 0)
                self.boot.alle_pumpen_aus()
                self.boot.status.color = (0, 0, 1)
                self.client_sock = None
                try: sock.close()
                except OSError: pass

    def _handle_client(self, sock):
        buf = b""
        while self.running:
            data = sock.recv(4096)
            if not data:
                return
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    cmd = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self.last_cmd_time = time.time()
                try:
                    self.handle_command(cmd)
                except Exception as e:
                    print(f"[server] cmd error ({cmd}): {e}")
                # Nochmal nachziehen: fahren() blockiert bei
                # Richtungswechsel REVERSE_PAUSE Sekunden. Ohne das laeuft
                # der Watchdog (Timeout 1.0 s) waehrend eines legitimen
                # Commands ab und schaltet die Motoren direkt nach dem
                # Wechsel wieder aus.
                self.last_cmd_time = time.time()


# ---------------------------------------------------------------- Logger

# Datei-Pfad relativ zum Arbeitsverzeichnis. Bei systemd-Service via
# WorkingDirectory= setzen oder hier absoluten Pfad eintragen.
LOG_DB_PATH = "uboot_telemetry.db"

LOG_FLUSH_INTERVAL = 2.0      # s, spätestens commit nach so langer Zeit
LOG_BATCH_SIZE     = 20       # bzw. nach so vielen Records

LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  REAL NOT NULL,
    ended_at    REAL,
    source      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry (
    session_id    INTEGER NOT NULL,
    ts            REAL    NOT NULL,
    voltage       REAL,
    current_ctrl  REAL,
    current_motor REAL,
    current_pump  REAL,
    pressure_bar  REAL,
    depth_m       REAL,
    depth_cal     REAL,
    depth_offset  REAL,
    water_front   REAL,
    water_back    REAL,
    leak          INTEGER,
    autonomous    INTEGER
);

CREATE INDEX IF NOT EXISTS idx_telemetry_session_ts
    ON telemetry(session_id, ts);
CREATE INDEX IF NOT EXISTS idx_telemetry_ts
    ON telemetry(ts);
"""

LOG_INSERT = """
INSERT INTO telemetry
(session_id, ts, voltage, current_ctrl, current_motor, current_pump,
 pressure_bar, depth_m, depth_cal, depth_offset,
 water_front, water_back, leak, autonomous)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class TelemetryLogger:
    """Asynchroner SQLite-Logger für Telemetrie.

    Eigener Thread, eigene Connection. Der Caller (telemetry_loop) ruft
    log(msg) auf - das ist non-blocking, die Daten landen in einer
    Queue. Der Worker schreibt sie batched (WAL, synchronous=NORMAL).

    Bei Leak-Detection wird sofort committet, damit die Daten auf der
    SD-Karte landen bevor sie eventuell den Geist aufgibt.
    """

    def __init__(self, db_path, source,
                 flush_interval=LOG_FLUSH_INTERVAL,
                 batch_size=LOG_BATCH_SIZE):
        self.db_path = db_path
        self.source = source
        self.flush_interval = flush_interval
        self.batch_size = batch_size
        self._queue = queue.Queue(maxsize=1000)
        self._stop = threading.Event()
        self._thread = None
        self.session_id = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"logger-{self.source}")
        self._thread.start()

    def log(self, msg):
        """Non-blocking. Bei voller Queue wird das älteste Sample verworfen."""
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            try: self._queue.get_nowait()
            except queue.Empty: pass
            try: self._queue.put_nowait(msg)
            except queue.Full: pass

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None

    def _run(self):
        import sqlite3
        try:
            conn = sqlite3.connect(self.db_path)
            conn.executescript(LOG_SCHEMA)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            cur = conn.execute(
                "INSERT INTO sessions (started_at, source) VALUES (?, ?)",
                (time.time(), self.source))
            self.session_id = cur.lastrowid
            conn.commit()
            print(f"[logger] session #{self.session_id} -> {self.db_path}")
        except Exception as e:
            print(f"[logger] DB init failed: {e}")
            return

        batch = []
        last_flush = time.time()

        def flush():
            if not batch:
                return
            try:
                conn.executemany(LOG_INSERT, batch)
                conn.commit()
            except Exception as e:
                print(f"[logger] write failed: {e}")
            batch.clear()

        try:
            while not self._stop.is_set():
                timeout = max(0.0, self.flush_interval
                              - (time.time() - last_flush))
                try:
                    msg = self._queue.get(timeout=timeout)
                except queue.Empty:
                    msg = None

                if msg is not None:
                    batch.append((
                        self.session_id,
                        msg.get("t", time.time()),
                        msg.get("voltage"),
                        msg.get("current_ctrl"),
                        msg.get("current_motor"),
                        msg.get("current_pump"),
                        msg.get("pressure_bar"),
                        msg.get("depth_m"),
                        msg.get("depth_cal"),
                        msg.get("depth_offset"),
                        msg.get("water_front"),
                        msg.get("water_back"),
                        1 if msg.get("leak") else 0,
                        1 if msg.get("autonomous") else 0,
                    ))

                force = bool(msg and msg.get("leak"))   # Leak -> sofort raus
                if (len(batch) >= self.batch_size
                        or (batch and time.time() - last_flush
                                       >= self.flush_interval)
                        or force):
                    flush()
                    last_flush = time.time()
        finally:
            flush()
            try:
                conn.execute("UPDATE sessions SET ended_at=? WHERE id=?",
                             (time.time(), self.session_id))
                conn.commit()
            except Exception as e:
                print(f"[logger] session close: {e}")
            try: conn.close()
            except Exception: pass
            print(f"[logger] session #{self.session_id} closed")


# ---------------------------------------------------------------- main

def main():
    print(f"[main] PWM-Backend: {PWM_BACKEND}")
    boot = UBoot()
    print("[main] Strom-Nullpunkt-Kalibrierung läuft (alles muss aus sein)...")
    so = boot.analog.kalibriere_strom()
    print("[main] Strom-Offsets: "
          + ", ".join(f"{k}={v*1000:+.1f} mV" for k, v in so.items()))
    print("[main] Tiefen-Kalibrierung läuft...")
    offset = boot.analog.kalibriere_tiefe()
    print(f"[main] Tiefen-Offset: {offset:.3f} m")

    logger = TelemetryLogger(LOG_DB_PATH, source="server")
    logger.start()

    server = Server(boot, logger=logger)
    try:
        server.serve()
    except KeyboardInterrupt:
        pass
    finally:
        server.running = False
        boot.notaus()
        logger.stop()
        print("[server] shutdown")


if __name__ == "__main__":
    main()