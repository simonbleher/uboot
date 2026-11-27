"""
uboot_client_v2.py - Testversion mit neuer Oberfläche.

Nutzt Netzwerk, Video, Gamepad und Logger 1:1 aus uboot_client.py und
ersetzt nur die Oberfläche:

  * dunkles, flaches Design, Video füllt die ganze freie Fläche
  * HUD direkt im Video (Tiefe, Modus, Antrieb, Leck-Warnung, Status)
  * eigene Buttons mit Hover-/Druck-/Aktiv-Zustand, Tastenkürzel-Chip
  * Pumpen-Kacheln leuchten auch, wenn per Tastatur/Gamepad gepumpt wird
  * feste, DPI-skalierte Seitenleiste; F9 blendet sie aus, F11 Vollbild
  * ein Verbinden/Trennen-Knopf mit farbigem Status-Punkt

Start: python uboot_client_v2.py [host]
Steuerung wie gehabt (WASD, Q/E, Pfeile, L, F, Enter, T, K, Esc, Leertaste).
"""

import time
import tkinter as tk
from tkinter import ttk

import uboot_client as uc

# ------------------------------------------------------------- Design

C = {
    "bg":        "#0b0f14",
    "panel":     "#121821",
    "card":      "#18202b",
    "card_hi":   "#1f2935",
    "line":      "#263241",
    "fg":        "#e6edf3",
    "mut":       "#8a97a6",
    "dim":       "#5b6878",
    "accent":    "#2f81f7",
    "accent_hi": "#4c94ff",
    "ok":        "#3fb950",
    "warn":      "#d29922",
    "bad":       "#f85149",
    "bad_hi":    "#ff6a61",
    "bad_dn":    "#c93c35",
    "video":     "#000000",
}
FONT = "Segoe UI"
MONO = "Cascadia Mono"

# Linux: Segoe UI / Cascadia gibt es dort meist nicht -> beim Start eine
# vorhandene Schrift wählen (Windows bleibt unverändert).
FONT_FALLBACK = ["Segoe UI", "Inter", "Noto Sans", "Cantarell", "Ubuntu",
                 "DejaVu Sans", "Liberation Sans"]
MONO_FALLBACK = ["Cascadia Mono", "JetBrains Mono", "Noto Sans Mono",
                 "Ubuntu Mono", "DejaVu Sans Mono", "Liberation Mono"]


def _pick_fonts(root):
    global FONT, MONO
    if uc.IS_WINDOWS:
        return
    try:
        from tkinter import font as tkfont
        have = set(tkfont.families(root))
    except tk.TclError:
        return
    FONT = next((f for f in FONT_FALLBACK if f in have), "TkDefaultFont")
    MONO = next((f for f in MONO_FALLBACK if f in have), "TkFixedFont")

SIDEBAR_W = 330          # bei 96 dpi, wird mit DPI skaliert


def _rr(cv, x1, y1, x2, y2, r, **kw):
    """Abgerundetes Rechteck als geglättetes Polygon."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


class Btn(tk.Canvas):
    """Flacher, abgerundeter Button.

    kind:  "default" | "accent" | "danger" | "toggle"
    command:         Klick (beim Loslassen über dem Button)
    on_press/on_release: für Halte-Buttons (Pumpen)
    """

    PALETTE = {
        "default": (C["card_hi"], "#273343", "#30405a", C["fg"]),
        "accent":  (C["accent"], C["accent_hi"], "#2468cc", "#ffffff"),
        "danger":  (C["bad"], C["bad_hi"], C["bad_dn"], "#ffffff"),
        "toggle":  (C["card_hi"], "#273343", "#30405a", C["fg"]),
    }

    def __init__(self, parent, text, kind="default", key=None, command=None,
                 on_press=None, on_release=None, height=44, font_size=10,
                 bold=False, radius=10):
        bg = parent.cget("bg")
        super().__init__(parent, height=height, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2")
        self.text, self.kind, self.key = text, kind, key
        self.command, self.on_press, self.on_release = command, on_press, on_release
        self.font = (FONT, font_size, "bold" if bold else "normal")
        self.radius = radius
        self._hover = self._down = self._active = False
        self._enabled = True
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

    # Zustände
    def set_active(self, on):
        if on != self._active:
            self._active = on
            self._draw()

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self._draw()

    def set_kind(self, kind):
        if kind != self.kind:
            self.kind = kind
            self._draw()

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, "_" + k, v)
        self._draw()

    def _leave(self, e):
        was_down = self._down
        self._set(hover=False, down=False)
        if was_down and self.on_release:
            self.on_release()

    def _press(self, e):
        self._set(down=True)
        if self.on_press:
            self.on_press()

    def _release(self, e):
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        was_down = self._down
        self._set(down=False)
        if was_down and self.on_release:
            self.on_release()
        if was_down and inside and self.command:
            self.command()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        base, hov, dn, fg = self.PALETTE[self.kind]
        if self.kind == "toggle" and self._active:
            base, hov, dn, fg = C["accent"], C["accent_hi"], "#2468cc", "#ffffff"
        fill = dn if self._down else hov if self._hover else base
        outline = C["accent"] if (self._active and self.kind != "toggle") else ""
        _rr(self, 1, 1, w - 1, h - 1, self.radius, fill=fill,
            outline=outline, width=2 if outline else 0)
        if self.key:
            # Tastenkürzel als kleiner Chip rechts
            kf = (FONT, max(7, self.font[1] - 2))
            tid = self.create_text(0, 0, text=self.key, font=kf, fill=fg)
            x1, y1, x2, y2 = self.bbox(tid)
            kw_, kh = (x2 - x1) + 10, (y2 - y1) + 2
            cx = w - 10 - kw_ / 2
            _rr(self, cx - kw_ / 2, h / 2 - kh / 2, cx + kw_ / 2, h / 2 + kh / 2,
                5, fill="", outline=fg, width=1)
            self.coords(tid, cx, h / 2)
            self.tag_raise(tid)
            tx = (w - kw_ - 14) / 2 + 2
        else:
            tx = w / 2
        self.create_text(tx, h / 2, text=self.text, font=self.font, fill=fg)


class Card(tk.Frame):
    """Abgesetzter Block in der Seitenleiste mit kleiner Überschrift."""

    def __init__(self, parent, title=None, pad=12):
        super().__init__(parent, bg=C["card"], padx=pad, pady=pad - 2)
        if title:
            tk.Label(self, text=title.upper(), bg=C["card"], fg=C["mut"],
                     font=(FONT, 8, "bold"), anchor="w").pack(fill="x",
                                                              pady=(0, 6))


# ------------------------------------------------------------- App

class AppV2(uc.App):

    # -------- Fenster / Skalierung
    def _fit_to_screen(self, want_w, want_h):
        super()._fit_to_screen(1440, 880)
        _pick_fonts(self)
        try:
            self.ui_scale = self.winfo_fpixels("1i") / 96.0
        except tk.TclError:
            self.ui_scale = 1.0
        self.configure(bg=C["bg"])
        self.title("U-Boot Steuerung")

    def px(self, v):
        return int(round(v * self.ui_scale))

    # -------- Aufbau
    def _build_ui(self):
        self.start_host = uc.sys.argv[1] if len(uc.sys.argv) > 1 else uc.DEFAULT_HOST
        self.host_var = tk.StringVar(value=self.start_host)
        self.port_var = tk.StringVar(value=str(uc.DEFAULT_PORT))
        self.status_var = tk.StringVar(value="bereit")
        self.drive_var = tk.StringVar(value="")       # vom Basis-Loop benutzt
        self.dive_target_var = tk.StringVar(value="1.0")
        self.active_host = None
        self.toggle_btns = {}
        self._last_tel = 0.0
        self._last_msg = {}
        self._fullscreen = False
        self._sidebar_visible = True
        self._last_status_time = time.time()
        self._drive = (0.0, 0.0)

        self._style_ttk()
        self._build_topbar()

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True)
        self.body = body

        # Seitenleiste rechts, feste (DPI-skalierte) Breite
        self.sidebar = tk.Frame(body, bg=C["panel"], width=self.px(SIDEBAR_W))
        self.sidebar.pack(side="right", fill="y")
        self.sidebar.pack_propagate(False)
        self._build_sidebar(self.sidebar)

        # Video füllt den Rest
        vwrap = tk.Frame(body, bg=C["video"])
        vwrap.pack(side="left", fill="both", expand=True)
        self._build_video(vwrap)

        self.after(250, self._ui_tick)

    def _style_ttk(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Dark.TCombobox", fieldbackground=C["card_hi"],
                     background=C["card_hi"], foreground=C["fg"],
                     arrowcolor=C["fg"], bordercolor=C["line"],
                     lightcolor=C["card_hi"], darkcolor=C["card_hi"],
                     selectbackground=C["card_hi"], selectforeground=C["fg"],
                     padding=(8, 4))
        st.map("Dark.TCombobox",
               fieldbackground=[("readonly", C["card_hi"])],
               foreground=[("readonly", C["fg"])])
        self.option_add("*TCombobox*Listbox.background", C["card"])
        self.option_add("*TCombobox*Listbox.foreground", C["fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
        self.option_add("*TCombobox*Listbox.font", (FONT, 10))

    def _build_topbar(self):
        bar = tk.Frame(self, bg=C["panel"], height=self.px(54))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        inner = tk.Frame(bar, bg=C["panel"])
        inner.pack(fill="both", expand=True, padx=self.px(14))

        tk.Label(inner, text="U-BOOT", bg=C["panel"], fg=C["fg"],
                 font=(FONT, 13, "bold")).pack(side="left")

        # Status-Pille
        pill = tk.Frame(inner, bg=C["card"], padx=self.px(10), pady=self.px(4))
        pill.pack(side="left", padx=(self.px(16), 0))
        self.dot = tk.Canvas(pill, width=self.px(10), height=self.px(10),
                             bg=C["card"], highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(1, 1, self.px(10) - 1, self.px(10) - 1,
                                           fill=C["dim"], outline="")
        self.conn_lbl = tk.Label(pill, text="offline", bg=C["card"], fg=C["mut"],
                                 font=(FONT, 9))
        self.conn_lbl.pack(side="left", padx=(self.px(6), 0))

        # rechts: Hilfe-Knöpfe + Verbinden
        self.btn_conn = Btn(inner, "Verbinden", kind="accent", height=self.px(34),
                            command=self._toggle_connect, font_size=10, bold=True)
        self.btn_conn.configure(width=self.px(130))
        self.btn_conn.pack(side="right", pady=self.px(10))
        cb = ttk.Combobox(inner, textvariable=self.host_var, width=15,
                          values=[uc.AUTO_HOST] + uc.HOST_CANDIDATES,
                          style="Dark.TCombobox", font=(FONT, 10))
        cb.pack(side="right", padx=self.px(10))
        tk.Label(inner, text="Host", bg=C["panel"], fg=C["mut"],
                 font=(FONT, 9)).pack(side="right")

        for txt, key, cmd in [("Vollbild", "F11", self._toggle_fullscreen),
                              ("Seitenleiste", "F9", self._toggle_sidebar),
                              ("Browser", None, self._open_browser)]:
            b = Btn(inner, txt, key=key, height=self.px(34), font_size=9,
                    command=cmd)
            b.configure(width=self.px(150 if key else 100))
            b.pack(side="right", padx=(0, self.px(8)), pady=self.px(10))

        self.pad_lbl = tk.Label(inner, text="", bg=C["panel"], fg=C["mut"],
                                font=(FONT, 9))
        self.pad_lbl.pack(side="left", padx=self.px(16))
        if self.gamepad.is_present():
            self.pad_lbl.configure(text="🎮 " + (self.gamepad.name() or "Gamepad"))

    def _build_sidebar(self, sb):
        pad = self.px(12)
        wrap = tk.Frame(sb, bg=C["panel"])
        wrap.pack(fill="both", expand=True, padx=pad, pady=pad)

        # NOTAUS unten, immer sichtbar
        self.btn_estop = Btn(wrap, "NOTAUS", kind="danger", key="Leertaste",
                             height=self.px(64), font_size=15, bold=True,
                             radius=14, command=self._estop)
        self.btn_estop.pack(side="bottom", fill="x", pady=(self.px(10), 0))

        # --- Tiefe + Auto
        c = Card(wrap, "Tiefe")
        c.pack(fill="x")
        row = tk.Frame(c, bg=C["card"]); row.pack(fill="x")
        self.depth_lbl = tk.Label(row, text="–", bg=C["card"], fg=C["fg"],
                                  font=(FONT, 26, "bold"), anchor="w")
        self.depth_lbl.pack(side="left")
        tk.Label(row, text=" m", bg=C["card"], fg=C["mut"],
                 font=(FONT, 12)).pack(side="left", anchor="s", pady=(0, self.px(6)))
        self.mode_lbl = tk.Label(row, text="MANUELL", bg=C["card_hi"], fg=C["mut"],
                                 font=(FONT, 8, "bold"), padx=self.px(8),
                                 pady=self.px(2))
        self.mode_lbl.pack(side="right")

        trow = tk.Frame(c, bg=C["card"]); trow.pack(fill="x", pady=(self.px(8), 0))
        tk.Label(trow, text="Ziel", bg=C["card"], fg=C["mut"],
                 font=(FONT, 9)).pack(side="left")
        for txt, d in (("−", -0.1),):
            b = Btn(trow, txt, height=self.px(30), font_size=11,
                    command=lambda d=d: self._step_target(d))
            b.configure(width=self.px(30)); b.pack(side="left", padx=(self.px(8), 0))
        e = tk.Entry(trow, textvariable=self.dive_target_var, width=5,
                     justify="center", bg=C["card_hi"], fg=C["fg"],
                     insertbackground=C["fg"], relief="flat",
                     font=(FONT, 11, "bold"))
        e.pack(side="left", padx=self.px(4), ipady=self.px(4))
        e.bind("<Return>", lambda ev: (self.focus_set(), self._dive_to()))
        b = Btn(trow, "+", height=self.px(30), font_size=11,
                command=lambda: self._step_target(0.1))
        b.configure(width=self.px(30)); b.pack(side="left")
        tk.Label(trow, text="m", bg=C["card"], fg=C["mut"],
                 font=(FONT, 9)).pack(side="left", padx=(self.px(4), 0))

        g = tk.Frame(c, bg=C["card"]); g.pack(fill="x", pady=(self.px(8), 0))
        for i in range(2):
            g.columnconfigure(i, weight=1, uniform="a")
        h = self.px(38)
        Btn(g, "Tauchen", kind="accent", key="T", height=h,
            command=self._dive_to).grid(row=0, column=0, sticky="ew",
                                        padx=(0, self.px(3)), pady=(0, self.px(6)))
        Btn(g, "Auftauchen", key="↵", height=h,
            command=self._surface).grid(row=0, column=1, sticky="ew",
                                        padx=(self.px(3), 0), pady=(0, self.px(6)))
        Btn(g, "Kalibrieren", key="K", height=h,
            command=self._calibrate).grid(row=1, column=0, sticky="ew",
                                          padx=(0, self.px(3)))
        Btn(g, "Abbrechen", key="Esc", height=h,
            command=self._abort).grid(row=1, column=1, sticky="ew",
                                      padx=(self.px(3), 0))

        # --- Aktoren
        c = Card(wrap, "Licht & Pumpen")
        c.pack(fill="x", pady=(self.px(10), 0))
        g = tk.Frame(c, bg=C["card"]); g.pack(fill="x")
        for i in range(2):
            g.columnconfigure(i, weight=1, uniform="a")
        h = self.px(44)
        for i, (k, label, key) in enumerate([("light", "Licht", "L"),
                                             ("fan", "Lüfter", "F")]):
            b = Btn(g, label, kind="toggle", key=key, height=h,
                    command=lambda k=k: self._toggle(k))
            b.grid(row=0, column=i, sticky="ew",
                   padx=(0, self.px(3)) if i == 0 else (self.px(3), 0),
                   pady=(0, self.px(6)))
            self.toggle_btns[k] = b
        self.pump_btns = {}
        for i, (d, label, key) in enumerate([("up", "▲  Hoch", "↑"),
                                             ("down", "▼  Runter", "↓")]):
            b = Btn(g, label, kind="toggle", key=key, height=h,
                    on_press=lambda d=d: self._set_pump(d, True),
                    on_release=lambda d=d: self._set_pump(d, False))
            b.grid(row=1, column=i, sticky="ew",
                   padx=(0, self.px(3)) if i == 0 else (self.px(3), 0))
            self.pump_btns[d] = b
        tk.Label(c, text="Pumpen laufen, solange gedrückt", bg=C["card"],
                 fg=C["dim"], font=(FONT, 8)).pack(anchor="w", pady=(self.px(6), 0))

        # --- Telemetrie
        c = Card(wrap, "Telemetrie")
        c.pack(fill="x", pady=(self.px(10), 0))
        self.tel_lbls = {}
        rows = [("voltage", "12 V Bus", "V", 2), ("voltage_5v", "5 V Bus", "V", 2),
                ("current_motor", "Motoren", "A", 2), ("current_pump", "Pumpen", "A", 2),
                ("current_ctrl", "Elektronik", "A", 2), ("pressure_bar", "Druck", "bar", 3),
                ("water_front", "Wasser vorn", "V", 2), ("water_back", "Wasser hinten", "V", 2)]
        g = tk.Frame(c, bg=C["card"]); g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        g.columnconfigure(4, weight=1)
        for i, (k, label, unit, prec) in enumerate(rows):
            r, col = divmod(i, 2)
            cc = col * 3
            tk.Label(g, text=label, bg=C["card"], fg=C["mut"],
                     font=(FONT, 8)).grid(row=r * 2, column=cc, columnspan=2,
                                          sticky="w", padx=(self.px(12) if col else 0, 0))
            v = tk.Label(g, text="–", bg=C["card"], fg=C["fg"],
                         font=(MONO, 11), anchor="w")
            v.grid(row=r * 2 + 1, column=cc, sticky="w",
                   padx=(self.px(12) if col else 0, 0), pady=(0, self.px(6)))
            tk.Label(g, text=unit, bg=C["card"], fg=C["dim"],
                     font=(FONT, 8)).grid(row=r * 2 + 1, column=cc + 1, sticky="w",
                                          pady=(0, self.px(6)))
            self.tel_lbls[k] = (v, prec)

    def _build_video(self, parent):
        if uc.HAS_WEBRTC:
            self.video_backend = "webrtc"
            self.video = uc.WebRTCVideoPanel(parent, on_status=self._on_status,
                                             width=640, height=360)
            self.video.canvas.configure(bg=C["video"])
            self.video.pack(fill="both", expand=True)
            self.cv = self.video.canvas
            self._build_hud()
        elif uc.HAS_VLC:
            self.video_backend = "rtsp"
            self.video = uc.RTSPVideoPanel(parent, width=640, height=360)
            self.video.pack(fill="both", expand=True)
            self.cv = None
        else:
            self.video_backend = "none"
            self.video = None
            self.cv = None
            tk.Label(parent, text="Kein Video-Backend installiert\n"
                     "(pip install aiortc httpx pillow)",
                     bg=C["video"], fg=C["mut"], font=(FONT, 12)).pack(expand=True)

    # -------- HUD im Video
    def _build_hud(self):
        cv = self.cv
        f_big = (FONT, 28, "bold")
        self.hud = {
            "nosig": cv.create_text(0, 0, text="Kein Videosignal",
                                    fill=C["dim"], font=(FONT, 14), tags="hud"),
            "depth_bg": _rr(cv, 0, 0, 1, 1, 12, fill=C["panel"], tags="hud"),
            "depth": cv.create_text(0, 0, text="– m", fill="#ffffff",
                                    font=f_big, anchor="nw", tags="hud"),
            "depth_sub": cv.create_text(0, 0, text="TIEFE", fill=C["mut"],
                                        font=(FONT, 8, "bold"), anchor="nw",
                                        tags="hud"),
            "mode": cv.create_text(0, 0, text="", fill=C["warn"],
                                   font=(FONT, 11, "bold"), tags="hud"),
            "leak_bg": cv.create_rectangle(0, 0, 0, 0, fill=C["bad"], outline="",
                                           state="hidden", tags="hud"),
            "leak": cv.create_text(0, 0, text="⚠  LECK ERKANNT", fill="#ffffff",
                                   font=(FONT, 16, "bold"), state="hidden",
                                   tags="hud"),
            "status": cv.create_text(0, 0, text="", fill=C["mut"],
                                     font=(FONT, 9), anchor="se", tags="hud"),
        }
        # Antriebs-Balken links unten (L / R)
        self.hud_bars = {}
        for side in ("L", "R"):
            self.hud_bars[side] = (
                cv.create_rectangle(0, 0, 0, 0, fill=C["panel"],
                                    outline=C["line"], tags="hud"),
                cv.create_rectangle(0, 0, 0, 0, fill=C["accent"], outline="",
                                    tags="hud"),
                cv.create_text(0, 0, text=side, fill=C["mut"],
                               font=(FONT, 8, "bold"), tags="hud"),
            )
        cv.bind("<Configure>", lambda e: self._layout_hud(), add="+")
        self._layout_hud()

    def _layout_hud(self):
        cv = self.cv
        w, h = max(cv.winfo_width(), 2), max(cv.winfo_height(), 2)
        m = self.px(18)
        cv.coords(self.hud["nosig"], w / 2, h / 2)
        cv.coords(self.hud["depth_sub"], m + self.px(14), m + self.px(10))
        cv.coords(self.hud["depth"], m + self.px(12), m + self.px(24))
        bw, bh = self.px(190), self.px(78)
        cv.delete(self.hud["depth_bg"])
        self.hud["depth_bg"] = _rr(cv, m, m, m + bw, m + bh, self.px(12),
                                   fill=C["panel"], outline=C["line"], tags="hud")
        cv.tag_lower(self.hud["depth_bg"], self.hud["depth"])
        cv.coords(self.hud["mode"], w / 2, m + self.px(10))
        cv.coords(self.hud["leak_bg"], 0, h - self.px(54), w, h)
        cv.coords(self.hud["leak"], w / 2, h - self.px(27))
        cv.coords(self.hud["status"], w - m, h - m)
        self._layout_bars()

    def _layout_bars(self):
        if not self.cv:
            return
        cv = self.cv
        h = max(cv.winfo_height(), 2)
        m = self.px(18)
        bw, bh, gap = self.px(14), self.px(120), self.px(10)
        off = self.px(54) if getattr(self, "_leak", False) else 0   # Leck-Banner
        y0, y1 = h - m - bh - self.px(14) - off, h - m - self.px(14) - off
        mid = (y0 + y1) / 2
        for i, side in enumerate(("L", "R")):
            x0 = m + i * (bw + gap)
            bg, fill, lbl = self.hud_bars[side]
            cv.coords(bg, x0, y0, x0 + bw, y1)
            val = self._drive[i]
            top = mid - val * (bh / 2)
            cv.coords(fill, x0 + 2, min(mid, top), x0 + bw - 2, max(mid, top))
            cv.itemconfigure(fill, fill=C["accent"] if val >= 0 else C["warn"])
            cv.coords(lbl, x0 + bw / 2, y1 + self.px(10))

    # -------- laufende Aktualisierung (4 Hz)
    def _ui_tick(self):
        now = time.time()
        # Verbindungs-Pille + Knopf
        st = self.status_var.get()
        if self.conn.running:
            stale = now - self._last_tel > 1.5
            color = C["warn"] if stale else C["ok"]
            text = f"verbunden · {self.active_host or ''}" + ("  · keine Telemetrie" if stale else "")
            self.btn_conn.set_text("Trennen"); self.btn_conn.set_kind("default")
        elif st.startswith("verbinde"):
            color, text = C["warn"], st
            self.btn_conn.set_text("Verbinde …"); self.btn_conn.set_kind("default")
        else:
            color = C["bad"] if st.startswith("Fehler") else C["dim"]
            text = "Pi nicht erreichbar" if st.startswith("Fehler") else "offline"
            self.btn_conn.set_text("Verbinden"); self.btn_conn.set_kind("accent")
        self.dot.itemconfigure(self.dot_id, fill=color)
        self.conn_lbl.configure(text=text, fg=C["fg"] if self.conn.running else C["mut"])

        # Pumpen-Kacheln spiegeln echten Zustand (auch Tastatur/Gamepad)
        for d, b in self.pump_btns.items():
            b.set_active(self.pump_state.get(d, False))

        if self.cv:
            # Statuszeile im Video blendet nach 6 s aus
            self.cv.itemconfigure(self.hud["status"],
                                  text=st if now - self._last_status_time < 6 else "")
            has_img = getattr(self.video, "_img_item", None) is not None
            self.cv.itemconfigure(self.hud["nosig"],
                                  state="hidden" if has_img else "normal")
            self.cv.tag_raise("hud")
        self.after(250, self._ui_tick)

    def _control_tick(self):
        super()._control_tick()
        l, r = self._read_drive()
        if (l, r) != self._drive:
            self._drive = (l, r)
            self._layout_bars()

    # -------- Telemetrie
    def _update_telemetry(self, msg):
        self._last_tel = time.time()
        for k, (lbl, prec) in self.tel_lbls.items():
            v = msg.get(k)
            if isinstance(v, (int, float)):
                lbl.configure(text=f"{v:.{prec}f}")
        d = msg.get("depth_cal")
        if isinstance(d, (int, float)):
            self.depth_lbl.configure(text=f"{d:.2f}")
            if self.cv:
                self.cv.itemconfigure(self.hud["depth"], text=f"{d:.2f} m")
        u = msg.get("voltage")
        if isinstance(u, (int, float)) and u < 11.0:
            self.tel_lbls["voltage"][0].configure(fg=C["warn"])

        leak = bool(msg.get("leak"))
        if leak != getattr(self, "_leak", False):
            self._leak = leak
            self._layout_bars()
        if self.cv:
            st = "normal" if leak else "hidden"
            self.cv.itemconfigure(self.hud["leak_bg"], state=st)
            self.cv.itemconfigure(self.hud["leak"], state=st)
        for k in ("water_front", "water_back"):
            self.tel_lbls[k][0].configure(fg=C["bad"] if leak else C["fg"])

        autonomous = bool(msg.get("autonomous", False))
        if autonomous and not self.autonomous:
            self.pump_state = {"up": False, "down": False}
        self.autonomous = autonomous
        if autonomous:
            self.mode_lbl.configure(text="AUTONOM", bg=C["warn"], fg="#000000")
            if self.cv:
                self.cv.itemconfigure(self.hud["mode"],
                                      text="AUTONOM  ·  Esc / Steuern = Abbruch")
        else:
            self.mode_lbl.configure(text="MANUELL", bg=C["card_hi"], fg=C["mut"])
            if self.cv:
                self.cv.itemconfigure(self.hud["mode"], text="")

    def _on_status(self, s):
        self._last_status_time = time.time()
        super()._on_status(s)

    # -------- Aktionen
    def _toggle(self, key):
        self.toggles[key] = not self.toggles[key]
        self.conn.send({"cmd": key, "on": self.toggles[key]})
        self.toggle_btns[key].set_active(self.toggles[key])

    def _estop(self):
        self.conn.send({"cmd": "estop"})
        for k, on in list(self.toggles.items()):
            if on:
                self.conn.send({"cmd": k, "on": False})
            self.toggles[k] = False
            self.toggle_btns[k].set_active(False)
        self.pump_state = {"up": False, "down": False}
        self._on_status("NOTAUS ausgelöst")

    def _step_target(self, d):
        try:
            v = float(self.dive_target_var.get().replace(",", "."))
        except ValueError:
            v = 0.0
        self.dive_target_var.set(f"{max(0.0, v + d):.1f}")

    def _toggle_connect(self):
        if self.conn.running:
            self._do_disconnect()
            self._on_status("getrennt")
        else:
            self._do_connect()

    def _toggle_fullscreen(self):
        self._fullscreen = not self._fullscreen
        self.attributes("-fullscreen", self._fullscreen)

    def _toggle_sidebar(self):
        if self._sidebar_visible:
            self.sidebar.pack_forget()
        else:
            self.sidebar.pack(side="right", fill="y", before=self.body.winfo_children()[-1])
        self._sidebar_visible = not self._sidebar_visible

    def _bind_keys(self):
        super()._bind_keys()
        self.bind("<F11>", lambda e: self._toggle_fullscreen())
        self.bind("<F9>", lambda e: self._toggle_sidebar())
        # Klick ins Video nimmt den Fokus aus dem Tiefen-Feld (Tasten wieder aktiv)
        if self.cv:
            self.cv.bind("<Button-1>", lambda e: self.focus_set(), add="+")


if __name__ == "__main__":
    uc._enable_dpi_awareness()
    AppV2().mainloop()
