"""
uboot_client.py - läuft auf dem Laptop (Linux + Windows).

GUI zur Steuerung des U-Boots inkl. eingebetteter Video-Anzeige.
Passt zum aktuellen uboot_server.py (Commands: drive, light, fan, pump_up,
pump_down, led, calibrate, surface, dive_to, abort, estop, ping).

Video-Backends (in dieser Reihenfolge probiert):
    1. WebRTC (aiortc + Pillow)   - niedrigste Latenz, ~100-200 ms
    2. RTSP (python-vlc + VLC)    - mittlere Latenz, ~300-500 ms
    3. Hinweis + Browser-Button   - wenn nichts geht

Voraussetzungen:
    pip install aiortc httpx pillow       # WebRTC (empfohlen)
    pip install python-vlc                # Fallback
    pip install pygame                    # Xbox-/Gamepad-Support

    Auf Linux brauchst du zusätzlich ffmpeg-Libs (für PyAV das aiortc nutzt):
      sudo apt install libavformat-dev libavcodec-dev libavutil-dev \\
                       libswscale-dev libswresample-dev libavdevice-dev

    Für RTSP-Fallback VLC installieren (gleiche Bitness wie Python):
      Windows: https://www.videolan.org/
      Linux:   sudo apt install vlc

Steuerung Tastatur:
    W/S            vor/zurück
    A/D            drehen
    Q/E            nur linker / rechter Motor (Solo-Spin)
    Pfeil oben     Pumpe HOCH (halten)
    Pfeil unten    Pumpe RUNTER (halten)
    L              Frontlicht togglen
    F              Kamera-Lüfter togglen
    Return/Enter   Auftauchen (autonom)
    T              Tauchen auf eingegebene Tiefe (autonom)
    K              Tiefen-Offset rekalibrieren
    Esc            autonome Op abbrechen
    Leertaste      NOTAUS

Steuerung Xbox-Controller (SDL2-Mapping):
    Linker Stick   fahren (Y vor/zurück, X drehen)
    LT             Pumpe runter (halten)
    RT             Pumpe hoch (halten)
    A              Auftauchen (Surface)
    B              NOTAUS
    X              Frontlicht togglen
    Y              Lüfter togglen
    LB             Tauchen auf eingegebene Tiefe
    RB             Abort (autonome Op abbrechen)
    Start          Kalibrieren
"""

import asyncio
import ctypes
import json
import os
import platform
import queue
import socket
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import webbrowser
from urllib.parse import urljoin

# WebRTC-Backend
try:
    from aiortc import (RTCPeerConnection, RTCSessionDescription,
                        RTCConfiguration)
    import httpx
    HAS_AIORTC = True
except ImportError:
    HAS_AIORTC = False

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

HAS_WEBRTC = HAS_AIORTC and HAS_PIL

# RTSP-Fallback
try:
    import vlc
    HAS_VLC = True
except (ImportError, OSError) as e:
    print(f"VLC nicht verfügbar: {e}")
    HAS_VLC = False

# Gamepad
if platform.system() != "Windows":
    # pygame.init() öffnet sonst auch das Audio-Gerät (ALSA/Pulse) - unnötig
    # und auf Linux ohne Soundkarte nur Fehlermeldungen.
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
try:
    import pygame
    HAS_PYGAME = True
except ImportError:
    HAS_PYGAME = False


# "auto" probiert HOST_CANDIDATES der Reihe nach durch (kurzer Timeout je
# Host) und nimmt den ersten, der auf DEFAULT_PORT antwortet.
#   192.168.1.20     Pi eth0, feste IP (Laptop per LAN-Kabel direkt dran,
#                    Laptop-Adapter auf z.B. 192.168.1.10/24 stellen)
#   uboot / .local   Hostname bzw. mDNS (WLAN oder LAN)
#   192.168.222.110  Pi im Heim-WLAN
#   169.254.19.143   Pi eth0 Link-Local (Laptop-LAN ohne IP-Konfig)
AUTO_HOST       = "auto"
HOST_CANDIDATES = ["192.168.1.20", "uboot", "uboot.local",
                   "192.168.222.110", "169.254.19.143"]
DEFAULT_HOST    = AUTO_HOST
AUTO_TIMEOUT    = 1.5       # s Connect-Timeout pro Kandidat im Auto-Modus
DEFAULT_PORT   = 8765
RTSP_PORT      = 8554
WEBRTC_PORT    = 8889
CAM_PATH       = "cam"

CONTROL_HZ     = 20
JOY_DEADZONE   = 0.10
TRIGGER_THRESH = 0.30      # ab wann LT/RT als "gedrückt" zählt
IS_WINDOWS     = platform.system() == "Windows"
KEY_RELEASE_DEBOUNCE_MS = 40   # nur Linux/X11: Auto-Repeat-Filter
RENDER_HZ      = 30        # Frame-Polling-Rate fürs Canvas
# libswscale-Interpolation beim Skalieren auf Fenstergröße:
# "BILINEAR" schnell, "BICUBIC" schärfer, "LANCZOS" am schärfsten/teuerste
SCALE_INTERP   = "BICUBIC"


# ================================================================ Video
# Beide Panels teilen ein Interface:
#   .play(host)
#   .stop()
#   .destroy()


# ---------------------------------------------------------------- WebRTC

class _WebRTCWorker:
    """Eigener Thread mit asyncio-loop und WebRTC-Connection.

    Spricht den MediaMTX WHEP-Endpoint per HTTP, empfängt Video-Frames
    und pusht sie als RGB-numpy-Arrays in frame_q. Bei stop() wird die
    WHEP-Resource per DELETE abgemeldet, sonst hält MediaMTX den Stream.
    """

    def __init__(self, url, frame_q, on_status, target_size):
        self.url = url                  # http://host:8889/path/whep
        self.frame_q = frame_q
        self.on_status = on_status
        self.target_size = target_size  # () -> (w, h) der Anzeigefläche
        self._thread = None
        self._loop = None
        self._pc = None
        self._whep_resource = None
        self._running = False

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._thread_main, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None

    # --- Thread / Loop ---
    def _thread_main(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._setup())
            loop.run_forever()
        except Exception as e:
            self.on_status(f"WebRTC-Fehler: {e}")
        finally:
            # Pending Tasks canceln
            try:
                pending = asyncio.all_tasks(loop=loop)
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            try:
                loop.run_until_complete(self._teardown())
            except Exception as e:
                print(f"[webrtc] teardown: {e}")
            try: loop.close()
            except Exception: pass

    async def _setup(self):
        # Keine STUN-Server: wir sind im LAN, brauchen nur Host-Candidates.
        # Spart die Gathering-Wartezeit und vermeidet externe DNS/Calls.
        self._pc = RTCPeerConnection(
            configuration=RTCConfiguration(iceServers=[])
        )
        # Nur Video - die Kamera hat keinen Ton, ein Audio-Transceiver
        # kostet nur ICE/DTLS-Overhead.
        self._pc.addTransceiver("video", direction="recvonly")

        @self._pc.on("track")
        def on_track(track):
            if track.kind == "video":
                asyncio.create_task(self._consume_video(track))

        @self._pc.on("connectionstatechange")
        async def on_state():
            s = self._pc.connectionState
            if s in ("failed", "closed", "disconnected"):
                self.on_status(f"WebRTC: {s}")

        offer = await self._pc.createOffer()
        await self._pc.setLocalDescription(offer)
        await self._wait_ice()

        # WHEP-Signaling: POST SDP-Offer -> SDP-Answer + Location-Header
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(
                self.url,
                content=self._pc.localDescription.sdp,
                headers={"Content-Type": "application/sdp"},
            )
            r.raise_for_status()
            answer_sdp = r.text
            self._whep_resource = r.headers.get("Location")

        await self._pc.setRemoteDescription(
            RTCSessionDescription(sdp=answer_sdp, type="answer")
        )
        self.on_status("WebRTC verbunden")

    async def _wait_ice(self, timeout=2.0):
        if self._pc.iceGatheringState == "complete":
            return
        ev = asyncio.Event()

        @self._pc.on("icegatheringstatechange")
        def _on_change():
            if self._pc.iceGatheringState == "complete":
                ev.set()
        try:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass        # mit den vorhandenen Candidates weitermachen

    async def _consume_video(self, track):
        while self._running:
            try:
                frame = await track.recv()
            except Exception:
                break
            # aiortc puffert dekodierte Frames in einer UNBEGRENZTEN Queue.
            # Kommt die Anzeige kurz nicht hinterher, wächst sie endlos ->
            # Sekunden Verzögerung + RAM-Leck. Daher: Rückstau verwerfen und
            # immer nur das neueste Frame anzeigen.
            q = getattr(track, "_queue", None)
            if q is not None:
                while q.qsize() > 0:
                    nxt = q.get_nowait()
                    if nxt is None:          # Stream-Ende-Marker
                        q.put_nowait(None)
                        break
                    frame = nxt
            # Skalieren + YUV->RGB in EINEM Schritt per libswscale (C, im
            # Worker-Thread) statt PIL-Resize im Tk-Thread. Zielgröße =
            # aktuelle Canvas-Größe, Seitenverhältnis bleibt erhalten.
            try:
                cw, ch = self.target_size()
                ratio = min(cw / frame.width, ch / frame.height)
                w = max(2, int(frame.width * ratio) & ~1)
                h = max(2, int(frame.height * ratio) & ~1)
                img = frame.reformat(width=w, height=h, format="rgb24",
                                     interpolation=SCALE_INTERP
                                     ).to_image()   # fertiges PIL-Bild
            except Exception:
                continue
            # älteste Frame wegwerfen wenn Queue voll (Latenz statt Backpressure)
            if self.frame_q.full():
                try: self.frame_q.get_nowait()
                except queue.Empty: pass
            try:
                self.frame_q.put_nowait(img)
            except queue.Full:
                pass

    async def _teardown(self):
        if self._whep_resource:
            try:
                resource_url = self._whep_resource
                if not resource_url.lower().startswith("http"):
                    resource_url = urljoin(self.url, resource_url)
                async with httpx.AsyncClient(timeout=2.0) as client:
                    await client.delete(resource_url)
            except Exception:
                pass
            self._whep_resource = None
        if self._pc:
            try:
                await self._pc.close()
            except Exception:
                pass
            self._pc = None


class WebRTCVideoPanel(ttk.Frame):
    """Embedded WebRTC-Player via aiortc + PIL/Tk."""

    def __init__(self, parent, on_status, width=480, height=270):
        super().__init__(parent)
        self.on_status = on_status
        self.canvas = tk.Canvas(self, bg="black",
                                width=width, height=height,
                                highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        self._frame_q = queue.Queue(maxsize=3)
        self._worker = None
        self._tkimg = None            # Referenz halten (sonst GC)
        self._img_item = None         # Canvas-Item, wird wiederverwendet
        self._resize_job = None
        self._pending_size = (width, height)
        self._cw, self._ch = width, height

        self.canvas.bind("<Configure>",
                         lambda e: self._on_resize(e.width, e.height))
        self._poll_id = self.after(int(1000 / RENDER_HZ), self._poll_frames)

    def _on_resize(self, w, h):
        # Entprellt: Beim Aufziehen/Maximieren feuert <Configure> viele Male.
        # Würde jede Zwischengröße sofort an den Video-Thread gehen, legt
        # Tk pro Frame ein neues Riesen-PhotoImage an -> Sekunden Ruckeln.
        # Stattdessen erst 150 ms nach der letzten Größenänderung umstellen;
        # bis dahin bleibt das alte Bild zentriert stehen.
        self._pending_size = (max(1, w), max(1, h))
        self._recenter()
        if self._resize_job is not None:
            try: self.after_cancel(self._resize_job)
            except Exception: pass
        self._resize_job = self.after(150, self._apply_resize)

    def _apply_resize(self):
        self._resize_job = None
        self._cw, self._ch = self._pending_size
        if self._img_item is not None:
            self.canvas.coords(self._img_item, self._cw // 2, self._ch // 2)

    def _recenter(self):
        if self._img_item is not None:
            w, h = self._pending_size
            self.canvas.coords(self._img_item, w // 2, h // 2)

    def play(self, host):
        self.stop()
        url = f"http://{host}:{WEBRTC_PORT}/{CAM_PATH}/whep"
        self._worker = _WebRTCWorker(url, self._frame_q, self.on_status,
                                     lambda: (self._cw, self._ch))
        self._worker.start()

    def stop(self):
        if self._worker:
            self._worker.stop()
            self._worker = None
        while not self._frame_q.empty():
            try: self._frame_q.get_nowait()
            except queue.Empty: break

    def _poll_frames(self):
        # Nur das NEUESTE Frame anzeigen, ältere verwerfen (Latenz).
        img = None
        while True:
            try:
                img = self._frame_q.get_nowait()
            except queue.Empty:
                break
        if img is not None:
            try:
                pil = img                    # schon skaliertes PIL-Bild
                cx, cy = (self._pending_size[0] // 2,   # aktuelle Mitte,
                          self._pending_size[1] // 2)   # auch beim Aufziehen
                if self._tkimg is not None and \
                        (self._tkimg.width(), self._tkimg.height()) == pil.size:
                    # Gleiche Größe: Pixel in bestehendes PhotoImage kopieren,
                    # kein neues Tk-Objekt, kein Canvas-Item neu anlegen.
                    self._tkimg.paste(pil)
                    self.canvas.coords(self._img_item, cx, cy)
                else:
                    self._tkimg = ImageTk.PhotoImage(pil)
                    if self._img_item is None:
                        self._img_item = self.canvas.create_image(
                            cx, cy, image=self._tkimg)
                    else:
                        self.canvas.itemconfigure(self._img_item,
                                                  image=self._tkimg)
                        self.canvas.coords(self._img_item, cx, cy)
            except Exception as e:
                print(f"[render] {e}")
        self._poll_id = self.after(int(1000 / RENDER_HZ), self._poll_frames)

    def destroy(self):
        try: self.after_cancel(self._poll_id)
        except Exception: pass
        self.stop()
        super().destroy()


# ---------------------------------------------------------------- RTSP/VLC

class RTSPVideoPanel(ttk.Frame):
    """Fallback: VLC + RTSP. Strukturell höhere Latenz als WebRTC."""

    def __init__(self, parent, width=480, height=270):
        super().__init__(parent)
        self.canvas = tk.Frame(self, bg="black", width=width, height=height)
        self.canvas.pack(fill="both", expand=True)

        self._instance = vlc.Instance(
            "--no-audio",
            "--no-stats",
            "--no-snapshot-preview",
            "--no-video-title-show",
            "--network-caching=50",
            "--live-caching=50",
            "--sout-mux-caching=0",
            "--file-caching=0",
            "--rtsp-tcp",
            "--clock-jitter=0",
            "--clock-synchro=0",
            "--drop-late-frames",
            "--skip-frames",
            "--avcodec-fast",
            "--avcodec-hw=none",
        )
        self._player = self._instance.media_player_new()
        self._attached = False

    def attach(self):
        if self._attached:
            return
        wid = self.canvas.winfo_id()
        sysname = platform.system()
        if sysname == "Windows":
            self._player.set_hwnd(wid)
        elif sysname == "Darwin":
            self._player.set_nsobject(wid)
        else:
            self._player.set_xwindow(wid)
        self._attached = True

    def play(self, host):
        self.attach()
        url = f"rtsp://{host}:{RTSP_PORT}/{CAM_PATH}"
        media = self._instance.media_new(url)
        media.add_options("network-caching=50", "live-caching=50",
                          ":rtsp-tcp")
        self._player.set_media(media)
        self._player.play()

    def stop(self):
        try: self._player.stop()
        except Exception: pass


# ---------------------------------------------------------------- Netzwerk

class Connection:
    """TCP-Client, JSON-Line-Protokoll, eigene Send/Recv-Threads."""

    def __init__(self, on_telemetry, on_status):
        self.sock = None
        self.send_q = queue.Queue(maxsize=100)
        self.running = False
        self.on_telemetry = on_telemetry
        self.on_status = on_status

    def connect(self, hosts, port, on_connected=None):
        """hosts: ein Host-String oder eine Liste (wird der Reihe nach
        probiert). on_connected(host) wird mit dem erfolgreichen Host
        aufgerufen (aus dem Connect-Thread)."""
        self.disconnect()
        if isinstance(hosts, str):
            hosts = [hosts]
        threading.Thread(target=self._connect_thread,
                         args=(list(hosts), port, on_connected),
                         daemon=True).start()

    def _connect_thread(self, hosts, port, on_connected):
        timeout = AUTO_TIMEOUT if len(hosts) > 1 else 3.0
        sock, host, last_err = None, None, None
        for h in hosts:
            try:
                self.on_status(f"verbinde {h}:{port} ...")
                s = socket.create_connection((h, port), timeout=timeout)
                sock, host = s, h
                break
            except Exception as e:
                last_err = e
        if sock is None:
            tried = ", ".join(hosts)
            self.on_status(f"Fehler: kein Pi erreichbar ({tried}): {last_err}")
            self.running = False
            return
        try:
            sock.settimeout(None)
            self.sock = sock
            self.running = True
            self.on_status(f"verbunden mit {host}:{port}")
            if on_connected:
                on_connected(host)
            threading.Thread(target=self._send_loop, daemon=True).start()
            self._recv_loop()
        except Exception as e:
            self.on_status(f"Fehler: {e}")
            self.running = False

    def _send_loop(self):
        while self.running and self.sock:
            try:
                msg = self.send_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.sock.sendall((json.dumps(msg) + "\n").encode())
            except OSError as e:
                self.on_status(f"Sende-Fehler: {e}")
                self.running = False
                return

    def _recv_loop(self):
        buf = b""
        while self.running and self.sock:
            try:
                data = self.sock.recv(4096)
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("type") == "telemetry":
                    self.on_telemetry(msg)
        self.running = False
        self.on_status("getrennt")

    def send(self, msg):
        if self.running:
            try:
                self.send_q.put_nowait(msg)
            except queue.Full:
                pass

    def disconnect(self):
        self.running = False
        if self.sock:
            try: self.sock.close()
            except OSError: pass
            self.sock = None


# ---------------------------------------------------------------- Gamepad

class Gamepad:
    """Xbox-Controller (SDL2-Mapping) über pygame."""

    BTN_A     = 0
    BTN_B     = 1
    BTN_X     = 2
    BTN_Y     = 3
    BTN_LB    = 4
    BTN_RB    = 5
    BTN_BACK  = 6
    BTN_START = 7

    def __init__(self):
        self.joy = None
        self._prev_buttons = set()
        self._init()

    def _init(self):
        if not HAS_PYGAME:
            return
        try:
            pygame.init()
            pygame.joystick.init()
            if pygame.joystick.get_count() > 0:
                self.joy = pygame.joystick.Joystick(0)
                self.joy.init()
        except Exception as e:
            print(f"Joystick init failed: {e}")

    def name(self):
        return self.joy.get_name() if self.joy else None

    def is_present(self):
        return self.joy is not None

    def pump(self):
        if HAS_PYGAME:
            try: pygame.event.pump()
            except Exception: pass

    def get_stick(self):
        """Linker Stick -> (fwd, turn) mit Deadzone."""
        if not self.joy:
            return 0.0, 0.0
        try:
            fwd  = -self.joy.get_axis(1)
            turn =  self.joy.get_axis(0)
            if abs(fwd)  < JOY_DEADZONE: fwd  = 0.0
            if abs(turn) < JOY_DEADZONE: turn = 0.0
            return fwd, turn
        except Exception:
            return 0.0, 0.0

    def get_triggers(self):
        """(LT, RT) jeweils [0, 1]. Linux: LT=Axis2/RT=Axis5,
        Windows XInput: LT=Axis4/RT=Axis5."""
        if not self.joy:
            return 0.0, 0.0
        try:
            n = self.joy.get_numaxes()
            if n < 6:
                return 0.0, 0.0
            lt_axis = 4 if platform.system() == "Windows" else 2
            lt_raw = self.joy.get_axis(lt_axis)
            rt_raw = self.joy.get_axis(5)
            return (lt_raw + 1.0) * 0.5, (rt_raw + 1.0) * 0.5
        except Exception:
            return 0.0, 0.0

    def get_button_edges(self):
        """Set der neu gedrückten Buttons (Rising Edge) seit letztem Aufruf."""
        if not self.joy:
            return set()
        cur = set()
        try:
            for i in range(self.joy.get_numbuttons()):
                if self.joy.get_button(i):
                    cur.add(i)
        except Exception:
            return set()
        edges = cur - self._prev_buttons
        self._prev_buttons = cur
        return edges


# ---------------------------------------------------------------- Logger
# Dieselbe Klasse + Schema wie im Server. Beide DBs sind dadurch
# schema-kompatibel und lassen sich später mergen oder vergleichen.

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
    """Asynchroner SQLite-Logger.

    Eigener Thread, eigene Connection. log(msg) ist non-blocking, die
    Daten landen in einer Queue. Der Worker schreibt batched (WAL,
    synchronous=NORMAL). Bei Leak-Detection wird sofort committet.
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
                # Ohne offene Daten normal blockierend warten. Vorher lief
                # der Timeout bei leerem Batch auf 0 -> get() kehrte sofort
                # zurück -> Endlosschleife mit 100 % CPU, die über den GIL
                # die ganze Oberfläche ausgebremst hat (v.a. ohne Verbindung).
                if batch:
                    timeout = max(0.01, self.flush_interval
                                  - (time.time() - last_flush))
                else:
                    timeout = self.flush_interval
                    last_flush = time.time()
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


# --------------------------------------------------------------- HiDPI
# Ohne DPI-Awareness behandelt Windows geometry() als logische Pixel und
# streckt das fertige Fenster per Bitmap hoch: unscharf. Schlimmer noch,
# bei 150 % Skalierung will ein 1180x800-Fenster 1770x1200 echte Pixel und
# passt damit nicht mehr auf einen 1080p-Schirm.

def _enable_dpi_awareness():
    """Muss vor dem ersten Tk-Fenster laufen, sonst wirkungslos."""
    if platform.system() != "Windows":
        return
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE, Windows 8.1+
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()      # Vista+
    except (AttributeError, OSError):
        pass


# ---------------------------------------------------------------- GUI

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("U-Boot Steuerung")
        self._fit_to_screen(1180, 800)

        self.conn = Connection(self._on_telemetry, self._on_status)

        self.toggles    = {"light": False, "fan": False}
        self.pump_state = {"up": False, "down": False}
        self.autonomous = False
        self.keys = set()
        self._key_release_jobs = {}     # nur Linux: verzögerte KeyRelease
        self._closing = False

        # UI-Queue für Updates aus Background-Threads.
        # Tkinter ist single-threaded; self.after() aus anderen Threads
        # crasht auf Windows (GIL-Fehler). Stattdessen pushen alle Threads
        # in diese Queue, der Main-Thread arbeitet sie im _poll_ui_queue ab.
        self._ui_queue = queue.Queue()

        self.gamepad = Gamepad()
        self.video   = None
        self.video_backend = "none"

        # Telemetrie-Logger (eigene DB, unabhängig vom Server)
        self.logger = TelemetryLogger(LOG_DB_PATH, source="client")
        self.logger.start()

        self._build_ui()
        self._bind_keys()

        # VLC braucht ein lebendiges winfo_id - winfo erst nach update verfügbar
        self.update_idletasks()
        if isinstance(self.video, RTSPVideoPanel):
            self.video.attach()

        if self.gamepad.is_present():
            self._on_status(f"Gamepad: {self.gamepad.name()}")

        self.after(int(1000 / CONTROL_HZ), self._control_tick)
        self.after(50, self._poll_ui_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if not IS_WINDOWS:
            self._install_signal_handlers()

    def _fit_to_screen(self, want_w, want_h):
        """Fenster an echte DPI und Bildschirmgroesse anpassen.

        want_* sind die Wunschmasse bei 96 dpi. Bei hoeherer Skalierung
        waechst das Fenster mit, wird aber nie groesser als der Schirm.
        """
        try:
            dpi = self.winfo_fpixels("1i")
        except tk.TclError:
            dpi = 96.0
        scale = dpi / 96.0

        # Tk bemisst Fonts und Widgets in Punkten (72 pt = 1 Zoll).
        self.tk.call("tk", "scaling", dpi / 72.0)

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # Rand fuer Taskleiste und Fensterrahmen freilassen.
        w = min(int(want_w * scale), sw - 40)
        h = min(int(want_h * scale), sh - 80)

        self.minsize(min(int(760 * scale), w), min(int(520 * scale), h))
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2),
                                       max(0, (sh - h) // 3)))

    def _post_to_ui(self, fn, *args, **kwargs):
        """Thread-sicher: fn(*args, **kwargs) später im Main-Thread ausführen.

        Wird aus Background-Threads benutzt statt self.after(0, ...).
        self.after() ist auf Windows nicht thread-safe und crasht mit
        Fatal Python error: PyEval_RestoreThread (GIL released).
        """
        try:
            self._ui_queue.put_nowait((fn, args, kwargs))
        except queue.Full:
            pass

    def _poll_ui_queue(self):
        # Läuft im Main-Thread, holt alle pending Updates ab.
        try:
            while True:
                fn, args, kwargs = self._ui_queue.get_nowait()
                try:
                    fn(*args, **kwargs)
                except Exception as e:
                    print(f"[ui] {e}")
        except queue.Empty:
            pass
        self.after(50, self._poll_ui_queue)

    # ---- UI ----
    def _build_ui(self):
        # Top-Leiste: Verbindung
        top = ttk.Frame(self); top.pack(fill="x", padx=8, pady=6)
        ttk.Label(top, text="Pi-IP:").pack(side="left")
        start_host = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_HOST
        self.host_var = tk.StringVar(value=start_host)
        self.active_host = None     # tatsächlich verbundener Host
        ttk.Combobox(top, textvariable=self.host_var, width=16,
                     values=[AUTO_HOST] + HOST_CANDIDATES
                     ).pack(side="left", padx=4)
        ttk.Label(top, text="Port:").pack(side="left")
        self.port_var = tk.StringVar(value=str(DEFAULT_PORT))
        ttk.Entry(top, textvariable=self.port_var, width=6
                  ).pack(side="left", padx=4)
        ttk.Button(top, text="Connect",
                   command=self._do_connect).pack(side="left", padx=4)
        ttk.Button(top, text="Disconnect",
                   command=self._do_disconnect).pack(side="left")
        ttk.Button(top, text="Video im Browser",
                   command=self._open_browser).pack(side="right")

        self.status_var = tk.StringVar(value="bereit")
        ttk.Label(self, textvariable=self.status_var,
                  foreground="blue").pack(fill="x", padx=8)

        # Hauptbereich
        main = ttk.Frame(self); main.pack(fill="both", expand=True,
                                          padx=8, pady=6)

        # --- Video (links) ---
        # Backend wählen: WebRTC bevorzugt, dann VLC, dann Hinweis
        if HAS_WEBRTC:
            backend_label = "Video (WebRTC, low latency)"
            self.video_backend = "webrtc"
        elif HAS_VLC:
            backend_label = "Video (RTSP, ~50 ms cache, höhere Latenz)"
            self.video_backend = "rtsp"
        else:
            backend_label = "Video (kein Backend)"
            self.video_backend = "none"

        left = ttk.LabelFrame(main, text=backend_label)
        left.pack(side="left", fill="both", expand=True, padx=(0, 4))
        if self.video_backend == "webrtc":
            self.video = WebRTCVideoPanel(left, on_status=self._on_status,
                                          width=480, height=270)
            self.video.pack(fill="both", expand=True, padx=4, pady=4)
        elif self.video_backend == "rtsp":
            self.video = RTSPVideoPanel(left, width=480, height=270)
            self.video.pack(fill="both", expand=True, padx=4, pady=4)
            ttk.Label(left, text="Für minimale Latenz: aiortc + Pillow "
                      "installieren (pip install aiortc httpx pillow).",
                      foreground="gray").pack(fill="x", padx=4, pady=(0, 4))
        else:
            ttk.Label(left,
                      text="Kein Video-Backend installiert.\n\n"
                           "WebRTC (empfohlen):\n"
                           "  pip install aiortc httpx pillow\n\n"
                           "Oder RTSP-Fallback:\n"
                           "  pip install python-vlc + VLC installieren\n\n"
                           "Workaround: 'Video im Browser' oben rechts.",
                      foreground="red", padding=20).pack(expand=True)

        # --- Steuerung (rechts) ---
        right = ttk.Frame(main)
        right.pack(side="right", fill="both", padx=(4, 0))

        # Telemetrie
        tel = ttk.LabelFrame(right, text="Telemetrie")
        tel.pack(fill="x", pady=(0, 6))
        self.tel_vars = {}
        self.tel_precision = {}
        rows = [
            ("voltage",       "12V Bus (V)",   2),
            ("voltage_5v",    "5V Bus (V)",    2),
            ("current_ctrl",  "I Ctrl (A)",    2),
            ("current_motor", "I Motor (A)",   2),
            ("current_pump",  "I Pumpe (A)",   2),
            ("pressure_bar",  "Druck (bar)",   3),
            ("depth_m",       "Tiefe abs (m)", 3),
            ("depth_cal",     "Tiefe kal (m)", 3),
            ("water_front",   "H₂O vorn (V)",  2),
            ("water_back",    "H₂O hinten (V)",2),
        ]
        for i, (k, label, prec) in enumerate(rows):
            ttk.Label(tel, text=label).grid(
                row=i, column=0, sticky="w", padx=4, pady=1)
            v = tk.StringVar(value="–")
            ttk.Label(tel, textvariable=v, width=10, anchor="e"
                      ).grid(row=i, column=1, sticky="e", padx=4)
            self.tel_vars[k] = v
            self.tel_precision[k] = prec

        self.leak_var = tk.StringVar(value="kein Leck")
        self.leak_label = ttk.Label(tel, textvariable=self.leak_var,
                                    foreground="green",
                                    font=("TkDefaultFont", 11, "bold"))
        self.leak_label.grid(row=len(rows), column=0, columnspan=2,
                             sticky="w", padx=4, pady=6)
        self.auto_var = tk.StringVar(value="Modus: manuell")
        self.auto_label = ttk.Label(tel, textvariable=self.auto_var,
                                    foreground="gray",
                                    font=("TkDefaultFont", 10, "bold"))
        self.auto_label.grid(row=len(rows) + 1, column=0, columnspan=2,
                             sticky="w", padx=4, pady=2)

        # Antrieb
        drv = ttk.LabelFrame(right, text="Antrieb")
        drv.pack(fill="x", pady=6)
        self.drive_var = tk.StringVar(value="L=+0.00   R=+0.00")
        ttk.Label(drv, textvariable=self.drive_var,
                  font=("TkFixedFont", 14)).pack(padx=4, pady=4)
        info = "WASD: fahren • Q/E: Solo-Spin • Leertaste: NOTAUS"
        if self.gamepad.is_present():
            info += "\nL-Stick: fahren • LT/RT: Pumpe runter/hoch"
        ttk.Label(drv, text=info, foreground="gray"
                  ).pack(padx=4, pady=2)

        # Aktoren (Toggle)
        tog = ttk.LabelFrame(right, text="Aktoren")
        tog.pack(fill="x", pady=6)
        self.toggle_btns = {}
        for i, (key, label) in enumerate([("light", "Licht (L)"),
                                          ("fan",   "Lüfter (F)")]):
            b = ttk.Button(tog, text=label,
                           command=lambda k=key: self._toggle(k))
            b.grid(row=0, column=i, padx=4, pady=4, sticky="ew")
            tog.columnconfigure(i, weight=1)
            self.toggle_btns[key] = b

        # Pumpen (press-and-hold)
        pump = ttk.LabelFrame(right, text="Pumpen (halten)")
        pump.pack(fill="x", pady=6)
        b_up = ttk.Button(pump, text="▲ Hoch (↑)")
        b_up.grid(row=0, column=0, padx=4, pady=4, sticky="ew")
        b_up.bind("<ButtonPress-1>",   lambda e: self._set_pump("up", True))
        b_up.bind("<ButtonRelease-1>", lambda e: self._set_pump("up", False))
        b_dn = ttk.Button(pump, text="▼ Runter (↓)")
        b_dn.grid(row=0, column=1, padx=4, pady=4, sticky="ew")
        b_dn.bind("<ButtonPress-1>",   lambda e: self._set_pump("down", True))
        b_dn.bind("<ButtonRelease-1>", lambda e: self._set_pump("down", False))
        pump.columnconfigure(0, weight=1)
        pump.columnconfigure(1, weight=1)

        # Auto-Tauchen
        auto = ttk.LabelFrame(right, text="Auto-Tauchen")
        auto.pack(fill="x", pady=6)
        row1 = ttk.Frame(auto); row1.pack(fill="x", padx=4, pady=2)
        ttk.Label(row1, text="Tiefe (m):").pack(side="left")
        self.dive_target_var = tk.StringVar(value="1.0")
        ttk.Entry(row1, textvariable=self.dive_target_var,
                  width=6).pack(side="left", padx=4)
        ttk.Button(row1, text="Tauchen (T)",
                   command=self._dive_to).pack(side="left", padx=4)
        ttk.Button(row1, text="Surface (Enter)",
                   command=self._surface).pack(side="left", padx=4)
        row2 = ttk.Frame(auto); row2.pack(fill="x", padx=4, pady=2)
        ttk.Button(row2, text="Kalibrieren (K)",
                   command=self._calibrate).pack(side="left", padx=4)
        ttk.Button(row2, text="Abbrechen (Esc)",
                   command=self._abort).pack(side="left", padx=4)

        # NOTAUS
        estop = tk.Button(self, text="NOTAUS",
                          bg="red", fg="white",
                          font=("TkDefaultFont", 18, "bold"),
                          height=2, command=self._estop)
        estop.pack(fill="x", padx=8, pady=8)

    def _open_browser(self):
        host = self.active_host or self.host_var.get()
        if host.lower() == AUTO_HOST:
            host = HOST_CANDIDATES[0]
        webbrowser.open(f"http://{host}:{WEBRTC_PORT}/{CAM_PATH}")

    # ---- Key-Bindings ----
    def _bind_keys(self):
        self.bind("<KeyPress>",   self._on_key_press)
        self.bind("<KeyRelease>", self._on_key_release)

        def maybe(action, *a):
            return lambda e: (None if self._entry_has_focus()
                              else action(*a))

        self.bind("<space>",           maybe(self._estop))
        self.bind("<KeyPress-l>",      maybe(self._toggle, "light"))
        self.bind("<KeyPress-f>",      maybe(self._toggle, "fan"))
        self.bind("<KeyPress-Return>", maybe(self._surface))
        self.bind("<KeyPress-t>",      maybe(self._dive_to))
        self.bind("<KeyPress-k>",      maybe(self._calibrate))
        self.bind("<KeyPress-Escape>", maybe(self._abort))
        self.bind("<FocusOut>", lambda e: self.keys.clear())

    def _entry_has_focus(self):
        f = self.focus_get()
        return isinstance(f, (ttk.Entry, tk.Entry))

    def _on_key_press(self, e):
        if self._entry_has_focus():
            return
        k = e.keysym.lower()
        if not IS_WINDOWS:
            # Linux/X11: Auto-Repeat-Release dieser Taste verwerfen
            pending = self._key_release_jobs.pop(k, None)
            if pending is not None:
                self.after_cancel(pending)
        self.keys.add(k)

    def _on_key_release(self, e):
        if self._entry_has_focus():
            self.keys.clear()
            return
        k = e.keysym.lower()
        if IS_WINDOWS:
            self.keys.discard(k)
            return
        # Linux/X11 schickt bei gehaltener Taste dauernd Release+Press-Paare
        # (Auto-Repeat). Release daher kurz verzögern; kommt sofort wieder
        # ein Press, war es nur Repeat und die Taste bleibt gedrückt.
        old_job = self._key_release_jobs.pop(k, None)
        if old_job is not None:
            self.after_cancel(old_job)
        self._key_release_jobs[k] = self.after(
            KEY_RELEASE_DEBOUNCE_MS, self._key_released_late, k)

    def _key_released_late(self, k):
        self._key_release_jobs.pop(k, None)
        self.keys.discard(k)

    def _install_signal_handlers(self):
        """Linux: Strg+C / kill im Terminal beendet den Client sauber.

        SDL (pygame) fängt SIGINT/SIGTERM sonst selbst ab und das Fenster
        bliebe offen. Der Handler läuft im Main-Thread, sobald Python-Code
        dran ist (spätestens im 50-ms-Poll der UI-Queue).
        """
        import signal

        def handler(signum, frame):
            if not self._closing:
                self._post_to_ui(self._on_close)
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass

    # ---- callbacks ----
    def _do_connect(self):
        try:
            host = self.host_var.get()
            port = int(self.port_var.get())
        except ValueError:
            self._on_status("ungültiger Port")
            return
        host = host.strip()
        hosts = HOST_CANDIDATES if host.lower() in ("", AUTO_HOST) else [host]
        if self.video:
            self.video.stop()
        self.conn.connect(hosts, port, on_connected=self._on_connected)

    def _on_connected(self, host):
        # Läuft im Connect-Thread -> Video-Start in den UI-Thread schieben.
        self.active_host = host
        if self.video:
            self._post_to_ui(self.video.play, host)

    def _do_disconnect(self):
        self.active_host = None
        self.conn.disconnect()
        if self.video:
            self.video.stop()

    def _on_status(self, s):
        self._post_to_ui(self.status_var.set, s)

    def _on_telemetry(self, msg):
        if self.logger is not None:
            self.logger.log(msg)
        self._post_to_ui(self._update_telemetry, msg)

    def _update_telemetry(self, msg):
        for k, var in self.tel_vars.items():
            if k in msg:
                v = msg[k]
                prec = self.tel_precision.get(k, 2)
                var.set(f"{v:.{prec}f}" if isinstance(v, (int, float))
                        else str(v))
        if msg.get("leak"):
            self.leak_var.set("⚠ LECK ERKANNT")
            self.leak_label.configure(foreground="red")
        else:
            self.leak_var.set("kein Leck")
            self.leak_label.configure(foreground="green")

        autonomous = bool(msg.get("autonomous", False))
        if autonomous and not self.autonomous:
            self.pump_state = {"up": False, "down": False}
        self.autonomous = autonomous
        if autonomous:
            self.auto_var.set("Modus: AUTONOM "
                              "(Esc/RB/Steuer-Input=Abort)")
            self.auto_label.configure(foreground="orange")
        else:
            self.auto_var.set("Modus: manuell")
            self.auto_label.configure(foreground="gray")

    # ---- Aktionen ----
    def _toggle(self, key):
        self.toggles[key] = not self.toggles[key]
        self.conn.send({"cmd": key, "on": self.toggles[key]})
        btn = self.toggle_btns.get(key)
        if btn:
            btn.state(["pressed"] if self.toggles[key] else ["!pressed"])

    def _set_pump(self, direction, on):
        if self.pump_state[direction] == on:
            return
        self.pump_state[direction] = on
        cmd = "pump_up" if direction == "up" else "pump_down"
        self.conn.send({"cmd": cmd, "on": on})

    def _surface(self):
        self.conn.send({"cmd": "surface"})

    def _dive_to(self):
        try:
            depth = float(self.dive_target_var.get().replace(",", "."))
        except ValueError:
            self._on_status("Tiefe ungültig (Zahl in Meter angeben)")
            return
        if depth < 0:
            depth = 0.0
        self.conn.send({"cmd": "dive_to", "depth": depth})

    def _calibrate(self):
        self.conn.send({"cmd": "calibrate"})
        self._on_status("Tiefen-Offset rekalibriert")

    def _abort(self):
        self.conn.send({"cmd": "abort"})

    def _estop(self):
        self.conn.send({"cmd": "estop"})
        for k, on in list(self.toggles.items()):
            if on:
                self.conn.send({"cmd": k, "on": False})
            self.toggles[k] = False
            self.toggle_btns[k].state(["!pressed"])
        self.pump_state = {"up": False, "down": False}

    # ---- 20 Hz Steuer-Loop ----
    def _control_tick(self):
        self.gamepad.pump()

        left, right = self._read_drive()
        self.conn.send({"cmd": "drive",
                        "left":  round(left, 3),
                        "right": round(right, 3)})
        self.drive_var.set(f"L={left:+.2f}   R={right:+.2f}")

        self._update_pumps()

        for btn in self.gamepad.get_button_edges():
            self._handle_gamepad_button(btn)

        self.after(int(1000 / CONTROL_HZ), self._control_tick)

    def _read_drive(self):
        fwd, turn = self.gamepad.get_stick()
        if abs(fwd) > 0.01 or abs(turn) > 0.01:
            left  = max(-1.0, min(1.0, fwd + turn * 0.7))
            right = max(-1.0, min(1.0, fwd - turn * 0.7))
            return left, right

        fwd  = ("w" in self.keys) - ("s" in self.keys)
        turn = ("d" in self.keys) - ("a" in self.keys)
        left  = max(-1.0, min(1.0, fwd + turn * 0.7))
        right = max(-1.0, min(1.0, fwd - turn * 0.7))
        if "q" in self.keys: left  = 1.0
        if "e" in self.keys: right = 1.0
        return left, right

    def _update_pumps(self):
        kbd_up   = "up"   in self.keys
        kbd_down = "down" in self.keys
        lt, rt = self.gamepad.get_triggers()
        gpd_down = lt > TRIGGER_THRESH
        gpd_up   = rt > TRIGGER_THRESH

        want_up   = kbd_up   or gpd_up
        want_down = kbd_down or gpd_down
        if want_up and want_down:
            want_up = want_down = False

        # NICHT mehr unterdrücken während autonom - der Server nimmt
        # pump_*:True während Auto als manuelle Übernahme und bricht
        # die Auto-Op ab. Wäre der Command client-seitig blockiert,
        # könntest du Auto nicht per Pumpen-Knopf abwürgen.

        self._set_pump("up",   want_up)
        self._set_pump("down", want_down)

    def _handle_gamepad_button(self, btn):
        if btn == Gamepad.BTN_A:
            self._surface()
        elif btn == Gamepad.BTN_B:
            self._estop()
        elif btn == Gamepad.BTN_X:
            self._toggle("light")
        elif btn == Gamepad.BTN_Y:
            self._toggle("fan")
        elif btn == Gamepad.BTN_LB:
            self._dive_to()
        elif btn == Gamepad.BTN_RB:
            self._abort()
        elif btn == Gamepad.BTN_START:
            self._calibrate()

    def _on_close(self):
        if self._closing:
            return
        self._closing = True
        self.conn.send({"cmd": "drive", "left": 0, "right": 0})
        time.sleep(0.1)
        self.conn.disconnect()
        if self.video:
            self.video.stop()
            try: self.video.destroy()
            except Exception: pass
        if self.logger:
            self.logger.stop()
        if HAS_PYGAME:
            try: pygame.quit()
            except Exception: pass
        self.destroy()


if __name__ == "__main__":
    _enable_dpi_awareness()
    App().mainloop()