# U-Boot-Steuerung

Ferngesteuertes Modell-U-Boot: Raspberry Pi 5 im Rumpf, Leitstand auf dem
Laptop, Verbindung per LAN. Video über WebRTC, Steuerung per Tastatur oder
Xbox-Controller, autonomes Tauchen auf Zieltiefe, Telemetrie-Logging auf
beiden Seiten. Entstanden als Schulprojekt; eine Simulation der Tiefenregelung
läuft auf [simon-bleher.de](https://simon-bleher.de/#uboot).

**Auf einen Blick**

- Steuer-Server in Python auf dem Pi, Protokoll: ein JSON-Objekt pro Zeile über TCP
- Tiefenregelung auf ±5 cm, autonomes Auf- und Abtauchen mit 60 s Timeout
- Sicherheit: Watchdog (1 s), Notaus, Leckerkennung mit automatischem Auftauchen,
  jeder Handeingriff bricht die Autonomie ab
- Telemetrie mit 5 Hz, auf Boot und Laptop in SQLite protokolliert, Auswertung mit DuckDB
- Leitstand für Windows und Linux, Builds per GitHub Actions; dazu ein Stream-Deck-Plugin
- Power-Board als KiCad-Schaltplan

![Telemetrie-Plot mit Leck-Event (Demo-Daten)](docs/plot_compare_leak.png)

## Aufbau

| Ordner      | Läuft auf | Inhalt |
|-------------|-----------|--------|
| `pi/`       | Raspberry Pi 5 | Steuer-Server, systemd-Units, MediaMTX-Config, Motortest |
| `client/`   | Laptop (Windows/Linux) | GUI mit Video, Telemetrie, Gamepad; PyInstaller-Specs |
| `tools/`    | Laptop | Telemetrie-Plots, Demo-Datenbank, Gamepad-Drift-Test |
| `streamdeck/` | Laptop | Stream-Deck-Plugin: Status, Temperatur, Kamera, Client, Reboot/Aus ([Anleitung](streamdeck/README.md)) |
| `hardware/` | KiCad | Schaltplan Power-Board |

## Pi einrichten

```bash
sudo apt install -y python3-lgpio python3-gpiozero
pip install -r pi/requirements.txt --break-system-packages

# MediaMTX (ARM64)
wget https://github.com/bluenviron/mediamtx/releases/latest/download/mediamtx_linux_arm64.tar.gz
mkdir -p ~/mediamtx && tar xzf mediamtx_linux_arm64.tar.gz -C ~/mediamtx
cp pi/mediamtx.yml ~/mediamtx/

# Code + Dienste
rsync -av pi/ ~/uboot/
sudo cp pi/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mediamtx uboot
journalctl -u uboot -f
```

Motoren ohne Server testen: `pi/scripts/motor_test.sh`

## Laptop

```bash
pip install -r client/requirements.txt
python client/uboot_client.py
```

Als Windows-exe: `pyinstaller client/uboot_client.spec`
(`uboot_client_debug.spec` mit Konsole für Tracebacks).

**Linux** (getestet mit Ubuntu 24.04, Python 3.12):

```bash
sudo apt install python3-venv python3-tk   # einmalig
client/start_linux.sh                      # legt beim 1. Start client/.venv an
client/start_linux.sh 192.168.1.20         # optional fester Host
```

Strg+C im Terminal beendet den Client sauber. Fertige Builds für Windows
und Linux baut der Workflow *Client-Release* (Actions → Run workflow, Tag
angeben) und hängt sie an ein GitHub-Release; dieselbe
`uboot_client.spec` funktioniert auch unter Linux.

| Taste        | Gamepad | Aktion |
|--------------|---------|--------|
| W/A/S/D      | L-Stick | fahren |
| Q / E        |         | nur linker / rechter Motor |
| ↑ / ↓ halten | RT / LT | Pumpe hoch / runter |
| L / F        | X / Y   | Licht / Lüfter |
| Enter        | A       | auftauchen (autonom) |
| T            | LB      | auf eingegebene Tiefe tauchen |
| K            | Start   | Tiefe neu kalibrieren |
| Esc          | RB      | autonome Fahrt abbrechen |
| Leertaste    | B       | NOTAUS |

Jede manuelle Steuereingabe beendet eine laufende autonome Fahrt sofort.

## Auswertung

```bash
pip install -r tools/requirements.txt
python tools/plot_telemetry.py --db uboot_telemetry.db             # Sessions listen
python tools/plot_telemetry.py 3 --db uboot_telemetry.db --compare # Server vs. Client
```

Demo-Daten: `python tools/gen_demo_db.py` → `uboot_telemetry_demo.db`.

Hardware, Protokoll und Sicherheitslogik: [docs/TECHNIK.md](docs/TECHNIK.md).

## Lizenz

Eigener Code: [MIT](LICENSE). Die gebauten Programme enthalten Fremdsoftware
(u. a. FFmpeg mit x264/x265 unter GPL/LGPL, pygame unter LGPL), siehe
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Lokale Builds:
nach `pyinstaller uboot_client.spec` noch `python collect_licenses.py dist/uboot_client`
in `client/` ausführen.
