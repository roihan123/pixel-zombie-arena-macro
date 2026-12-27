"""AFK State-Machine Macro Engine for Pixel Zombie Arena (Roblox).

Implements the complete automated loop:
  1. POPUP       -> Dismiss 'Let's go!', claim Daily Rewards, or close '[X]'
  2. LOBBY       -> Click 'Play'
  3. CHOOSE_MODE -> Click 'SURVIVE'
  4. SQUAD_SETUP -> Select 'Hard'/'Normal', click 'Wait for a full squad' until green,
                    then wait for automatic matchmaking & teleport
  5. LOADING     -> Wait passively through Teleporting / Returning to camp
  6. IN_GAME     -> Stay still (auto-fire handles zombies), click 'Skip' until yellow,
                    auto-enter nearby bunkers ('[F] Enter Bunker' green vs red),
                    and tap enabled action keys (V/C/Q/E/R/T + dead anti-AFK heartbeat)
  7. LAST_STAND  -> Click 'Give up' (NEVER 'Revive'), wait for squad to finish
  8. MATCH_END   -> Click 'Lobby' (NEVER 'Play Again'), wait to return to camp -> repeat!
"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import threading
import time
from typing import Callable, Deque, Dict, List, Optional, Protocol, Tuple

import numpy as np

from paths import app_data_dir
from roblox_launcher import (
    FpsCapManager,
    WINDOW_PRESETS,
    close_roblox_processes,
    launch_pixel_zombie_arena,
)
from vision import FrameAnalysis, GameState, ScreenAnalyzer
from win_io import (
    KeySender,
    MouseClicker,
    RegionCapturer,
    RobloxWindowInfo,
    find_roblox_window,
    focus_roblox_window,
    resize_roblox_window,
)


CONFIG_PATH = app_data_dir() / "config.json"


@dataclass
class MacroConfig:
    # Step 1: Launcher, Window Resize & FPS Cap
    auto_launch_roblox: bool = True
    auto_rejoin: bool = True
    rejoin_stall_sec: float = 95.0
    auto_resize_window: bool = True
    window_size_preset: str = "small"  # "small" (1066x600), "compact" (960x540), "medium" (1280x720), "keep"
    fps_cap_enabled: bool = True
    fps_cap: int = 20
    restore_fps_on_exit: bool = True

    # Core loop toggles
    hard_mode: bool = True
    wait_full_squad: bool = True
    auto_skip: bool = True
    auto_enter_bunker: bool = True

    # In-game action keys (V = weapons, C = HP +20, Q/E/R = skills, T = ultimate)
    auto_buy_weapons: bool = True
    weapon_buy_interval_sec: float = 3.0
    key_c_enabled: bool = False
    key_c_interval_sec: float = 10.0
    key_q_enabled: bool = False
    key_q_interval_sec: float = 15.0
    key_e_enabled: bool = False
    key_e_interval_sec: float = 12.0
    key_r_enabled: bool = False
    key_r_interval_sec: float = 12.0
    key_t_enabled: bool = False
    key_t_interval_sec: float = 10.0
    skill_delay_sec: float = 90.0  # Delay Q/E/R at start of match so V buys weapons first

    dead_anti_afk_interval_sec: float = 25.0
    auto_give_up: bool = True
    auto_return_lobby: bool = True
    require_roblox_focus: bool = True
    click_hold_sec: float = 0.10
    poll_hz: float = 4.0
    always_on_top: bool = False

    def save(self, path: Path = CONFIG_PATH) -> None:
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except Exception:
            pass

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "MacroConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                return cls()
            defaults = asdict(cls())
            filtered: Dict[str, object] = {}
            for k, default_val in defaults.items():
                if k not in raw:
                    continue
                val = raw[k]
                if isinstance(default_val, bool):
                    if isinstance(val, bool):
                        filtered[k] = val
                elif isinstance(default_val, int):
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        filtered[k] = int(val)
                elif isinstance(default_val, float):
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        filtered[k] = float(val)
                elif isinstance(default_val, str):
                    if isinstance(val, str):
                        filtered[k] = val
            return cls(**filtered)
        except Exception:
            return cls()


@dataclass
class MacroSnapshot:
    running: bool = False
    roblox_found: bool = False
    roblox_focused: bool = False
    client_rect: Optional[Tuple[int, int, int, int]] = None
    fps_cap_active: Optional[int] = None
    fps_has_backup: bool = False
    rejoins_count: int = 0
    analysis: FrameAnalysis = field(default_factory=FrameAnalysis)
    status_line: str = "Paused. Press F8 to start."
    matches_completed: int = 0
    weapon_buys_sent: int = 0
    key_taps: Dict[str, int] = field(default_factory=dict)
    session_elapsed_sec: float = 0.0
    match_elapsed_sec: float = 0.0
    logs: List[str] = field(default_factory=list)


class InputBackend(Protocol):
    def click(
        self,
        x: int,
        y: int,
        hold_sec: float = 0.10,
        park_xy: Optional[Tuple[int, int]] = None,
    ) -> None: ...

    def tap_key(self, key: str, hold_sec: float = 0.08) -> None: ...


class Win32InputBackend:
    def __init__(self) -> None:
        self.mouse = MouseClicker()
        self.keys = KeySender()

    def click(
        self,
        x: int,
        y: int,
        hold_sec: float = 0.10,
        park_xy: Optional[Tuple[int, int]] = None,
    ) -> None:
        self.mouse.click_at(x, y, hold_sec=hold_sec, park_xy=park_xy)

    def tap_key(self, key: str, hold_sec: float = 0.08) -> None:
        self.keys.tap(key, hold_sec=hold_sec)

    def release_all(self) -> None:
        self.mouse.force_release()
        self.keys.release_all()


class PixelZombieMacroEngine:
    """Thread-safe AFK macro engine with live GUI preview and testable step()."""

    def __init__(
        self,
        config: Optional[MacroConfig] = None,
        analyzer: Optional[ScreenAnalyzer] = None,
        inputs: Optional[InputBackend] = None,
        window_finder: Callable[[], Optional[RobloxWindowInfo]] = find_roblox_window,
        fps_manager: Optional[FpsCapManager] = None,
    ) -> None:
        self.config = config or MacroConfig.load()
        self.analyzer = analyzer or ScreenAnalyzer()
        self.inputs: InputBackend = inputs or Win32InputBackend()
        self._window_finder = window_finder
        self.fps_manager = fps_manager or FpsCapManager()
        self.fps_manager.set_auto_restore(self.config.restore_fps_on_exit)
        self._capturer = RegionCapturer()

        self._lock = threading.RLock()
        self._running = False
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

        # Telemetry & live state
        self._roblox_found = False
        self._roblox_focused = False
        self._client_rect: Optional[Tuple[int, int, int, int]] = None
        self._last_analysis = FrameAnalysis()
        self._status_line = "Paused. Press F8 to start."
        self._logs: Deque[str] = deque(maxlen=80)

        # Stats
        self._session_start: Optional[float] = None
        self._session_accum_sec: float = 0.0
        self._match_start: Optional[float] = None
        self._in_active_match = False
        self._match_counted_this_end = False
        self._matches_completed = 0
        self._weapon_buys_sent = 0
        self._key_taps: Dict[str, int] = {k: 0 for k in ("v", "c", "q", "e", "r", "t")}
        self._rejoins_count = 0

        # Launcher / resize / auto-rejoin tracking
        self._resized_hwnd = 0
        self._roblox_missing_since: Optional[float] = None
        self._last_launch_at = 0.0
        self._launch_in_progress = False
        self._expect_focus_after_launch = False

        # Cooldowns & stability tracking
        self._current_state = GameState.UNKNOWN
        self._state_entered_at = 0.0
        self._state_streak = 0
        self._last_click_at = 0.0
        self._last_v_tap_at = 0.0
        self._last_key_tap_at: Dict[str, float] = {}
        self._last_any_key_at = 0.0
        self._last_bunker_enter_at = 0.0
        self._bunker_enter_attempts = 0
        self._gave_up_this_wipe = False
        self._give_up_clicked_at = 0.0
        self._give_up_retries = 0
        self._give_up_patch_sig: Optional[float] = None
        self._popup_claim_attempts = 0
        self._unknown_since: Optional[float] = None
        self._logged_unknown_stall = False

        self._log("Macro initialized.")

    # ------------------------------------------------------------------
    # Lifecycle Controls
    # ------------------------------------------------------------------

    def start_worker(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="PixelZombieMacroWorker"
        )
        self._thread.start()

    def shutdown(self) -> None:
        self.stop_macro()
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._capturer.close()
        if isinstance(self.inputs, Win32InputBackend):
            self.inputs.release_all()
        if self.config.restore_fps_on_exit and self.fps_manager.has_backup():
            restored = self.fps_manager.restore()
            if restored:
                self._log("Restored FPS: " + ", ".join(restored))

    def launch_game_now(self, close_existing: bool = False) -> Tuple[bool, str]:
        """Apply FPS cap (if enabled) and launch Pixel Zombie Arena in Roblox."""
        with self._lock:
            if self._launch_in_progress:
                return False, "Launch already in progress."
            self._launch_in_progress = True
            fps_cap = self.config.fps_cap if self.config.fps_cap_enabled else None

        try:
            if close_existing:
                self._log("Closing unresponsive Roblox instance...")
                close_roblox_processes()
            ok, msg = launch_pixel_zombie_arena(fps_cap=fps_cap, fps_manager=self.fps_manager)
            now = time.monotonic()
            with self._lock:
                self._last_launch_at = now
                self._resized_hwnd = 0
                self._expect_focus_after_launch = True
                self._unknown_since = None
                self._logged_unknown_stall = False
                self._roblox_missing_since = None
                self._log(msg)
                if ok:
                    self._status_line = "Launching Pixel Zombie Arena..."
            return ok, msg
        finally:
            with self._lock:
                self._launch_in_progress = False

    def resize_roblox_now(self) -> Tuple[bool, str]:
        """Manually resize the active Roblox window to the configured 16:9 preset."""
        win = self._window_finder()
        if win is None:
            return False, "Roblox window not found."
        preset = WINDOW_PRESETS.get(self.config.window_size_preset)
        if preset is None:
            return False, "Window preset is set to Keep current."
        new_rect = resize_roblox_window(win.hwnd, preset[0], preset[1])
        if new_rect is None:
            return False, "Could not resize Roblox window."
        with self._lock:
            self._resized_hwnd = win.hwnd
            self._client_rect = new_rect
            msg = f"Resized Roblox client to {new_rect[2]}x{new_rect[3]}"
            self._log(msg)
        return True, msg

    def restore_fps_now(self) -> List[str]:
        restored = self.fps_manager.restore()
        with self._lock:
            if restored:
                self._log("Restored FPS: " + ", ".join(restored))
            else:
                self._log("No FPS backup to restore.")
        return restored

    def start_macro(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            now = time.monotonic()
            self._session_start = now
            self._last_click_at = 0.0
            self._unknown_since = None
            self._logged_unknown_stall = False
            self._status_line = "Running: scanning Roblox..."
            self._log("Macro STARTED.")

    def pause_macro(self) -> None:
        with self._lock:
            if not self._running:
                return
            if self._session_start is not None:
                self._session_accum_sec += max(0.0, time.monotonic() - self._session_start)
                self._session_start = None
            self._running = False
            self._status_line = "Paused. Press F8 to resume."
            self._log("Macro PAUSED.")
        if isinstance(self.inputs, Win32InputBackend):
            self.inputs.release_all()

    def stop_macro(self) -> None:
        with self._lock:
            was_running = self._running
            self._running = False
            self._session_start = None
            self._session_accum_sec = 0.0
            self._match_start = None
            self._in_active_match = False
            self._match_counted_this_end = False
            self._gave_up_this_wipe = False
            self._last_bunker_enter_at = 0.0
            self._bunker_enter_attempts = 0
            self._status_line = "Stopped. Press F8 to start."
            if was_running:
                self._log("Macro STOPPED (emergency stop).")
        if isinstance(self.inputs, Win32InputBackend):
            self.inputs.release_all()

    def toggle_macro(self) -> bool:
        with self._lock:
            running = self._running
        if running:
            self.pause_macro()
            return False
        self.start_macro()
        return True

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def update_config(self, **kwargs) -> None:
        with self._lock:
            for k, v in kwargs.items():
                if hasattr(self.config, k):
                    setattr(self.config, k, v)
            if "window_size_preset" in kwargs:
                self._resized_hwnd = 0
            self.fps_manager.set_auto_restore(self.config.restore_fps_on_exit)
            self.config.save()

    def snapshot(self) -> MacroSnapshot:
        with self._lock:
            now = time.monotonic()
            sess = self._session_accum_sec
            if self._running and self._session_start is not None:
                sess += max(0.0, now - self._session_start)
            match_s = (now - self._match_start) if (self._in_active_match and self._match_start) else 0.0
            return MacroSnapshot(
                running=self._running,
                roblox_found=self._roblox_found,
                roblox_focused=self._roblox_focused,
                client_rect=self._client_rect,
                fps_cap_active=self.fps_manager.applied_fps,
                fps_has_backup=self.fps_manager.has_backup(),
                rejoins_count=self._rejoins_count,
                analysis=self._last_analysis,
                status_line=self._status_line,
                matches_completed=self._matches_completed,
                weapon_buys_sent=self._weapon_buys_sent,
                key_taps=dict(self._key_taps),
                session_elapsed_sec=sess,
                match_elapsed_sec=match_s,
                logs=list(self._logs),
            )

    def _log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self._logs.append(f"[{stamp}] {msg}")

    # ------------------------------------------------------------------
    # Background Loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            tick_start = time.monotonic()
            try:
                self._tick(tick_start)
            except Exception as exc:
                with self._lock:
                    self._log(f"Loop warning: {exc}")
            poll_hz = max(1.0, min(10.0, float(self.config.poll_hz)))
            interval = (1.0 / poll_hz) if self.is_running() else 0.5
            elapsed = time.monotonic() - tick_start
            sleep_for = max(0.02, interval - elapsed)
            self._stop_evt.wait(sleep_for)

    def _tick(self, now: float) -> None:
        win = self._window_finder()
        if win is None:
            should_launch = False
            with self._lock:
                self._roblox_found = False
                self._roblox_focused = False
                self._client_rect = None
                self._last_analysis = FrameAnalysis(detail="Roblox not running")
                if self._running:
                    if self._roblox_missing_since is None:
                        self._roblox_missing_since = now
                    missing_for = now - self._roblox_missing_since
                    cooldown_ok = (now - self._last_launch_at) >= 45.0
                    # Auto-launch immediately if starting with Roblox closed, or rejoin after 8s crash/close
                    if not self._launch_in_progress and cooldown_ok:
                        if self.config.auto_launch_roblox and self._last_launch_at == 0.0 and missing_for >= 1.5:
                            should_launch = True
                        elif self.config.auto_rejoin and missing_for >= 8.0:
                            should_launch = True
                            self._rejoins_count += 1
                    if not should_launch:
                        self._status_line = "Waiting for Roblox to open..."
            if should_launch:
                self.launch_game_now(close_existing=False)
            return

        # Roblox window is present: auto-resize once per HWND when macro is running
        need_resize = False
        need_focus = False
        with self._lock:
            self._roblox_missing_since = None
            if self._running and self.config.auto_resize_window and win.hwnd != self._resized_hwnd:
                preset = WINDOW_PRESETS.get(self.config.window_size_preset)
                if preset is not None:
                    need_resize = True
            if self._running and self._expect_focus_after_launch and (now - self._last_launch_at) < 60.0:
                need_focus = True

        if need_resize:
            preset = WINDOW_PRESETS.get(self.config.window_size_preset)
            if preset is not None:
                resized = resize_roblox_window(win.hwnd, preset[0], preset[1])
                if resized is not None:
                    with self._lock:
                        self._resized_hwnd = win.hwnd
                        self._log(f"Resized Roblox client to {resized[2]}x{resized[3]}.")
                    win = RobloxWindowInfo(
                        hwnd=win.hwnd,
                        title=win.title,
                        client_rect=resized,
                        is_focused=win.is_focused,
                    )

        if need_focus and not win.is_focused:
            if focus_roblox_window(win.hwnd):
                with self._lock:
                    self._expect_focus_after_launch = False
                win = RobloxWindowInfo(
                    hwnd=win.hwnd,
                    title=win.title,
                    client_rect=win.client_rect,
                    is_focused=True,
                )

        frame = self._capturer.grab(win.client_rect)
        if frame is None:
            return

        analysis = self.analyzer.analyze(frame)

        with self._lock:
            self._roblox_found = True
            self._roblox_focused = win.is_focused
            self._client_rect = win.client_rect
            self._last_analysis = analysis

            if not self._running:
                return

            if self.config.require_roblox_focus and not win.is_focused:
                self._status_line = "Paused (click Roblox window to focus)"
                return

        action = self.step(
            frame=frame,
            analysis=analysis,
            client_rect=win.client_rect,
            now=now,
        )

        # Auto-rejoin watchdog if Roblox stays stuck on Disconnected / unrecognized screen
        if action == "TRIGGER_REJOIN":
            with self._lock:
                self._rejoins_count += 1
            self.launch_game_now(close_existing=True)

    # ------------------------------------------------------------------
    # Deterministic State-Machine Step (Also Used Directly in Offline Tests)
    # ------------------------------------------------------------------

    def _park_xy(self, client_rect: Tuple[int, int, int, int]) -> Tuple[int, int]:
        """Neutral area outside every modal, button, and HUD widget."""
        cx, cy, cw, ch = client_rect
        return (cx + int(cw * 0.18), cy + int(ch * 0.15))

    def _queue_click(
        self,
        frame_xy: Tuple[int, int],
        client_rect: Tuple[int, int, int, int],
        now: float,
    ) -> Tuple[int, int, float, Tuple[int, int]]:
        sx = client_rect[0] + int(frame_xy[0])
        sy = client_rect[1] + int(frame_xy[1])
        self._last_click_at = now
        return (sx, sy, self.config.click_hold_sec, self._park_xy(client_rect))

    def _patch_mean(self, frame: np.ndarray, xy: Tuple[int, int], radius: int = 24) -> float:
        fh, fw = frame.shape[:2]
        x, y = int(xy[0]), int(xy[1])
        patch = frame[max(0, y - radius):min(fh, y + radius), max(0, x - radius):min(fw, x + radius)]
        if patch.size == 0:
            return 0.0
        return float(patch.mean())

    def step(
        self,
        frame: np.ndarray,
        analysis: FrameAnalysis,
        client_rect: Tuple[int, int, int, int],
        now: Optional[float] = None,
    ) -> Optional[str]:
        """Process one classified frame and execute at most one safe action.

        Returns a short action tag when an input was fired (useful for tests/logs).
        """
        now = time.monotonic() if now is None else now
        state = analysis.state
        pending_click: Optional[Tuple[int, int, float, Tuple[int, int]]] = None
        pending_key: Optional[Tuple[str, float]] = None
        action_tag: Optional[str] = None

        with self._lock:
            if state != self._current_state:
                self._current_state = state
                self._state_entered_at = now
                self._state_streak = 1
                if state != GameState.UNKNOWN:
                    self._unknown_since = None
                    self._logged_unknown_stall = False
            else:
                self._state_streak += 1

            state_age = now - self._state_entered_at
            since_click = now - self._last_click_at
            cfg = self.config

            # --------------------------------------------------------------
            # 1. LOBBY -> Click green 'Play'
            # --------------------------------------------------------------
            if state == GameState.LOBBY:
                self._in_active_match = False
                self._match_start = None
                self._match_counted_this_end = False
                self._gave_up_this_wipe = False
                self._give_up_retries = 0
                self._last_bunker_enter_at = 0.0
                self._bunker_enter_attempts = 0
                self._popup_claim_attempts = 0
                if analysis.play_xy and since_click >= 1.5 and self._state_streak >= 1:
                    self._status_line = "Lobby: clicking Play"
                    self._log("Lobby detected -> clicking Play.")
                    pending_click = self._queue_click(analysis.play_xy, client_rect, now)
                    action_tag = "CLICK_PLAY"
                else:
                    self._status_line = "Lobby: waiting for Mode menu..."

            # --------------------------------------------------------------
            # 1b. LAUNCH / LOBBY POPUPS (Quests, Day X Is Open!, Daily Rewards)
            # --------------------------------------------------------------
            elif state == GameState.POPUP:
                if since_click >= 1.2:
                    if analysis.popup_kind == "lets_go" and analysis.popup_action_xy:
                        self._status_line = "Popup: clicking Let's go!"
                        self._log("Launch popup -> clicking 'Let's go!'.")
                        pending_click = self._queue_click(analysis.popup_action_xy, client_rect, now)
                        action_tag = "CLICK_POPUP_LETS_GO"
                    elif (
                        analysis.popup_kind == "claim"
                        and analysis.popup_action_xy
                        and self._popup_claim_attempts < 2
                    ):
                        self._popup_claim_attempts += 1
                        self._status_line = "Daily Rewards: claiming reward"
                        self._log("Daily Rewards popup -> clicking 'Claim Day'.")
                        pending_click = self._queue_click(analysis.popup_action_xy, client_rect, now)
                        action_tag = "CLICK_POPUP_CLAIM"
                    elif analysis.popup_close_xy:
                        self._status_line = "Popup: closing [X]"
                        self._log("Lobby popup -> clicking [X] close.")
                        pending_click = self._queue_click(analysis.popup_close_xy, client_rect, now)
                        action_tag = "CLICK_POPUP_CLOSE"
                if action_tag is None:
                    self._status_line = "Dismissing launch popup..."

            # --------------------------------------------------------------
            # 2. CHOOSE MODE -> Click 'SURVIVE'
            # --------------------------------------------------------------
            elif state == GameState.CHOOSE_MODE:
                if analysis.survive_xy and since_click >= 1.4:
                    self._status_line = "Mode menu: clicking SURVIVE"
                    self._log("Choose a Mode detected -> clicking SURVIVE.")
                    pending_click = self._queue_click(analysis.survive_xy, client_rect, now)
                    action_tag = "CLICK_SURVIVE"
                else:
                    self._status_line = "Mode menu: opening squad..."

            # --------------------------------------------------------------
            # 3. SQUAD SETUP -> Hard Mode (red) -> Wait for full squad (green) -> Wait
            # --------------------------------------------------------------
            elif state == GameState.SQUAD_SETUP:
                self._in_active_match = False
                self._match_counted_this_end = False
                self._gave_up_this_wipe = False

                if not analysis.squad_is_leader:
                    self._status_line = "In squad (member): waiting for match"
                elif cfg.hard_mode and not analysis.squad_hard_on:
                    if analysis.squad_hard_xy and since_click >= 1.2:
                        self._status_line = "Squad: selecting Hard"
                        self._log("Squad setup -> clicking Hard.")
                        pending_click = self._queue_click(analysis.squad_hard_xy, client_rect, now)
                        action_tag = "CLICK_HARD"
                    else:
                        self._status_line = "Squad: confirming Hard..."
                elif (not cfg.hard_mode) and analysis.squad_hard_on:
                    if analysis.squad_normal_xy and since_click >= 1.2:
                        self._status_line = "Squad: selecting Normal"
                        self._log("Squad setup -> clicking Normal.")
                        pending_click = self._queue_click(analysis.squad_normal_xy, client_rect, now)
                        action_tag = "CLICK_NORMAL"
                    else:
                        self._status_line = "Squad: confirming Normal..."
                elif cfg.wait_full_squad and not analysis.squad_wait_on:
                    if analysis.squad_wait_xy and since_click >= 1.2:
                        self._status_line = "Squad: enabling Wait for full squad"
                        self._log("Squad setup -> clicking 'Wait for a full squad'.")
                        pending_click = self._queue_click(analysis.squad_wait_xy, client_rect, now)
                        action_tag = "CLICK_WAIT_FULL"
                    else:
                        self._status_line = "Squad: confirming full squad..."
                else:
                    diff_lbl = "Hard" if cfg.hard_mode else "Normal"
                    self._status_line = f"Squad ready ({diff_lbl}) - waiting for match..."

            # --------------------------------------------------------------
            # 4. LOADING / TELEPORTING -> Wait passively
            # --------------------------------------------------------------
            elif state == GameState.LOADING:
                self._gave_up_this_wipe = False
                self._give_up_retries = 0
                self._status_line = "Teleporting / Loading..."

            # --------------------------------------------------------------
            # 5. IN GAME -> Auto-Skip until yellow + AFK + Auto-buy weapons (V)
            # --------------------------------------------------------------
            elif state == GameState.IN_GAME:
                if not self._in_active_match:
                    self._in_active_match = True
                    self._match_start = now
                    self._match_counted_this_end = False
                    self._last_v_tap_at = now
                    self._last_key_tap_at = {k: now for k in ("c", "q", "e", "r", "t")}
                    self._last_any_key_at = now
                    self._last_bunker_enter_at = 0.0
                    self._bunker_enter_attempts = 0
                    self._log("Entered match -> AFK auto-fire active.")

                # If a teammate revived during Last Stand, we're back in-game -> re-arm Give Up
                if self._gave_up_this_wipe and state_age >= 2.5:
                    self._gave_up_this_wipe = False
                    self._give_up_retries = 0
                    self._log("Teammate saved run -> re-armed Give Up.")

                # Step 5a: Click Skip button until it turns bright yellow
                if (
                    cfg.auto_skip
                    and analysis.skip_detected
                    and not analysis.skip_is_yellow
                    and analysis.skip_xy is not None
                ):
                    if state_age >= 0.4 and since_click >= 1.6:
                        self._status_line = "In Game: clicking Skip until yellow"
                        self._log("Skip not yellow -> clicking Skip.")
                        pending_click = self._queue_click(analysis.skip_xy, client_rect, now)
                        action_tag = "CLICK_SKIP"
                    else:
                        self._status_line = "In Game: confirming Skip..."
                else:
                    # Step 5b: Auto-enter bunker when green '[F] Enter Bunker' appears
                    # (Never clicks or presses F when red '[F] Exit Bunker' is active)
                    if analysis.in_bunker or analysis.bunker_enter_xy is None:
                        self._bunker_enter_attempts = 0
                    elif cfg.auto_enter_bunker and not analysis.is_dead:
                        since_bunker = now - self._last_bunker_enter_at
                        if since_click >= 1.5 and since_bunker >= 1.8 and (now - self._last_any_key_at) >= 0.35:
                            self._last_bunker_enter_at = now
                            attempt = self._bunker_enter_attempts
                            self._bunker_enter_attempts += 1
                            if attempt % 2 == 0:
                                self._status_line = "In Game: clicking [F] Enter Bunker"
                                self._log("Bunker detected -> clicking [F] Enter Bunker.")
                                pending_click = self._queue_click(analysis.bunker_enter_xy, client_rect, now)
                                action_tag = "CLICK_ENTER_BUNKER"
                            else:
                                self._last_any_key_at = now
                                self._status_line = "In Game: pressing [F] to enter bunker"
                                self._log("Enter Bunker still green -> pressing [F].")
                                pending_key = ("f", 0.08)
                                action_tag = "TAP_F_BUNKER"

                    # Step 5c: Periodic action keys (V weapons, C HP+20, T ultimate, Q/E/R skills after delay)
                    # Space individual key taps by >= 0.25s so Roblox never drops rapid back-to-back keys
                    if action_tag is None and (now - self._last_any_key_at) >= 0.25:
                        if analysis.is_dead:
                            # While dead/spectating, send slow anti-AFK V heartbeat even if V buying is off
                            afk_int = max(5.0, float(cfg.dead_anti_afk_interval_sec))
                            if (now - self._last_v_tap_at) >= afk_int:
                                self._last_v_tap_at = now
                                self._last_any_key_at = now
                                pending_key = ("v", 0.08)
                                self._status_line = "Dead / Spectating: anti-AFK heartbeat"
                                action_tag = "TAP_V_AFK"
                        else:
                            match_elapsed = (now - self._match_start) if self._match_start else 0.0
                            skills_unlocked = match_elapsed >= max(0.0, float(cfg.skill_delay_sec))

                            # Priority 1: V (Weapon buy / upgrade)
                            if cfg.auto_buy_weapons:
                                v_int = max(1.0, float(cfg.weapon_buy_interval_sec))
                                if (now - self._last_v_tap_at) >= v_int:
                                    self._last_v_tap_at = now
                                    self._last_any_key_at = now
                                    pending_key = ("v", 0.08)
                                    self._weapon_buys_sent += 1
                                    self._key_taps["v"] = self._key_taps.get("v", 0) + 1
                                    self._status_line = "In Game: tapped [V] weapon buy"
                                    action_tag = "TAP_V"

                            # Priority 2: C (HP +20) & T (ultimate), then diamond skills Q, E, R (after delay)
                            if action_tag is None:
                                schedule = [
                                    ("c", cfg.key_c_enabled, cfg.key_c_interval_sec, True),
                                    ("t", cfg.key_t_enabled, cfg.key_t_interval_sec, True),
                                    ("q", cfg.key_q_enabled, cfg.key_q_interval_sec, skills_unlocked),
                                    ("e", cfg.key_e_enabled, cfg.key_e_interval_sec, skills_unlocked),
                                    ("r", cfg.key_r_enabled, cfg.key_r_interval_sec, skills_unlocked),
                                ]
                                for key, enabled, raw_int, allowed in schedule:
                                    if not enabled or not allowed:
                                        continue
                                    k_int = max(1.0, float(raw_int))
                                    last_t = self._last_key_tap_at.get(key, 0.0)
                                    if (now - last_t) >= k_int:
                                        self._last_key_tap_at[key] = now
                                        self._last_any_key_at = now
                                        pending_key = (key, 0.08)
                                        self._key_taps[key] = self._key_taps.get(key, 0) + 1
                                        self._status_line = f"In Game: tapped [{key.upper()}]"
                                        action_tag = f"TAP_{key.upper()}"
                                        break

                    if action_tag is None:
                        if analysis.is_dead:
                            self._status_line = "Dead / Spectating: waiting for squad wipe"
                        elif analysis.in_bunker:
                            skip_lbl = "Skip ON" if analysis.skip_is_yellow else "Skip OFF"
                            self._status_line = f"In Game (In Bunker, {skip_lbl})"
                        else:
                            skip_lbl = "Skip ON" if analysis.skip_is_yellow else "Skip OFF"
                            self._status_line = f"In Game ({skip_lbl})"

            # --------------------------------------------------------------
            # 6. LAST STAND (Whole squad down) -> Click 'Give up', NEVER 'Revive'
            # --------------------------------------------------------------
            elif state == GameState.LAST_STAND:
                if not cfg.auto_give_up:
                    self._status_line = "Last Stand: auto Give Up is off"
                elif not self._gave_up_this_wipe:
                    if analysis.give_up_xy and state_age >= 0.35 and since_click >= 1.0:
                        self._give_up_patch_sig = self._patch_mean(frame, analysis.give_up_xy)
                        self._gave_up_this_wipe = True
                        self._give_up_clicked_at = now
                        self._give_up_retries = 0
                        self._status_line = "Last Stand: clicking Give up"
                        self._log("Whole squad down -> clicking 'Give up'.")
                        pending_click = self._queue_click(analysis.give_up_xy, client_rect, now)
                        action_tag = "CLICK_GIVE_UP"
                    else:
                        self._status_line = "Last Stand: waiting to click Give up..."
                elif (
                    self._give_up_retries == 0
                    and analysis.give_up_xy
                    and (now - self._give_up_clicked_at) >= 3.5
                    and since_click >= 3.0
                ):
                    # If lag at Wave 70+ dropped the first click, retry at most ONCE if button pixels stayed identical
                    cur_sig = self._patch_mean(frame, analysis.give_up_xy)
                    if self._give_up_patch_sig is not None and abs(cur_sig - self._give_up_patch_sig) < 0.35:
                        self._give_up_retries += 1
                        self._give_up_clicked_at = now
                        self._status_line = "Last Stand: retrying Give up (lag guard)"
                        self._log("Last Stand button unchanged -> retrying 'Give up' once.")
                        pending_click = self._queue_click(analysis.give_up_xy, client_rect, now)
                        action_tag = "CLICK_GIVE_UP_RETRY"
                    else:
                        self._status_line = "Last Stand: waiting for squad..."
                else:
                    self._status_line = "Last Stand: waiting for squad..."

            # --------------------------------------------------------------
            # 7. MATCH END (Results screen) -> Click 'Lobby', NEVER 'Play Again'
            # --------------------------------------------------------------
            elif state == GameState.MATCH_END:
                if not self._match_counted_this_end:
                    self._match_counted_this_end = True
                    self._matches_completed += 1
                    self._in_active_match = False
                    self._log(f"Match #{self._matches_completed} finished.")

                if cfg.auto_return_lobby and analysis.lobby_xy and state_age >= 0.45 and since_click >= 2.2:
                    self._status_line = "Results: clicking Lobby"
                    self._log("Results screen -> clicking 'Lobby'.")
                    pending_click = self._queue_click(analysis.lobby_xy, client_rect, now)
                    action_tag = "CLICK_LOBBY"
                else:
                    self._status_line = "Results: returning to lobby..."

            # --------------------------------------------------------------
            # 8. UNKNOWN -> Wait calmly (dark teleport fade, etc.), rejoin if stalled
            # --------------------------------------------------------------
            else:
                if self._unknown_since is None:
                    self._unknown_since = now
                stall_sec = max(30.0, float(cfg.rejoin_stall_sec))
                stalled_for = now - self._unknown_since
                if stalled_for >= stall_sec:
                    if cfg.auto_rejoin and (now - self._last_launch_at) >= 60.0:
                        self._unknown_since = None
                        self._logged_unknown_stall = False
                        self._status_line = "Disconnected / stalled: relaunching Roblox..."
                        self._log(f"Unrecognized screen for {int(stalled_for)}s -> auto-rejoining.")
                        action_tag = "TRIGGER_REJOIN"
                    elif not self._logged_unknown_stall:
                        self._logged_unknown_stall = True
                        self._log(f"Screen unrecognized for >{int(stall_sec)}s (disconnected or menu open?).")
                if action_tag is None:
                    self._status_line = "Waiting for game screen..."

        # Execute blocking mouse/keyboard I/O outside self._lock so UI & hotkeys stay responsive
        if pending_click is not None:
            sx, sy, hold_sec, park_xy = pending_click
            self.inputs.click(sx, sy, hold_sec=hold_sec, park_xy=park_xy)
        elif pending_key is not None:
            key, hold_sec = pending_key
            self.inputs.tap_key(key, hold_sec=hold_sec)

        return action_tag
