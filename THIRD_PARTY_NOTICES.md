# Fremdkomponenten

Der eigene Code dieses Repos steht unter der [MIT-Lizenz](LICENSE).
Die fertigen Programme (Client für Windows und Linux, Stream-Deck-Plugin)
enthalten zusätzlich Fremdsoftware unter eigenen Lizenzen. Die vollständigen
Lizenztexte liegen jeweils im Ordner `licenses/` neben dem Programm bzw. in
`THIRD_PARTY_NOTICES.txt` im Plugin.

## Client (`uboot_client`, Windows und Linux)

| Komponente | Lizenz |
|---|---|
| Python | PSF-2.0 |
| Tcl/Tk (tkinter) | Tcl/Tk-Lizenz (BSD-artig) |
| PyInstaller-Bootloader | GPL-2.0 mit Bootloader-Ausnahme |
| aiortc, aioice, pylibsrtp (inkl. libsrtp) | BSD-3-Clause |
| PyAV (`av`) | BSD-3-Clause |
| FFmpeg (in PyAV) | LGPL-3.0-or-later |
| **x264, x265 (in PyAV)** | **GPL-2.0-or-later** |
| libvpx, opus, dav1d, SVT-AV1, libwebp, zlib u. a. (in PyAV) | BSD/MIT/zlib |
| pygame | LGPL-2.1 |
| SDL2, SDL2_image/mixer/ttf (in pygame) | zlib |
| Pillow (inkl. libjpeg-turbo, libpng, freetype u. a.) | MIT-CMU u. a. |
| cryptography, pyOpenSSL (inkl. OpenSSL) | Apache-2.0 / BSD-3-Clause |
| httpx, httpcore, anyio, h11, idna, dnspython, pyee, ifaddr, cffi, google-crc32c | BSD/MIT/ISC/Apache-2.0 |
| certifi | MPL-2.0 |

Die genaue Paketliste mit Versionen und Lizenztexten erzeugt
`client/collect_licenses.py` beim Build (`licenses/THIRD_PARTY_LICENSES.txt`).

### GPL/LGPL

Weil die PyAV-Wheels x264 und x265 enthalten, wird das gebündelte Programm
als Ganzes unter den Bedingungen der GPL weitergegeben. Der eigene Quellcode
bleibt MIT-lizenziert (GPL-kompatibel). FFmpeg, pygame und SDL liegen als
eigene DLLs bzw. `.so`-Dateien in `_internal/` und können durch eigene
Builds ersetzt werden.

Quellcode der GPL/LGPL-Komponenten:

- FFmpeg samt x264/x265 und Build-Skripten, wie von PyAV verwendet:
  <https://github.com/PyAV-Org/pyav-ffmpeg> und <https://github.com/PyAV-Org/PyAV>
- FFmpeg: <https://ffmpeg.org/download.html>
- x264: <https://code.videolan.org/videolan/x264>
- x265: <https://bitbucket.org/multicoreware/x265_git>
- pygame: <https://github.com/pygame/pygame>, SDL: <https://github.com/libsdl-org>
- PyInstaller: <https://github.com/pyinstaller/pyinstaller>

Auf Anfrage (Issue in diesem Repo) stellen wir den zur jeweiligen
Release-Version passenden Quellcode dieser Komponenten bereit, mindestens
drei Jahre nach dem Release.

## Stream-Deck-Plugin

`bin/plugin.js` bündelt `@elgato/streamdeck`, `@elgato/utils`,
`@elgato/schemas`, `@streamdeck/core` (Corsair Memory Inc.), `ws` und `zod`,
alle MIT. Die Texte erzeugt `npm run build` in
`de.simonbleher.uboot.sdPlugin/THIRD_PARTY_NOTICES.txt`.
Die Icons sind eigene Werke (`streamdeck/tools/make_icons.py`).

## Nur auf dem Pi bzw. nicht weitergegeben

mediamtx (MIT), gpiozero (BSD-3-Clause), lgpio (Unlicense),
Adafruit-ADS1x15 (MIT) sowie die Pakete der `tools/` (duckdb, matplotlib, …)
werden per Paketmanager installiert und nicht mit diesem Repo verteilt.
