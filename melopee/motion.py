"""Smooth motion: pages that slide, fades and springs. Plain Windows drawing, no extra packages.

Tk redraws a page widget by widget, so a page that is moved while it appears looks broken. Here
nothing in the window moves at all: a picture of the old page and one of the new page slide in a
layer above it, drawn by a thread of its own at the screen's refresh rate, while the window
underneath already shows (and reacts as) the new page. If any of it fails, the page simply changes.
"""

from __future__ import annotations

import ctypes
import io
import logging
import math
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes as wt

from PIL import Image

log = logging.getLogger(__name__)

PUSH_SPEED = 17.0  # springs: higher = quicker (1/s); a page is ~99 % there after 6.6 / speed seconds
FADE_S = 0.18
FLOW_S = 0.26
GAP = 28           # px (logical) between two pages that slide past
EDGE = 18          # px (logical) at the sides where a sliding page fades out; pages have nothing there

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")
dwmapi = ctypes.WinDLL("dwmapi")

for _dll, _name, _res, _args in (
        (gdi32, "CreateCompatibleDC", wt.HDC, [wt.HDC]),
        (gdi32, "CreateDIBSection", wt.HBITMAP, [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.c_void_p, wt.HANDLE,
                                                 wt.DWORD]),
        (gdi32, "SelectObject", wt.HGDIOBJ, [wt.HDC, wt.HGDIOBJ]),
        (gdi32, "DeleteObject", wt.BOOL, [wt.HGDIOBJ]),
        (gdi32, "DeleteDC", wt.BOOL, [wt.HDC]),
        (gdi32, "BitBlt", wt.BOOL, [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC,
                                    ctypes.c_int, ctypes.c_int, wt.DWORD]),
        (gdi32, "GdiAlphaBlend", wt.BOOL, [wt.HDC] + [ctypes.c_int] * 4 + [wt.HDC] + [ctypes.c_int] * 4 + [wt.DWORD]),
        (gdi32, "CreateFontW", wt.HFONT, [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]),
        (gdi32, "SetTextColor", wt.DWORD, [wt.HDC, wt.DWORD]),
        (gdi32, "SetBkMode", ctypes.c_int, [wt.HDC, ctypes.c_int]),
        (gdi32, "GetTextExtentPoint32W", wt.BOOL, [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.c_void_p]),
        (gdi32, "GdiFlush", wt.BOOL, []),
        (user32, "DrawTextW", ctypes.c_int, [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.c_void_p, wt.UINT]),
        (gdi32, "GetDeviceCaps", ctypes.c_int, [wt.HDC, ctypes.c_int]),
        (user32, "GetWindowDC", wt.HDC, [wt.HWND]),
        (user32, "ReleaseDC", ctypes.c_int, [wt.HWND, wt.HDC]),
        (user32, "GetWindowRect", wt.BOOL, [wt.HWND, ctypes.c_void_p]),
        (user32, "GetAncestor", wt.HWND, [wt.HWND, wt.UINT]),
        (user32, "IsWindowVisible", wt.BOOL, [wt.HWND]),
        (gdi32, "GetGlyphIndicesW", wt.DWORD, [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.WORD), wt.DWORD]),
        (user32, "GetWindowLongW", wt.LONG, [wt.HWND, ctypes.c_int]),
        (user32, "SetWindowLongW", wt.LONG, [wt.HWND, ctypes.c_int, wt.LONG]),
        (user32, "IsIconic", wt.BOOL, [wt.HWND]),
        (user32, "RedrawWindow", wt.BOOL, [wt.HWND, ctypes.c_void_p, wt.HRGN, wt.UINT]),
        (user32, "ShowWindowAsync", wt.BOOL, [wt.HWND, ctypes.c_int]),
        (user32, "DestroyWindow", wt.BOOL, [wt.HWND]),
        (user32, "CreateWindowExW", wt.HWND, [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD] + [ctypes.c_int] * 4
                                             + [wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]),
        (user32, "UpdateLayeredWindow", wt.BOOL, [wt.HWND, wt.HDC, ctypes.c_void_p, ctypes.c_void_p, wt.HDC,
                                                  ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD]),
        (dwmapi, "DwmSetWindowAttribute", ctypes.c_long, [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]),
        (user32, "MonitorFromWindow", wt.HANDLE, [wt.HWND, wt.DWORD]),
        (user32, "MonitorFromPoint", wt.HANDLE, [wt.POINT, wt.DWORD]),
        (user32, "GetSystemMetrics", ctypes.c_int, [ctypes.c_int]),
        (user32, "ScreenToClient", wt.BOOL, [wt.HWND, ctypes.POINTER(wt.POINT)]),
        (user32, "MapWindowPoints", ctypes.c_int, [wt.HWND, wt.HWND, ctypes.POINTER(wt.POINT), wt.UINT]),
        (user32, "ChildWindowFromPointEx", wt.HWND, [wt.HWND, wt.POINT, wt.UINT]),
        (user32, "GetAsyncKeyState", ctypes.c_short, [ctypes.c_int]),
        (user32, "CreateIconFromResourceEx", wt.HICON, [ctypes.c_char_p, wt.DWORD, wt.BOOL, wt.DWORD, ctypes.c_int,
                                                        ctypes.c_int, wt.UINT]),
        (user32, "GetMonitorInfoW", wt.BOOL, [wt.HANDLE, ctypes.c_void_p]),
        (user32, "SystemParametersInfoW", wt.BOOL, [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT])):
    _f = getattr(_dll, _name)
    _f.restype, _f.argtypes = _res, _args

SRCCOPY = 0x00CC0020


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class _Blend(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                ("format", ctypes.c_ubyte)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def animations_on() -> bool:
    """Windows Settings > Accessibility > Visual effects > Animation effects."""
    on = wt.BOOL(True)
    user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(on.value)


def fine_timer(on: bool) -> None:
    """Windows lets a program wait in steps of 15.6 ms, which limits Tk to 64 pictures a second at best
    (often 32). While something moves the app asks for 1 ms. Every True needs its False."""
    (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)


def fine_timer_for(widget, seconds: float) -> None:
    fine_timer(True)
    widget.winfo_toplevel().after(round(seconds * 1000) + 50, fine_timer, False)


@contextmanager
def unseen(win):
    """Windows treats the window as shown but keeps it off the screen meanwhile ("cloaked"), so that it can
    be drawn first. Otherwise a reopened window is white until Tk has drawn everything (0.3 s)."""
    hwnd = user32.GetAncestor(win.winfo_id(), 2)

    def cloak(on: int) -> None:
        dwmapi.DwmSetWindowAttribute(hwnd, 13, ctypes.byref(ctypes.c_int(on)), 4)

    cloak(1)
    try:
        yield
    finally:
        cloak(0)  # whatever happened, never leave it invisible


def paint(area) -> None:
    """Has Tk draw everything in `area` now (without running timers)."""
    import _tkinter

    tk = area.tk
    for _ in range(4):
        area.update_idletasks()
        user32.RedrawWindow(area.winfo_id(), None, None, 0x100 | 0x80)  # what waits to be painted, with children
        busy = False
        while tk.dooneevent(_tkinter.WINDOW_EVENTS | _tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT):
            busy = True
        if not busy:
            break


def repaint(win) -> None:
    """Has the whole window drawn again, also what Windows takes for drawn (~70 ms with the Guide open)."""
    user32.RedrawWindow(user32.GetAncestor(win.winfo_id(), 2), None, None, 0x1 | 0x80 | 0x400)  # with children and frame


def soft_corners(win, border: str) -> bool:
    """Windows 11: rounded corners, a thin outline and a shadow for a window without a title bar."""
    r, g, b = (int(border[i:i + 2], 16) for i in (1, 3, 5))
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    # DWMWA_WINDOW_CORNER_PREFERENCE, DWMWA_BORDER_COLOR
    return all(dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(ctypes.c_uint(value)), 4) == 0
               for attr, value in ((33, 2), (34, r | g << 8 | b << 16)))


def never_active(win) -> None:
    """The window doesn't take the focus when it is clicked, like the menus of Windows itself."""
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x08000000)  # WS_EX_NOACTIVATE


def frame_time(hwnd: int) -> float:
    """Seconds between two pictures on the screen (60 to 240 a second)."""
    dc = user32.GetWindowDC(hwnd)
    rate = gdi32.GetDeviceCaps(dc, 116)  # VREFRESH; 0 or 1 = unknown
    user32.ReleaseDC(hwnd, dc)
    return 1 / min(240, max(60, rate))


def work_area(hwnd: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the screen a window is on, without the taskbar."""
    info = _MonitorInfo(ctypes.sizeof(_MonitorInfo))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))  # the nearest one
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def screen_at(x: int, y: int) -> tuple[tuple[int, int, int, int], float] | None:
    """(work area, scale) of the screen with this point, or None."""
    monitor = user32.MonitorFromPoint(wt.POINT(x, y), 0)
    if not monitor:
        return None
    info = _MonitorInfo(ctypes.sizeof(_MonitorInfo))
    user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    r, dx, dy = info.rcWork, wt.UINT(), wt.UINT()
    ctypes.windll.shcore.GetDpiForMonitor(wt.HMONITOR(monitor), 0, ctypes.byref(dx), ctypes.byref(dy))
    return (r.left, r.top, r.right, r.bottom), (dx.value or 96) / 96


def on_a_screen(x: int, y: int) -> bool:
    return bool(user32.MonitorFromPoint(wt.POINT(x, y), 0))


def screens() -> tuple[int, ...]:
    """Changes when a screen is switched on or off: where they all are together, and how many."""
    return tuple(user32.GetSystemMetrics(which) for which in range(76, 81))


def parts_at(win, x: int, y: int) -> list[int] | None:
    """The handles of the window's parts at this place of the screen, each in the one before. Unlike Tk's
    winfo_containing it isn't stopped by another program's window in front. None if it can't be told."""
    at, p = win.winfo_id(), wt.POINT(x, y)
    if not user32.ScreenToClient(at, ctypes.byref(p)):
        return None
    parts = [at]
    while True:
        part = user32.ChildWindowFromPointEx(at, p, 1)  # the foremost that isn't hidden
        if not part or part == at:
            return parts
        user32.MapWindowPoints(at, part, ctypes.byref(p), 1)
        parts.append(part)
        at = part


def mouse_down() -> bool:
    """Anywhere, so also while a window is dragged by its title bar."""
    return any(user32.GetAsyncKeyState(button) < 0 for button in (1, 2))


def icon_handle(img: Image.Image) -> int:
    """A Windows icon from a picture, without a file in between."""
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    data = buf.getvalue()
    return user32.CreateIconFromResourceEx(data, len(data), True, 0x00030000, img.width, img.height, 0) or 0


def spring(x: float, v: float, to: float, speed: float, dt: float) -> tuple[float, float]:
    """One step of a spring that arrives without overshooting: (position, velocity) after dt seconds.
    Exact for any dt, and a new target halfway keeps the speed, so it never jerks."""
    d = x - to
    b = v + speed * d
    e = math.exp(-speed * dt)
    return to + (d + b * dt) * e, (b - speed * (d + b * dt)) * e


class Surface:
    """A picture in memory that Windows can draw on (32 bits per pixel, top row first)."""

    def __init__(self, w: int, h: int) -> None:
        self.w, self.h = w, h
        head = _BitmapInfo(ctypes.sizeof(_BitmapInfo), w, -h, 1, 32)
        bits = ctypes.c_void_p()
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not self.bmp:
            gdi32.DeleteDC(self.dc)
            raise OSError(f"no memory for a {w} x {h} picture")
        self.bits = bits.value
        self._old = gdi32.SelectObject(self.dc, self.bmp)

    def close(self) -> None:
        if self.dc:
            gdi32.SelectObject(self.dc, self._old)
            gdi32.DeleteObject(self.bmp)
            gdi32.DeleteDC(self.dc)
            self.dc = None

    __del__ = close

    def put(self, img: Image.Image) -> None:
        data = img.convert("RGBA").tobytes("raw", "BGRA")
        ctypes.memmove(self.bits, data, len(data))

    def image(self) -> Image.Image:
        gdi32.GdiFlush()
        return Image.frombytes("RGB", (self.w, self.h), ctypes.string_at(self.bits, self.w * self.h * 4), "raw", "BGRX")

    def draw(self, src: "Surface", x: int, y: int = 0) -> None:
        gdi32.BitBlt(self.dc, x, y, src.w, src.h, src.dc, 0, 0, SRCCOPY)


class TextPen:
    """Text drawn by Windows itself, so it looks exactly like the text Tk draws."""

    def __init__(self, family: str, px: int, bold: bool) -> None:
        # Segoe UI has Cyrillic, Greek and Arabic, Yu Gothic UI Japanese. For what a font lacks Windows would
        # pick one itself, often a coarse old one.
        self.fonts = [gdi32.CreateFontW(-px, 0, 0, 0, 700 if bold else 400, 0, 0, 0, 1, 0, 0, 0, 0, name)
                      for name in (family, "Segoe UI", "Yu Gothic UI")]
        self.font = self.fonts[0]

    def close(self) -> None:
        while self.fonts:
            gdi32.DeleteObject(self.fonts.pop())

    def _choose(self, dc, text: str) -> None:
        """Selects the first font with every letter of the text, or Segoe UI if none has."""
        n = len(text.encode("utf-16-le", "surrogatepass")) // 2  # some names end in half an emoji
        found = (wt.WORD * max(1, n))()
        for font in self.fonts:
            gdi32.SelectObject(dc, font)
            gdi32.GetGlyphIndicesW(dc, text, n, found, 1)  # GGI_MARK_NONEXISTING_GLYPHS
            if 0xFFFF not in found[:n]:
                return
        gdi32.SelectObject(dc, self.fonts[1])

    __del__ = close

    def width(self, text: str) -> int:
        dc, size = gdi32.CreateCompatibleDC(None), wt.SIZE()
        old = gdi32.SelectObject(dc, self.font)
        gdi32.GetTextExtentPoint32W(dc, text, len(text), ctypes.byref(size))
        gdi32.SelectObject(dc, old)
        gdi32.DeleteDC(dc)
        return size.cx

    def write(self, img: Image.Image, labels, color: str, centred: bool = True) -> Image.Image:
        """img with each (text, left, right[, top, bottom]) of labels in the middle of that box, or at its left."""
        s = Surface(*img.size)
        s.put(img)
        old = gdi32.SelectObject(s.dc, self.font)
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        gdi32.SetTextColor(s.dc, r | g << 8 | b << 16)
        gdi32.SetBkMode(s.dc, 1)  # transparent
        for text, x0, x1, *rows in labels:
            y0, y1 = rows or (0, s.h)
            box = wt.RECT(round(x0), y0, round(x1), y1)
            self._choose(s.dc, text)
            user32.DrawTextW(s.dc, text, -1, ctypes.byref(box), int(centred) | 0x4 | 0x20 | 0x100 | 0x800)  # one line
        out = s.image()
        gdi32.SelectObject(s.dc, old)
        s.close()
        return out


class Stage:
    """The layer above the window in which pages slide and fade."""

    def __init__(self, root) -> None:
        self.root = root
        self.hwnd = None
        self._run: _Run | None = None
        self._busy = False

    # ---- for the window ----

    def push(self, area, change, side: int, scale: float, back: str) -> None:
        """change() shows another page in `area`; it slides in from the right (side 1) or left (-1)."""
        self._play(area, change, lambda old, new: _Push(self, area, old, new, side, scale, back))

    def flow(self, area, change, side: int, scale: float, back: str, slots, below=None) -> None:
        """change() alters what `area` shows: in the slots (widgets, or pairs: from this one to that one) the
        old content slides out and the new in, and everything else blends over."""
        self._play(area, change, lambda old, new: _Flow(self, area, old, new, side, scale, back, slots, below), below)

    def fade(self, area, change, below=None, above=None) -> None:
        """change() alters what `area` shows, and the old look fades out over it. below / above: only the
        part under or over these widgets."""
        self._play(area, change, lambda old, new: _Fade(self, area, old), below, above, picture_new=False)

    def moving(self) -> bool:
        return self._run is not None and self._run.alive()

    def stop(self) -> None:
        run, self._run = self._run, None
        if run:
            run.stop()

    def end(self, inside) -> None:
        """No animation in this widget any more: it is about to move, and the layer isn't cut off at its edges."""
        if self._run and f"{self._run.area}.".startswith(f"{inside}."):
            self.stop()
            self.hide()

    # ---- inside ----

    def _play(self, area, change, make, below=None, above=None, picture_new=True) -> None:
        # not while the window is still opening: a picture of what isn't drawn yet would stay as a hole
        if self._busy or not area.winfo_viewable() or not self._can_show():
            change()
            return
        self._busy = True  # drawing the new page handles waiting clicks, which can end up here again
        try:
            top = below.winfo_rooty() + below.winfo_height() - area.winfo_rooty() if below is not None else 0
            cut = area.winfo_rooty() + area.winfo_height() - above.winfo_rooty() if above is not None else 0
            old = None
            try:
                old = self._cover(area, top, cut)
            except Exception:  # noqa: BLE001
                log.warning("page animation failed", exc_info=True)
            change()  # whatever happened to the picture, the page must change
            if old is None:
                self.hide()
                return
            paint(area)
            run = make(old, self._grab(area, top, cut) if picture_new else None)
            run.top, run.cut = top, cut
            self._run = run
            run.start()
        except Exception:
            self.stop()
            self.hide()
            raise
        finally:
            self._busy = False

    def _can_show(self) -> bool:
        top = user32.GetAncestor(self.root.winfo_id(), 2)
        if not user32.IsWindowVisible(top) or user32.IsIconic(top) or not animations_on():
            return False
        if self.hwnd is None:  # click-through, never activated, not in the taskbar; always above the window
            self.hwnd = user32.CreateWindowExW(0x80000 | 0x20 | 0x08000000 | 0x80, "Static", None, 0x80000000,
                                               0, 0, 1, 1, top, None, None, None)
        return bool(self.hwnd)

    def _cover(self, area, top: int, cut: int) -> Surface:
        """Shows the page as it looks now in the layer, and returns the picture."""
        run, self._run, mixed = self._run, None, None
        if run:
            run.stop()
            if run.area is area and run.frame is not None and run.size() == (run.frame.w, run.frame.h):
                # still sliding: go on from what is on the screen
                if (run.top, run.cut) == (top, cut):
                    self.show(run.frame, *run.place())
                    return run.frame
                mixed = self._grab(area, top, cut)  # another part of the page this time
                mixed.draw(run.frame, 0, run.top - top)
        old = mixed or self._grab(area, top, cut)
        x, y = self._pos(area)
        self.show(old, x, y + top)
        return old

    @staticmethod
    def _rect(hwnd: int) -> wt.RECT:
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        return r

    def _pos(self, area) -> tuple[int, int]:
        r = self._rect(area.winfo_id())
        return r.left, r.top

    def _grab(self, area, top: int, cut: int) -> Surface:
        """A picture of what the window shows there (other windows in front of it don't matter)."""
        win = user32.GetAncestor(area.winfo_id(), 2)
        r, w = self._rect(area.winfo_id()), self._rect(win)
        s = Surface(r.right - r.left, r.bottom - r.top - top - cut)
        dc = user32.GetWindowDC(win)
        gdi32.BitBlt(s.dc, 0, 0, s.w, s.h, dc, r.left - w.left, r.top - w.top + top, SRCCOPY)
        user32.ReleaseDC(win, dc)
        gdi32.GdiFlush()
        return s

    def show(self, s: Surface, x: int, y: int, alpha: int = 255) -> None:
        pos, size, zero = wt.POINT(x, y), wt.SIZE(s.w, s.h), wt.POINT(0, 0)
        blend = _Blend(0, 0, alpha, 0)
        user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(pos), ctypes.byref(size), s.dc, ctypes.byref(zero), 0,
                                   ctypes.byref(blend), 2)
        if not user32.IsWindowVisible(self.hwnd):
            user32.ShowWindowAsync(self.hwnd, 4)  # without activating it

    def hide(self) -> None:
        if self.hwnd:
            user32.ShowWindowAsync(self.hwnd, 0)


class _Run:
    """One animation, on its own thread."""

    top = cut = 0  # px of the area left out at the top and bottom
    frame: Surface | None = None

    def __init__(self, stage: Stage, area) -> None:
        self.stage, self.area = stage, area
        self.hwnd = area.winfo_id()
        self.win = user32.GetAncestor(self.hwnd, 2)
        self.steps = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._main, name="motion", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def alive(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(0.2)

    def place(self) -> tuple[int, int]:  # follows the window when it is moved meanwhile
        r = Stage._rect(self.hwnd)
        return r.left, r.top + self.top

    def size(self) -> tuple[int, int]:
        r = Stage._rect(self.hwnd)
        return r.right - r.left, r.bottom - r.top - self.top - self.cut

    def _main(self) -> None:
        try:
            last = time.perf_counter()
            every = frame_time(self.win)
            while not self._stop.is_set() and user32.IsWindowVisible(self.win) and not user32.IsIconic(self.win):
                now = time.perf_counter()
                if not self.step(now - last):
                    break
                last = now
                self.steps += 1
                time.sleep(max(0.001, now + every - time.perf_counter()))
        except Exception:  # noqa: BLE001
            log.warning("page animation stopped", exc_info=True)
        if not self._stop.is_set():  # when stopped, the next animation takes over the layer as it is
            self.stage.hide()

    def step(self, dt: float) -> bool:
        raise NotImplementedError


class _Slide:
    """One picture slides out while another slides in, with a gap between them and soft edges at the sides."""

    def __init__(self, old: Surface, new: Surface, side: int, scale: float, back: str) -> None:
        self.old, self.new, self.side = old, new, side
        self.dist = float(new.w + round(GAP * scale))
        self.left, self.speed = self.dist, 0.0  # how far the new one still has to go
        self.frame = Surface(new.w, new.h)
        self.empty = Surface(new.w, new.h)
        self.empty.put(Image.new("RGB", (new.w, new.h), back))
        edge = max(1, round(EDGE * scale))
        rgb = [int(back[i:i + 2], 16) for i in (1, 3, 5)]
        self.edges = []
        for flip in (False, True):
            strip = Image.new("RGBA", (edge, 1))
            for x in range(edge):
                a = 1 - (x + 0.5) / edge
                a = a * a * (3 - 2 * a)
                strip.putpixel((edge - 1 - x if flip else x, 0), (*(round(c * a) for c in rgb), round(255 * a)))
            s = Surface(edge, 1)
            s.put(strip)
            self.edges.append((s, new.w - edge if flip else 0))

    def step(self, dt: float) -> bool:
        """Draws the next picture; False: it has arrived."""
        self.left, self.speed = spring(self.left, self.speed, 0.0, PUSH_SPEED, dt)
        f = self.frame
        if self.left < 0.5:
            f.draw(self.new, 0)
            return False
        x = round(self.left)
        f.draw(self.empty, 0)
        f.draw(self.new, x * self.side)
        f.draw(self.old, (x - round(self.dist)) * self.side)
        blend = ctypes.c_uint.from_buffer_copy(_Blend(0, 0, 255, 1)).value
        for s, at in self.edges:
            gdi32.GdiAlphaBlend(f.dc, at, 0, s.w, f.h, s.dc, 0, 0, s.w, 1, blend)
        return True


class _Push(_Run):
    def __init__(self, stage, area, old: Surface, new: Surface, side: int, scale: float, back: str) -> None:
        super().__init__(stage, area)
        self.slide = _Slide(old, new, side, scale, back)
        self.frame = self.slide.frame

    def step(self, dt: float) -> bool:
        if not self.slide.step(dt):
            return False
        gdi32.GdiFlush()
        self.stage.show(self.frame, *self.place())
        return True


class _Flow(_Run):
    def __init__(self, stage, area, old: Surface, new: Surface, side: int, scale: float, back: str, slots,
                 below) -> None:
        super().__init__(stage, area)
        self.old, self.new, self.t = old, new, 0.0
        self.frame = Surface(new.w, new.h)
        at = Stage._rect(self.hwnd)
        y = below.winfo_rooty() + below.winfo_height() if below is not None else at.top
        self.slides = []
        for slot in slots:
            first, last = slot if isinstance(slot, tuple) else (slot, slot)
            a, b = Stage._rect(first.winfo_id()), Stage._rect(last.winfo_id())
            box = min(a.left, b.left) - at.left, a.top - y, max(a.right, b.right) - at.left, b.bottom - y
            self.slides.append((_Slide(self._cut(old, box), self._cut(new, box), side, scale, back), box[0], box[1]))

    @staticmethod
    def _cut(s: Surface, box) -> Surface:
        part = Surface(box[2] - box[0], box[3] - box[1])
        gdi32.BitBlt(part.dc, 0, 0, part.w, part.h, s.dc, box[0], box[1], SRCCOPY)
        return part

    def step(self, dt: float) -> bool:
        self.t = min(1.0, self.t + dt / FLOW_S)
        f, a = self.frame, 1 - self.t
        f.draw(self.new, 0)
        if a:
            blend = ctypes.c_uint.from_buffer_copy(_Blend(0, 0, round(255 * a * a * (3 - 2 * a)), 0)).value
            gdi32.GdiAlphaBlend(f.dc, 0, 0, f.w, f.h, self.old.dc, 0, 0, f.w, f.h, blend)
        more = a > 0
        for slide, x, y in self.slides:
            more = slide.step(dt) or more
            f.draw(slide.frame, x, y)
        gdi32.GdiFlush()
        if more:
            self.stage.show(f, *self.place())
        return more


class _Fade(_Run):
    def __init__(self, stage, area, old: Surface) -> None:
        super().__init__(stage, area)
        self.old, self.t = old, 0.0

    def step(self, dt: float) -> bool:
        self.t += dt / FADE_S
        if self.t >= 1:
            return False
        a = 1 - self.t
        self.stage.show(self.old, *self.place(), alpha=round(255 * a * a * (3 - 2 * a)))
        return True
