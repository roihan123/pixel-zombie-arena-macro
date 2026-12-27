"""Natro-style Roblox launcher, safe FPS cap manager (with backup/restore),
and stuck-client cleanup for Pixel Zombie Arena.

Supports stock Roblox, Fishstrap, and Bloxstrap without memory injection.
Handles read-only GlobalBasicSettings_13.xml and active Versions folders so
the FPS cap takes effect reliably even when Fishstrap FastFlag Manager is off.
"""

from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from paths import app_data_dir


PLACE_ID = 133429828096108
GAME_URL = f"https://www.roblox.com/games/{PLACE_ID}/Pixel-Zombie-Arena"
ROBLOX_DEEP_LINK = f"roblox://placeId={PLACE_ID}"

# 16:9 client viewport presets verified against live & recorded frames
WINDOW_PRESETS: Dict[str, Optional[Tuple[int, int]]] = {
    "small": (1066, 600),    # Smallest exact 16:9 above Roblox's ~600px min height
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


def _is_readonly(path: Path) -> bool:
    try:
        return not bool(path.stat().st_mode & stat.S_IWRITE)
    except Exception:
        return False


def _set_readonly(path: Path, readonly: bool) -> None:
    try:
        mode = stat.S_IREAD if readonly else (stat.S_IREAD | stat.S_IWRITE)
        os.chmod(path, mode)
    except Exception:
        pass


def _bootstrapper_fflag_paths() -> List[Tuple[str, Path]]:
    """Return (label, ClientAppSettings.json path) for installed launchers and active version dirs."""
    local = _local_appdata()
    found: List[Tuple[str, Path]] = []
    seen: set[str] = set()

    def _add(label: str, path: Path) -> None:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            found.append((label, path))

    # 1. Fishstrap / Bloxstrap Modifications folder (used when UseFastFlagManager is true)
    for name in ("Fishstrap", "Bloxstrap"):
        root = local / name
        if root.exists():
            _add(name, root / "Modifications" / "ClientSettings" / "ClientAppSettings.json")

    # 2. Direct active Versions folders containing RobloxPlayerBeta.exe
    #    (works even when Fishstrap UseFastFlagManager is false or on stock Roblox)
    for name in ("Fishstrap", "Bloxstrap", "Roblox"):
        ver_root = local / name / "Versions"
        if not ver_root.exists():
            continue
        try:
            for ver_dir in sorted(ver_root.iterdir()):
                if ver_dir.is_dir() and (ver_dir / "RobloxPlayerBeta.exe").exists():
                    _add(
                        f"{name}:{ver_dir.name}",
                        ver_dir / "ClientSettings" / "ClientAppSettings.json",
                    )
        except Exception:
            pass

    return found


class FpsCapManager:
    """Safely applies a Roblox FPS cap and restores original settings on exit.

    Handles read-only GlobalBasicSettings_13.xml (temporarily unlocking to write,
    locking while capped so Roblox does not reset the cap, and restoring the exact
    original value and read-only bit on exit) plus ClientAppSettings.json in both
    bootstrapper Modifications and active RobloxPlayerBeta Versions directories.
    """

    def __init__(self, backup_path: Optional[Path] = None) -> None:
        self.backup_path = backup_path or FPS_BACKUP_PATH
        self._lock = threading.RLock()
        self._applied_fps: Optional[int] = None
        self._auto_restore = True
        atexit.register(self._atexit_restore)

    @property
    def applied_fps(self) -> Optional[int]:
        with self._lock:
            return self._applied_fps

    def set_auto_restore(self, enabled: bool) -> None:
        with self._lock:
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
        """Capture original settings once and append any newly discovered version paths."""
        backup: Dict[str, Any]
        if self.backup_path.exists():
            try:
                backup = json.loads(self.backup_path.read_text(encoding="utf-8"))
                if not isinstance(backup, dict):
                    backup = {}
            except Exception:
                backup = {}
        else:
            backup = {}

        if "xml_path" not in backup:
            xml_path = _roblox_basic_settings_path()
            backup["xml_path"] = str(xml_path)
            backup["xml_original_cap"] = None
            backup["xml_was_readonly"] = _is_readonly(xml_path) if xml_path.exists() else False
            if xml_path.exists():
                try:
                    txt = xml_path.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r'<int\s+name="FramerateCap">(\d+)</int>', txt)
                    if m:
                        backup["xml_original_cap"] = m.group(1)
                except Exception:
                    pass
        elif "xml_was_readonly" not in backup:
            xml_path = Path(backup["xml_path"])
            backup["xml_was_readonly"] = _is_readonly(xml_path) if xml_path.exists() else False

        fflags = backup.setdefault("fflags", {})
        for label, fpath in _bootstrapper_fflag_paths():
            if label in fflags:
                continue
            entry: Dict[str, Any] = {
                "path": str(fpath),
                "existed": fpath.exists(),
                "had_key": False,
                "original_value": None,
                "was_readonly": _is_readonly(fpath) if fpath.exists() else False,
            }
            if fpath.exists():
                try:
                    data = json.loads(fpath.read_text(encoding="utf-8-sig"))
                    if isinstance(data, dict) and "DFIntTaskSchedulerTargetFps" in data:
                        entry["had_key"] = True
                        entry["original_value"] = data["DFIntTaskSchedulerTargetFps"]
                except Exception:
                    pass
            fflags[label] = entry

        try:
            tmp = self.backup_path.with_suffix(self.backup_path.suffix + ".tmp")
            tmp.write_text(json.dumps(backup, indent=2), encoding="utf-8")
            os.replace(tmp, self.backup_path)
        except Exception:
            pass
        return backup

    def apply(self, target_fps: int) -> List[str]:
        """Apply target FPS (10-240) to Roblox XML and ClientAppSettings.json targets."""
        with self._lock:
            fps = max(10, min(240, int(target_fps)))
            self._ensure_backup()
            updated: List[str] = []

            # 1. Native Roblox GlobalBasicSettings_13.xml (clear read-only, write, lock read-only)
            xml_path = _roblox_basic_settings_path()
            if xml_path.exists():
                was_ro = _is_readonly(xml_path)
                wrote_xml = False
                try:
                    _set_readonly(xml_path, False)
                    txt = xml_path.read_text(encoding="utf-8", errors="ignore")
                    new_txt, count = re.subn(
                        r'(<int\s+name="FramerateCap">)\d+(</int>)',
                        rf"\g<1>{fps}\g<2>",
                        txt,
                        count=1,
                    )
                    if count > 0:
                        xml_path.write_text(new_txt, encoding="utf-8")
                        wrote_xml = True
                        # Keep read-only while capped so Roblox cannot reset low FPS caps on launch
                        _set_readonly(xml_path, True)
                        updated.append(f"Roblox XML ({fps} FPS)")
                except Exception:
                    pass
                finally:
                    if not wrote_xml and was_ro:
                        _set_readonly(xml_path, True)

            # 2. Bootstrapper Modifications + direct active Versions ClientAppSettings.json
            for label, fpath in _bootstrapper_fflag_paths():
                existed = fpath.exists()
                was_ro = _is_readonly(fpath) if existed else False
                wrote_json = False
                try:
                    fpath.parent.mkdir(parents=True, exist_ok=True)
                    if existed:
                        _set_readonly(fpath, False)
                    data: Dict[str, Any] = {}
                    if existed:
                        loaded = json.loads(fpath.read_text(encoding="utf-8-sig"))
                        if isinstance(loaded, dict):
                            data = loaded
                    # Version ClientSettings prefers int; preserve str in Modifications if already str
                    if ":" in label:
                        data["DFIntTaskSchedulerTargetFps"] = fps
                    else:
                        data["DFIntTaskSchedulerTargetFps"] = str(fps)
                    fpath.write_text(json.dumps(data, indent=2), encoding="utf-8")
                    wrote_json = True
                    updated.append(f"{label} ({fps} FPS)")
                except Exception:
                    pass
                finally:
                    if existed and not wrote_json and was_ro:
                        _set_readonly(fpath, True)

            if updated:
                self._applied_fps = fps
            return updated

    def restore(self) -> List[str]:
        """Restore original FPS values and original read-only attributes from backup."""
        with self._lock:
            if not self.backup_path.exists():
                self._applied_fps = None
                return []

            restored: List[str] = []
            try:
                backup = json.loads(self.backup_path.read_text(encoding="utf-8-sig"))
            except Exception:
                return []

            # 1. Restore Roblox GlobalBasicSettings_13.xml + original read-only state
            xml_str = backup.get("xml_path")
            orig_cap = backup.get("xml_original_cap")
            was_ro = bool(backup.get("xml_was_readonly", False))
            if xml_str and orig_cap is not None:
                xml_path = Path(xml_str)
                if xml_path.exists():
                    try:
                        _set_readonly(xml_path, False)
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
                        _set_readonly(xml_path, was_ro)
                    except Exception:
                        pass

            # 2. Restore all ClientAppSettings.json targets
            for label, entry in (backup.get("fflags") or {}).items():
                fpath = Path(entry.get("path", ""))
                if not fpath.exists():
                    continue
                try:
                    _set_readonly(fpath, False)
                    if not entry.get("existed", True):
                        fpath.unlink(missing_ok=True)
                        # Remove empty ClientSettings dir we created
                        try:
                            if fpath.parent.name == "ClientSettings" and not any(fpath.parent.iterdir()):
                                fpath.parent.rmdir()
                        except Exception:
                            pass
                        restored.append(f"{label} (removed)")
                        continue
                    data = json.loads(fpath.read_text(encoding="utf-8-sig"))
                    if not isinstance(data, dict):
                        continue
                    if entry.get("had_key"):
                        data["DFIntTaskSchedulerTargetFps"] = entry.get("original_value")
                    else:
                        data.pop("DFIntTaskSchedulerTargetFps", None)
                    fpath.write_text(json.dumps(data, indent=2), encoding="utf-8")
                    if entry.get("was_readonly"):
                        _set_readonly(fpath, True)
                    restored.append(f"{label} ({entry.get('original_value', 'removed')})")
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
        try:
            os.startfile(GAME_URL)
            return True, f"Opened game page in browser (roblox:// unavailable: {exc})"
        except Exception as exc2:
            return False, f"Failed to launch Roblox: {exc2}"


def close_roblox_processes(wait_sec: float = 2.5) -> bool:
    """Close running RobloxPlayerBeta.exe processes cleanly before relaunching."""
    try:
        subprocess.run(
            ["taskkill", "/IM", "RobloxPlayerBeta.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        time.sleep(min(wait_sec, 1.5))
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
