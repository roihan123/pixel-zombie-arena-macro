"""Natro-style Roblox launcher, safe FPS cap manager (with backup/restore),
and stuck-client cleanup for Pixel Zombie Arena.

Supports stock Roblox, Fishstrap, and Bloxstrap without memory injection.
"""

from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

from paths import app_data_dir


PLACE_ID = 133429828096108
GAME_URL = f"https://www.roblox.com/games/{PLACE_ID}/Pixel-Zombie-Arena"
ROBLOX_DEEP_LINK = f"roblox://placeId={PLACE_ID}"

# 16:9 client viewport presets verified >= 0.84 template confidence
WINDOW_PRESETS: Dict[str, Optional[Tuple[int, int]]] = {
    "small": (1066, 600),    # Smallest exact 16:9 above Roblox's ~600px min height (~3.2x lighter than 1080p)
    "compact": (960, 540),   # Half-1080p (auto-snaps to 16:9 if Roblox clamps height)
    "medium": (1280, 720),   # Standard 720p 16:9
    "keep": None,            # Keep current Roblox window size
}

FPS_BACKUP_PATH = app_data_dir() / "fps_backup.json"


def _local_appdata() -> Path:
    env = os.environ.get("LOCALAPPDATA")
    if env:
        return Path(env)
    return Path.home() / "AppData" / "Local"


def _roblox_basic_settings_path() -> Path:
    return _local_appdata() / "Roblox" / "GlobalBasicSettings_13.xml"


def _bootstrapper_fflag_paths() -> List[Tuple[str, Path]]:
    """Return (name, ClientAppSettings.json path) for installed bootstrappers."""
    local = _local_appdata()
    found: List[Tuple[str, Path]] = []
    for name in ("Fishstrap", "Bloxstrap"):
        root = local / name
        if root.exists():
            found.append((name, root / "Modifications" / "ClientSettings" / "ClientAppSettings.json"))
    return found


class FpsCapManager:
    """Safely applies a Roblox FPS cap and restores original settings on exit.

    Original values are persisted once into fps_backup.json so even a crash or
    power loss never loses the user's uncapped gaming configuration.
    """

    def __init__(self, backup_path: Optional[Path] = None) -> None:
        self.backup_path = backup_path or FPS_BACKUP_PATH
        self._applied_fps: Optional[int] = None
        self._auto_restore = True
        atexit.register(self._atexit_restore)

    @property
    def applied_fps(self) -> Optional[int]:
        return self._applied_fps

    def set_auto_restore(self, enabled: bool) -> None:
        self._auto_restore = bool(enabled)

    def has_backup(self) -> bool:
        return self.backup_path.exists()

    def _atexit_restore(self) -> None:
        if self._auto_restore and self.has_backup():
            try:
                self.restore()
            except Exception:
                pass

    def _ensure_backup(self) -> Dict[str, Any]:
        """Capture original settings once; never overwrite an existing backup."""
        if self.backup_path.exists():
            try:
                return json.loads(self.backup_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        backup: Dict[str, Any] = {
            "xml_path": str(_roblox_basic_settings_path()),
            "xml_original_cap": None,
            "fflags": {},
        }

        xml_path = _roblox_basic_settings_path()
        if xml_path.exists():
            try:
                txt = xml_path.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'<int\s+name="FramerateCap">(\d+)</int>', txt)
                if m:
                    backup["xml_original_cap"] = m.group(1)
            except Exception:
                pass

        for name, fpath in _bootstrapper_fflag_paths():
            entry: Dict[str, Any] = {
                "path": str(fpath),
                "existed": fpath.exists(),
                "had_key": False,
                "original_value": None,
            }
            if fpath.exists():
                try:
                    data = json.loads(fpath.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and "DFIntTaskSchedulerTargetFps" in data:
                        entry["had_key"] = True
                        entry["original_value"] = data["DFIntTaskSchedulerTargetFps"]
                except Exception:
                    pass
            backup["fflags"][name] = entry

        try:
            self.backup_path.write_text(json.dumps(backup, indent=2), encoding="utf-8")
        except Exception:
            pass
        return backup

    def apply(self, target_fps: int) -> List[str]:
        """Apply target FPS (10-240) to Roblox XML and Fishstrap/Bloxstrap FFlags.

        Returns a list of updated targets for logging.
        """
        fps = max(10, min(240, int(target_fps)))
        self._ensure_backup()
        updated: List[str] = []

        # 1. Native Roblox GlobalBasicSettings_13.xml
        xml_path = _roblox_basic_settings_path()
        if xml_path.exists():
            try:
                txt = xml_path.read_text(encoding="utf-8", errors="ignore")
                new_txt, count = re.subn(
                    r'(<int\s+name="FramerateCap">)\d+(</int>)',
                    rf"\g<1>{fps}\g<2>",
                    txt,
                    count=1,
                )
                if count > 0 and new_txt != txt:
                    xml_path.write_text(new_txt, encoding="utf-8")
                    updated.append(f"Roblox XML ({fps} FPS)")
                elif count > 0:
                    updated.append(f"Roblox XML ({fps} FPS)")
            except Exception:
                pass

        # 2. Fishstrap / Bloxstrap ClientAppSettings.json
        for name, fpath in _bootstrapper_fflag_paths():
            try:
                fpath.parent.mkdir(parents=True, exist_ok=True)
                data: Dict[str, Any] = {}
                if fpath.exists():
                    loaded = json.loads(fpath.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                data["DFIntTaskSchedulerTargetFps"] = str(fps)
                fpath.write_text(json.dumps(data, indent=2), encoding="utf-8")
                updated.append(f"{name} ({fps} FPS)")
            except Exception:
                pass

        self._applied_fps = fps
        return updated

    def restore(self) -> List[str]:
        """Restore original FPS settings from backup and remove backup file."""
        if not self.backup_path.exists():
            self._applied_fps = None
            return []

        restored: List[str] = []
        try:
            backup = json.loads(self.backup_path.read_text(encoding="utf-8"))
        except Exception:
            return []

        # 1. Restore Roblox GlobalBasicSettings_13.xml
        xml_str = backup.get("xml_path")
        orig_cap = backup.get("xml_original_cap")
        if xml_str and orig_cap is not None:
            xml_path = Path(xml_str)
            if xml_path.exists():
                try:
                    txt = xml_path.read_text(encoding="utf-8", errors="ignore")
                    new_txt, count = re.subn(
                        r'(<int\s+name="FramerateCap">)\d+(</int>)',
                        rf"\g<1>{orig_cap}\g<2>",
                        txt,
                        count=1,
                    )
                    if count > 0:
                        xml_path.write_text(new_txt, encoding="utf-8")
                        restored.append(f"Roblox XML ({orig_cap})")
                except Exception:
                    pass

        # 2. Restore Fishstrap / Bloxstrap ClientAppSettings.json
        for name, entry in (backup.get("fflags") or {}).items():
            fpath = Path(entry.get("path", ""))
            if not fpath.exists():
                continue
            try:
                if not entry.get("existed", True):
                    fpath.unlink(missing_ok=True)
                    restored.append(f"{name} (removed temp file)")
                    continue
                data = json.loads(fpath.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                if entry.get("had_key"):
                    data["DFIntTaskSchedulerTargetFps"] = entry.get("original_value")
                else:
                    data.pop("DFIntTaskSchedulerTargetFps", None)
                fpath.write_text(json.dumps(data, indent=2), encoding="utf-8")
                restored.append(f"{name} ({entry.get('original_value', 'removed')})")
            except Exception:
                pass

        try:
            self.backup_path.unlink(missing_ok=True)
        except Exception:
            pass
        self._applied_fps = None
        return restored


def launch_pixel_zombie_arena(
    fps_cap: Optional[int] = None,
    fps_manager: Optional[FpsCapManager] = None,
) -> Tuple[bool, str]:
    """Optionally apply FPS cap, then launch Pixel Zombie Arena via roblox:// protocol."""
    notes: List[str] = []
    if fps_cap is not None and fps_cap > 0 and fps_manager is not None:
        applied = fps_manager.apply(fps_cap)
        if applied:
            notes.append("FPS cap: " + ", ".join(applied))

    try:
        os.startfile(ROBLOX_DEEP_LINK)
        msg = f"Launched Pixel Zombie Arena (placeId={PLACE_ID})"
        if notes:
            msg += " [" + "; ".join(notes) + "]"
        return True, msg
    except Exception as exc:
        # Fallback: open web URL if roblox:// scheme isn't registered
        try:
            os.startfile(GAME_URL)
            return True, f"Opened game page in browser (roblox:// unavailable: {exc})"
        except Exception as exc2:
            return False, f"Failed to launch Roblox: {exc2}"


def close_roblox_processes(wait_sec: float = 2.5) -> bool:
    """Close running RobloxPlayerBeta.exe processes cleanly before relaunching."""
    try:
        # Graceful terminate first
        subprocess.run(
            ["taskkill", "/IM", "RobloxPlayerBeta.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        time.sleep(min(wait_sec, 1.5))
        # Ensure any frozen instance is gone
        subprocess.run(
            ["taskkill", "/F", "/IM", "RobloxPlayerBeta.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        return True
    except Exception:
        return False
