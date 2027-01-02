"""Windows media keys: a fallback that works without the Spotify Web API (and without Premium)."""

from __future__ import annotations

import ctypes

_VK = {"pause": 0xB3, "next": 0xB0, "previous": 0xB1}  # VK_MEDIA_PLAY_PAUSE / NEXT / PREV
_EXTENDED, _KEYUP = 0x1, 0x2


def press(action: str) -> bool:
    vk = _VK.get(action)
    if vk is None:
        return False
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, _EXTENDED, 0)
    user32.keybd_event(vk, 0, _EXTENDED | _KEYUP, 0)
    return True
