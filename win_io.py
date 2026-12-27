"""Win32 screen capture, Roblox client-area lookup, DirectInput scan-code
keyboard input, Roblox-safe UI mouse clicks, and global hotkeys.

Designed for 64-bit Windows with multi-monitor and DPI-scaling support,
requiring no administrator privileges.
"""

from __future__ import annotations

import atexit
import ctypes
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import numpy as np
from PIL import ImageGrab

_IS_WINDOWS = sys.platform == "win32"
if _IS_WINDOWS:
    from ctypes import wintypes
else:  # pragma: no cover - allows importing backend for offline tests on Linux/macOS
    wintypes = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# DPI Awareness & Taskbar / Titlebar Helpers
# ---------------------------------------------------------------------------

_dpi_initialized = False


def init_dpi_awareness() -> None:
    """Use System DPI Awareness (1) so Tkinter layouts stay sharp while virtual
    desktop coordinates stay unified across multi-monitor setups."""
    global _dpi_initialized
    if _dpi_initialized:
        return
    _dpi_initialized = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def set_app_user_model_id(app_id: str = "pixel.zombie.arena.afk.macro") -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def set_window_dark_titlebar(tk_hwnd: int, dark: bool = True) -> None:
    """Match native Windows 10/11 window title bar to dark or light mode."""
    try:
        hwnd = ctypes.windll.user32.GetParent(tk_hwnd) or tk_hwnd
        val = ctypes.c_int(1 if dark else 0)
        dwmapi = ctypes.windll.dwmapi
        res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Win32 API Bindings
# ---------------------------------------------------------------------------

if _IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:  # pragma: no cover
    user32 = None  # type: ignore[assignment]
    gdi32 = None  # type: ignore[assignment]
    kernel32 = None  # type: ignore[assignment]

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

SRCCOPY = 0x00CC0020

SW_RESTORE = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SPI_GETWORKAREA = 0x0030

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Common Virtual Keys (for global hotkeys & MapVirtualKeyW)
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_V = 0x56
VK_X = 0x58
VK_SPACE = 0x20

# Hardware PS/2 Set-1 scan codes (DirectInput / Roblox reliable)
SCAN_CODES = {
    "q": 0x10,
    "e": 0x12,
    "r": 0x13,
    "t": 0x14,
    "f": 0x21,
    "x": 0x2D,
    "c": 0x2E,
    "v": 0x2F,
    "space": 0x39,
    "esc": 0x01,
}


if _IS_WINDOWS:
    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]


    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]


    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]


    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]


    class INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("union", _INPUT_UNION),
        ]


    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]


    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]


    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SystemParametersInfoW.argtypes = [
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    user32.SystemParametersInfoW.restype = wintypes.BOOL
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL


# ---------------------------------------------------------------------------
# Roblox Window Discovery
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RobloxWindowInfo:
    hwnd: int
    title: str
    client_rect: Tuple[int, int, int, int]  # (x, y, w, h) in virtual desktop coords
    is_focused: bool


_OWN_PID = os.getpid()


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _get_process_basename(hwnd: int) -> str:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == 0 or pid.value == _OWN_PID:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(hproc)


def _get_client_rect_screen(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    w = int(rect.right - rect.left)
    h = int(rect.bottom - rect.top)
    if w < 320 or h < 240:
        return None
    pt = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    return int(pt.x), int(pt.y), w, h


def _is_roblox_window(hwnd: int) -> Optional[Tuple[str, Tuple[int, int, int, int]]]:
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == _OWN_PID:
        return None
    title = _get_window_title(hwnd).strip()
    if not title:
        return None
    tlow = title.lower()
    is_match = False
    if "roblox" in tlow:
        proc = _get_process_basename(hwnd)
        if "robloxplayer" in proc or "windows10universal" in proc:
            is_match = True
        elif tlow == "roblox" and proc == "":
            # Fallback if OpenProcess cannot query an elevated Roblox process,
            # while still rejecting non-Roblox windows titled "Roblox" (e.g. File Explorer).
            is_match = True
    if not is_match:
        return None
    client = _get_client_rect_screen(hwnd)
    if client is None:
        return None
    return title, client


def find_roblox_window() -> Optional[RobloxWindowInfo]:
    """Locate the live Roblox player window and its exact screen client rect.

    Prefers the foreground window if it is Roblox; otherwise returns the largest
    visible non-minimized Roblox client window.
    """
    init_dpi_awareness()
    fg = int(user32.GetForegroundWindow() or 0)
    if fg:
        checked = _is_roblox_window(fg)
        if checked is not None:
            title, client = checked
            return RobloxWindowInfo(hwnd=fg, title=title, client_rect=client, is_focused=True)

    candidates: list[RobloxWindowInfo] = []

    @WNDENUMPROC
    def _cb(hwnd, _lparam):
        checked = _is_roblox_window(int(hwnd))
        if checked is not None:
            title, client = checked
            candidates.append(
                RobloxWindowInfo(
                    hwnd=int(hwnd),
                    title=title,
                    client_rect=client,
                    is_focused=(int(hwnd) == fg),
                )
            )
        return True

    user32.EnumWindows(_cb, 0)
    if not candidates:
        return None
    candidates.sort(key=lambda c: c.client_rect[2] * c.client_rect[3], reverse=True)
    return candidates[0]


def get_primary_work_area() -> Tuple[int, int, int, int]:
    """Return primary monitor working area (x, y, w, h) excluding taskbar."""
    init_dpi_awareness()
    rect = wintypes.RECT()
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (
            int(rect.left),
            int(rect.top),
            int(rect.right - rect.left),
            int(rect.bottom - rect.top),
        )
    return (0, 0, 1920, 1040)


def focus_roblox_window(hwnd: int) -> bool:
    """Bring the Roblox window to the foreground."""
    if not hwnd:
        return False
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        return bool(user32.SetForegroundWindow(hwnd))
    except Exception:
        return False


def resize_roblox_window(
    hwnd: int,
    target_client_w: int,
    target_client_h: int,
    pos_xy: Optional[Tuple[int, int]] = None,
) -> Optional[Tuple[int, int, int, int]]:
    """Resize Roblox to a compact 16:9 client viewport while preserving aspect ratio.

    Un-maximizes the window first if needed, accounts for titlebar/border chrome,
    and automatically widens to exact 16:9 if Roblox clamps minimum height.
    Returns the final screen client rect (x, y, w, h) or None on failure.
    """
    if not hwnd:
        return None
    init_dpi_awareness()

    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.15)

    wrect = wintypes.RECT()
    crect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(wrect)):
        return None
    if not user32.GetClientRect(hwnd, ctypes.byref(crect)):
        return None

    extra_w = int((wrect.right - wrect.left) - (crect.right - crect.left))
    extra_h = int((wrect.bottom - wrect.top) - (crect.bottom - crect.top))
    if not (0 <= extra_w <= 64):
        extra_w = 16
    if not (0 <= extra_h <= 96):
        extra_h = 39

    work_x, work_y, work_w, work_h = get_primary_work_area()
    req_w = min(int(target_client_w), max(640, work_w - extra_w - 16))
    req_h = min(int(target_client_h), max(360, work_h - extra_h - 16))

    if pos_xy is not None:
        wx, wy = int(pos_xy[0]), int(pos_xy[1])
    else:
        wx, wy = work_x + 12, work_y + 12

    user32.SetWindowPos(
        hwnd,
        0,
        wx,
        wy,
        req_w + extra_w,
        req_h + extra_h,
        SWP_NOZORDER | SWP_NOACTIVATE,
    )
    time.sleep(0.08)

    actual = _get_client_rect_screen(hwnd)
    if actual is None:
        return None

    # If Roblox enforced a larger minimum height/width, snap to exact 16:9 so UI proportions stay crisp
    _, _, act_w, act_h = actual
    expected_w_for_h = int(round(act_h * 16.0 / 9.0))
    if abs(act_w - expected_w_for_h) >= 16 and (expected_w_for_h + extra_w) <= work_w:
        user32.SetWindowPos(
            hwnd,
            0,
            wx,
            wy,
            expected_w_for_h + extra_w,
            act_h + extra_h,
            SWP_NOZORDER | SWP_NOACTIVATE,
        )
        time.sleep(0.06)
        actual = _get_client_rect_screen(hwnd) or actual

    return actual


# ---------------------------------------------------------------------------
# Fast Reusable Win32 BitBlt Screen Capturer
# ---------------------------------------------------------------------------

class RegionCapturer:
    """Zero-allocation Win32 BitBlt screen capturer returning BGR uint8 arrays."""

    def __init__(self) -> None:
        init_dpi_awareness()
        self._lock = threading.Lock()
        self._w = 0
        self._h = 0
        self._hdc_screen: Optional[int] = None
        self._hdc_mem: Optional[int] = None
        self._hbmp: Optional[int] = None
        self._old_obj: Optional[int] = None
        self._bits = ctypes.c_void_p()

    def _ensure_surface(self, w: int, h: int) -> bool:
        if self._hbmp and self._w == w and self._h == h:
            return True
        self._release_surface()

        hdc_screen = user32.GetDC(0)
        if not hdc_screen:
            return False
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            user32.ReleaseDC(0, hdc_screen)
            return False

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(
            hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0
        )
        if not hbmp or not bits.value:
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(0, hdc_screen)
            return False

        old_obj = gdi32.SelectObject(hdc_mem, hbmp)
        self._hdc_screen = hdc_screen
        self._hdc_mem = hdc_mem
        self._hbmp = hbmp
        self._old_obj = old_obj
        self._bits = bits
        self._w = w
        self._h = h
        return True

    def _release_surface(self) -> None:
        if self._hdc_mem and self._old_obj:
            gdi32.SelectObject(self._hdc_mem, self._old_obj)
        if self._hbmp:
            gdi32.DeleteObject(self._hbmp)
        if self._hdc_mem:
            gdi32.DeleteDC(self._hdc_mem)
        if self._hdc_screen:
            user32.ReleaseDC(0, self._hdc_screen)
        self._hdc_screen = None
        self._hdc_mem = None
        self._hbmp = None
        self._old_obj = None
        self._bits = ctypes.c_void_p()
        self._w = 0
        self._h = 0

    def grab(self, rect: Tuple[int, int, int, int]) -> Optional[np.ndarray]:
        x, y, w, h = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
        if w <= 0 or h <= 0:
            return None

        with self._lock:
            if self._ensure_surface(w, h):
                ok = gdi32.BitBlt(
                    self._hdc_mem, 0, 0, w, h, self._hdc_screen, x, y, SRCCOPY
                )
                if ok and self._bits.value:
                    raw = (ctypes.c_ubyte * (w * h * 4)).from_address(self._bits.value)
                    bgra = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4))
                    return bgra[:, :, :3].copy()
                self._release_surface()

        try:
            pil_img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
            rgb = np.asarray(pil_img, dtype=np.uint8)
            return rgb[:, :, ::-1].copy()
        except Exception:
            return None

    def close(self) -> None:
        with self._lock:
            self._release_surface()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# DirectInput Scan-Code Keyboard & Roblox-Safe Mouse Clicker
# ---------------------------------------------------------------------------

class KeySender:
    """Thread-safe hardware scan-code keyboard sender for Roblox."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held_scans: set[int] = set()
        atexit.register(self.release_all)

    def _resolve_scan(self, key: str) -> int:
        k = key.lower()
        if k in SCAN_CODES:
            return SCAN_CODES[k]
        if len(k) == 1:
            vk = ord(k.upper())
            scan = int(user32.MapVirtualKeyW(vk, 0))
            if scan:
                return scan
        raise ValueError(f"Unsupported key: {key!r}")

    def _send_scan(self, scan: int, key_up: bool) -> None:
        flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if key_up else 0)
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.union.ki = KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def tap(self, key: str, hold_sec: float = 0.08) -> None:
        scan = self._resolve_scan(key)
        with self._lock:
            self._send_scan(scan, key_up=False)
            self._held_scans.add(scan)
        time.sleep(max(0.03, hold_sec))
        with self._lock:
            self._send_scan(scan, key_up=True)
            self._held_scans.discard(scan)

    def release_all(self) -> None:
        with self._lock:
            for scan in list(self._held_scans):
                try:
                    self._send_scan(scan, key_up=True)
                except Exception:
                    pass
            self._held_scans.clear()


class MouseClicker:
    """Roblox-safe Win32 mouse clicker with hover nudge and optional cursor parking.

    Roblox's GuiButton hit-testing often ignores clicks immediately after
    SetCursorPos unless a small relative WM_MOUSEMOVE / SendInput nudge wakes
    up the hover state first.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._is_down = False
        atexit.register(self.force_release)

    def _send_mouse(self, flags: int, dx: int = 0, dy: int = 0) -> None:
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.union.mi = MOUSEINPUT(
            dx=dx, dy=dy, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0
        )
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def click_at(
        self,
        x: int,
        y: int,
        hold_sec: float = 0.09,
        hover_sec: float = 0.04,
        park_xy: Optional[Tuple[int, int]] = None,
    ) -> None:
        with self._lock:
            user32.SetCursorPos(int(x), int(y))
            # Wake up Roblox GuiButton hover detection
            self._send_mouse(MOUSEEVENTF_MOVE, dx=2, dy=0)
            time.sleep(0.012)
            self._send_mouse(MOUSEEVENTF_MOVE, dx=-2, dy=0)
            time.sleep(max(0.015, hover_sec))

            self._send_mouse(MOUSEEVENTF_LEFTDOWN)
            self._is_down = True
            time.sleep(max(0.03, hold_sec))
            self._send_mouse(MOUSEEVENTF_LEFTUP)
            self._is_down = False

            if park_xy is not None:
                time.sleep(0.02)
                user32.SetCursorPos(int(park_xy[0]), int(park_xy[1]))

    def force_release(self) -> None:
        with self._lock:
            if self._is_down:
                try:
                    self._send_mouse(MOUSEEVENTF_LEFTUP)
                except Exception:
                    pass
                self._is_down = False


# ---------------------------------------------------------------------------
# Global Hotkey Watcher (No Admin Privileges Needed)
# ---------------------------------------------------------------------------

class HotkeyWatcher:
    """Polls Win32 GetAsyncKeyState for rising edges on registered virtual keys."""

    def __init__(self, bindings: dict[int, Callable[[], None]], poll_hz: float = 35.0) -> None:
        self._bindings = dict(bindings)
        self._interval = 1.0 / poll_hz
        self._prev_down = {vk: False for vk in self._bindings}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="HotkeyWatcher")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.25)

    def _run(self) -> None:
        while not self._stop.is_set():
            for vk, callback in self._bindings.items():
                down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                if down and not self._prev_down[vk]:
                    try:
                        callback()
                    except Exception:
                        pass
                self._prev_down[vk] = down
            time.sleep(self._interval)
