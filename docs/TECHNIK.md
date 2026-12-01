# Technik

Hardware, Protokoll und Sicherheitslogik der U-Boot-Steuerung. Einstieg und Einrichtung: [README](../README.md).

## Protokoll Laptop ↔ Pi

TCP 8765, ein JSON-Objekt pro Zeile.

Client → Server: `drive{left,right}` (−1..1), `light{on}`, `fan{on}`,
`pump_up{on}`, `pump_down{on}`, `led{r,g,b}`, `calibrate` (Tiefe),
`calibrate_current` (Strom-Nullpunkt), `surface`, `dive_to{depth}`, `abort`,
`estop`, `ping`. Der Client sendet `drive` mit 20 Hz.

Server → Client (`type:"telemetry"`, 5 Hz fester Takt): `t`, `voltage`,
`voltage_5v`, `current_ctrl`, `current_motor`, `current_pump`, `pressure_bar`,
`depth_m`, `depth_cal`, `depth_offset`, `water_front`, `water_back`, `leak`,
`autonomous`.

Video separat über MediaMTX: WebRTC/WHEP `http://uboot:8889/cam/whep`
(Client: aiortc), RTSP `rtsp://uboot:8554/cam` als Fallback (VLC).

## Hardware

| Funktion            | GPIO | Logik |
|---------------------|------|-------|
| Frontlicht          | 23   | active high |
| Kamera-Lüfter       | 24   | active high |
| Motor rechts IN1/IN2 | 13 / 19 | PWM |
| Motor links IN1/IN2  | 18 / 12 | PWM |
| Pumpe hoch / runter | 5 / 6 | active high, gegenseitig verriegelt |
| Status-LED R/G/B    | 16 / 20 / 21 | active LOW |
| I2C SDA/SCL         | 2 / 3 | |

**H-Brücken: 2× XY-MC10** (eine pro Motor; die frühere Dual-Brücke ZK-BM1
hatte bekannte Probleme):

| Zustand    | IN1 | IN2 |
|------------|-----|-----|
| vorwärts   | PWM | 0   |
| rückwärts  | 0   | PWM |
| Freilauf   | 0   | 0   |
| Bremse     | 1   | 1   |

PWM 1000 Hz über gpiozero mit **`LGPIOFactory`** (Pi 5; pigpio läuft dort
nicht). lgpio-PWM ist softwaregetaktet. **Nie 50 Hz** – hat das Netzteil per
Überstromschutz abgeschaltet.

Motor-Verhalten im Code: `set(0)` = Freilauf. Aktiv gebremst wird nur
während der Richtungswechsel-Pause (`REVERSE_PAUSE = 1.0` s). Notaus =
Freilauf (stromlos, Boot lässt sich von Hand bergen).
`INVERT_MOTOR_LINKS/RECHTS = False`.

Analog, 2× ADS1115, gain=1, alle Zugriffe über `Analog._adc_lock`
(sonst lesen Threads sich gegenseitig den falschen Mux-Kanal):

- **0x48**: A0 I_ctrl, A1 I_motor, A2 I_pumpe (ACS712-5A), A3 12 V über 12k/3k3
  (`U = V·15.3/3.3·U12_KORREKTUR`).
- **0x49**: A0 Druck (0,5–4,5 V über 1k5/3k3, Faktor 0,6875),
  A1/A2 Wasser vorn/hinten (Leck ab **1,5 V**),
  A3 5-V-Schiene der ACS712 über 3k3/4k7 (`U = V·8.0/4.7·U5V_KORREKTUR`).

ACS712 ratiometrisch: Nullpunkt U5V/2 + Exemplar-Offset (`kalibriere_strom()`
beim Start, alles muss aus sein), Empfindlichkeit 185 mV/A·U5V/5.
`ACS_NEGATE = False` (Messung 07.09.2026: Stromaufnahme positiv).

Tiefe: `V_sensor = V_adc/0.6875`, `depth = (V_sensor − 0.5)·1.725 m/V`,
Nullpunkt beim Start gemittelt (`depth_cal`).

**Masse:** Pi und Motorelektronik hatten getrennte Masseleitungen, nur am
Netzteil verbunden → Fehlschaltungen der H-Brücken-Eingänge unter Last.
Signal-GND der H-Brücken direkt und kurz mit Pi-GND verbinden.

## Sicherheitslogik

- Watchdog: 1 s ohne Command → Motoren aus; Pumpen nur, wenn keine autonome
  Op läuft. `last_cmd_time` wird nach jedem Command nachgezogen.
- Pumpen hoch/runter nie gleichzeitig.
- Autonom (`dive_to`/`surface`): eigener Thread, 60 s Timeout, bei Leck
  dauerhaft hochpumpen. **Jeder manuelle Steuer-Input** (drive > 0,05 oder
  pump_*:on) bricht die Auto-Op ab, bevor der Befehl ausgeführt wird.
- Notaus: Motoren Freilauf, Pumpen aus, Auto-Op abbrechen, LED rot.
- Telemetrie wird auf beiden Seiten in SQLite geloggt (`uboot_telemetry.db`,
  WAL, Batch-Commit, Leck → sofort commit), auf dem Pi auch ohne Client.
  Schema in `TelemetryLogger` (Server und Client identisch, Spalte `source`).
