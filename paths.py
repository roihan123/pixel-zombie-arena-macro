"""Portable path helpers supporting both Python source and PyInstaller --onefile."""

from __future__ import annotations

from pathlib import Path
import sys


def resource_dir() -> Path:
    """Directory containing bundled read-only assets (templates, icons)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


def app_data_dir() -> Path:
    """Writable directory next to the .exe (when frozen) or source folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent
