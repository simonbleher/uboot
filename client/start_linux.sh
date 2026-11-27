#!/usr/bin/env bash
# Startet den U-Boot-Client unter Linux.
#
#   ./start_linux.sh              Host automatisch suchen
#   ./start_linux.sh 192.168.1.20 fester Host
#
# Beim ersten Start wird client/.venv angelegt und requirements.txt
# installiert. Systempakete (Debian/Ubuntu):
#   sudo apt install python3-venv python3-tk
# Optional RTSP-Fallback:  sudo apt install vlc && .venv/bin/pip install python-vlc
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
PY="${PYTHON:-python3}"

if ! "$PY" -c "import tkinter" 2>/dev/null; then
    echo "Tkinter fehlt. Installieren mit:  sudo apt install python3-tk" >&2
    exit 1
fi

if [ ! -x .venv/bin/python ]; then
    echo "Lege .venv an und installiere Abhängigkeiten ..."
    "$PY" -m venv .venv
    .venv/bin/pip install --upgrade pip
    .venv/bin/pip install -r requirements.txt
    touch .venv/.req-stamp
elif [ requirements.txt -nt .venv/.req-stamp ]; then
    .venv/bin/pip install -r requirements.txt
    touch .venv/.req-stamp
fi

# Telemetrie-DB (uboot_telemetry.db) landet wie unter Windows im
# Arbeitsverzeichnis, hier also in client/.
exec .venv/bin/python uboot_client_v2.py "$@"
