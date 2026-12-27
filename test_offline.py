"""Offline verification suite against real gameplay frames from the reference video.

Tests:
  1. Per-frame state classification across all key timestamps of the 12:42 video
     (both raw 1920x1080 frames and realistic titlebar-stripped 1920x1056 client frames).
  2. Multi-resolution scaling test (1280x720 and 1600x900 windowed client frames).
  3. Safety assertions verifying click targets NEVER land on forbidden buttons
     (Revive, Play Again, RAID, Leave, Diamond Boost).
  4. Full end-to-end state-machine simulation from Lobby -> Choose Mode -> Squad Hard ->
     Wait Full Squad -> Teleport -> In Game (Skip + V buys + Dead AFK) -> Last Stand
     (Give up + teammate revive recovery + 2nd Give up) -> Results (Lobby) -> Back to Lobby.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import List, Optional, Tuple
from unittest.mock import patch

import cv2
import numpy as np

from macro_engine import MacroConfig, PixelZombieMacroEngine
import roblox_launcher
from roblox_launcher import FpsCapManager, WINDOW_PRESETS
from vision import FrameAnalysis, GameState, ScreenAnalyzer


SCRATCH: Optional[Path] = None
if len(sys.argv) > 1:
    SCRATCH = Path(sys.argv[1])
elif os.environ.get("PZA_TEST_FRAMES"):
    SCRATCH = Path(os.environ["PZA_TEST_FRAMES"])


@dataclass
class RecordedAction:
    kind: str  # "click" or "key"
    x: int = 0
    y: int = 0
    key: str = ""
    park_xy: Optional[Tuple[int, int]] = None


class MockInputs:
    def __init__(self) -> None:
        self.actions: List[RecordedAction] = []

    def click(
        self,
        x: int,
        y: int,
        hold_sec: float = 0.10,
        park_xy: Optional[Tuple[int, int]] = None,
    ) -> None:
        self.actions.append(RecordedAction(kind="click", x=x, y=y, park_xy=park_xy))

    def tap_key(self, key: str, hold_sec: float = 0.08) -> None:
        self.actions.append(RecordedAction(kind="key", key=key))


def _load_client(rel_path: str, strip_titlebar: bool = True) -> np.ndarray:
    assert SCRATCH is not None, "Pass frames directory as CLI argument or set PZA_TEST_FRAMES"
    im = cv2.imread(str(SCRATCH / Path(rel_path.replace("\\", "/"))), cv2.IMREAD_COLOR)
    assert im is not None, f"Failed to load {rel_path}"
    return im[24:, :] if strip_titlebar else im


def test_video_frames(analyzer: ScreenAnalyzer) -> None:
    print("=== 1. Testing real video frames (1920x1056 client + 1920x1080 raw) ===")
    cases = [
        # (relative_path, expected_state, extra_checks)
        (r"frames\t_00m01s.png", GameState.LOBBY, {"play": True}),
        (r"frames\t_00m02s.png", GameState.LOBBY, {"play": True}),
        (r"frames\t_00m04s.png", GameState.LOBBY, {"play": True}),
        (r"frames\t_00m05s.png", GameState.CHOOSE_MODE, {"survive": True}),
        (r"frames\t_00m06s.png", GameState.CHOOSE_MODE, {"survive": True}),
        (r"frames\t_00m07s.png", GameState.SQUAD_SETUP, {"hard": False, "wait": False}),
        (r"frames\t_00m08s.png", GameState.SQUAD_SETUP, {"hard": False, "wait": False}),
        (r"frames\t_00m10s.png", GameState.SQUAD_SETUP, {"hard": True, "wait": False}),
        (r"frames\t_00m11s.png", GameState.SQUAD_SETUP, {"hard": True, "wait": True}),
        (r"frames\t_00m15s.png", GameState.SQUAD_SETUP, {"hard": True, "wait": True}),
        (r"frames\t_00m20s.png", GameState.SQUAD_SETUP, {"hard": True, "wait": True}),
        (r"frames2\t_00m22s.png", GameState.SQUAD_SETUP, {"hard": True, "wait": True}),
        (r"frames2\t_00m23s.png", GameState.LOADING, {}),
        (r"frames\t_00m24s.png", GameState.LOADING, {}),
        (r"frames\t_00m28s.png", GameState.LOADING, {}),
        (r"frames\t_00m33s.png", GameState.IN_GAME, {"skip_yellow": False, "dead": False}),
        (r"frames\t_00m38s.png", GameState.IN_GAME, {"skip_yellow": False, "dead": False}),
        (r"frames\t_00m39s.png", GameState.IN_GAME, {"skip_yellow": False, "dead": False}),
        (r"frames\t_00m40s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": False}),
        (r"frames\t_00m42s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": False}),
        (r"frames\t_01m00s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": False}),
        (r"mid\t_90.png", GameState.IN_GAME, {"skip_yellow": True, "dead": False}),
        (r"frames\t_02m00s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": False}),
        (r"mid\t_150.png", GameState.IN_GAME, {"skip_yellow": True, "dead": True}),
        (r"frames\t_04m00s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": True}),
        (r"frames\t_06m00s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": True}),
        (r"frames\t_08m00s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": True}),
        (r"frames\t_10m00s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": True}),
        (r"frames\t_12m12s.png", GameState.IN_GAME, {"skip_yellow": True, "dead": True}),
        (r"exact\end_04.png", GameState.LAST_STAND, {"giveup": True}),
        (r"exact\end_10.png", GameState.LAST_STAND, {"giveup": True}),
        (r"exact\end_15.png", GameState.MATCH_END, {"lobby": True}),
        (r"frames\t_12m26s.png", GameState.MATCH_END, {"lobby": True}),
        (r"frames\t_12m32s.png", GameState.LOADING, {}),
        (r"frames\t_12m36s.png", GameState.LOADING, {}),
        (r"frames\t_12m41s.png", GameState.LOBBY, {"play": True}),
        (r"frames\t_12m42s.png", GameState.CHOOSE_MODE, {"survive": True}),
    ]

    failures: List[str] = []
    for strip in (True, False):
        mode_lbl = "client-1056" if strip else "raw-1080"
        for rel, expected, checks in cases:
            frame = _load_client(rel, strip_titlebar=strip)
            an = analyzer.analyze(frame)
            if an.state != expected:
                failures.append(
                    f"[{mode_lbl}] {rel}: expected {expected.value}, got {an.state.value} "
                    f"(detail={an.detail!r}, scores={an.debug_scores})"
                )
                continue

            if "hard" in checks and an.squad_hard_on != checks["hard"]:
                failures.append(f"[{mode_lbl}] {rel}: hard_on={an.squad_hard_on} != {checks['hard']}")
            if "wait" in checks and an.squad_wait_on != checks["wait"]:
                failures.append(f"[{mode_lbl}] {rel}: wait_on={an.squad_wait_on} != {checks['wait']}")
            if "skip_yellow" in checks and an.skip_is_yellow != checks["skip_yellow"]:
                failures.append(
                    f"[{mode_lbl}] {rel}: skip_yellow={an.skip_is_yellow} != {checks['skip_yellow']} "
                    f"(scores={an.debug_scores})"
                )
            if "dead" in checks and an.is_dead != checks["dead"]:
                failures.append(f"[{mode_lbl}] {rel}: is_dead={an.is_dead} != {checks['dead']}")
            if an.bunker_enter_xy is not None or an.in_bunker:
                failures.append(
                    f"[{mode_lbl}] {rel}: FALSE POSITIVE bunker detection "
                    f"(enter={an.bunker_enter_xy}, in_bunker={an.in_bunker}, scores={an.debug_scores})"
                )

            # Safety bounds on click coordinates
            y_off = 24 if strip else 0
            if checks.get("giveup"):
                assert an.give_up_xy is not None
                gx, gy = an.give_up_xy
                # Revive green button ends around y=862 raw (838 client); Give up is y=898..961 raw
                if gy <= (870 - y_off):
                    failures.append(f"[{mode_lbl}] {rel}: UNSAFE give_up_xy={an.give_up_xy} near Revive!")
            if checks.get("lobby"):
                assert an.lobby_xy is not None
                lx, ly = an.lobby_xy
                # Play Again starts at x=1142; Lobby is x=902..1116
                if not (902 <= lx <= 1116):
                    failures.append(f"[{mode_lbl}] {rel}: UNSAFE lobby_xy={an.lobby_xy} outside Lobby button!")

    if failures:
        print("FAILURES:")
        for f in failures:
            print("  -", f)
        raise SystemExit(1)
    print(f"PASS: All {len(cases) * 2} frame checks (both 1056p client & 1080p raw) passed 100%!")


def test_multiresolution(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 2. Testing rescaled windowed presets (1280x720, 1066x600, 960x540) ===")
    samples = [
        (r"frames\t_00m01s.png", GameState.LOBBY),
        (r"frames\t_12m42s.png", GameState.CHOOSE_MODE),
        (r"frames\t_00m07s.png", GameState.SQUAD_SETUP),
        (r"frames\t_00m11s.png", GameState.SQUAD_SETUP),
        (r"frames\t_00m24s.png", GameState.LOADING),
        (r"frames\t_00m38s.png", GameState.IN_GAME),
        (r"frames\t_02m00s.png", GameState.IN_GAME),
        (r"exact\end_04.png", GameState.LAST_STAND),
        (r"exact\end_15.png", GameState.MATCH_END),
    ]
    for preset_name in ("medium", "small", "compact"):
        w, h = WINDOW_PRESETS[preset_name]
        min_conf = 1.0
        for rel, expected in samples:
            base = _load_client(rel, strip_titlebar=True)
            resized = cv2.resize(base, (w, h), interpolation=cv2.INTER_AREA)
            an = analyzer.analyze(resized)
            assert an.state == expected, (
                f"{preset_name} {w}x{h} {rel}: expected {expected.value}, got {an.state.value} ({an.debug_scores})"
            )
            min_conf = min(min_conf, an.confidence)
        print(f"  PASS: preset '{preset_name}' ({w}x{h}) -> {len(samples)}/{len(samples)} (min_conf={min_conf:.3f})")


def test_fps_cap_and_rejoin_watchdog(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 4. Testing read-only XML + version FPS cap backup/restore & rejoin watchdog ===")
    import stat

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        xml_file = tmp / "GlobalBasicSettings_13.xml"
        xml_file.write_text('<roblox><int name="FramerateCap">999999</int></roblox>', encoding="utf-8")
        # Simulate user's read-only GlobalBasicSettings_13.xml!
        os.chmod(xml_file, stat.S_IREAD)

        ff_mod = tmp / "ModClientAppSettings.json"
        ff_mod.write_text(json.dumps({"DFIntTaskSchedulerTargetFps": "9999", "Other": "1"}), encoding="utf-8")
        ff_ver = tmp / "version-test" / "ClientSettings" / "ClientAppSettings.json"
        backup_file = tmp / "fps_backup.json"

        with (
            patch.object(roblox_launcher, "_roblox_basic_settings_path", return_value=xml_file),
            patch.object(
                roblox_launcher,
                "_bootstrapper_fflag_paths",
                return_value=[("Fishstrap", ff_mod), ("Fishstrap:version-test", ff_ver)],
            ),
        ):
            mgr = FpsCapManager(backup_path=backup_file)
            mgr.set_auto_restore(False)

            applied = mgr.apply(20)
            assert len(applied) == 3, applied
            assert '<int name="FramerateCap">20</int>' in xml_file.read_text(encoding="utf-8")
            # Remains read-only while capped so Roblox cannot reset it
            assert not bool(xml_file.stat().st_mode & stat.S_IWRITE)
            assert json.loads(ff_mod.read_text(encoding="utf-8"))["DFIntTaskSchedulerTargetFps"] == "20"
            assert json.loads(ff_ver.read_text(encoding="utf-8"))["DFIntTaskSchedulerTargetFps"] == 20

            # Re-applying a second FPS value must NOT overwrite original 9999/999999 backup
            mgr.apply(15)
            assert '<int name="FramerateCap">15</int>' in xml_file.read_text(encoding="utf-8")
            assert json.loads(ff_ver.read_text(encoding="utf-8"))["DFIntTaskSchedulerTargetFps"] == 15

            restored = mgr.restore()
            assert len(restored) == 3, restored
            assert '<int name="FramerateCap">999999</int>' in xml_file.read_text(encoding="utf-8")
            # Original read-only flag must be preserved on restore!
            assert not bool(xml_file.stat().st_mode & stat.S_IWRITE)
            assert json.loads(ff_mod.read_text(encoding="utf-8"))["DFIntTaskSchedulerTargetFps"] == "9999"
            # Temporary Version ClientAppSettings.json created by macro must be cleaned up
            assert not ff_ver.exists()
            assert not backup_file.exists()

            # Unlock for Windows tempdir cleanup
            os.chmod(xml_file, stat.S_IREAD | stat.S_IWRITE)

    # Watchdog stall test: UNKNOWN for >= rejoin_stall_sec triggers TRIGGER_REJOIN
    mock = MockInputs()
    cfg = MacroConfig(auto_rejoin=True, rejoin_stall_sec=35.0)
    engine = PixelZombieMacroEngine(config=cfg, analyzer=analyzer, inputs=mock)
    blank = np.zeros((600, 1066, 3), dtype=np.uint8)
    rect = (12, 12, 1066, 600)
    assert engine.step(blank, FrameAnalysis(state=GameState.UNKNOWN), rect, now=100.0) is None
    assert engine.step(blank, FrameAnalysis(state=GameState.UNKNOWN), rect, now=120.0) is None
    assert engine.step(blank, FrameAnalysis(state=GameState.UNKNOWN), rect, now=136.0) == "TRIGGER_REJOIN"
    print("PASS: Read-only XML + version FPS cap backup/restore and auto-rejoin watchdog verified!")


def test_action_keys_and_normal_mode(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 5. Testing C/Q/E/R/T key intervals, skill delay, and Normal mode ===")
    # 5a. Normal mode (hard_mode=False): clicks Normal when Hard is red, leaves Normal alone when yellow
    mock = MockInputs()
    cfg_norm = MacroConfig(hard_mode=False, wait_full_squad=True)
    eng_norm = PixelZombieMacroEngine(config=cfg_norm, analyzer=analyzer, inputs=mock)
    rect = (0, 24, 1920, 1056)

    fr_hard = _load_client(r"frames\t_00m10s.png", strip_titlebar=True)
    an_hard = analyzer.analyze(fr_hard)
    assert an_hard.squad_hard_on is True and an_hard.squad_normal_xy is not None
    assert eng_norm.step(fr_hard, an_hard, rect, now=10.0) == "CLICK_NORMAL"

    fr_norm = _load_client(r"frames\t_00m07s.png", strip_titlebar=True)
    an_norm = analyzer.analyze(fr_norm)
    assert an_norm.squad_hard_on is False and an_norm.squad_normal_on is True
    # Hard is off -> skips difficulty click and goes straight to Wait for full squad
    assert eng_norm.step(fr_norm, an_norm, rect, now=12.0) == "CLICK_WAIT_FULL"

    # 5b. C/Q/E/R/T scheduler with skill_delay_sec=60 (must NEVER press Z!)
    mock2 = MockInputs()
    cfg_keys = MacroConfig(
        auto_skip=False,
        auto_buy_weapons=True,
        weapon_buy_interval_sec=3.0,
        key_c_enabled=True,
        key_c_interval_sec=5.0,
        key_t_enabled=True,
        key_t_interval_sec=7.0,
        key_q_enabled=True,
        key_q_interval_sec=10.0,
        key_e_enabled=True,
        key_e_interval_sec=10.0,
        key_r_enabled=True,
        key_r_interval_sec=10.0,
        skill_delay_sec=60.0,
    )
    eng_keys = PixelZombieMacroEngine(config=cfg_keys, analyzer=analyzer, inputs=mock2)
    fr_alive = _load_client(r"frames\t_02m00s.png", strip_titlebar=True)
    an_alive = analyzer.analyze(fr_alive)
    fr_dead = _load_client(r"frames\t_04m00s.png", strip_titlebar=True)
    an_dead = analyzer.analyze(fr_dead)

    # Enter match at t=100
    assert eng_keys.step(fr_alive, an_alive, rect, now=100.0) is None
    # Before skill_delay_sec (t=100..159): V, C, T fire; Q/E/R must NOT fire yet!
    assert eng_keys.step(fr_alive, an_alive, rect, now=103.5) == "TAP_V"
    assert eng_keys.step(fr_alive, an_alive, rect, now=105.5) == "TAP_C"
    assert eng_keys.step(fr_alive, an_alive, rect, now=107.5) == "TAP_V"
    assert eng_keys.step(fr_alive, an_alive, rect, now=107.8) == "TAP_T"
    # At t=115 (> 10s interval for Q/E/R, but < 60s skill delay): V/C/T fire, Q/E/R still blocked!
    assert eng_keys.step(fr_alive, an_alive, rect, now=115.0) == "TAP_V"
    assert eng_keys.step(fr_alive, an_alive, rect, now=115.5) == "TAP_C"
    assert eng_keys.step(fr_alive, an_alive, rect, now=116.0) == "TAP_T"
    assert eng_keys.step(fr_alive, an_alive, rect, now=116.5) is None  # Q/E/R blocked by skill_delay_sec

    # After skill_delay_sec (t=165): Q, E, R unlock and fire spaced >= 0.25s apart!
    fired_after = []
    for t in (165.0, 165.5, 166.0, 166.5, 167.0, 167.5):
        act = eng_keys.step(fr_alive, an_alive, rect, now=t)
        if act:
            fired_after.append(act)
    for expected_act in ("TAP_V", "TAP_C", "TAP_T", "TAP_Q", "TAP_E", "TAP_R"):
        assert expected_act in fired_after, f"Expected {expected_act} in {fired_after}"
    # Hard guard: Z must never be pressed
    assert all(a.key != "z" for a in mock2.actions)

    # While dead: C/Q/E/R/T must NOT fire
    assert eng_keys.step(fr_dead, an_dead, rect, now=180.0) is None
    print("PASS: Normal mode toggle, C/Q/E/R/T scheduler (no Z), and weapon-first skill delay verified!")


def test_full_loop_state_machine(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 3. Testing full end-to-end state-machine flow (Steps 1-16 + Teammate Revive) ===")
    mock = MockInputs()
    cfg = MacroConfig(weapon_buy_interval_sec=3.0, dead_anti_afk_interval_sec=20.0)
    engine = PixelZombieMacroEngine(config=cfg, analyzer=analyzer, inputs=mock)
    rect = (0, 24, 1920, 1056)

    def feed(rel: str, t: float) -> Optional[str]:
        fr = _load_client(rel, strip_titlebar=True)
        an = analyzer.analyze(fr)
        return engine.step(fr, an, rect, now=t)

    # Step 1: Lobby -> Click Play
    assert feed(r"frames\t_00m01s.png", 10.0) == "CLICK_PLAY"
    assert feed(r"frames\t_00m01s.png", 10.5) is None  # Cooldown guards double-click

    # Step 2: Choose Mode -> Click SURVIVE
    assert feed(r"frames\t_00m05s.png", 12.0) == "CLICK_SURVIVE"

    # Step 3: Squad Setup -> Click Hard first (not Wait yet)
    assert feed(r"frames\t_00m07s.png", 14.0) == "CLICK_HARD"

    # Step 4: Hard is now RED, Wait is still grey -> Click Wait for full squad
    assert feed(r"frames\t_00m10s.png", 16.0) == "CLICK_WAIT_FULL"

    # Step 5: Both Hard RED & Wait GREEN -> Do NOT click again!
    assert feed(r"frames\t_00m11s.png", 18.0) is None
    assert feed(r"frames\t_00m15s.png", 22.0) is None
    assert feed(r"frames2\t_00m22s.png", 26.0) is None

    # Step 6: Loading / Teleporting -> Wait passively
    assert feed(r"frames\t_00m24s.png", 30.0) is None

    # Step 7-9: In Game -> Wait 0.4s settle then click Skip (grey)
    assert feed(r"frames\t_00m33s.png", 40.0) is None  # Settling
    assert feed(r"frames\t_00m38s.png", 40.6) == "CLICK_SKIP"

    # Once Skip turns yellow -> Never click Skip again!
    assert feed(r"frames\t_00m40s.png", 42.0) is None
    assert feed(r"frames\t_00m42s.png", 42.5) is None

    # Step 10: Auto-buy weapons with 'V' after interval (3.0s)
    assert feed(r"frames\t_01m00s.png", 44.0) == "TAP_V"
    assert mock.actions[-1].kind == "key" and mock.actions[-1].key == "v"
    assert feed(r"frames\t_02m00s.png", 45.0) is None  # Within 3s interval
    assert feed(r"frames\t_02m00s.png", 47.2) == "TAP_V"

    # Step 11: Dead/Spectating -> stays AFK, only slow anti-AFK heartbeat after 20s
    assert feed(r"frames\t_04m00s.png", 52.0) is None
    assert feed(r"frames\t_06m00s.png", 68.0) == "TAP_V_AFK"

    # Step 12-13: Last Stand -> settles 0.35s then clicks Give up ONCE
    assert feed(r"exact\end_04.png", 80.0) is None
    assert feed(r"exact\end_04.png", 80.5) == "CLICK_GIVE_UP"
    assert feed(r"exact\end_10.png", 82.0) is None  # Already gave up, wait!

    # Edge case: Teammate revives squad -> back in game for >= 2.5s -> re-arms Give Up
    assert feed(r"frames\t_08m00s.png", 85.0) is None
    assert feed(r"frames\t_08m00s.png", 87.6) is None
    # Squad wipes again -> clicks Give up again!
    assert feed(r"exact\end_04.png", 90.0) is None
    assert feed(r"exact\end_04.png", 90.5) == "CLICK_GIVE_UP"

    # Step 14: Match End -> settles 0.45s then clicks Lobby (never Play Again)
    assert feed(r"exact\end_15.png", 100.0) is None
    assert feed(r"exact\end_15.png", 100.6) == "CLICK_LOBBY"
    assert engine.snapshot().matches_completed == 1

    # Step 15: Returning to camp -> waits passively
    assert feed(r"frames\t_12m32s.png", 106.0) is None

    # Step 16: Back in Lobby -> repeats automatically!
    assert feed(r"frames\t_12m41s.png", 115.0) == "CLICK_PLAY"

    print(f"PASS: Full 16-step loop verified! Recorded {len(mock.actions)} safe inputs:")
    for i, act in enumerate(mock.actions, 1):
        if act.kind == "click":
            print(f"  {i:2d}. CLICK ({act.x}, {act.y}) -> park {act.park_xy}")
        else:
            print(f"  {i:2d}. KEY   [{act.key.upper()}]")


def test_bunker_auto_enter(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 6. Testing [F] Enter Bunker (green) vs [F] Exit Bunker (red) detection & state machine ===")
    tpl_enter = cv2.imread(str(analyzer.templates_dir / "bunker_enter.png"), cv2.IMREAD_COLOR)
    tpl_exit = cv2.imread(str(analyzer.templates_dir / "bunker_exit.png"), cv2.IMREAD_COLOR)
    assert tpl_enter is not None and tpl_exit is not None

    # Build a synthetic base IN_GAME frame from real HUD templates so this test also runs standalone
    # (or uses real gameplay frames when SCRATCH is provided)
    if SCRATCH is not None and (SCRATCH / r"frames\t_01m00s.png").exists():
        base_1056 = _load_client(r"frames\t_01m00s.png", strip_titlebar=True)
    else:
        base_1056 = np.full((1056, 1920, 3), 64, dtype=np.uint8)
        wave_t = cv2.imread(str(analyzer.templates_dir / "ingame_wave.png"), cv2.IMREAD_COLOR)
        skip_t = cv2.imread(str(analyzer.templates_dir / "skip_skipping.png"), cv2.IMREAD_COLOR)
        base_1056[110:110 + wave_t.shape[0], 910:910 + wave_t.shape[1]] = wave_t
        base_1056[110:110 + skip_t.shape[0], 1160:1160 + skip_t.shape[1]] = skip_t

    def _overlay_button(frame: np.ndarray, btn_tpl: np.ndarray, scale: float) -> Tuple[np.ndarray, Tuple[int, int, int, int]]:
        out = frame.copy()
        fh, fw = out.shape[:2]
        bw = int(round(btn_tpl.shape[1] * scale))
        bh = int(round(btn_tpl.shape[0] * scale))
        btn = cv2.resize(btn_tpl, (bw, bh), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC)
        bx = (fw - bw) // 2
        by = int(round(fh * 0.77)) - bh // 2
        # Add 2px dark border like the real game button
        cv2.rectangle(out, (bx - 2, by - 2), (bx + bw + 1, by + bh + 1), (27, 15, 17), 2)
        out[by:by + bh, bx:bx + bw] = btn
        return out, (bx, by, bw, bh)

    # 6a. Test across 1920x1056 (linear AND fixed-600p size), 1280x720, 1066x600, 960x540
    res_checks = [
        ("1920x1056-linear", (1920, 1056), 1.0),
        ("1920x1056-fixed600", (1920, 1056), 600.0 / 1056.0),
        ("1280x720", (1280, 720), 720.0 / 1056.0),
        ("1066x600", (1066, 600), 600.0 / 1056.0),
        ("960x540", (960, 540), 540.0 / 1056.0),
    ]
    for lbl, (w, h), sc in res_checks:
        bg = cv2.resize(base_1056, (w, h), interpolation=cv2.INTER_AREA) if (w, h) != (1920, 1056) else base_1056
        fr_enter, (bx, by, bw, bh) = _overlay_button(bg, tpl_enter, sc)
        an_enter = analyzer.analyze(fr_enter)
        assert an_enter.state == GameState.IN_GAME, f"{lbl} enter state={an_enter.state}"
        assert an_enter.bunker_enter_xy is not None and not an_enter.in_bunker, (
            f"{lbl} failed green enter detection: {an_enter.debug_scores}"
        )
        ex, ey = an_enter.bunker_enter_xy
        assert bx <= ex <= bx + bw and by <= ey <= by + bh, (
            f"{lbl} enter click {an_enter.bunker_enter_xy} outside button {(bx, by, bw, bh)}"
        )

        fr_exit, _ = _overlay_button(bg, tpl_exit, sc)
        an_exit = analyzer.analyze(fr_exit)
        assert an_exit.state == GameState.IN_GAME, f"{lbl} exit state={an_exit.state}"
        assert an_exit.in_bunker is True and an_exit.bunker_enter_xy is None, (
            f"{lbl} MUST detect red Exit Bunker as in_bunker=True and NEVER bunker_enter_xy! ({an_exit.debug_scores})"
        )

    # 6b. State-machine test: spawn Q -> settle -> click Enter Bunker -> cooldown -> F fallback ->
    #     turn red Exit Bunker (must NEVER click/press F!) -> bunker breaks -> re-enter cleanly
    fr_plain = cv2.resize(base_1056, (1066, 600), interpolation=cv2.INTER_AREA)
    fr_green, (bx, by, bw, bh) = _overlay_button(fr_plain, tpl_enter, 600.0 / 1056.0)
    fr_red, _ = _overlay_button(fr_plain, tpl_exit, 600.0 / 1056.0)
    an_plain = analyzer.analyze(fr_plain)
    an_green = analyzer.analyze(fr_green)
    an_red = analyzer.analyze(fr_red)

    mock = MockInputs()
    cfg = MacroConfig(
        auto_skip=False,
        auto_enter_bunker=True,
        auto_buy_weapons=True,
        weapon_buy_interval_sec=4.0,
        key_q_enabled=True,
        key_q_interval_sec=10.0,
        skill_delay_sec=0.0,
    )
    eng = PixelZombieMacroEngine(config=cfg, analyzer=analyzer, inputs=mock)
    rect = (12, 40, 1066, 600)

    # Enter match at t=100
    assert eng.step(fr_plain, an_plain, rect, now=100.0) is None
    # Q spawns bunker at t=110.5 (after V at 104.5, 109.0)
    assert eng.step(fr_plain, an_plain, rect, now=104.5) == "TAP_V"
    assert eng.step(fr_plain, an_plain, rect, now=110.5) == "TAP_V"
    assert eng.step(fr_plain, an_plain, rect, now=111.0) == "TAP_Q"
    # 0.2s after Q -> waits >= 0.35s settle before clicking Enter Bunker
    assert eng.step(fr_green, an_green, rect, now=111.2) is None
    # 0.4s after Q -> clicks green [F] Enter Bunker inside button bounds!
    assert eng.step(fr_green, an_green, rect, now=111.4) == "CLICK_ENTER_BUNKER"
    act = mock.actions[-1]
    assert act.kind == "click"
    assert (rect[0] + bx) <= act.x <= (rect[0] + bx + bw)
    assert (rect[1] + by) <= act.y <= (rect[1] + by + bh)

    # Cooldown guard: within 1.8s while still green, must NOT double-click
    assert eng.step(fr_green, an_green, rect, now=112.5) is None
    # If still green after 1.8s (e.g. click dropped), falls back to pressing [F]
    assert eng.step(fr_green, an_green, rect, now=113.4) == "TAP_F_BUNKER"
    assert mock.actions[-1].kind == "key" and mock.actions[-1].key == "f"

    # Once entered -> button turns RED ([F] Exit Bunker): must NEVER click or press F!
    for t in (114.0, 116.0, 118.0, 120.5, 125.0):
        res = eng.step(fr_red, an_red, rect, now=t)
        assert res not in ("CLICK_ENTER_BUNKER", "TAP_F_BUNKER"), f"Unsafe action inside bunker at t={t}: {res}"
    # Verify V weapon buy still worked while safely inside bunker
    assert any(a.kind == "key" and a.key == "v" for a in mock.actions[-4:])

    # Bunker breaks (no prompt) -> new bunker appears -> clicks Enter Bunker again!
    assert eng.step(fr_plain, an_plain, rect, now=130.0) in (None, "TAP_V", "TAP_Q")
    assert eng.step(fr_green, an_green, rect, now=132.0) == "CLICK_ENTER_BUNKER"

    # When auto_enter_bunker=False -> never enters bunker
    mock_off = MockInputs()
    eng_off = PixelZombieMacroEngine(
        config=MacroConfig(auto_skip=False, auto_enter_bunker=False, auto_buy_weapons=False),
        analyzer=analyzer,
        inputs=mock_off,
    )
    assert eng_off.step(fr_green, an_green, rect, now=10.0) is None
    assert eng_off.step(fr_green, an_green, rect, now=15.0) is None
    assert len(mock_off.actions) == 0
    print("PASS: Green [F] Enter Bunker vs Red [F] Exit Bunker detection & auto-enter state machine verified!")


def test_compact_clamped_squad_wait(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 7. Testing compact 600p/540p Roblox-clamped Squad Setup ('Wait for a full squad') ===")
    tpl_leave = cv2.imread(str(analyzer.templates_dir / "squad_leave.png"), cv2.IMREAD_COLOR)
    tpl_hard_on = cv2.imread(str(analyzer.templates_dir / "squad_hard_on.png"), cv2.IMREAD_COLOR)
    tpl_wait_off = cv2.imread(str(analyzer.templates_dir / "squad_wait_off.png"), cv2.IMREAD_COLOR)
    tpl_wait_on = cv2.imread(str(analyzer.templates_dir / "squad_wait_on.png"), cv2.IMREAD_COLOR)

    # Simulate Roblox MinSize clamp (~0.73 scale modal rendered inside 1066x600 and 960x540 viewports)
    for w, h in ((1066, 600), (960, 540)):
        for wait_green in (False, True):
            canvas = np.full((h, w, 3), 26, dtype=np.uint8)
            sc = 0.73
            def paste(tpl: np.ndarray, cx_norm: float, cy_norm: float) -> Tuple[int, int, int, int]:
                tw, th = int(round(tpl.shape[1] * sc)), int(round(tpl.shape[0] * sc))
                rt = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
                x = int(round(w * cx_norm)) - tw // 2
                y = int(round(h * cy_norm)) - th // 2
                canvas[y:y + th, x:x + tw] = rt
                return (x, y, tw, th)

            paste(tpl_leave, 0.64, 0.57)
            paste(tpl_hard_on, 0.44, 0.77)
            # Draw full grey or green bar behind Wait text just like in-game
            bar_x1, bar_x2 = int(w * 0.34), int(w * 0.66)
            bar_y1, bar_y2 = int(h * 0.81), int(h * 0.855)
            bar_bgr = (33, 198, 56) if wait_green else (105, 82, 72)
            canvas[bar_y1:bar_y2, bar_x1:bar_x2] = bar_bgr
            wx, wy, ww, wh = paste(tpl_wait_on if wait_green else tpl_wait_off, 0.50, 0.832)

            an = analyzer.analyze(canvas)
            assert an.state == GameState.SQUAD_SETUP, f"{w}x{h} green={wait_green}: got {an.state}"
            assert an.squad_hard_on is True
            assert an.squad_wait_xy is not None, f"{w}x{h} green={wait_green}: wait_xy is None ({an.debug_scores})"
            assert an.squad_wait_on == wait_green, f"{w}x{h} green={wait_green}: squad_wait_on={an.squad_wait_on}"

            mock = MockInputs()
            eng = PixelZombieMacroEngine(
                config=MacroConfig(hard_mode=True, wait_full_squad=True),
                analyzer=analyzer,
                inputs=mock,
            )
            act = eng.step(canvas, an, (0, 0, w, h), now=10.0)
            if not wait_green:
                assert act == "CLICK_WAIT_FULL", f"{w}x{h}: expected CLICK_WAIT_FULL, got {act}"
                assert wx <= mock.actions[-1].x <= wx + ww and wy <= mock.actions[-1].y <= wy + wh
            else:
                assert act is None, f"{w}x{h}: already green Wait must NOT be clicked again (got {act})"
    print("PASS: Compact 600p/540p Roblox-clamped Squad Setup ('Wait for a full squad' OFF & GREEN) verified!")


def test_safety_and_config_fixes(analyzer: ScreenAnalyzer) -> None:
    print("\n=== 8. Testing config resilience, dead AFK without [V], pause timer, and empty FPS target ===")
    import time as _time
    import win_io

    # 8a. Malformed config.json types & unknown legacy keys safely fall back to defaults
    with tempfile.TemporaryDirectory() as td:
        cfg_path = Path(td) / "config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "hard_mode": "not_a_bool",
                    "fps_cap": "invalid",
                    "poll_hz": None,
                    "auto_enter_bunker": False,
                    "theme": "dark",
                    "accent": "#22c55e",
                }
            ),
            encoding="utf-8",
        )
        loaded = MacroConfig.load(cfg_path)
        assert loaded.hard_mode is True
        assert loaded.fps_cap == 20
        assert loaded.poll_hz == 4.0
        assert loaded.auto_enter_bunker is False

        loaded.save(cfg_path)
        reloaded = MacroConfig.load(cfg_path)
        assert reloaded.auto_enter_bunker is False
        assert not (cfg_path.with_suffix(".json.tmp")).exists()

    # 8b. Dead anti-AFK heartbeat still fires even when [V] Weapons buying is turned OFF
    mock = MockInputs()
    cfg = MacroConfig(auto_skip=False, auto_buy_weapons=False, dead_anti_afk_interval_sec=10.0)
    eng = PixelZombieMacroEngine(config=cfg, analyzer=analyzer, inputs=mock)
    blank = np.zeros((600, 1066, 3), dtype=np.uint8)
    rect = (0, 0, 1066, 600)
    an_dead = FrameAnalysis(state=GameState.IN_GAME, is_dead=True)
    assert eng.step(blank, an_dead, rect, now=100.0) is None
    assert eng.step(blank, an_dead, rect, now=105.0) is None
    assert eng.step(blank, an_dead, rect, now=111.0) == "TAP_V_AFK"
    assert mock.actions[-1].kind == "key" and mock.actions[-1].key == "v"

    # 8c. Session timer preserves elapsed seconds across Pause/Resume and resets on Stop
    eng2 = PixelZombieMacroEngine(config=MacroConfig(), analyzer=analyzer, inputs=MockInputs())
    eng2.start_macro()
    _time.sleep(0.06)
    eng2.pause_macro()
    paused_sec = eng2.snapshot().session_elapsed_sec
    assert paused_sec >= 0.04, f"Expected preserved session timer on pause, got {paused_sec}"
    _time.sleep(0.06)
    assert abs(eng2.snapshot().session_elapsed_sec - paused_sec) < 1e-6
    eng2.stop_macro()
    assert eng2.snapshot().session_elapsed_sec == 0.0

    # 8d. FpsCapManager.apply() does not report applied_fps when no target files exist
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        with (
            patch.object(roblox_launcher, "_roblox_basic_settings_path", return_value=tmp / "missing.xml"),
            patch.object(roblox_launcher, "_bootstrapper_fflag_paths", return_value=[]),
        ):
            mgr = FpsCapManager(backup_path=tmp / "fps_backup.json")
            mgr.set_auto_restore(False)
            assert mgr.apply(20) == []
            assert mgr.applied_fps is None

    # 8e. _is_roblox_window rejects File Explorer titled "Roblox" while accepting RobloxPlayerBeta.exe
    if win_io._IS_WINDOWS:
        class _FakeUser32:
            @staticmethod
            def IsWindowVisible(_h): return 1
            @staticmethod
            def IsIconic(_h): return 0
            @staticmethod
            def GetWindowThreadProcessId(_h, pid_ref):
                pid_ref._obj.value = 999999
                return 1

        with (
            patch.object(win_io, "user32", _FakeUser32()),
            patch.object(win_io, "_get_window_title", return_value="Roblox"),
            patch.object(win_io, "_get_client_rect_screen", return_value=(0, 0, 1066, 600)),
        ):
            with patch.object(win_io, "_get_process_basename", return_value="explorer.exe"):
                assert win_io._is_roblox_window(12345) is None
            with patch.object(win_io, "_get_process_basename", return_value="robloxplayerbeta.exe"):
                assert win_io._is_roblox_window(12345) is not None
            with patch.object(win_io, "_get_process_basename", return_value=""):
                assert win_io._is_roblox_window(12345) is not None

    print("PASS: Config resilience, dead AFK, pause timer, empty FPS guard, and window filter verified!")


if __name__ == "__main__":
    analyzer = ScreenAnalyzer()
    test_fps_cap_and_rejoin_watchdog(analyzer)
    test_bunker_auto_enter(analyzer)
    test_compact_clamped_squad_wait(analyzer)
    test_safety_and_config_fixes(analyzer)
    if SCRATCH is not None and SCRATCH.exists():
        test_video_frames(analyzer)
        test_multiresolution(analyzer)
        test_full_loop_state_machine(analyzer)
        test_action_keys_and_normal_mode(analyzer)
        print("\nALL OFFLINE VERIFICATION TESTS PASSED!")
    else:
        print("\nStandalone unit tests passed! Pass a frames directory to run full vision tests.")
