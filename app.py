"""Pixel-art desktop UI for the Pixel Zombie Arena (Roblox) AFK Macro.

Palette and bevel geometry match Pixel Zombie Arena's in-game HUD:
  - Canvas #141720, Panel #1c202c, Recessed #262c3b, Pixel Border #0b0d13
  - Primary Accent: Pixel Green #29c74c (CTA + Running state)
  - Semantic Game States: Hard Red #c8282a, Skip Gold #eab308

Global Hotkeys (work while Roblox is focused, no admin rights required):
  F8 -> Start / Pause macro
  F9 -> Emergency Stop
"""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageTk

from macro_engine import MacroConfig, PixelZombieMacroEngine
from paths import resource_dir
from vision import GameState
from win_io import (
    HotkeyWatcher,
    VK_F8,
    VK_F9,
    init_dpi_awareness,
    set_app_user_model_id,
    set_window_dark_titlebar,
)


# Verified WCAG AA palette (>= 5.5:1 across all text pairs)
PAL = {
    "bg": "#141720",
    "panel": "#1c202c",
    "recess": "#262c3b",
    "recess_hover": "#31394c",
    "border": "#0b0d13",
    "bevel_top": "#2f374a",
    "text": "#f4f6fa",
    "muted": "#b4bccf",
    "green": "#29c74c",
    "green_hover": "#35dc59",
    "green_bevel": "#187d2f",
    "green_fg": "#071d0c",
    "red": "#c8282a",
    "red_hover": "#de3436",
    "red_bevel": "#7e1618",
    "red_fg": "#ffffff",
    "gold": "#eab308",
    "gold_hover": "#facc15",
    "gold_bevel": "#9a7204",
    "gold_fg": "#141002",
    "slate": "#384156",
    "slate_hover": "#46516b",
    "slate_bevel": "#222836",
    "focus": "#facc15",
    "status_green": "#36d95b",
    "status_red": "#f87171",
    "status_gold": "#facc15",
}

FONT_TITLE = ("Consolas", 13, "bold")
FONT_MONO = ("Consolas", 9, "bold")
FONT_MONO_SM = ("Consolas", 8)
FONT_UI = ("Segoe UI", 9)
FONT_UI_BOLD = ("Segoe UI", 9, "bold")
FONT_UI_SM = ("Segoe UI", 8, "bold")


def _fmt_time(sec: float) -> str:
    total = max(0, int(sec))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------------------
# Reusable Pixel-Art HUD Widgets (Keyboard-Accessible, Sharp 2px Outlines)
# ---------------------------------------------------------------------------

class PixelPanel(tk.Frame):
    """Dark slate panel with 2px pixel outline and subtle 1px top rim."""

    def __init__(self, parent: tk.Misc, pad_x: int = 10, pad_y: int = 8) -> None:
        super().__init__(parent, bg=PAL["border"], padx=2, pady=2)
        rim = tk.Frame(self, bg=PAL["bevel_top"], padx=0, pady=0)
        rim.pack(fill="both", expand=True)
        self.body = tk.Frame(rim, bg=PAL["panel"], padx=pad_x, pady=pad_y)
        self.body.pack(fill="both", expand=True, pady=(1, 0))


class PixelButton(tk.Frame):
    """Hard-edged game-style button with bottom pixel bevel and focus ring."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        bg: str = PAL["slate"],
        hover_bg: str = PAL["slate_hover"],
        bevel_bg: str = PAL["slate_bevel"],
        fg: str = PAL["text"],
        font: Tuple = FONT_UI_BOLD,
        pad_x: int = 12,
        pad_y: int = 6,
        enabled: bool = True,
    ) -> None:
        super().__init__(
            parent,
            bg=PAL["border"],
            padx=2,
            pady=2,
            takefocus=1,
            highlightthickness=2,
            highlightbackground=PAL["bg"],
            highlightcolor=PAL["focus"],
        )
        self._command = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._bevel_bg = bevel_bg
        self._fg = fg
        self._enabled = enabled
        self._hovered = False

        self._bevel = tk.Frame(self, bg=bevel_bg)
        self._bevel.pack(fill="both", expand=True)

        self._lbl = tk.Label(
            self._bevel,
            text=text,
            font=font,
            fg=fg,
            bg=bg,
            padx=pad_x,
            pady=pad_y,
            cursor="hand2" if enabled else "arrow",
        )
        self._lbl.pack(fill="both", expand=True, pady=(0, 3))

        for w in (self, self._bevel, self._lbl):
            w.bind("<Enter>", self._on_enter)
            w.bind("<Leave>", self._on_leave)
            w.bind("<ButtonPress-1>", self._on_press)
            w.bind("<ButtonRelease-1>", self._on_release)

        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self._sync_colors()

    def set_style(
        self,
        text: Optional[str] = None,
        bg: Optional[str] = None,
        hover_bg: Optional[str] = None,
        bevel_bg: Optional[str] = None,
        fg: Optional[str] = None,
        enabled: Optional[bool] = None,
    ) -> None:
        if text is not None:
            self._lbl.configure(text=text)
        if bg is not None:
            self._bg = bg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if bevel_bg is not None:
            self._bevel_bg = bevel_bg
        if fg is not None:
            self._fg = fg
        if enabled is not None:
            self._enabled = enabled
            self.configure(takefocus=1 if enabled else 0)
            self._lbl.configure(cursor="hand2" if enabled else "arrow")
        self._sync_colors()

    def _sync_colors(self) -> None:
        if not self._enabled:
            self._bevel.configure(bg=PAL["border"])
            self._lbl.configure(bg=PAL["recess"], fg=PAL["muted"])
            return
        cur_bg = self._hover_bg if self._hovered else self._bg
        self._bevel.configure(bg=self._bevel_bg)
        self._lbl.configure(bg=cur_bg, fg=self._fg)

    def _on_enter(self, _e=None) -> None:
        self._hovered = True
        self._sync_colors()

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        self._lbl.pack_configure(pady=(0, 3))
        self._sync_colors()

    def _on_press(self, _e=None) -> None:
        if not self._enabled:
            return
        self.focus_set()
        self._lbl.pack_configure(pady=(2, 1))

    def _on_release(self, _e=None) -> None:
        if not self._enabled:
            return
        self._lbl.pack_configure(pady=(0, 3))
        if self._hovered:
            self.invoke()

    def invoke(self) -> None:
        if self._enabled:
            self._command()


class PixelCheck(tk.Frame):
    """Crisp pixel-square checkbox with keyboard Space/Enter support."""

    def __init__(
        self,
        parent: tk.Misc,
        label: str,
        var: tk.BooleanVar,
        on_change: Callable[[], None],
        bg: str = PAL["panel"],
    ) -> None:
        super().__init__(
            parent,
            bg=bg,
            takefocus=1,
            highlightthickness=1,
            highlightbackground=bg,
            highlightcolor=PAL["focus"],
            cursor="hand2",
            padx=2,
            pady=2,
        )
        self._var = var
        self._on_change = on_change
        self._bg = bg

        self._box_border = tk.Frame(self, bg=PAL["border"], padx=2, pady=2)
        self._box_border.pack(side="left", padx=(0, 7))
        self._box_inner = tk.Frame(self._box_border, width=12, height=12, bg=PAL["recess"])
        self._box_inner.pack_propagate(False)
        self._box_inner.pack()
        self._tick = tk.Frame(self._box_inner, width=8, height=8, bg=PAL["green"])

        self._lbl = tk.Label(
            self,
            text=label,
            font=FONT_UI,
            fg=PAL["text"],
            bg=bg,
            cursor="hand2",
        )
        self._lbl.pack(side="left")

        for w in (self, self._box_border, self._box_inner, self._tick, self._lbl):
            w.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self.refresh()

    def _toggle(self, _e=None) -> None:
        self.focus_set()
        self._var.set(not self._var.get())
        self.refresh()
        self._on_change()

    def refresh(self) -> None:
        if self._var.get():
            self._box_inner.configure(bg=PAL["green_bevel"])
            self._tick.configure(bg=PAL["green"])
            self._tick.place(relx=0.5, rely=0.5, anchor="center")
        else:
            self._box_inner.configure(bg=PAL["recess"])
            self._tick.place_forget()


class PixelSegment(tk.Frame):
    """Inline pixel-bordered segmented selector."""

    def __init__(
        self,
        parent: tk.Misc,
        options: List[Tuple[str, str, str, str]],  # (value, label, active_bg, active_fg)
        initial: str,
        on_select: Callable[[str], None],
    ) -> None:
        super().__init__(parent, bg=PAL["border"], padx=2, pady=2)
        self._choices = options
        self._value = initial
        self._on_select = on_select
        self._btns: Dict[str, tk.Button] = {}

        for idx, (val, label, _abg, _afg) in enumerate(options):
            b = tk.Button(
                self,
                text=label,
                font=FONT_UI_SM,
                relief="flat",
                bd=0,
                padx=9,
                pady=4,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=PAL["border"],
                highlightcolor=PAL["focus"],
                command=lambda v=val: self.select(v),
            )
            b.pack(side="left", padx=(0 if idx == 0 else 2, 0))
            self._btns[val] = b

        self._render()

    @property
    def value(self) -> str:
        return self._value

    def select(self, val: str, fire: bool = True) -> None:
        if val not in self._btns:
            return
        self._value = val
        self._render()
        if fire:
            self._on_select(val)

    def _render(self) -> None:
        for val, _lbl, abg, afg in self._choices:
            btn = self._btns[val]
            if val == self._value:
                btn.configure(bg=abg, fg=afg, activebackground=abg, activeforeground=afg)
            else:
                btn.configure(
                    bg=PAL["recess"],
                    fg=PAL["muted"],
                    activebackground=PAL["recess_hover"],
                    activeforeground=PAL["text"],
                )


# ---------------------------------------------------------------------------
# Main Application Window
# ---------------------------------------------------------------------------

class PixelZombieMacroApp:
    KEY_SPECS = [
        ("v", "Weapons", "auto_buy_weapons", "weapon_buy_interval_sec"),
        ("c", "HP +20", "key_c_enabled", "key_c_interval_sec"),
        ("q", "", "key_q_enabled", "key_q_interval_sec"),
        ("e", "", "key_e_enabled", "key_e_interval_sec"),
        ("r", "", "key_r_enabled", "key_r_interval_sec"),
        ("t", "Ultimate", "key_t_enabled", "key_t_interval_sec"),
    ]

    def __init__(self) -> None:
        init_dpi_awareness()
        set_app_user_model_id()

        self.root = tk.Tk()
        self.root.title("Pixel Zombie Arena Macro")
        self.root.configure(bg=PAL["bg"])
        self.root.resizable(False, False)
        self.root.geometry("456x680")

        self.root.update_idletasks()
        set_window_dark_titlebar(self.root.winfo_id(), dark=True)

        self._closing = False
        self._launching = False
        self._icon_photo: Optional[ImageTk.PhotoImage] = None
        self._load_icons()

        self.config = MacroConfig.load()
        self.engine = PixelZombieMacroEngine(config=self.config)
        self.engine.start_worker()
        self.root.attributes("-topmost", bool(self.config.always_on_top))

        # Bound Tk variables
        self.var_wait_full = tk.BooleanVar(value=self.config.wait_full_squad)
        self.var_skip = tk.BooleanVar(value=self.config.auto_skip)
        self.var_bunker = tk.BooleanVar(value=self.config.auto_enter_bunker)
        self.var_give_up = tk.BooleanVar(value=self.config.auto_give_up)
        self.var_lobby = tk.BooleanVar(value=self.config.auto_return_lobby)
        self.var_focus = tk.BooleanVar(value=self.config.require_roblox_focus)
        self.var_topmost = tk.BooleanVar(value=self.config.always_on_top)

        self.var_auto_launch = tk.BooleanVar(value=self.config.auto_launch_roblox)
        self.var_auto_rejoin = tk.BooleanVar(value=self.config.auto_rejoin)
        self.var_auto_resize = tk.BooleanVar(value=self.config.auto_resize_window)
        self.var_fps_enabled = tk.BooleanVar(value=self.config.fps_cap_enabled)
        self.var_restore_fps = tk.BooleanVar(value=self.config.restore_fps_on_exit)

        self.var_skill_delay = tk.StringVar(value=str(int(round(self.config.skill_delay_sec))))
        self.var_dead_afk = tk.StringVar(value=str(int(round(self.config.dead_anti_afk_interval_sec))))

        self.key_vars: Dict[str, Tuple[tk.BooleanVar, tk.StringVar]] = {}
        self.key_checks: Dict[str, PixelCheck] = {}
        self.key_count_lbls: Dict[str, tk.Label] = {}
        for k, _role, en_attr, int_attr in self.KEY_SPECS:
            self.key_vars[k] = (
                tk.BooleanVar(value=bool(getattr(self.config, en_attr))),
                tk.StringVar(value=f"{float(getattr(self.config, int_attr)):.1f}"),
            )

        self._active_tab = "run"
        self._tab_frames: Dict[str, tk.Frame] = {}
        self._tab_btns: Dict[str, tk.Button] = {}
        self._last_logs: List[str] = []

        self._build_ui()

        # Keyboard shortcuts for tabs
        self.root.bind("<Control-Key-1>", lambda _e: self._switch_tab("run"))
        self.root.bind("<Control-Key-2>", lambda _e: self._switch_tab("keys"))
        self.root.bind("<Control-Key-3>", lambda _e: self._switch_tab("window"))

        self.hotkeys = HotkeyWatcher(
            {
                VK_F8: lambda: self._safe_after(self._on_toggle),
                VK_F9: lambda: self._safe_after(self._on_stop),
            }
        )
        self.hotkeys.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._schedule_refresh()

    def _safe_after(self, fn: Callable[[], None]) -> None:
        if self._closing:
            return
        try:
            self.root.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def _load_icons(self) -> None:
        assets = resource_dir() / "assets"
        ico = assets / "icon.ico"
        emblem = assets / "emblem_36.png"
        if ico.exists():
            try:
                self.root.iconbitmap(default=str(ico))
            except Exception:
                pass
        if emblem.exists():
            try:
                im = Image.open(emblem)
                self._icon_photo = ImageTk.PhotoImage(im)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Layout Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        wrap = tk.Frame(self.root, bg=PAL["bg"], padx=14, pady=12)
        wrap.pack(fill="both", expand=True)

        # 1. Pixel-Art Header Bar
        hdr = tk.Frame(wrap, bg=PAL["bg"])
        hdr.pack(fill="x", pady=(0, 10))

        if self._icon_photo is not None:
            tk.Label(hdr, image=self._icon_photo, bg=PAL["bg"]).pack(side="left", padx=(0, 10))

        title_block = tk.Frame(hdr, bg=PAL["bg"])
        title_block.pack(side="left", fill="x", expand=True)

        # Signature PIXEL red plate + ZOMBIE ARENA title motif matching the game logo
        logo_row = tk.Frame(title_block, bg=PAL["bg"])
        logo_row.pack(anchor="w")
        tk.Label(
            logo_row,
            text="PIXEL",
            font=("Consolas", 9, "bold"),
            fg=PAL["red_fg"],
            bg=PAL["red"],
            padx=5,
            pady=1,
        ).pack(side="left", padx=(0, 6))
        tk.Label(
            logo_row,
            text="ZOMBIE",
            font=FONT_TITLE,
            fg=PAL["status_green"],
            bg=PAL["bg"],
        ).pack(side="left")
        tk.Label(
            logo_row,
            text=" ARENA",
            font=FONT_TITLE,
            fg=PAL["text"],
            bg=PAL["bg"],
        ).pack(side="left")

        self.lbl_roblox_hdr = tk.Label(
            title_block,
            text="Roblox: Not open",
            font=FONT_MONO_SM,
            fg=PAL["muted"],
            bg=PAL["bg"],
            anchor="w",
        )
        self.lbl_roblox_hdr.pack(anchor="w", pady=(2, 0))

        # Status Badge (strictly functional: RUNNING / PAUSED)
        badge_wrap = tk.Frame(hdr, bg=PAL["border"], padx=2, pady=2)
        badge_wrap.pack(side="right", anchor="n")
        self.lbl_badge = tk.Label(
            badge_wrap,
            text="PAUSED",
            font=FONT_MONO,
            fg=PAL["gold_fg"],
            bg=PAL["gold"],
            padx=8,
            pady=3,
        )
        self.lbl_badge.pack()

        # 2. Live HUD Readout Panel
        hud = PixelPanel(wrap, pad_x=10, pad_y=8)
        hud.pack(fill="x", pady=(0, 10))

        state_row = tk.Frame(hud.body, bg=PAL["panel"])
        state_row.pack(fill="x")
        self.lbl_state = tk.Label(
            state_row,
            text="UNKNOWN",
            font=("Consolas", 11, "bold"),
            fg=PAL["text"],
            bg=PAL["panel"],
            anchor="w",
        )
        self.lbl_state.pack(side="left")
        self.lbl_sub = tk.Label(
            state_row,
            text="",
            font=FONT_MONO_SM,
            fg=PAL["muted"],
            bg=PAL["panel"],
            anchor="e",
        )
        self.lbl_sub.pack(side="right")

        self.lbl_status = tk.Label(
            hud.body,
            text="Paused. Press F8 to start.",
            font=FONT_UI,
            fg=PAL["muted"],
            bg=PAL["panel"],
            anchor="w",
        )
        self.lbl_status.pack(fill="x", pady=(2, 8))

        # Compact 4-column real telemetry strip
        stats = tk.Frame(hud.body, bg=PAL["border"], padx=2, pady=2)
        stats.pack(fill="x")
        stats_in = tk.Frame(stats, bg=PAL["recess"], padx=6, pady=5)
        stats_in.pack(fill="x")
        for c in range(4):
            stats_in.columnconfigure(c, weight=1)

        self.stat_matches = self._make_stat(stats_in, 0, "Matches", "0")
        self.stat_session = self._make_stat(stats_in, 1, "Session", "00:00")
        self.stat_match = self._make_stat(stats_in, 2, "Match", "00:00")
        self.stat_rejoins = self._make_stat(stats_in, 3, "Rejoins", "0")

        # 3. Primary Action Bar (Start/Pause F8, Stop F9, Launch Game)
        actions = tk.Frame(wrap, bg=PAL["bg"])
        actions.pack(fill="x", pady=(0, 10))

        self.btn_toggle = PixelButton(
            actions,
            text="Start  [F8]",
            command=self._on_toggle,
            bg=PAL["green"],
            hover_bg=PAL["green_hover"],
            bevel_bg=PAL["green_bevel"],
            fg=PAL["green_fg"],
            font=("Consolas", 10, "bold"),
            pad_x=14,
            pad_y=7,
        )
        self.btn_toggle.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_stop = PixelButton(
            actions,
            text="Stop [F9]",
            command=self._on_stop,
            bg=PAL["red"],
            hover_bg=PAL["red_hover"],
            bevel_bg=PAL["red_bevel"],
            fg=PAL["red_fg"],
            font=("Consolas", 9, "bold"),
            pad_x=10,
            pad_y=7,
        )
        self.btn_stop.pack(side="left", padx=(0, 6))

        self.btn_launch = PixelButton(
            actions,
            text="Launch",
            command=self._on_launch_clicked,
            bg=PAL["slate"],
            hover_bg=PAL["slate_hover"],
            bevel_bg=PAL["slate_bevel"],
            fg=PAL["text"],
            font=("Consolas", 9, "bold"),
            pad_x=10,
            pad_y=7,
        )
        self.btn_launch.pack(side="right")

        # 4. Tab Strip (Run | Keys | Window)
        tabs_bar = tk.Frame(wrap, bg=PAL["bg"])
        tabs_bar.pack(fill="x")
        for key, title in (("run", "Run"), ("keys", "Keys"), ("window", "Window")):
            tb = tk.Button(
                tabs_bar,
                text=title,
                font=FONT_MONO,
                relief="flat",
                bd=0,
                padx=14,
                pady=5,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=PAL["border"],
                highlightcolor=PAL["focus"],
                command=lambda k=key: self._switch_tab(k),
            )
            tb.pack(side="left", padx=(0, 3))
            self._tab_btns[key] = tb

        # Main Tab Container Panel
        self.tab_panel = PixelPanel(wrap, pad_x=10, pad_y=10)
        self.tab_panel.pack(fill="both", expand=True)

        self._build_tab_run()
        self._build_tab_keys()
        self._build_tab_window()
        self._switch_tab("run")

    def _make_stat(self, parent: tk.Frame, col: int, label: str, initial: str) -> tk.Label:
        cell = tk.Frame(parent, bg=PAL["recess"])
        cell.grid(row=0, column=col, sticky="ew")
        tk.Label(cell, text=label, font=FONT_MONO_SM, fg=PAL["muted"], bg=PAL["recess"]).pack()
        val = tk.Label(cell, text=initial, font=FONT_MONO, fg=PAL["text"], bg=PAL["recess"])
        val.pack()
        return val

    def _build_tab_run(self) -> None:
        f = tk.Frame(self.tab_panel.body, bg=PAL["panel"])
        self._tab_frames["run"] = f

        # Difficulty segmented toggle: Normal | Hard
        diff_row = tk.Frame(f, bg=PAL["panel"])
        diff_row.pack(fill="x", pady=(0, 10))
        tk.Label(diff_row, text="Difficulty", font=FONT_UI_BOLD, fg=PAL["text"], bg=PAL["panel"]).pack(side="left")
        self.seg_diff = PixelSegment(
            diff_row,
            options=[
                ("normal", "Normal", PAL["gold"], PAL["gold_fg"]),
                ("hard", "Hard", PAL["red"], PAL["red_fg"]),
            ],
            initial="hard" if self.config.hard_mode else "normal",
            on_select=lambda _v: self._save_settings(),
        )
        self.seg_diff.pack(side="right")

        # Compact 2-column checkboxes
        grid = tk.Frame(f, bg=PAL["panel"])
        grid.pack(fill="x", pady=(0, 10))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        items = [
            (0, 0, "Full squad wait", self.var_wait_full),
            (0, 1, "Auto-skip wave", self.var_skip),
            (1, 0, "Auto-enter bunker", self.var_bunker),
            (1, 1, "Auto give up", self.var_give_up),
            (2, 0, "Return to lobby", self.var_lobby),
            (2, 1, "Roblox focus only", self.var_focus),
            (3, 0, "Always on top", self.var_topmost),
        ]
        for r, c, lbl, var in items:
            cb = PixelCheck(grid, lbl, var, self._save_settings)
            cb.grid(row=r, column=c, sticky="w", pady=2)

        # Activity Log
        tk.Label(
            f,
            text="Activity",
            font=FONT_UI_SM,
            fg=PAL["muted"],
            bg=PAL["panel"],
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        log_box = tk.Frame(f, bg=PAL["border"], padx=2, pady=2)
        log_box.pack(fill="both", expand=True)
        self.txt_log = tk.Text(
            log_box,
            height=7,
            font=FONT_MONO_SM,
            fg=PAL["text"],
            bg=PAL["recess"],
            relief="flat",
            bd=0,
            padx=7,
            pady=5,
            state="disabled",
            wrap="word",
        )
        self.txt_log.pack(fill="both", expand=True)

    def _build_tab_keys(self) -> None:
        f = tk.Frame(self.tab_panel.body, bg=PAL["panel"])
        self._tab_frames["keys"] = f

        # Column headers aligned with key rows
        hdr = tk.Frame(f, bg=PAL["panel"], padx=8)
        hdr.pack(fill="x", pady=(0, 3))
        tk.Label(hdr, text="Key / Action", font=FONT_MONO_SM, fg=PAL["muted"], bg=PAL["panel"]).pack(side="left")
        tk.Label(hdr, text="Taps", width=5, font=FONT_MONO_SM, fg=PAL["muted"], bg=PAL["panel"], anchor="e").pack(side="right")
        tk.Label(hdr, text="Interval", font=FONT_MONO_SM, fg=PAL["muted"], bg=PAL["panel"]).pack(side="right", padx=(0, 14))

        # 6 action key rows: V, C, Q, E, R, T
        for key, role, _en, _iv in self.KEY_SPECS:
            en_var, iv_var = self.key_vars[key]
            row_border = tk.Frame(f, bg=PAL["border"], padx=1, pady=1)
            row_border.pack(fill="x", pady=1)
            row = tk.Frame(row_border, bg=PAL["recess"], padx=8, pady=2)
            row.pack(fill="x")

            label = f"[{key.upper()}]  {role}" if role else f"[{key.upper()}]"
            cb = PixelCheck(row, label, en_var, self._save_settings, bg=PAL["recess"])
            cb.pack(side="left")
            self.key_checks[key] = cb

            cnt_lbl = tk.Label(row, text="0", width=5, font=FONT_MONO_SM, fg=PAL["muted"], bg=PAL["recess"], anchor="e")
            cnt_lbl.pack(side="right")
            self.key_count_lbls[key] = cnt_lbl

            tk.Label(row, text="s", font=FONT_MONO_SM, fg=PAL["muted"], bg=PAL["recess"]).pack(side="right", padx=(2, 8))
            sp = tk.Spinbox(
                row,
                from_=1.0,
                to=120.0,
                increment=0.5,
                width=5,
                textvariable=iv_var,
                font=FONT_MONO_SM,
                fg=PAL["text"],
                bg=PAL["panel"],
                buttonbackground=PAL["slate"],
                insertbackground=PAL["text"],
                relief="flat",
                bd=0,
                highlightthickness=1,
                highlightbackground=PAL["border"],
                highlightcolor=PAL["focus"],
                command=self._save_settings,
            )
            sp.pack(side="right")
            sp.bind("<FocusOut>", lambda _e: self._save_settings())
            sp.bind("<Return>", lambda _e: self._save_settings())

        # Bottom timing controls (Q/E/R match-start delay + Dead AFK tap)
        foot = tk.Frame(f, bg=PAL["panel"])
        foot.pack(fill="x", pady=(10, 0))

        self._make_num_row(foot, "Delay Q/E/R at match start (s)", self.var_skill_delay, 0, 600, 10)
        self._make_num_row(foot, "Dead AFK heartbeat (s)", self.var_dead_afk, 5, 120, 5)

    def _make_num_row(
        self,
        parent: tk.Frame,
        label: str,
        var: tk.StringVar,
        lo: int,
        hi: int,
        inc: int,
    ) -> None:
        r = tk.Frame(parent, bg=PAL["panel"])
        r.pack(fill="x", pady=2)
        tk.Label(r, text=label, font=FONT_UI, fg=PAL["muted"], bg=PAL["panel"]).pack(side="left")
        sp = tk.Spinbox(
            r,
            from_=lo,
            to=hi,
            increment=inc,
            width=5,
            textvariable=var,
            font=FONT_MONO_SM,
            fg=PAL["text"],
            bg=PAL["recess"],
            buttonbackground=PAL["slate"],
            insertbackground=PAL["text"],
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=PAL["border"],
            highlightcolor=PAL["focus"],
            command=self._save_settings,
        )
        sp.pack(side="right")
        sp.bind("<FocusOut>", lambda _e: self._save_settings())
        sp.bind("<Return>", lambda _e: self._save_settings())

    def _build_tab_window(self) -> None:
        f = tk.Frame(self.tab_panel.body, bg=PAL["panel"])
        self._tab_frames["window"] = f

        # Section 1: Launch & Rejoin
        tk.Label(f, text="Roblox Session", font=FONT_UI_BOLD, fg=PAL["text"], bg=PAL["panel"], anchor="w").pack(
            fill="x", pady=(0, 4)
        )
        PixelCheck(f, "Launch game on Start if closed", self.var_auto_launch, self._save_settings).pack(anchor="w", pady=1)
        PixelCheck(f, "Auto-rejoin on crash or disconnect", self.var_auto_rejoin, self._save_settings).pack(
            anchor="w", pady=(1, 10)
        )

        # Section 2: Compact 16:9 Window Size
        win_hdr = tk.Frame(f, bg=PAL["panel"])
        win_hdr.pack(fill="x", pady=(0, 5))
        tk.Label(win_hdr, text="Window Size (16:9)", font=FONT_UI_BOLD, fg=PAL["text"], bg=PAL["panel"]).pack(side="left")

        self.seg_size = PixelSegment(
            f,
            options=[
                ("small", "1066x600", PAL["green"], PAL["green_fg"]),
                ("compact", "960x540", PAL["green"], PAL["green_fg"]),
                ("medium", "1280x720", PAL["green"], PAL["green_fg"]),
                ("keep", "Keep", PAL["slate"], PAL["text"]),
            ],
            initial=self.config.window_size_preset,
            on_select=lambda _v: self._save_settings(),
        )
        self.seg_size.pack(anchor="w", pady=(0, 6))

        sz_row = tk.Frame(f, bg=PAL["panel"])
        sz_row.pack(fill="x", pady=(0, 12))
        PixelCheck(sz_row, "Auto-resize on detect", self.var_auto_resize, self._save_settings).pack(side="left")
        self.btn_resize = PixelButton(
            sz_row,
            text="Resize Now",
            command=self._on_resize_now,
            pad_x=10,
            pad_y=4,
            font=FONT_UI_SM,
        )
        self.btn_resize.pack(side="right")

        # Section 3: Safe FPS Cap (XML + Fishstrap/Bloxstrap, backup/restore)
        tk.Label(f, text="FPS Cap (Applied on Launch)", font=FONT_UI_BOLD, fg=PAL["text"], bg=PAL["panel"], anchor="w").pack(
            fill="x", pady=(0, 4)
        )
        fps_row = tk.Frame(f, bg=PAL["panel"])
        fps_row.pack(fill="x", pady=(0, 6))
        PixelCheck(fps_row, "Limit FPS", self.var_fps_enabled, self._save_settings).pack(side="left")

        cur_fps = str(self.config.fps_cap) if str(self.config.fps_cap) in ("15", "20", "30", "60") else "20"
        self.seg_fps = PixelSegment(
            fps_row,
            options=[
                ("15", "15", PAL["green"], PAL["green_fg"]),
                ("20", "20", PAL["green"], PAL["green_fg"]),
                ("30", "30", PAL["green"], PAL["green_fg"]),
                ("60", "60", PAL["green"], PAL["green_fg"]),
            ],
            initial=cur_fps,
            on_select=lambda _v: self._save_settings(),
        )
        self.seg_fps.pack(side="right")

        PixelCheck(f, "Restore original FPS on exit", self.var_restore_fps, self._save_settings).pack(
            anchor="w", pady=(0, 8)
        )

        fps_foot = tk.Frame(f, bg=PAL["panel"])
        fps_foot.pack(fill="x")
        self.lbl_fps_state = tk.Label(
            fps_foot,
            text="Original FPS active",
            font=FONT_MONO_SM,
            fg=PAL["muted"],
            bg=PAL["panel"],
            anchor="w",
        )
        self.lbl_fps_state.pack(side="left", fill="x", expand=True)
        self.btn_restore_fps = PixelButton(
            fps_foot,
            text="Restore FPS",
            command=self._on_restore_fps,
            pad_x=10,
            pad_y=4,
            font=FONT_UI_SM,
            enabled=False,
        )
        self.btn_restore_fps.pack(side="right")

    def _switch_tab(self, name: str) -> None:
        self._active_tab = name
        for k, frame in self._tab_frames.items():
            if k == name:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()
        for k, btn in self._tab_btns.items():
            if k == name:
                btn.configure(bg=PAL["panel"], fg=PAL["text"], activebackground=PAL["panel"], activeforeground=PAL["text"])
            else:
                btn.configure(
                    bg=PAL["recess"],
                    fg=PAL["muted"],
                    activebackground=PAL["recess_hover"],
                    activeforeground=PAL["text"],
                )

    # ------------------------------------------------------------------
    # Settings & Command Callbacks
    # ------------------------------------------------------------------

    def _parse_float(self, var: tk.StringVar, fallback: float, lo: float, hi: float) -> float:
        try:
            v = float(var.get())
        except ValueError:
            v = fallback
        v = max(lo, min(hi, v))
        var.set(f"{v:.1f}")
        return v

    def _parse_int(self, var: tk.StringVar, fallback: int, lo: int, hi: int) -> int:
        try:
            v = int(round(float(var.get())))
        except ValueError:
            v = fallback
        v = max(lo, min(hi, v))
        var.set(str(v))
        return v

    def _save_settings(self) -> None:
        updates = {
            "hard_mode": self.seg_diff.value == "hard",
            "wait_full_squad": bool(self.var_wait_full.get()),
            "auto_skip": bool(self.var_skip.get()),
            "auto_enter_bunker": bool(self.var_bunker.get()),
            "auto_give_up": bool(self.var_give_up.get()),
            "auto_return_lobby": bool(self.var_lobby.get()),
            "require_roblox_focus": bool(self.var_focus.get()),
            "always_on_top": bool(self.var_topmost.get()),
            "auto_launch_roblox": bool(self.var_auto_launch.get()),
            "auto_rejoin": bool(self.var_auto_rejoin.get()),
            "auto_resize_window": bool(self.var_auto_resize.get()),
            "window_size_preset": self.seg_size.value,
            "fps_cap_enabled": bool(self.var_fps_enabled.get()),
            "fps_cap": int(self.seg_fps.value),
            "restore_fps_on_exit": bool(self.var_restore_fps.get()),
            "skill_delay_sec": float(self._parse_int(self.var_skill_delay, 90, 0, 600)),
            "dead_anti_afk_interval_sec": float(self._parse_int(self.var_dead_afk, 25, 5, 120)),
        }
        for key, _role, en_attr, int_attr in self.KEY_SPECS:
            en_var, iv_var = self.key_vars[key]
            updates[en_attr] = bool(en_var.get())
            updates[int_attr] = self._parse_float(iv_var, float(getattr(self.config, int_attr)), 1.0, 120.0)

        self.root.attributes("-topmost", updates["always_on_top"])
        self.engine.update_config(**updates)

    def _on_toggle(self) -> None:
        self._save_settings()
        self.engine.toggle_macro()
        self._refresh_once()

    def _on_stop(self) -> None:
        self.engine.stop_macro()
        self._refresh_once()

    def _on_launch_clicked(self) -> None:
        self._save_settings()
        self._launching = True
        self.btn_launch.set_style(text="Opening...", enabled=False)
        # If Roblox is already open, close it first so updated FPS cap settings take effect cleanly
        had_roblox = self.engine.snapshot().roblox_found

        def _done() -> None:
            self._launching = False
            if not self._closing:
                lbl = "Relaunch" if self.engine.snapshot().roblox_found else "Launch"
                self.btn_launch.set_style(text=lbl, enabled=True)

        def _worker() -> None:
            self.engine.launch_game_now(close_existing=had_roblox)
            self._safe_after(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_resize_now(self) -> None:
        self._save_settings()
        self.engine.resize_roblox_now()
        self._refresh_once()

    def _on_restore_fps(self) -> None:
        self.engine.restore_fps_now()
        self._refresh_once()

    def _on_close(self) -> None:
        self._closing = True
        self._save_settings()
        self.hotkeys.stop()
        self.engine.shutdown()
        self.root.destroy()

    # ------------------------------------------------------------------
    # Live UI Refresh (200 ms)
    # ------------------------------------------------------------------

    def _schedule_refresh(self) -> None:
        if self._closing:
            return
        self._refresh_once()
        self.root.after(200, self._schedule_refresh)

    def _refresh_once(self) -> None:
        if self._closing:
            return
        snap = self.engine.snapshot()
        an = snap.analysis

        if snap.running:
            self.lbl_badge.configure(text="RUNNING", fg=PAL["green_fg"], bg=PAL["green"])
            self.btn_toggle.set_style(
                text="Pause  [F8]",
                bg=PAL["gold"],
                hover_bg=PAL["gold_hover"],
                bevel_bg=PAL["gold_bevel"],
                fg=PAL["gold_fg"],
            )
        else:
            self.lbl_badge.configure(text="PAUSED", fg=PAL["gold_fg"], bg=PAL["gold"])
            self.btn_toggle.set_style(
                text="Start  [F8]",
                bg=PAL["green"],
                hover_bg=PAL["green_hover"],
                bevel_bg=PAL["green_bevel"],
                fg=PAL["green_fg"],
            )

        if not self._launching:
            self.btn_launch.set_style(text="Relaunch" if snap.roblox_found else "Launch")

        if not snap.roblox_found or snap.client_rect is None:
            self.lbl_roblox_hdr.configure(text="Roblox: Not open", fg=PAL["status_red"])
        elif snap.roblox_focused:
            w, h = snap.client_rect[2], snap.client_rect[3]
            self.lbl_roblox_hdr.configure(text=f"Roblox: {w}x{h} (Focused)", fg=PAL["status_green"])
        else:
            w, h = snap.client_rect[2], snap.client_rect[3]
            self.lbl_roblox_hdr.configure(text=f"Roblox: {w}x{h} (Unfocused)", fg=PAL["status_gold"])

        state_colors = {
            GameState.LOBBY: PAL["status_green"],
            GameState.POPUP: PAL["status_gold"],
            GameState.CHOOSE_MODE: PAL["text"],
            GameState.SQUAD_SETUP: PAL["status_gold"],
            GameState.LOADING: PAL["muted"],
            GameState.IN_GAME: PAL["status_green"],
            GameState.LAST_STAND: PAL["status_red"],
            GameState.MATCH_END: PAL["status_gold"],
            GameState.UNKNOWN: PAL["muted"],
        }
        if not snap.roblox_found:
            self.lbl_state.configure(text="OFFLINE", fg=PAL["muted"])
            self.lbl_sub.configure(text="Open Roblox or click Launch")
        else:
            self.lbl_state.configure(
                text=an.state.value.replace("_", " "),
                fg=state_colors.get(an.state, PAL["text"]),
            )
            self.lbl_sub.configure(text=an.detail)
        self.lbl_status.configure(text=snap.status_line)

        self.stat_matches.configure(text=str(snap.matches_completed))
        self.stat_session.configure(text=_fmt_time(snap.session_elapsed_sec))
        self.stat_match.configure(text=_fmt_time(snap.match_elapsed_sec))
        self.stat_rejoins.configure(text=str(snap.rejoins_count))

        for k, lbl in self.key_count_lbls.items():
            lbl.configure(text=str(snap.key_taps.get(k, 0)))

        # FPS status readout & Restore button state
        if snap.fps_cap_active:
            self.lbl_fps_state.configure(text=f"Capped at {snap.fps_cap_active} FPS (backup saved)", fg=PAL["status_green"])
        elif snap.fps_has_backup:
            self.lbl_fps_state.configure(text="Backup found (click Restore FPS)", fg=PAL["status_gold"])
        else:
            self.lbl_fps_state.configure(text="Original FPS active", fg=PAL["muted"])
        self.btn_restore_fps.set_style(enabled=bool(snap.fps_has_backup))

        # Activity Log (with honest empty state)
        if snap.logs != self._last_logs:
            self._last_logs = list(snap.logs)
            self.txt_log.configure(state="normal")
            self.txt_log.delete("1.0", "end")
            if self._last_logs:
                self.txt_log.insert("end", "\n".join(self._last_logs[-30:]))
                self.txt_log.see("end")
            else:
                self.txt_log.insert("end", "No actions yet. Press F8 to start.")
            self.txt_log.configure(state="disabled")

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    app = PixelZombieMacroApp()
    app.run()


if __name__ == "__main__":
    main()
