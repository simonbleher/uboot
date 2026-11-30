# U-Boot Stream-Deck-Plugin

Stream-Deck-Plugin (SDK v2, Node.js 24, Stream Deck ab 7.1) für den U-Boot-Pi.
Alles läuft über SSH mit Schlüssel. Der Steuer-Server auf Port 8765 wird nicht
angefasst, weil er nur einen Client gleichzeitig zulässt.

## Tasten

| Taste | Funktion |
|---|---|
| Status / Ping | Pi online? Steuer-Server läuft? Client verbunden? Drücken = SSH-Ping in ms |
| Temperatur | Live-CPU-Temperatur, farbig, rot umrandet bei Drosselung/Unterspannung |
| Kamera an/aus | `systemctl start/stop mediamtx` |
| Video im Browser | öffnet `http://<host>:8889/cam` |
| Client öffnen | startet `uboot_client.exe` |
| SSH-Terminal | öffnet `ssh simon@<host>` in einem Fenster |
| Server-Dienst neu starten | `systemctl restart uboot` (2x drücken) |
| Pi neu starten | `systemctl reboot` (2x drücken) |
| Pi herunterfahren | `systemctl poweroff` (2x drücken) |

Bei den gefährlichen Tasten wird die Taste nach dem ersten Druck rot („SICHER?“);
nur ein zweiter Druck innerhalb von 4 Sekunden führt sie aus.

## Einstellungen (in jeder Taste, gelten global)

- **Host**: `auto` (probiert 192.168.1.20, uboot, uboot.local, 192.168.222.110) oder fester Name/IP
- **SSH-Benutzer**: Standard `simon`
- **Abfrage (s)**: Abfrageintervall, Standard 5
- **Client-Pfad**: Pfad zu `uboot_client.exe`
- Button **Verbindung testen**

## Voraussetzungen auf einem neuen PC

1. SSH-Schlüssel des PCs auf dem Pi hinterlegen: `ssh-copy-id simon@uboot`
   (unter Windows: Inhalt von `%USERPROFILE%\.ssh\id_ed25519.pub` an `~/.ssh/authorized_keys` auf dem Pi anhängen).
   Test: `ssh -o BatchMode=yes simon@uboot hostname` muss ohne Passwort gehen.
2. `release\de.simonbleher.uboot.streamDeckPlugin` doppelklicken.
3. Tasten aus der Kategorie „U-Boot“ aufs Deck ziehen, Host/Client-Pfad einstellen.

## Entwickeln

```
npm install
npm run build      # bundelt src/ nach de.simonbleher.uboot.sdPlugin/bin/plugin.js
                   # + THIRD_PARTY_NOTICES.txt und LICENSE ins .sdPlugin
npm run validate
npm run pack       # erzeugt release/de.simonbleher.uboot.streamDeckPlugin
npx streamdeck restart de.simonbleher.uboot
python tools/make_icons.py       # statische Icons neu erzeugen
node tools/preview.mjs out.html  # Vorschau der Tastenbilder
python tools/make_profile.py <ProfilesV3-Ordner> <Model> <DeviceUUID> [ZurückProfil]
```

Auf Obelix ist der Plugin-Ordner per `streamdeck link` verlinkt, ein `npm run build`
plus Restart reicht also.
