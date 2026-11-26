"""
plot_telemetry.py - Plottet eine Session aus der U-Boot-Telemetrie-DB.

Verwendung:
    python plot_telemetry.py                  # Sessions auflisten
    python plot_telemetry.py 3                # Session 3 plotten
    python plot_telemetry.py --last           # zuletzt gestartete Session
    python plot_telemetry.py 1 --compare      # Session + andere Quelle
                                              # (zeigt Lücken im Client/Server)
    python plot_telemetry.py 3 --save out.png # in Datei speichern statt anzeigen
    python plot_telemetry.py 3 --db pfad.db   # andere DB-Datei

Vier Panels (von oben):
    Tiefe (kal/abs), Ströme (Motor/Pumpe/Ctrl), Spannung, Wassersensoren.
    Gelbe Schraffur = autonomer Modus. Rote Schraffur = Leck-Flag.
"""

import argparse
import sys
from datetime import datetime

import duckdb
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

DB_PATH_DEFAULT = "uboot_telemetry.db"

# Muss zu LEAK_SCHWELLE in uboot_server.py passen. Stand 17.06.: 1.5 V
# (vorher 1.0 V - die Linie im Plot zeigte danach die falsche Schwelle).
LEAK_SCHWELLE = 1.5


# ---------------------------------------------------------------- DB

def open_db(path):
    con = duckdb.connect()
    con.execute("INSTALL sqlite; LOAD sqlite;")
    con.execute(f"ATTACH '{path}' AS db (TYPE sqlite, READ_ONLY)")
    return con


def list_sessions(con):
    df = con.sql("""
        SELECT id, source,
               to_timestamp(started_at) AS start,
               round(ended_at - started_at, 1) AS dauer_s,
               (SELECT COUNT(*) FROM db.telemetry WHERE session_id=s.id) AS rows
        FROM db.sessions s ORDER BY id
    """).df()
    if df.empty:
        print("Keine Sessions in der DB.")
        return
    print(df.to_string(index=False))


def session_meta(con, session_id):
    row = con.execute(
        "SELECT started_at, ended_at, source FROM db.sessions WHERE id=?",
        [session_id]).fetchone()
    return row


def session_data(con, session_id):
    return con.sql(f"""
        SELECT ts, voltage, current_ctrl, current_motor, current_pump,
               pressure_bar, depth_m, depth_cal, depth_offset,
               water_front, water_back, leak, autonomous
        FROM db.telemetry
        WHERE session_id={session_id}
        ORDER BY ts
    """).df()


def find_overlapping_session(con, session_id):
    """Finde eine Session der anderen Quelle, die zeitlich überlappt."""
    row = con.execute("""
        SELECT id FROM db.sessions
        WHERE source != (SELECT source FROM db.sessions WHERE id=?)
          AND started_at < (SELECT ended_at FROM db.sessions WHERE id=?)
          AND ended_at   > (SELECT started_at FROM db.sessions WHERE id=?)
        ORDER BY abs(started_at - (SELECT started_at FROM db.sessions WHERE id=?))
        LIMIT 1
    """, [session_id, session_id, session_id, session_id]).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------- Plot helpers

def runs_of_true(arr):
    """Yield (start_idx, end_idx_inclusive) für jede zusammenhängende True-Region."""
    a = np.asarray(arr).astype(bool)
    if not a.any():
        return
    d = np.diff(a.astype(int), prepend=0, append=0)
    starts = np.where(d == 1)[0]
    ends   = np.where(d == -1)[0]
    for s, e in zip(starts, ends):
        yield s, min(e - 1, len(a) - 1)


def shade_regions(ax, times, mask, color, alpha):
    for s, e in runs_of_true(mask):
        ax.axvspan(times[s], times[e], color=color, alpha=alpha, zorder=0)


# ---------------------------------------------------------------- Plot

def plot_session(con, session_id, compare=False, save_path=None):
    meta = session_meta(con, session_id)
    if not meta:
        print(f"Session #{session_id} existiert nicht.", file=sys.stderr)
        return
    started_at, ended_at, source = meta

    df = session_data(con, session_id)
    if df.empty:
        print(f"Session #{session_id} ist leer.", file=sys.stderr)
        return

    times = [datetime.fromtimestamp(t) for t in df["ts"]]

    # Vergleichssession (optional)
    cmp_id, cmp_df, cmp_times, cmp_meta = None, None, None, None
    if compare:
        cmp_id = find_overlapping_session(con, session_id)
        if cmp_id is None:
            print("Keine überlappende Session der anderen Quelle gefunden.",
                  file=sys.stderr)
        else:
            cmp_meta = session_meta(con, cmp_id)
            cmp_df = session_data(con, cmp_id)
            cmp_times = [datetime.fromtimestamp(t) for t in cmp_df["ts"]]
            print(f"Vergleich mit Session #{cmp_id} ({cmp_meta[2]}, "
                  f"{len(cmp_df)} samples)")

    # Compare-Modus: schmale "Coverage"-Spur oben drauf, sonst nur 4 Panels
    if cmp_df is not None:
        fig, axes_all = plt.subplots(5, 1, figsize=(13, 10), sharex=True,
                                     gridspec_kw={"height_ratios":
                                                  [0.4, 2, 2, 2, 2]})
        cov_ax = axes_all[0]
        axes = axes_all[1:]
    else:
        fig, axes = plt.subplots(4, 1, figsize=(13, 9.5), sharex=True)
        cov_ax = None

    title = (f"Session #{session_id} · {source} · "
             f"{datetime.fromtimestamp(started_at):%Y-%m-%d %H:%M:%S} · "
             f"{(ended_at-started_at):.0f} s · {len(df)} samples")
    if cmp_df is not None:
        title += (f"\nvs Session #{cmp_id} ({cmp_meta[2]}, "
                  f"{len(cmp_df)} samples)")
    fig.suptitle(title, fontsize=11)

    # --- Panel 0: Coverage-Spur (nur im Compare-Modus) ---
    if cov_ax is not None:
        # Markiere jeden Zeitpunkt wo die Vergleichs-Session ein Sample hat.
        # Lücken bleiben weiß = "Verbindung weg".
        cov_ax.scatter(cmp_times, [1] * len(cmp_times),
                       s=4, color="forestgreen", marker="|")
        cov_ax.set_ylim(0.5, 1.5)
        cov_ax.set_yticks([1])
        cov_ax.set_yticklabels([f"{cmp_meta[2]}\nsamples"], fontsize=8)
        cov_ax.set_facecolor("#ffe0e0")     # rosa = "kein Sample"
        cov_ax.grid(False)
        cov_ax.set_title("Datenabdeckung der anderen Quelle "
                         "(grün=Sample da, rosa=Lücke)",
                         fontsize=9, loc="left")

    def shade_all(ax):
        shade_regions(ax, times, df["autonomous"], "gold", 0.18)
        shade_regions(ax, times, df["leak"],       "red",  0.20)

    # --- Panel 1: Tiefe ---
    ax = axes[0]
    shade_all(ax)
    ax.plot(times, df["depth_cal"], color="steelblue", lw=1.4,
            label="Tiefe kal.")
    ax.plot(times, df["depth_m"],   color="steelblue", lw=0.8, ls=":",
            alpha=0.6, label="Tiefe abs.")
    if cmp_df is not None:
        ax.plot(cmp_times, cmp_df["depth_cal"], color="black", lw=0.9,
                ls="--", alpha=0.5, label=f"Tiefe ({cmp_meta[2]})")
    ax.set_ylabel("Tiefe (m)")
    ax.invert_yaxis()
    ax.axhline(0, color="gray", lw=0.5)
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", fontsize=9)

    # --- Panel 2: Ströme ---
    ax = axes[1]
    shade_all(ax)
    ax.plot(times, df["current_motor"], color="forestgreen", lw=1, label="Motor")
    ax.plot(times, df["current_pump"],  color="darkmagenta", lw=1, label="Pumpe")
    ax.plot(times, df["current_ctrl"],  color="gray", lw=0.7,
            alpha=0.6, label="Ctrl")
    ax.set_ylabel("Strom (A)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", fontsize=9)

    # --- Panel 3: Spannung ---
    ax = axes[2]
    shade_all(ax)
    ax.plot(times, df["voltage"], color="darkorange", lw=1, label="12 V Bus")
    ax.set_ylabel("Spannung (V)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", fontsize=9)

    # --- Panel 4: Wasser-Sensoren ---
    ax = axes[3]
    shade_all(ax)
    ax.plot(times, df["water_front"], color="deepskyblue", lw=1, label="vorn")
    ax.plot(times, df["water_back"],  color="crimson",     lw=1, label="hinten")
    ax.axhline(LEAK_SCHWELLE, color="red", ls="--", lw=0.7, alpha=0.7,
               label=f"Leck-Schwelle ({LEAK_SCHWELLE} V)")
    ax.set_ylabel("Wasser (V)")
    ax.set_xlabel("Zeit")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", fontsize=9)

    # X-Achse als HH:MM:SS
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    fig.autofmt_xdate()

    # Globale Legende für die Schraffuren
    fig.legend(
        handles=[
            Patch(facecolor="gold", alpha=0.18, label="autonomer Modus"),
            Patch(facecolor="red",  alpha=0.20, label="Leck-Flag"),
        ],
        loc="lower center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 0.0))

    plt.tight_layout(rect=[0, 0.03, 1, 0.96])

    if save_path:
        fig.savefig(save_path, dpi=120, bbox_inches="tight")
        print(f"Gespeichert: {save_path}")
    else:
        plt.show()


# ---------------------------------------------------------------- CLI

def main():
    p = argparse.ArgumentParser(
        description="Plottet eine U-Boot-Telemetrie-Session.")
    p.add_argument("session_id", nargs="?", type=int,
                   help="ID der Session. Ohne Angabe: Liste anzeigen.")
    p.add_argument("--db", default=DB_PATH_DEFAULT,
                   help=f"Pfad zur SQLite-DB (default: {DB_PATH_DEFAULT})")
    p.add_argument("--last", action="store_true",
                   help="Plotte die zuletzt gestartete Session.")
    p.add_argument("--compare", action="store_true",
                   help="Zeige zeitlich überlappende Session der anderen "
                        "Quelle (server vs client) als Overlay.")
    p.add_argument("--save", metavar="PNG", default=None,
                   help="In Datei speichern statt anzeigen.")
    args = p.parse_args()

    try:
        con = open_db(args.db)
    except Exception as e:
        print(f"Konnte DB nicht öffnen ({args.db}): {e}", file=sys.stderr)
        sys.exit(1)

    if args.last:
        row = con.execute(
            "SELECT id FROM db.sessions ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            print("DB hat keine Sessions.", file=sys.stderr)
            sys.exit(1)
        plot_session(con, row[0], compare=args.compare, save_path=args.save)
    elif args.session_id is not None:
        plot_session(con, args.session_id, compare=args.compare,
                     save_path=args.save)
    else:
        list_sessions(con)


if __name__ == "__main__":
    main()