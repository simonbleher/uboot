# CLAUDE.md – U-Boot-Steuerung

Kontext für Claude Code. Ferngesteuertes Modell-U-Boot: **Raspberry Pi 5** im
Boot, Laptop (Windows 11) als Leitstand, Verbindung per **LAN-Kabel**.
Projektsprache Deutsch (Kommentare, UI, Commit-Messages).

## Aufbau

```
pi/uboot_server.py        Server auf dem Pi (Host "uboot", WLAN 192.168.222.110,
                          LAN eth0 fest 192.168.1.20/24 + Link-Local, User simon)
pi/systemd/*.service      systemd-Units (uboot, mediamtx) – Pfade vor Deploy mit
                          `systemctl cat uboot` auf dem Pi abgleichen
pi/mediamtx.yml           Kamera-Streaming
pi/scripts/motor_test.sh  Motor-Hardwaretest direkt auf dem Pi
client/uboot_client.py    Netzwerk, Video (WebRTC), Gamepad, Logger + alte Tk-GUI
client/uboot_client_v2.py Neue Oberfläche (erbt App aus uboot_client.py) = Hauptversion;
                          uboot_client.spec baut daraus dist/uboot_client/
client/start_linux.sh     Linux-Start (legt .venv an); Linux-Weichen im Code
                          per `IS_WINDOWS`, Windows-Verhalten unverändert
.github/workflows/release-client.yml  baut Windows-zip + Linux-tar.gz → Release
client/collect_licenses.py Lizenzhinweise nach dist/uboot_client/licenses/ (läuft im Release-Workflow)
licenses/                 GPL/LGPL-Volltexte für die Builds; THIRD_PARTY_NOTICES.md = Übersicht
tools/hw_test.py          Hardware-Test über das Protokoll (telemetrie|licht|motoren|pumpen|notaus)
tools/pi_temp_live.py     Live-Temperatur des Pi im Browser (localhost:8077, per SSH)
tools/plot_telemetry.py   Graphen aus der Telemetrie-DB (DuckDB + matplotlib)
tools/gen_demo_db.py      realistische Test-DB erzeugen
tools/joystick_drift.py   Gamepad-Drift messen, Deadzones vorschlagen
hardware/power/           KiCad-Schaltplan Power-Board (PCB noch leer)
streamdeck/               Stream-Deck-Plugin (Node/SDK v2, alles per SSH, nicht über 8765);
                          npm run build / pack, siehe streamdeck/README.md
```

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

## Sicherheitslogik (nicht kaputtmachen)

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

## Offene Bugs / TODOs (Priorität von oben)

1. **Notaus wird während eines Richtungswechsels bis zu 1 s verzögert.**
   `UBoot.fahren()` schläft `REVERSE_PAUSE` im Command-Thread; `estop` und
   ~20 gestaute `drive`-Befehle werden erst danach abgearbeitet. Lösung:
   Richtungswechsel als nicht-blockierende Zustandsmaschine im Motor
   (Zielwert + Zeitstempel, Umschalten aus einem Regel-Thread), Notaus
   greift sofort.
2. `Motor._last_dir` wird bei `set(0)`/`stop()` nie zurückgesetzt → auch nach
   minutenlangem Stillstand kostet die nächste Gegenrichtung 1 s Pause.
   Zeitbasiert machen (Pause nur, wenn der Motor kürzlich lief).
3. Kopfkommentar/Docstrings in `uboot_server.py` veraltet (pigpio/DMA,
   „A3 N.C.“, Leck >1 V, Motor-Docstring „L298N“).
4. 5-V-Schiene wird pro Telemetrie-Sample 4× gewandelt (einmal direkt, je
   einmal pro Stromkanal) → einmal lesen und weiterreichen.
5. Logger-Schema ohne `voltage_5v` → Spalte + Migration
   (`ALTER TABLE … ADD COLUMN`) für bestehende DBs, Server und Client.
6. Client: kein Button/Shortcut für `calibrate_current`.
7. Client: `SetProcessDpiAwareness(2)` (per Monitor) → `1` (systemweit);
   Tk kann kein echtes Per-Monitor-DPI.
8. Client: DB-Pfad relativ zum Arbeitsverzeichnis → bei der PyInstaller-exe
   neben die exe bzw. ins Benutzerverzeichnis legen.
9. `tools/gen_demo_db.py` nutzt noch Leckschwelle 1,0 V → 1,5 V und
   simulierte Sensorwerte anheben.
10. `TelemetryLogger` + Schema dupliziert → gemeinsames Modul.
11. Konstanten (Pins, Schwellen, Faktoren) in eine Config-Datei.
12. Tiefenregelung Bang-Bang ±5 cm → Hysterese/PI, Pumpen evtl. per PWM.
13. Entscheidung offen: bei Verbindungsverlust automatisch auftauchen?
14. Tests ohne Hardware: gpiozero `MockFactory`, Fake-ADS1115 → Watchdog,
    Pumpen-Mutex, Override, Richtungswechsel, Notaus testbar machen.
15. Linux-Client: läuft (Xvfb/Ubuntu getestet), Trigger-Achsen in
    `Gamepad.get_triggers()` mit echtem Controller prüfen.

## Bekannte Fallen

- Client-Host "auto" probiert 192.168.1.20, uboot, uboot.local, 192.168.222.110,
  169.254.19.143 (Pi-eth0-Link-Local) der Reihe nach.
- Video-Pfad: aiortc puffert dekodierte Frames UNBEGRENZT → im Client immer
  Rückstau verwerfen (nur neuestes Frame), sonst Sekunden Lag + RAM-Leck.
  Skalierung per `frame.reformat()` (libswscale) im Video-Thread, Tk-Bild per
  `PhotoImage.paste()` wiederverwenden, Resize entprellt (150 ms).
- `TelemetryLogger._run`: bei leerem Batch Timeout NICHT auf 0 laufen lassen
  (war Busy-Loop mit 100 % CPU, im Client behoben, im Server noch offen).
- Pi 5 hat keinen HW-H.264-Encoder, Raspbian ist 32-bit (armhf) → Kamera
  kodiert in Software (OpenH264). `dtoverlay=w1-gpio` ist aktiv ohne echten
  Sensor und kostet ~70 % eines Kerns (prüfen, ob abschaltbar).

- **Tkinter ist nicht thread-safe.** Aus Background-Threads nie `after()`
  oder Widgets anfassen, nur `App._post_to_ui()` (Queue im Mainloop). Sonst auf
  Windows `Fatal Python error: PyEval_RestoreThread`.
- Linux/X11 schickt bei gehaltener Taste Release+Press-Paare (Auto-Repeat)
  → `_on_key_release` verzögert dort um 40 ms. SDL fängt SIGINT/SIGTERM ab
  → eigener Signal-Handler ruft `_on_close`.
- DuckDB: Unix-Zeit mit `to_timestamp(ts)`, nicht SQLite-`datetime()`.

## Deploy auf den Pi

```bash
rsync -av pi/ simon@uboot:~/uboot/
ssh simon@uboot 'sudo systemctl restart uboot && journalctl -u uboot -n 20'
```

Erste Log-Zeile nennt das PWM-Backend (muss `lgpio` sein). Live-Logs:
`journalctl -u uboot -f`.
