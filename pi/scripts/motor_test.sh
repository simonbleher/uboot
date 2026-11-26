#!/usr/bin/env bash
# Motor-Hardwaretest direkt auf dem Pi 5 (2x XY-MC10, lgpio-PWM 1000 Hz).
# Stoppt uboot.service, testet beide Motoren, startet den Dienst wieder.
# Strg-C bremst sofort.
trap 'sudo systemctl start uboot 2>/dev/null' EXIT
sudo systemctl stop uboot
sleep 1

python3 - <<'PYEOF'
from gpiozero import PWMOutputDevice, Device
from gpiozero.pins.lgpio import LGPIOFactory
import time, signal, sys

Device.pin_factory = LGPIOFactory()
PWM_FREQ, REVERSE_PAUSE = 1000, 1.0
INVERT = {"links": False, "rechts": False}            # wie in uboot_server.py
PINS   = {"links": (18, 12), "rechts": (13, 19)}       # (IN1, IN2)

motors   = {n: (PWMOutputDevice(a, frequency=PWM_FREQ),
                PWMOutputDevice(b, frequency=PWM_FREQ)) for n, (a, b) in PINS.items()}
last_dir = {n: 0 for n in motors}

def sign(v): return 0 if abs(v) < 1e-3 else (1 if v > 0 else -1)

def brake(name):                       # XY-MC10: IN1=1, IN2=1
    a, b = motors[name]; a.value = 1; b.value = 1; last_dir[name] = 0

def brake_all():
    for n in motors: brake(n)

def drive(name, speed):
    a, b = motors[name]
    if INVERT[name]: speed = -speed
    speed = max(-1.0, min(1.0, speed)); d = sign(speed)
    if d and last_dir[name] and d != last_dir[name]:
        print(f"    [{name}] Richtungswechsel -> {REVERSE_PAUSE}s bremsen")
        brake(name); time.sleep(REVERSE_PAUSE)
    if d == 0:   brake(name); return
    if d > 0:    b.value = 0; a.value = speed
    else:        a.value = 0; b.value = -speed
    last_dir[name] = d

def stop_all(*_):
    print("\n!!! Abbruch -> bremsen"); brake_all(); sys.exit(0)
signal.signal(signal.SIGINT, stop_all)

def step(label, fn, sec=2.0):
    print(f"  {label}"); fn(); time.sleep(sec)

try:
    for n in ("links", "rechts"):
        print(f"\n=== Motor {n.upper()} ===")
        for s in (0.5, 1.0, -0.5, -1.0):
            step(f"{'vor' if s > 0 else 'rück'}wärts {abs(s):.0%}", lambda n=n, s=s: drive(n, s))
            step("Bremse", brake_all, 1.0)
        step("Direktwechsel vor->rück (Schutz greift)",
             lambda n=n: (drive(n, 0.6), time.sleep(1.5), drive(n, -0.6)))
        step("Bremse", brake_all, 1.0)
    print("\n=== beide ===")
    step("vorwärts 70%", lambda: (drive("links", 0.7), drive("rechts", 0.7)))
    step("Bremse", brake_all, 1.0)
    step("Tank-Turn",    lambda: (drive("links", 0.7), drive("rechts", -0.7)))
    step("Bremse", brake_all, 1.0)
    print("\nFertig.")
finally:
    brake_all(); time.sleep(0.2)
    for a, b in motors.values(): a.value = 0; b.value = 0
PYEOF
