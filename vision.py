"""Fast multi-scale OpenCV template + HSV color-verified screen state detector
for Pixel Zombie Arena (Roblox).

Runs template matching on a 0.5x working pyramid (~15-30ms per 1080p frame)
and maps matched boxes back to full client coordinates for exact clicking and
full-resolution HSV color verification.

Detects every phase of the AFK farming loop directly from the live Roblox
client frame without requiring manual coordinate calibration:

    LOADING      -> Pixel Zombie Arena splash ('Teleporting' / 'Returning to camp')
    LAST_STAND   -> Whole squad down modal ('Revive' vs 'Give up')
    MATCH_END    -> Post-match results modal ('Lobby' vs 'Play Again')
    CHOOSE_MODE  -> 'CHOOSE A MODE' modal ('SURVIVE' vs 'RAID')
    SQUAD_SETUP  -> Truck squad panel ('Hard'/'Normal', 'Wait for a full squad', 'Leave')
    LOBBY        -> Main camp hub (bright green 'Play' button)
    IN_GAME      -> Active match HUD (Skip grey vs yellow, alive/dead, bunker enter/exit)
    POPUP        -> Launch/lobby popups ('Let's go!', Daily Rewards 'Claim Day', red '[X]')
    UNKNOWN      -> Black transition / unrecognized screen
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from paths import resource_dir


# Reference viewport height used when cropping templates (1920x1056 maximized client)
REF_CLIENT_H = 1056.0
# Downscale factor for fast template matching (~16x faster 2D correlation)
WORK_SCALE = 0.5


class GameState(str, Enum):
    UNKNOWN = "UNKNOWN"
    LOADING = "LOADING"
    LOBBY = "LOBBY"
    POPUP = "POPUP"
    CHOOSE_MODE = "CHOOSE_MODE"
    SQUAD_SETUP = "SQUAD_SETUP"
    IN_GAME = "IN_GAME"
    LAST_STAND = "LAST_STAND"
    MATCH_END = "MATCH_END"


@dataclass
class MatchHit:
    score: float
    x: int
    y: int
    w: int
    h: int
    scale: float

    @property
    def center(self) -> Tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)

    @property
    def box(self) -> Tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


@dataclass
class FrameAnalysis:
    state: GameState = GameState.UNKNOWN
    confidence: float = 0.0
    detail: str = ""

    # Click targets in frame-local coordinates (x, y)
    play_xy: Optional[Tuple[int, int]] = None
    survive_xy: Optional[Tuple[int, int]] = None

    # Squad setup flags + targets
    squad_is_leader: bool = False
    squad_hard_on: bool = False
    squad_hard_xy: Optional[Tuple[int, int]] = None
    squad_normal_on: bool = False
    squad_normal_xy: Optional[Tuple[int, int]] = None
    squad_wait_on: bool = False
    squad_wait_xy: Optional[Tuple[int, int]] = None

    # In-game flags + targets
    skip_detected: bool = False
    skip_is_yellow: bool = False
    skip_xy: Optional[Tuple[int, int]] = None
    is_dead: bool = False
    bunker_enter_xy: Optional[Tuple[int, int]] = None
    in_bunker: bool = False

    # End-of-match targets (never includes Revive or Play Again)
    give_up_xy: Optional[Tuple[int, int]] = None
    lobby_xy: Optional[Tuple[int, int]] = None

    # Launch / lobby popup targets (Let's go!, Claim Day, red [X] close)
    popup_action_xy: Optional[Tuple[int, int]] = None
    popup_close_xy: Optional[Tuple[int, int]] = None
    popup_kind: str = ""  # "lets_go", "claim", "close_x"

    debug_scores: Dict[str, float] = field(default_factory=dict)


def _hsv_ratio(
    bgr_patch: np.ndarray,
    h_lo: int,
    h_hi: int,
    s_lo: int,
    v_lo: int,
    s_hi: int = 255,
    v_hi: int = 255,
) -> float:
    if bgr_patch.size == 0:
        return 0.0
    hsv = cv2.cvtColor(bgr_patch, cv2.COLOR_BGR2HSV)
    if h_lo <= h_hi:
        mask = cv2.inRange(hsv, (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi))
    else:
        m1 = cv2.inRange(hsv, (h_lo, s_lo, v_lo), (179, s_hi, v_hi))
        m2 = cv2.inRange(hsv, (0, s_lo, v_lo), (h_hi, s_hi, v_hi))
        mask = cv2.bitwise_or(m1, m2)
    return float(np.count_nonzero(mask)) / float(mask.size)


def _green_ratio(patch: np.ndarray) -> float:
    return _hsv_ratio(patch, 42, 88, 110, 110)


def _red_ratio(patch: np.ndarray) -> float:
    return _hsv_ratio(patch, 168, 12, 110, 110)


def _yellow_ratio(patch: np.ndarray) -> float:
    return _hsv_ratio(patch, 14, 38, 120, 140)


def _crop_box(frame: np.ndarray, x: int, y: int, w: int, h: int, pad: int = 0) -> np.ndarray:
    fh, fw = frame.shape[:2]
    x1 = max(0, x - pad)
    y1 = max(0, y - pad)
    x2 = min(fw, x + w + pad)
    y2 = min(fh, y + h + pad)
    if x2 <= x1 or y2 <= y1:
        return np.empty((0, 0, 3), dtype=np.uint8)
    return frame[y1:y2, x1:x2]


def _roi_slice(frame: np.ndarray, roi_norm: Tuple[float, float, float, float]) -> Tuple[np.ndarray, int, int]:
    fh, fw = frame.shape[:2]
    rx1 = max(0, int(fw * roi_norm[0]))
    ry1 = max(0, int(fh * roi_norm[1]))
    rx2 = min(fw, int(fw * roi_norm[2]))
    ry2 = min(fh, int(fh * roi_norm[3]))
    return frame[ry1:ry2, rx1:rx2], rx1, ry1


class ScreenAnalyzer:
    """Loads UI templates and classifies Pixel Zombie Arena client frames."""

    REQUIRED_TEMPLATES = (
        "lobby_play",
        "mode_header",
        "mode_survive",
        "squad_leave",
        "squad_hard_off",
        "squad_hard_on",
        "squad_normal_off",
        "squad_normal_on",
        "squad_wait_off",
        "squad_wait_on",
        "loading_logo",
        "skip_off",
        "skip_waiting",
        "skip_skipping",
        "ingame_wave",
        "ingame_autofire",
        "dead_spectate",
        "last_stand_header",
        "last_stand_giveup",
        "match_end_lobby",
        "match_end_playagain",
        "popup_close_x",
        "popup_lets_go",
        "popup_claim",
        "bunker_enter",
        "bunker_exit",
    )

    def __init__(self, templates_dir: Optional[Path] = None) -> None:
        self.templates_dir = Path(
            templates_dir or (resource_dir() / "templates")
        )
        self._raw: Dict[str, np.ndarray] = {}
        self._scaled_cache: Dict[Tuple[str, int], np.ndarray] = {}
        self._load_templates()

    def _load_templates(self) -> None:
        missing: List[str] = []
        for name in self.REQUIRED_TEMPLATES:
            path = self.templates_dir / f"{name}.png"
            if not path.exists():
                missing.append(str(path))
                continue
            im = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if im is None:
                missing.append(str(path))
                continue
            self._raw[name] = im
        if missing:
            raise FileNotFoundError(
                f"Missing required UI templates: {', '.join(missing)}"
            )

    def _get_work_template(self, name: str, ui_scale: float) -> np.ndarray:
        """Return template scaled to match the 0.5x working frame."""
        eff_scale = ui_scale * WORK_SCALE
        key = (name, int(round(eff_scale * 1000)))
        cached = self._scaled_cache.get(key)
        if cached is not None:
            return cached
        raw = self._raw[name]
        h, w = raw.shape[:2]
        nw = max(6, int(round(w * eff_scale)))
        nh = max(6, int(round(h * eff_scale)))
        interp = cv2.INTER_AREA if eff_scale < 1.0 else cv2.INTER_LINEAR
        resized = cv2.resize(raw, (nw, nh), interpolation=interp)
        if len(self._scaled_cache) >= 512:
            self._scaled_cache.clear()
        self._scaled_cache[key] = resized
        return resized

    def _candidate_scales(self, frame_h: int) -> List[float]:
        primary = frame_h / REF_CLIENT_H
        scales = [primary]
        # Fullscreen 1080 vs maximized 1056 can keep pixel-offset UI near 1.0
        if 0.92 <= primary <= 1.08 and abs(primary - 1.0) >= 0.015:
            scales.append(1.0)
        elif primary < 0.92:
            # At compact 600p/540p viewports, Roblox UIScale / MinSize clamps can render
            # modal controls 20-45% larger than strict linear h/1056 scaling (e.g. ~0.73 at 600p).
            for mult in (0.95, 1.08, 1.18, 1.30, 1.42):
                sc = primary * mult
                if sc <= 1.02:
                    scales.append(sc)
        elif primary > 1.08:
            scales.extend([primary * 0.96, primary * 1.04])
        return scales

    def _match(
        self,
        work_frame: np.ndarray,
        name: str,
        roi_norm: Tuple[float, float, float, float],
        threshold: float,
        scales: List[float],
    ) -> Optional[MatchHit]:
        """Search a normalized ROI on the 0.5x working frame, returning full-res coords."""
        roi, rx1, ry1 = _roi_slice(work_frame, roi_norm)
        rh, rw = roi.shape[:2]
        if rw < 8 or rh < 8:
            return None

        best: Optional[MatchHit] = None
        inv = 1.0 / WORK_SCALE
        for sc in scales:
            tpl = self._get_work_template(name, sc)
            th, tw = tpl.shape[:2]
            if tw >= rw or th >= rh:
                continue
            res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            score = float(max_val)
            if best is None or score > best.score:
                best = MatchHit(
                    score=score,
                    x=int(round((rx1 + int(max_loc[0])) * inv)),
                    y=int(round((ry1 + int(max_loc[1])) * inv)),
                    w=int(round(tw * inv)),
                    h=int(round(th * inv)),
                    scale=sc,
                )
            if score >= 0.88:
                break

        if best is not None and best.score >= threshold:
            return best
        return None

    def _detect_yellow_skip_fallback(
        self,
        frame: np.ndarray,
        ui_scale: float,
    ) -> Optional[Tuple[Tuple[int, int], float]]:
        """Detect a bright golden-yellow Skip button even if the cursor obscures its text."""
        roi, rx1, ry1 = _roi_slice(frame, (0.57, 0.06, 0.72, 0.20))
        if roi.size == 0:
            return None
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (14, 130, 150), (38, 255, 255))
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cnts:
            return None
        c = max(cnts, key=cv2.contourArea)
        area = float(cv2.contourArea(c))
        x, y, w, h = cv2.boundingRect(c)
        min_area = 1600.0 * (ui_scale ** 2)
        min_w = 55.0 * ui_scale
        min_h = 22.0 * ui_scale
        if area >= min_area and w >= min_w and h >= min_h:
            fill = area / float(max(1, w * h))
            if fill >= 0.45:
                return ((rx1 + x + w // 2, ry1 + y + h // 2), fill)
        return None

    def analyze(self, frame: np.ndarray) -> FrameAnalysis:
        """Classify a single BGR client frame in strict modal-priority order."""
        out = FrameAnalysis()
        if frame is None or frame.size == 0:
            return out

        fh, fw = frame.shape[:2]
        if fw < 320 or fh < 240:
            return out

        ww = max(160, int(round(fw * WORK_SCALE)))
        wh = max(120, int(round(fh * WORK_SCALE)))
        work = cv2.resize(frame, (ww, wh), interpolation=cv2.INTER_AREA)

        scales = self._candidate_scales(fh)
        ui_scale = scales[0]

        # ------------------------------------------------------------------
        # 1. LOADING / TELEPORTING ('PIXEL ZOMBIE ARENA' splash screen)
        # ------------------------------------------------------------------
        bg_sample, _, _ = _roi_slice(work, (0.12, 0.12, 0.28, 0.24))
        if bg_sample.size > 0 and float(bg_sample.mean()) < 58.0:
            hit_logo = self._match(work, "loading_logo", (0.25, 0.22, 0.75, 0.62), 0.74, scales)
            if hit_logo is not None:
                out.debug_scores["loading_logo"] = hit_logo.score
                out.state = GameState.LOADING
                out.confidence = hit_logo.score
                out.detail = "Teleporting / Loading screen"
                return out

        # ------------------------------------------------------------------
        # 2. LAST STAND (Whole squad down -> click 'Give up', NEVER 'Revive')
        # ------------------------------------------------------------------
        ls_pre, _, _ = _roi_slice(work, (0.36, 0.12, 0.64, 0.28))
        if _red_ratio(ls_pre) >= 0.03:
            hit_ls_hdr = self._match(work, "last_stand_header", (0.25, 0.08, 0.75, 0.35), 0.72, scales)
            if hit_ls_hdr is not None:
                out.debug_scores["last_stand_header"] = hit_ls_hdr.score
                hit_giveup = self._match(work, "last_stand_giveup", (0.30, 0.72, 0.70, 0.97), 0.68, scales)
                if hit_giveup is not None:
                    out.debug_scores["last_stand_giveup"] = hit_giveup.score
                    patch = _crop_box(frame, *hit_giveup.box, pad=6)
                    if _green_ratio(patch) < 0.12 and hit_giveup.y > hit_ls_hdr.y + int(fh * 0.45):
                        out.state = GameState.LAST_STAND
                        out.confidence = min(hit_ls_hdr.score, hit_giveup.score)
                        out.give_up_xy = hit_giveup.center
                        out.detail = "Whole squad down (Last Stand)"
                        return out

        # ------------------------------------------------------------------
        # 3. MATCH END (Results screen -> click 'Lobby', NEVER 'Play Again')
        # ------------------------------------------------------------------
        again_pre, _, _ = _roi_slice(work, (0.56, 0.74, 0.84, 0.92))
        if _green_ratio(again_pre) >= 0.12:
            hit_again = self._match(work, "match_end_playagain", (0.52, 0.70, 0.86, 0.95), 0.68, scales)
            if hit_again is not None:
                out.debug_scores["match_end_playagain"] = hit_again.score
                hit_lobby = self._match(work, "match_end_lobby", (0.35, 0.70, 0.66, 0.95), 0.70, scales)
                if hit_lobby is not None:
                    out.debug_scores["match_end_lobby"] = hit_lobby.score
                    patch = _crop_box(frame, *hit_lobby.box, pad=4)
                    if _green_ratio(patch) < 0.12 and hit_lobby.center[0] < hit_again.x:
                        out.state = GameState.MATCH_END
                        out.confidence = min(hit_lobby.score, hit_again.score)
                        btn_cx = min(
                            hit_again.x - max(20, int(25 * hit_lobby.scale)),
                            hit_lobby.center[0] + int(22 * hit_lobby.scale),
                        )
                        out.lobby_xy = (btn_cx, hit_lobby.center[1])
                        out.detail = "Match finished (Results screen)"
                        return out

        # ------------------------------------------------------------------
        # 4. CHOOSE A MODE modal ('SURVIVE' vs 'RAID')
        # ------------------------------------------------------------------
        surv_pre, _, _ = _roi_slice(work, (0.14, 0.68, 0.50, 0.92))
        if _green_ratio(surv_pre) >= 0.20:
            hit_survive = self._match(work, "mode_survive", (0.08, 0.60, 0.56, 0.95), 0.70, scales)
            if hit_survive is not None:
                out.debug_scores["mode_survive"] = hit_survive.score
                hit_mode_hdr = self._match(work, "mode_header", (0.05, 0.05, 0.55, 0.35), 0.72, scales)
                if hit_mode_hdr is not None:
                    out.debug_scores["mode_header"] = hit_mode_hdr.score
                if hit_mode_hdr is not None or hit_survive.score >= 0.82:
                    patch = _crop_box(frame, *hit_survive.box)
                    if _green_ratio(patch) >= 0.25:
                        out.state = GameState.CHOOSE_MODE
                        out.confidence = hit_survive.score
                        out.survive_xy = hit_survive.center
                        out.detail = "Choose a Mode modal"
                        return out

        # ------------------------------------------------------------------
        # 5. SQUAD SETUP modal (Hard difficulty + Wait for a full squad)
        # ------------------------------------------------------------------
        hit_leave = self._match(work, "squad_leave", (0.46, 0.42, 0.78, 0.78), 0.72, scales)
        hit_h_off = self._match(work, "squad_hard_off", (0.34, 0.64, 0.58, 0.92), 0.70, scales)
        hit_h_on = self._match(work, "squad_hard_on", (0.34, 0.64, 0.58, 0.92), 0.70, scales)
        hit_n_off = self._match(work, "squad_normal_off", (0.28, 0.64, 0.48, 0.92), 0.70, scales)
        hit_n_on = self._match(work, "squad_normal_on", (0.28, 0.64, 0.48, 0.92), 0.70, scales)
        hit_w_off = self._match(work, "squad_wait_off", (0.30, 0.70, 0.70, 0.96), 0.70, scales)
        hit_w_on = self._match(work, "squad_wait_on", (0.30, 0.70, 0.70, 0.96), 0.70, scales)

        for k, h in (
            ("squad_leave", hit_leave),
            ("squad_hard_off", hit_h_off),
            ("squad_hard_on", hit_h_on),
            ("squad_normal_off", hit_n_off),
            ("squad_normal_on", hit_n_on),
            ("squad_wait_off", hit_w_off),
            ("squad_wait_on", hit_w_on),
        ):
            if h is not None:
                out.debug_scores[k] = h.score

        has_leader_controls = any(
            h is not None for h in (hit_h_off, hit_h_on, hit_n_off, hit_n_on, hit_w_off, hit_w_on)
        )
        if hit_leave is not None or has_leader_controls:
            leave_ok = False
            if hit_leave is not None:
                leave_ok = _red_ratio(_crop_box(frame, *hit_leave.box)) >= 0.30
            if has_leader_controls or leave_ok:
                out.state = GameState.SQUAD_SETUP
                out.squad_is_leader = has_leader_controls

                hard_hit = None
                if hit_h_on is not None and (hit_h_off is None or hit_h_on.score >= hit_h_off.score):
                    hard_hit = hit_h_on
                elif hit_h_off is not None:
                    hard_hit = hit_h_off
                if hard_hit is not None:
                    red_r = _red_ratio(_crop_box(frame, *hard_hit.box, pad=2))
                    out.squad_hard_on = red_r >= 0.30
                    out.squad_hard_xy = hard_hit.center

                norm_hit = None
                if hit_n_on is not None and (hit_n_off is None or hit_n_on.score >= hit_n_off.score):
                    norm_hit = hit_n_on
                elif hit_n_off is not None:
                    norm_hit = hit_n_off
                if norm_hit is not None:
                    yel_r = _yellow_ratio(_crop_box(frame, *norm_hit.box, pad=2))
                    out.squad_normal_on = yel_r >= 0.30
                    out.squad_normal_xy = norm_hit.center
                else:
                    out.squad_normal_on = not out.squad_hard_on

                wait_hit = None
                if hit_w_on is not None and (hit_w_off is None or hit_w_on.score >= hit_w_off.score):
                    wait_hit = hit_w_on
                elif hit_w_off is not None:
                    wait_hit = hit_w_off
                if wait_hit is not None:
                    pad_x = int(40 * wait_hit.scale)
                    bar_patch = _crop_box(
                        frame,
                        wait_hit.x - pad_x,
                        wait_hit.y,
                        wait_hit.w + 2 * pad_x,
                        wait_hit.h,
                    )
                    out.squad_wait_on = _green_ratio(bar_patch) >= 0.35
                    out.squad_wait_xy = wait_hit.center

                out.confidence = max(
                    (
                        h.score
                        for h in (hit_leave, hit_h_off, hit_h_on, hit_n_off, hit_n_on, hit_w_off, hit_w_on)
                        if h is not None
                    ),
                    default=0.75,
                )
                if not out.squad_is_leader:
                    out.detail = "In squad (non-leader, waiting)"
                else:
                    h_txt = "Hard ON" if out.squad_hard_on else "Hard OFF"
                    w_txt = "FullSquad GREEN" if out.squad_wait_on else "FullSquad OFF"
                    out.detail = f"Squad setup ({h_txt}, {w_txt})"
                return out

        # ------------------------------------------------------------------
        # 6. LOBBY (Main camp hub -> bright green 'Play' button)
        # ------------------------------------------------------------------
        play_pre, _, _ = _roi_slice(work, (0.40, 0.86, 0.60, 0.99))
        if _green_ratio(play_pre) >= 0.15:
            hit_play = self._match(work, "lobby_play", (0.34, 0.80, 0.66, 1.00), 0.72, scales)
            if hit_play is not None:
                out.debug_scores["lobby_play"] = hit_play.score
                if _green_ratio(_crop_box(frame, *hit_play.box)) >= 0.35:
                    out.state = GameState.LOBBY
                    out.confidence = hit_play.score
                    out.play_xy = hit_play.center
                    out.detail = "Main lobby (Play ready)"
                    return out

        # ------------------------------------------------------------------
        # 7. IN_GAME (Wave HUD + Skip button grey vs yellow + alive/dead)
        # ------------------------------------------------------------------
        skip_roi = (0.52, 0.04, 0.78, 0.25)
        hit_skip_sk = self._match(work, "skip_skipping", skip_roi, 0.68, scales)
        hit_skip_wt = self._match(work, "skip_waiting", skip_roi, 0.68, scales)
        hit_skip_off = self._match(work, "skip_off", skip_roi, 0.68, scales)

        hit_wave = self._match(work, "ingame_wave", (0.38, 0.04, 0.62, 0.22), 0.72, scales)
        hit_af = self._match(work, "ingame_autofire", (0.84, 0.60, 1.00, 0.86), 0.70, scales)

        for k, h in (
            ("skip_skipping", hit_skip_sk),
            ("skip_waiting", hit_skip_wt),
            ("skip_off", hit_skip_off),
            ("ingame_wave", hit_wave),
            ("ingame_autofire", hit_af),
        ):
            if h is not None:
                out.debug_scores[k] = h.score

        skip_candidates = [
            ("skipping", hit_skip_sk),
            ("waiting", hit_skip_wt),
            ("off", hit_skip_off),
        ]
        skip_candidates = [(kind, h) for kind, h in skip_candidates if h is not None]
        skip_candidates.sort(key=lambda item: item[1].score, reverse=True)

        if skip_candidates or hit_wave is not None or hit_af is not None:
            out.state = GameState.IN_GAME
            if skip_candidates:
                kind, sh = skip_candidates[0]
                out.skip_detected = True
                btn_right = _crop_box(
                    frame,
                    sh.x + int(sh.w * 0.36),
                    sh.y,
                    int(sh.w * 0.64),
                    sh.h,
                )
                y_ratio = _yellow_ratio(btn_right)
                out.debug_scores["skip_yellow_ratio"] = y_ratio
                out.skip_is_yellow = (y_ratio >= 0.38) or (kind in ("skipping", "waiting") and y_ratio >= 0.28)
                out.skip_xy = sh.center
                out.confidence = sh.score
            else:
                # Fallback: if cursor/particle temporarily obscured Skip text, still
                # detect the solid golden-yellow Skip button directly by HSV geometry
                fb = self._detect_yellow_skip_fallback(frame, ui_scale)
                if fb is not None:
                    fb_xy, fb_fill = fb
                    out.skip_detected = True
                    out.skip_is_yellow = True
                    out.skip_xy = fb_xy
                    out.debug_scores["skip_yellow_fallback"] = fb_fill
                out.confidence = max(
                    hit_wave.score if hit_wave else 0.0,
                    hit_af.score if hit_af else 0.0,
                )

            hit_dead = self._match(work, "dead_spectate", (0.30, 0.68, 0.65, 0.90), 0.72, scales)
            if hit_dead is not None:
                out.is_dead = True
                out.debug_scores["dead_spectate"] = hit_dead.score

            # Bunker prompt (bottom-center): check RED '[F] Exit Bunker' FIRST so we never
            # misclick/toggle out of a bunker, then check GREEN '[F] Enter Bunker'.
            if not out.is_dead:
                bunker_roi = (0.28, 0.62, 0.72, 0.92)
                bunker_pre, _, _ = _roi_slice(work, bunker_roi)
                pre_red = _red_ratio(bunker_pre)
                pre_green = _green_ratio(bunker_pre)
                if pre_red >= 0.015 or pre_green >= 0.015:
                    bunker_scales = list(scales)
                    fixed_600 = 600.0 / REF_CLIENT_H
                    for extra_sc in (fixed_600, ui_scale * 0.85, ui_scale * 0.72):
                        if 0.40 <= extra_sc <= 1.30 and all(abs(extra_sc - s) >= 0.04 for s in bunker_scales):
                            bunker_scales.append(extra_sc)

                    if pre_red >= 0.015:
                        hit_b_exit = self._match(work, "bunker_exit", bunker_roi, 0.68, bunker_scales)
                        if hit_b_exit is not None:
                            ex_patch = _crop_box(frame, *hit_b_exit.box)
                            ex_r = _red_ratio(ex_patch)
                            ex_g = _green_ratio(ex_patch)
                            out.debug_scores["bunker_exit"] = hit_b_exit.score
                            out.debug_scores["bunker_exit_red"] = ex_r
                            if ex_r >= 0.40 and ex_g < 0.10:
                                out.in_bunker = True

                    if not out.in_bunker and pre_green >= 0.015:
                        hit_b_enter = self._match(work, "bunker_enter", bunker_roi, 0.68, bunker_scales)
                        if hit_b_enter is not None:
                            en_patch = _crop_box(frame, *hit_b_enter.box)
                            en_g = _green_ratio(en_patch)
                            en_r = _red_ratio(en_patch)
                            out.debug_scores["bunker_enter"] = hit_b_enter.score
                            out.debug_scores["bunker_enter_green"] = en_g
                            if en_g >= 0.40 and en_r < 0.08:
                                out.bunker_enter_xy = hit_b_enter.center

            skip_str = "Skip YELLOW" if out.skip_is_yellow else ("Skip OFF" if out.skip_detected else "Skip ?")
            if out.is_dead:
                life_str = "Dead/Spectating"
            elif out.in_bunker:
                life_str = "In Bunker"
            elif out.bunker_enter_xy is not None:
                life_str = "Enter Bunker"
            else:
                life_str = "Alive"
            out.detail = f"In Game ({life_str}, {skip_str})"
            return out

        # ------------------------------------------------------------------
        # 8. LAUNCH / LOBBY POPUPS (Quests, Day X Is Open!, Events / Daily Rewards)
        #    Checked AFTER Choose Mode, Squad, Lobby, and In Game so it never
        #    closes Choose a Mode or misfires during active waves.
        # ------------------------------------------------------------------
        # 8a. 'Let's go!' green modal button (e.g. DAY 6 IS OPEN!)
        lg_pre, _, _ = _roi_slice(work, (0.30, 0.72, 0.70, 0.96))
        if _green_ratio(lg_pre) >= 0.10:
            hit_lg = self._match(work, "popup_lets_go", (0.28, 0.68, 0.72, 0.97), 0.70, scales)
            if hit_lg is not None:
                out.debug_scores["popup_lets_go"] = hit_lg.score
                if _green_ratio(_crop_box(frame, *hit_lg.box)) >= 0.30:
                    out.state = GameState.POPUP
                    out.confidence = hit_lg.score
                    out.popup_kind = "lets_go"
                    out.popup_action_xy = hit_lg.center
                    out.popup_close_xy = hit_lg.center
                    out.detail = "Launch popup (Let's go!)"
                    return out

        # 8b. Red [X] close button on Quests / Events / Shop / Update popups
        #     (plus optional 'Claim Day' green button on Daily Rewards)
        x_pre, _, _ = _roi_slice(work, (0.68, 0.08, 0.98, 0.32))
        if _red_ratio(x_pre) >= 0.008:
            hit_x = self._match(work, "popup_close_x", (0.65, 0.07, 0.99, 0.34), 0.70, scales)
            if hit_x is not None:
                out.debug_scores["popup_close_x"] = hit_x.score
                x_patch = _crop_box(frame, *hit_x.box)
                red_ok = _red_ratio(x_patch) >= 0.30
                # Confirm crisp white 'X' pixels inside the red square
                white_r = _hsv_ratio(x_patch, 0, 179, 0, 200, s_hi=65, v_hi=255)
                if red_ok and white_r >= 0.06:
                    out.state = GameState.POPUP
                    out.confidence = hit_x.score
                    out.popup_close_xy = hit_x.center
                    out.popup_kind = "close_x"
                    out.detail = "Lobby popup ([X] close)"

                    # Bonus: detect 'Claim Day' button on Daily Rewards popup
                    cl_pre, _, _ = _roi_slice(work, (0.30, 0.66, 0.70, 0.92))
                    if _green_ratio(cl_pre) >= 0.08:
                        hit_cl = self._match(work, "popup_claim", (0.28, 0.64, 0.72, 0.92), 0.68, scales)
                        if hit_cl is not None and _green_ratio(_crop_box(frame, *hit_cl.box)) >= 0.30:
                            out.debug_scores["popup_claim"] = hit_cl.score
                            out.popup_kind = "claim"
                            out.popup_action_xy = hit_cl.center
                            out.detail = "Daily Rewards popup (Claim / Close)"
                    return out

        out.detail = "Waiting / Transition"
        return out
