"""Lines of the song that the keyboard's own fonts can't show (Japanese, Korean, Arabic, Greek ...), drawn here
by Windows as a small black and white picture. Needs Pepinot v0.8 or newer."""

from __future__ import annotations

import ctypes
import unicodedata
from ctypes import wintypes as wt
from functools import lru_cache

from PIL import Image

from .motion import Surface, gdi32, user32

TITLE, ARTIST = 16, 12  # rows
MAX_W = 768             # px; the same as in the firmware
FONTS = {TITLE: 14, ARTIST: 11}  # Tahoma's size; MS UI Gothic has hand-made letters of just 16 and 12


def _drawable(ch: str) -> bool:
    """The keyboard has this letter: Latin with accents, and Cyrillic."""
    c = ord(ch)
    return 0x20 <= c <= 0x7E or 0xA0 <= c <= 0x17F or 0x400 <= c <= 0x45F or c in (0x490, 0x491)


def _emoji(ch: str) -> bool:
    c = ord(ch)
    return 0xFE00 <= c <= 0xFE0F or 0x1F000 <= c <= 0x1FAFF or c == 0x20E3


def without_emoji(text: str) -> str:
    """No font this small has them; a song called only that keeps them."""
    return " ".join("".join(ch for ch in text if not _emoji(ch)).split()) or text


def needed(text: str) -> bool:
    return not all(map(_drawable, text))


@lru_cache(maxsize=16)
def draw(text: str, rows: int) -> tuple[int, bytes]:
    """(width, bits): rows from the top, each a whole number of bytes, leftmost pixel in the lowest bit."""
    east = any(unicodedata.east_asian_width(ch) in "WF" and not 0xAC00 <= ord(ch) <= 0xD7A3 for ch in text)
    face, px = ("MS UI Gothic", rows) if east else ("Tahoma", FONTS[rows])
    s = Surface(MAX_W, rows)
    try:
        s.put(Image.new("RGB", (MAX_W, rows)))
        font = gdi32.CreateFontW(-px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, face)  # 3: no grey edges
        old = gdi32.SelectObject(s.dc, font)
        gdi32.SetTextColor(s.dc, 0xFFFFFF)
        gdi32.SetBkMode(s.dc, 1)
        box = wt.RECT(0, 0, MAX_W, rows)
        user32.DrawTextW(s.dc, text, -1, ctypes.byref(box), 0x4 | 0x20 | 0x100 | 0x800)  # one line, no & marks
        img = s.image().convert("L").point(lambda v: 255 * (v > 127))
        gdi32.SelectObject(s.dc, old)
        gdi32.DeleteObject(font)
    finally:
        s.close()
    ink = img.getbbox()
    if ink is None:
        return 0, b""
    img = img.crop((ink[0], 0, ink[2], rows)).convert("1")
    return img.width, img.tobytes("raw", "1;R")
