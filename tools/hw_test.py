"""Schrittweiser Hardware-Test fürs U-Boot über das Server-Protokoll (TCP 8765).

Aufruf: python uboot_test.py <schritt> [host]
  schritt: telemetrie | licht | motoren | pumpen | notaus
Am Ende jedes Schritts: alles aus (drive 0/0, Pumpen aus, Licht/Lüfter aus).
"""
import json, socket, sys, threading, time

HOST = sys.argv[2] if len(sys.argv) > 2 else "uboot"
PORT = 8765
step = sys.argv[1]

s = socket.create_connection((HOST, PORT), timeout=5)
s.settimeout(None)
lock = threading.Lock()
latest = {}
stop = False

def send(**cmd):
    with lock:
        s.sendall((json.dumps(cmd) + "\n").encode())

def reader():
    buf = b""
    while not stop:
        try:
            d = s.recv(4096)
        except OSError:
            return
        if not d:
            return
        buf += d
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            try:
                m = json.loads(line)
                if m.get("type") == "telemetry":
                    latest.update(m)
            except ValueError:
                pass

def keepalive():
    while not stop:
        send(cmd="ping")
        time.sleep(0.3)

threading.Thread(target=reader, daemon=True).start()
threading.Thread(target=keepalive, daemon=True).start()

def snap(label, dur=1.0):
    """Über dur Sekunden Telemetrie sammeln, Max-Ströme ausgeben."""
    t_end = time.time() + dur
    mx = {"current_motor": 0, "current_pump": 0, "current_ctrl": 0}
    while time.time() < t_end:
        for k in mx:
            mx[k] = max(mx[k], abs(latest.get(k, 0)))
        time.sleep(0.2)
    print(f"{label:28s} U12={latest.get('voltage')}V U5={latest.get('voltage_5v')}V "
          f"I_ctrl={mx['current_ctrl']:.2f}A I_mot={mx['current_motor']:.2f}A "
          f"I_pump={mx['current_pump']:.2f}A depth_cal={latest.get('depth_cal')}m "
          f"wasser v/h={latest.get('water_front')}/{latest.get('water_back')}V leak={latest.get('leak')}")

def all_off():
    send(cmd="drive", left=0, right=0)
    send(cmd="pump_up", on=False)
    send(cmd="pump_down", on=False)
    send(cmd="light", on=False)
    send(cmd="fan", on=False)

try:
    time.sleep(1.0)
    snap("Ruhezustand", 2.0)
    if step == "telemetrie":
        for i in range(3):
            snap(f"Telemetrie {i+1}", 1.0)
    elif step == "licht":
        send(cmd="light", on=True);  snap("Frontlicht AN", 2); send(cmd="light", on=False)
        send(cmd="fan", on=True);    snap("Lüfter AN", 2);     send(cmd="fan", on=False)
        for name, rgb in [("LED rot", (1,0,0)), ("LED grün", (0,1,0)), ("LED blau", (0,0,1))]:
            send(cmd="led", r=rgb[0], g=rgb[1], b=rgb[2]); snap(name, 1.5)
        send(cmd="led", r=0, g=1, b=0)  # zurück auf "Client verbunden"
    elif step == "motoren":
        SP = 0.3
        for name, l, r in [("Links vor 30%", SP, 0), ("Links rück 30%", -SP, 0),
                           ("Rechts vor 30%", 0, SP), ("Rechts rück 30%", 0, -SP)]:
            send(cmd="drive", left=l, right=r); snap(name, 1.5)
            send(cmd="drive", left=0, right=0); time.sleep(1.2)
    elif step == "pumpen":
        send(cmd="pump_up", on=True);   snap("Pumpe HOCH", 2); send(cmd="pump_up", on=False); time.sleep(1)
        send(cmd="pump_down", on=True); snap("Pumpe RUNTER", 2); send(cmd="pump_down", on=False)
    elif step == "notaus":
        send(cmd="light", on=True); send(cmd="drive", left=0.2, right=0.2); time.sleep(0.5)
        send(cmd="estop"); snap("Nach NOTAUS", 1.5)
    snap("Ende (alles aus)", 1.0)
finally:
    all_off()
    time.sleep(0.3)
    stop = True
    s.close()
