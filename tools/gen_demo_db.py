"""
Generiert eine realistisch aussehende Test-DB für die U-Boot-Telemetrie.

Vier Sessions:
  1. Server, gestern 14:00, "Erster Tauchgang"      (5 min)
  2. Client, gleiche Zeit, mit 18 s LAN-Aussetzer   (~5 min, Lücke drin)
  3. Server, heute 10:30, "Tauchgang mit Leck"      (3 min)
  4. Client, später dazugekommen ab Halbzeit        (~1.5 min)
"""

import math
import os
import random
import sqlite3
import time
from datetime import datetime, timedelta

random.seed(42)     # damit der Verlauf reproduzierbar ist

DB_PATH = "uboot_telemetry_demo.db"

SCHEMA = """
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

INSERT = """
INSERT INTO telemetry
(session_id, ts, voltage, current_ctrl, current_motor, current_pump,
 pressure_bar, depth_m, depth_cal, depth_offset,
 water_front, water_back, leak, autonomous)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

HZ = 5
DT = 1.0 / HZ           # 0.2 s

# Drucksensor: ~0.0975 bar pro Meter Wassertiefe
BAR_PER_M = 0.0975
LEAK_THRESH = 1.0       # V, Wasser-Sensor


def gauss(sigma):
    return random.gauss(0, sigma)


def add_session(conn, started_at, source):
    cur = conn.execute(
        "INSERT INTO sessions (started_at, source) VALUES (?, ?)",
        (started_at, source))
    return cur.lastrowid


def close_session(conn, session_id, ended_at):
    conn.execute("UPDATE sessions SET ended_at=? WHERE id=?",
                 (ended_at, session_id))


def sample(t0_unix, dt_s, depth_real, motor_load, pump_on,
           voltage_base, depth_offset, leaking_amount=0.0):
    """Erzeugt ein Telemetrie-Sample aus dem Zustand des Boots.

    depth_real:    tatsächliche Tiefe in m (>=0)
    motor_load:    geschätzte Motor-Stromaufnahme in A (vor Rauschen)
    pump_on:       True wenn gerade eine Pumpe läuft
    voltage_base:  aktuelle Batteriespannung (ohne Last-Sag)
    leaking_amount:Sensor-Spannungserhöhung am Heck (Leck-Simulation)
    """
    ts = t0_unix + dt_s + gauss(0.003)     # ts-Jitter wie reales Sampling
    ctrl_cur = 0.34 + gauss(0.02)
    motor_cur = max(0.0, motor_load + gauss(0.05))
    pump_cur  = 1.45 + gauss(0.06) if pump_on else 0.01 + gauss(0.005)
    load = motor_cur + pump_cur + ctrl_cur
    # Innenwiderstand: Spannung sackt unter Last leicht ein
    voltage = voltage_base - 0.12 * load + gauss(0.025)

    depth_m   = max(0.0, depth_real + gauss(0.008))
    depth_cal = depth_m - depth_offset
    pressure  = depth_m * BAR_PER_M + gauss(0.0005)

    water_front = 0.018 + gauss(0.004)
    water_back  = 0.018 + leaking_amount + gauss(0.004)
    leak = (water_front > LEAK_THRESH or water_back > LEAK_THRESH)

    return (ts,
            round(voltage,    2),
            round(ctrl_cur,   2),
            round(motor_cur,  2),
            round(pump_cur,   2),
            round(pressure,   4),
            round(depth_m,    4),
            round(depth_cal,  4),
            round(depth_offset, 4),
            round(water_front, 3),
            round(water_back,  3),
            1 if leak else 0,
            )


def session_first_dive(conn, t0_unix, source, skip_ranges=()):
    """Erster Tauchgang: idle -> manuell fahren -> dive 1m -> halten -> surface.

    skip_ranges: Liste von (start_s, end_s) Tupeln, in denen KEIN Sample
                 produziert wird (simuliert Verbindungsverlust auf Client-Seite).
    """
    sid = add_session(conn, t0_unix, source)
    rows = []
    duration_s = 300                    # 5 Minuten
    voltage_start = 12.62
    depth_offset = 0.043                # leichter Atmospheric-Offset

    n_samples = duration_s * HZ
    for i in range(n_samples):
        t = i * DT                      # Sekunden seit Session-Start
        if any(a <= t <= b for (a, b) in skip_ranges):
            continue                    # Aussetzer

        # Phasen
        if t < 30:
            depth, motor, pump, auto = 0.015, 0.02, False, False
        elif t < 90:
            # manuell rumfahren
            depth = 0.025 + 0.005*math.sin(t*0.6)
            motor = 1.10 + 0.5*math.sin(t*0.4)
            pump = False
            auto = False
        elif t < 120:
            # autonomes Abtauchen auf 1.0 m
            progress = (t - 90) / 30
            depth = 0.02 + 0.98 * progress
            motor = 0.04
            pump = True
            auto = True
        elif t < 200:
            # auf Tiefe halten, gelegentlich kurze Stupser
            depth = 1.00 + 0.04*math.sin(t*0.2)
            motor = 0.8 if 135 < t < 160 else 0.05
            pump = False
            auto = False
        elif t < 230:
            # autonomes Auftauchen
            progress = (t - 200) / 30
            depth = max(0.02, 1.0 * (1 - progress))
            motor = 0.04
            pump = True
            auto = True
        else:
            # wieder an der Oberfläche, leicht treibend
            depth = 0.02 + 0.01*math.sin(t*0.3)
            motor = max(0.0, 0.25 + 0.4*math.sin(t*0.15))
            pump = False
            auto = False

        voltage_base = voltage_start - 0.0008 * t   # langsamer Drain
        row = sample(t0_unix, t, depth, motor, pump,
                     voltage_base, depth_offset)
        rows.append((sid, *row, 1 if auto else 0))

    conn.executemany(INSERT, rows)
    close_session(conn, sid, t0_unix + duration_s)


def session_leak_dive(conn, t0_unix, source, start_offset_s=0):
    """Zweiter Tauchgang mit Leck.

    start_offset_s: ab welcher Server-Sekunde der Client dazukommt
                    (für Session 4: nur die zweite Hälfte).
    """
    duration_s = 180                    # 3 Minuten
    sid_t0 = t0_unix + start_offset_s
    sid = add_session(conn, sid_t0, source)
    rows = []
    voltage_start = 12.41               # Batterie schon etwas entladen
    depth_offset = 0.041

    n_samples = (duration_s - start_offset_s) * HZ
    for i in range(n_samples):
        t = start_offset_s + i * DT     # echte Zeit seit Tauchgang-Anfang

        if t < 15:
            depth, motor, pump, auto = 0.015, 0.02, False, False
            leak_amt = 0.0
        elif t < 40:
            # autonom auf 0.6 m
            progress = (t - 15) / 25
            depth = 0.02 + 0.58 * progress
            motor = 0.04
            pump = True
            auto = True
            leak_amt = 0.0
        elif t < 100:
            # auf Tiefe halten
            depth = 0.60 + 0.03*math.sin(t*0.25)
            motor = 0.05
            pump = False
            auto = False
            leak_amt = 0.0
        elif t < 120:
            # Wasser dringt langsam ein - sensor steigt
            depth = 0.60 + 0.03*math.sin(t*0.25)
            motor = 0.05
            pump = False
            auto = False
            leak_amt = (t - 100) / 20 * 0.6     # 0 -> 0.6 V
        elif t < 135:
            # Leck-Schwelle wird überschritten -> autonome Surface kickt rein
            depth = 0.60 + 0.03*math.sin(t*0.25)
            motor = 0.05
            pump = False
            auto = False
            leak_amt = 0.6 + (t - 120) / 15 * 0.7   # 0.6 -> 1.3 V (Leck!)
        elif t < 165:
            # emergency surface, pump hoch dauerhaft
            progress = (t - 135) / 30
            depth = max(0.02, 0.60 * (1 - progress))
            motor = 0.04
            pump = True
            auto = True
            leak_amt = 1.3 - (t - 135) / 30 * 0.2   # sensor leicht fallend (weniger Druck)
        else:
            # an der Oberfläche, sensor trocknet langsam
            depth = 0.02
            motor = 0.0
            pump = False
            auto = False
            leak_amt = max(0.0, 1.1 - (t - 165) / 15 * 0.4)

        voltage_base = voltage_start - 0.0012 * t
        row = sample(t0_unix, t, depth, motor, pump,
                     voltage_base, depth_offset, leaking_amount=leak_amt)
        rows.append((sid, *row, 1 if auto else 0))

    conn.executemany(INSERT, rows)
    close_session(conn, sid, t0_unix + duration_s)


def main():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    for ext in ("-wal", "-shm"):
        if os.path.exists(DB_PATH + ext):
            os.remove(DB_PATH + ext)

    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)

    # Realistische Zeitstempel: gestern Nachmittag + heute Vormittag
    yesterday_1400 = datetime.now().replace(
        hour=14, minute=0, second=0, microsecond=0) - timedelta(days=1)
    today_1030 = datetime.now().replace(
        hour=10, minute=30, second=0, microsecond=0)

    t1 = yesterday_1400.timestamp()
    # Client startet 4 s nach Server (typisch: erst Server an, dann Client connect)
    t2 = t1 + 4.0
    t3 = today_1030.timestamp()
    # Client kam erst ab Minute 1:30 dazu (vorher kein LAN)
    t4_offset = 90

    print(f"Session 1 (server) @ {yesterday_1400}")
    session_first_dive(conn, t1, source="server")

    # Client hat zwei Verbindungsabrisse während Session 1:
    # 1) bei 87..105 s (knapp 20 s) - mitten im Abtauchen
    # 2) bei 240..245 s (5 s) - kurzer Glitch nach dem Auftauchen
    print(f"Session 2 (client) @ {yesterday_1400 + timedelta(seconds=4)} "
          "mit Verbindungs-Aussetzern")
    session_first_dive(conn, t2, source="client",
                       skip_ranges=[(87, 105), (240, 245)])

    print(f"Session 3 (server) @ {today_1030}")
    session_leak_dive(conn, t3, source="server")

    print(f"Session 4 (client) @ {today_1030 + timedelta(seconds=t4_offset)} "
          "(erst ab 1:30 dazugekommen)")
    session_leak_dive(conn, t3, source="client", start_offset_s=t4_offset)

    conn.commit()

    # Übersicht ausgeben
    print()
    print("Sessions:")
    for row in conn.execute(
            "SELECT id, source, started_at, ended_at, "
            "(SELECT COUNT(*) FROM telemetry WHERE session_id=s.id) as n "
            "FROM sessions s ORDER BY id"):
        sid, src, st, et, n = row
        print(f"  #{sid}  {src:6s}  start={datetime.fromtimestamp(st)}  "
              f"end={datetime.fromtimestamp(et)}  rows={n}")

    print()
    print("Telemetry total rows:",
          conn.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0])
    print("Leak samples:",
          conn.execute("SELECT COUNT(*) FROM telemetry WHERE leak=1").fetchone()[0])
    print("Autonomous samples:",
          conn.execute("SELECT COUNT(*) FROM telemetry WHERE autonomous=1").fetchone()[0])
    print("Max Tiefe:",
          conn.execute("SELECT MAX(depth_cal) FROM telemetry").fetchone()[0], "m")
    print("Min Spannung:",
          conn.execute("SELECT MIN(voltage) FROM telemetry").fetchone()[0], "V")

    conn.close()
    print(f"\nGeschrieben: {DB_PATH}")


if __name__ == "__main__":
    main()
