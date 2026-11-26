"""
joystick_drift.py - Misst Achsen-Rauschen/Drift eines Gamepads.

Zweck:
    JOY_DEADZONE und OVERRIDE_DRIVE_THRESH (im uboot-Code) sind grob
    geschätzt. Dieser Tester zeigt, wie viel dein Controller in Ruhe
    "wackelt" und gibt empfohlene Werte für deine Konstanten aus.

Voraussetzungen:
    pip install pygame

Nutzung:
    python joystick_drift.py

Ablauf:
    1. Sticks loslassen, Trigger NICHT berühren - 10 s Messung.
    2. Live-Tabelle zeigt aktuelle Werte + Min/Max pro Achse.
    3. Am Ende: empfohlene JOY_DEADZONE und OVERRIDE_DRIVE_THRESH.
    4. Optional: ENTER für Button-/Hat-Test (zeigt welcher Index zu
       welchem Button gehört - hilft Mapping zu verifizieren).
"""

import os
import platform
import sys
import time

try:
    import pygame
except ImportError:
    print("pygame fehlt. Installieren mit:  pip install pygame")
    sys.exit(1)


MEASURE_DURATION = 10.0     # Sekunden
SAMPLE_HZ        = 50       # Pollrate
DISPLAY_HZ       = 8        # Anzeige-Refresh
BAR_WIDTH        = 21       # Spalten für ASCII-Balken


def enable_ansi():
    """ANSI-Escape-Codes auf Windows 10+ aktivieren."""
    if platform.system() == "Windows":
        os.system("")


def make_bar(value, width=BAR_WIDTH):
    """Zeichne value in [-1, +1] als Balken mit Mitte."""
    center = width // 2
    pos = max(0, min(width - 1, int(round(value * center)) + center))
    bar = ["-"] * width
    bar[center] = "|"
    bar[pos] = "#"
    return "[" + "".join(bar) + "]"


def main():
    enable_ansi()

    pygame.init()
    pygame.joystick.init()

    if pygame.joystick.get_count() == 0:
        print("Kein Gamepad gefunden.")
        print("Controller anschließen / einschalten und nochmal versuchen.")
        sys.exit(1)

    joy = pygame.joystick.Joystick(0)
    joy.init()

    name      = joy.get_name()
    n_axes    = joy.get_numaxes()
    n_buttons = joy.get_numbuttons()
    n_hats    = joy.get_numhats()
    guid      = joy.get_guid() if hasattr(joy, "get_guid") else "?"

    print(f"Controller: {name}")
    print(f"GUID:       {guid}")
    print(f"Hardware:   {n_axes} Achsen, {n_buttons} Buttons, {n_hats} Hat(s)")
    print()
    print(f"Messung läuft {MEASURE_DURATION:.0f} s.")
    print("STICKS LOSLASSEN, TRIGGER NICHT BERÜHREN.")
    print("(Strg-C zum Abbrechen)")
    print()

    # Tabellen-Header + leere Zeilen reservieren (werden überschrieben)
    print(f"  {'Achse':>5} {'aktuell':>9} {'min':>9} {'max':>9} {'amp':>8}  Balken")
    for _ in range(n_axes):
        print()
    print()    # Status-Zeile

    # Pro-Achse Tracking
    axis_data = [{"min": float("inf"), "max": float("-inf"),
                  "sum": 0.0, "sum_sq": 0.0, "n": 0,
                  "current": 0.0} for _ in range(n_axes)]

    t_start         = time.time()
    last_display    = 0.0
    sample_period   = 1.0 / SAMPLE_HZ
    display_period  = 1.0 / DISPLAY_HZ

    aborted = False
    try:
        while True:
            elapsed = time.time() - t_start
            if elapsed >= MEASURE_DURATION:
                break

            pygame.event.pump()
            for i in range(n_axes):
                v = joy.get_axis(i)
                d = axis_data[i]
                d["min"] = min(d["min"], v)
                d["max"] = max(d["max"], v)
                d["sum"] += v
                d["sum_sq"] += v * v
                d["n"] += 1
                d["current"] = v

            now = time.time()
            if now - last_display >= display_period:
                # n_axes + 1 Zeilen hoch (Achsen + Status)
                sys.stdout.write(f"\033[{n_axes + 1}A")
                for i, d in enumerate(axis_data):
                    amp = (d["max"] - d["min"]) if d["n"] else 0
                    bar = make_bar(d["current"])
                    sys.stdout.write(
                        f"\033[2K  {i:5d} {d['current']:+9.4f} "
                        f"{d['min']:+9.4f} {d['max']:+9.4f} "
                        f"{amp:8.4f}  {bar}\n"
                    )
                sys.stdout.write(
                    f"\033[2K  Restzeit: {MEASURE_DURATION - elapsed:4.1f} s\n"
                )
                sys.stdout.flush()
                last_display = now

            time.sleep(sample_period)
    except KeyboardInterrupt:
        aborted = True
        print("\n  Messung abgebrochen.")

    # ---- Auswertung ----
    print()
    print("=" * 76)
    print(" ZUSAMMENFASSUNG" + ("  (abgebrochen)" if aborted else ""))
    print("=" * 76)
    print(f"  {'Achse':>5} {'min':>9} {'max':>9} {'amp':>8} "
          f"{'mittel':>9} {'stddev':>10}")
    for i, d in enumerate(axis_data):
        if d["n"] == 0:
            print(f"  {i:5d}  keine Daten")
            continue
        mean = d["sum"] / d["n"]
        var  = max(0.0, d["sum_sq"] / d["n"] - mean * mean)
        std  = var ** 0.5
        amp  = d["max"] - d["min"]
        print(f"  {i:5d} {d['min']:+9.4f} {d['max']:+9.4f} {amp:8.4f} "
              f"{mean:+9.4f} {std:10.5f}")

    # ---- Empfehlungen ----
    print()
    print("=" * 76)
    print(" EMPFEHLUNG für deine uboot-Skripte")
    print("=" * 76)

    if n_axes >= 2 and axis_data[0]["n"] and axis_data[1]["n"]:
        max_drift = max(
            abs(axis_data[0]["min"]), abs(axis_data[0]["max"]),
            abs(axis_data[1]["min"]), abs(axis_data[1]["max"]),
        )
        # Deadzone: Drift mit 50% Marge, mindestens 0.04, höchstens 0.25
        deadzone = max(max_drift * 1.5 + 0.01, 0.04)
        deadzone = round(min(deadzone, 0.25), 3)
        # Override-Schwelle: doppelter Drift mit Marge
        override = max(max_drift * 2.0 + 0.02, 0.05)
        override = round(min(override, 0.20), 3)

        print(f"  Linker Stick (Achsen 0+1) max |Drift|: {max_drift:.4f}")
        print()
        print(f"  uboot_client.py:")
        print(f"      JOY_DEADZONE = {deadzone}        # aktuell: 0.10")
        print()
        print(f"  uboot_server.py:")
        print(f"      Server.OVERRIDE_DRIVE_THRESH = {override}   # aktuell: 0.05")
    else:
        print("  Zu wenige Achsen oder keine Samples - keine Empfehlung möglich.")

    # Trigger-Layout heuristisch
    print()
    print(" Trigger-Layout-Heuristik:")
    print("    Ruhewert nahe -1.00 -> Achse ist Trigger im SDL2-Layout")
    print("    Ruhewert nahe   0.00 -> Achse ist Stick im SDL2/XInput-Layout")
    for i in range(2, n_axes):
        if axis_data[i]["n"] == 0:
            continue
        mean = axis_data[i]["sum"] / axis_data[i]["n"]
        if abs(mean + 1.0) < 0.15:
            kind = "Trigger (LT oder RT)"
        elif abs(mean) < 0.15:
            kind = "Stick X/Y oder XInput-Trigger"
        else:
            kind = "??? ungewöhnlicher Ruhewert"
        print(f"    Achse {i}: ruhend {mean:+.3f}  -> {kind}")

    # ---- Optional: Button-Test ----
    print()
    print("=" * 76)
    print("Optional: Drücke ENTER für Button-/Hat-Test, oder Strg-C zum Beenden.")
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pygame.quit()
        return

    print()
    print("Button-/Hat-Test: drücke Knöpfe und das D-Pad.")
    print("Du siehst live welche IDs ausgelöst werden. Strg-C zum Beenden.")
    print()
    print("Aktuell gedrückt:")    # wird überschrieben
    print()
    print("Hat:")

    last_pressed = None
    last_hat = None
    try:
        while True:
            pygame.event.pump()
            pressed = set()
            for i in range(n_buttons):
                if joy.get_button(i):
                    pressed.add(i)
            hat = joy.get_hat(0) if n_hats > 0 else (0, 0)

            if pressed != last_pressed or hat != last_hat:
                sys.stdout.write("\033[3A")          # 3 Zeilen hoch
                sys.stdout.write("\033[2K  Aktuell gedrückt: "
                                 f"{sorted(pressed) if pressed else '(keiner)'}\n")
                sys.stdout.write("\033[2K\n")
                sys.stdout.write(f"\033[2K  Hat: {hat}\n")
                sys.stdout.flush()
                last_pressed, last_hat = pressed, hat

            time.sleep(0.02)
    except KeyboardInterrupt:
        print("\nFertig.")

    pygame.quit()


if __name__ == "__main__":
    main()
