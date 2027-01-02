"""What the app's window asks Windows for: the PC's screens with their scales, and text drawn by Windows itself. With
this the real window can be built in a test, also on Linux and on a screen that nobody sees."""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont

from melopee import gui, motion

FONTS = Path(gui.__file__).parent / "assets" / "fonts"


class Screen(NamedTuple):
    left: int
    top: int
    width: int
    height: int
    scale: float = 1.0

    @property
    def area(self) -> tuple[int, int, int, int]:
        """Without the taskbar, which is 48 px high in Windows 11."""
        return self.left, self.top, self.left + self.width, self.top + self.height - round(48 * self.scale)

    def has(self, x: int, y: int) -> bool:
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height

    def away(self, x: int, y: int) -> int:
        return (max(self.left - x, 0, x - self.left - self.width + 1)
                + max(self.top - y, 0, y - self.top - self.height + 1))


class Desktop:
    """The first of the screens is the main one: new windows start there."""

    def __init__(self, *screens: Screen) -> None:
        self.screens = list(screens)
        self.animations = False

    def at(self, x: int, y: int) -> Screen | None:
        return next((s for s in self.screens if s.has(x, y)), None)

    def of(self, win: tk.Misc) -> Screen:
        """The one the window is on, or the nearest."""
        win = win.winfo_toplevel()
        x, y = win.winfo_rootx() + win.winfo_width() // 2, win.winfo_rooty() + win.winfo_height() // 2
        return min(self.screens, key=lambda s: s.away(x, y))

    def install(self, monkeypatch) -> None:
        def window(hwnd) -> tk.Misc:
            root = tk._get_default_root()
            tops = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
            return next((w for w in tops if hwnd in (w.winfo_id(), int(w.wm_frame(), 16))), root)

        def screen_at(x: int, y: int):
            s = self.at(x, y)
            return (s.area, s.scale) if s else None

        monkeypatch.setattr(motion, "work_area", lambda hwnd: self.of(window(hwnd)).area)
        monkeypatch.setattr(motion, "screen_at", screen_at)
        monkeypatch.setattr(motion, "on_a_screen", lambda x, y: self.at(x, y) is not None)
        monkeypatch.setattr(motion, "animations_on", lambda: self.animations)
        monkeypatch.setattr(motion.Stage, "_can_show", lambda stage: False)
        monkeypatch.setattr(ctk.ScalingTracker, "get_window_dpi_scaling", classmethod(lambda cls, win: self.of(win).scale))
        # Tk takes .ico files on Windows only, and never gives back their 90 handles there: a program can have 10 000,
        # which was the end of Python after 95 windows.
        monkeypatch.setattr(gui.App, "_set_icon", lambda app: None)
        if sys.platform != "win32":
            monkeypatch.setattr(motion, "user32", SimpleNamespace(
                GetAncestor=lambda hwnd, _which: hwnd, GetSystemMetrics=lambda _which: 16, RedrawWindow=lambda *_a: True,
                GetAsyncKeyState=lambda _button: 0, ScreenToClient=lambda *_a: False, GetWindowLongW=lambda *_a: 0, SetWindowLongW=lambda *_a: 0))
            monkeypatch.setattr(motion, "TextPen", TextPen)
            monkeypatch.setattr(tk.Misc, "focus_force", focus)  # Tk's own crashes in X11 after some closed windows


def focus(widget: tk.Misc) -> None:
    """What a window manager does when its window is clicked."""
    from Xlib import X, display  # comes with pystray on Linux

    screen = display.Display()
    top = widget.winfo_toplevel()
    if top.winfo_viewable():
        outer = screen.create_resource_object("window", top.winfo_id()).query_tree().parent  # Tk wraps each in another
        outer.set_input_focus(X.RevertToParent, X.CurrentTime)
        screen.sync()
    screen.close()
    widget.focus_set()


class TextPen:
    """motion.TextPen without Windows."""

    def __init__(self, _family: str, px: int, bold: bool) -> None:
        self.font = ImageFont.truetype(str(FONTS / f"Lexend-{600 if bold else 400}.ttf"), px)

    def close(self) -> None:
        pass

    def width(self, text: str) -> int:
        return round(self.font.getlength(text))

    def write(self, img: Image.Image, labels, color: str, centred: bool = True) -> Image.Image:
        img = img.copy()
        d = ImageDraw.Draw(img)
        for text, x0, x1, *rows in labels:
            y0, y1 = rows or (0, img.height)
            text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
            d.text(((x0 + x1) / 2 if centred else x0, (y0 + y1) / 2), text, fill=color, font=self.font,
                   anchor="mm" if centred else "lm")
        return img
