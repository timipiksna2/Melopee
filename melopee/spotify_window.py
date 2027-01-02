"""What is Spotify playing on this PC? Read from its window title: free, and works without the Web API.

While a song plays the title is "Artist - Song"; paused, it is "Spotify", "Spotify Premium" or "Spotify Free".
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes as wt

_user32 = ctypes.WinDLL("user32")
_kernel32 = ctypes.WinDLL("kernel32")
_ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_user32.EnumWindows.argtypes = [_ENUM, wt.LPARAM]
_user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
_QUERY_LIMITED = 0x1000


def _exe(hwnd) -> str:
    pid = wt.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = _kernel32.OpenProcess(_QUERY_LIMITED, False, pid.value)
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        ok = _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        _kernel32.CloseHandle(h)


def state_from_title(title: str) -> bool | None:
    if title in ("Spotify", "Spotify Premium", "Spotify Free"):
        return False
    return True if " - " in title else None


def _find(wanted) -> str | None:
    """The title of the first of Spotify's windows whose title is wanted. Hidden ones count: it may be in the tray."""
    found: list[str] = []

    def check(hwnd, _):
        cls = ctypes.create_unicode_buffer(64)
        _user32.GetClassNameW(hwnd, cls, 64)
        if cls.value.startswith("Chrome_WidgetWin"):
            title = ctypes.create_unicode_buffer(512)
            _user32.GetWindowTextW(hwnd, title, 512)
            if wanted(title.value) and _exe(hwnd) == "spotify.exe":
                found.append(title.value)
                return False
        return True

    _user32.EnumWindows(_ENUM(check), 0)
    return found[0] if found else None


def read_title() -> str | None:
    """Spotify's window title, or None when it tells nothing (Spotify isn't running here, an ad)."""
    return _find(lambda title: state_from_title(title) is not None)


def is_open() -> bool:
    """Whether Spotify's program runs on this PC, whatever its window says."""
    return _find(lambda title: True) is not None


def is_playing() -> bool | None:
    """True / False, or None when it can't be told."""
    return state_from_title(read_title() or "")
