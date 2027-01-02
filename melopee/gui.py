"""Settings window (customtkinter, dark Spotify-style theme). Changes apply and save immediately."""

from __future__ import annotations

import io
import logging
import math
import os
import queue
import re
import threading
import sys
import time
import tkinter as tk
import webbrowser
from pathlib import Path

import customtkinter as ctk
import requests
from PIL import Image, ImageDraw

from . import __version__, brand, motion
from .config import (APP_DIR, Config, DEFAULT_REDIRECT_URI, KEY_NAMES, LED_MODES, MULTI_MODES, MUSIC_STYLES, PROGRESS_STYLES,
                     VOLUME_MODES)
from . import appupdate, oled_preview, updater
from .knob import REST, REST_V8, percent, suggest_middle
from .by_keyboard import ByKeyboard
from .controls import Box, Dropdown, RoundButton, SegmentedButton, Switch, still, text_on

ACCENT_MODES = {"keep": "Show as is (č š ž)", "plain": "Plain letters (c s z)"}
GUIDE_SECTIONS = [
    ("Connect Spotify", [
        "Melopee uses a small Spotify app of your own, so nobody sits in between. You make it once, for free; "
        "your account needs Spotify Premium.",
        "1. Click developer.spotify.com in the Spotify account card and log in with your Spotify account.",
        "2. Press Create app. The three buttons next to Copy for the form in the account card copy what to "
        "paste there. App name: My desk keys. App description: Shows and controls my music from the small "
        "keyboard on my desk. Your own words are fine too, but don't start the name with Spot.",
        "3. Redirect URI: copy it the same way, paste it there and press Add. It has to be exactly "
        f"{DEFAULT_REDIRECT_URI} – localhost doesn't work. If it asks which API you use, choose Web API.",
        "4. Accept Spotify's developer terms and press Save.",
        "5. Copy the Client ID from your new app's page. The client secret isn't needed; never share it.",
        "6. Paste the Client ID into the account card (Ctrl+V, or right-click > Paste) and press Connect.",
        "7. Your browser opens: log in if it asks, then press Agree. Back in the app, choose your playlists in "
        "the Buttons tab.",
        "Invalid redirect URI: the address in your Spotify app isn't exactly the one in step 3. Correct it there "
        "(Edit), save, and connect again.",
        "Spotify ends every login six months after it was made. The app then says that it has expired: press Connect "
        "again.",
        "Someone else with a keyboard should make their own app. To share yours, add them under User Management "
        "on its page (at most five people).",
    ]),
    ("Keyboard buttons", [
        "Like (heart): saves the song to Liked Songs. Press it twice quickly to unlike.",
        "Multifunction: plays your chosen playlist, toggles shuffle or cycles repeat (Buttons tab).",
        "Playlist: adds the song to the playlist you chose in the Buttons tab. Only playlists of your own (or "
        "shared ones you may edit) are listed. Reload, next to it, looks for new ones.",
        "Previous / Play-Pause / Next: playback. If Spotify can't do it (no Premium, offline, no "
        "active device) the app sends a normal media key instead, so these always work.",
        "Volume knob: Windows volume, Spotify volume, or Ignore knob (Buttons tab). If 50 % isn't in the "
        "middle of the knob, use Calibrate in the settings.",
    ]),
    ("Lights", [
        "Modes: Rainbow, Static, Per key, Music, Fireplace or Off.",
        "Static and one-colour Music: pick the colour in the row of dots – it colours every key. "
        "Click a key for its own brightness.",
        "Per key: click a key for its colour and brightness. In Rainbow and Fireplace a click sets a key's "
        "brightness; choosing a colour there switches to Per key.",
        "Fireplace: the keys flicker in warm reds and oranges like a fire.",
        "Music: every key pulses with its part of the sound – Like is the bass, Next the treble. "
        "Colours: a rainbow, your per-key colours, or one colour. Works with the window closed.",
        "Right-click a saved colour to remove it.",
        "Lights and screen switch off when the PC sleeps or shuts down; optionally also when the "
        "monitor turns off. If the PC cuts the USB power or puts it to sleep, they go dark in any case.",
        "Rest when nothing plays: after the chosen time without music the lights dim or switch off, "
        "and the keyboard screen can show a clock. Music playing or any key press wakes it up.",
        "Night hours: between the two times the lights dim or switch off – or the screen too. "
        "Pop-ups for key presses still show. (Resting and night hours need Pepinot v0.7 or newer.)",
    ]),
    ("Effects", [
        "Pick an effect at the top of the tab: Pressed keys, Music starts or Music pauses.",
        "Right below, choose where it shows: Pressed keys – Off, only the pressed key, or all keys; "
        "Music starts / pauses – Off, only the Play/Pause key, or all keys.",
        "Wave: the light spreads out from the key (the pressed key, or Play/Pause) instead of all at "
        "once – across all keys, or as a small ripple to the keys next to it. The line under it says "
        "exactly what will happen.",
        "Then the colour: One colour (pick it in the row of dots), "
        "Per key (click a key to give it a colour) or Opposite (the reverse of each key's light).",
        "Click a key for its brightness in that effect, or 'Keep its own colour': the key then "
        "keeps its normal colour and only its brightness changes (100 % = not at all).",
        "Try shows the effect on the keyboard right away.",
        "Like key shows liked songs: the Like key has one colour for a song in your Liked Songs and another for "
        "one that isn't (not while the lights are Off).",
        "Effect brightness sets how bright the flashes are, independent of the normal lights.",
    ]),
    ("Display", [
        "Progress bar: how the position in the song is shown (Pepinot v0.4 or newer). With Times + bar you choose "
        "whether the artist takes turns with it, the time played, and what stands on the right: the time left "
        "(-2:22), the whole length (3:45) or nothing. The preview shows the keyboard's screen with the song playing now.",
        "Show what was pressed: short pop-ups for Playing, Paused, Next and Previous. Answers such as Liked or "
        "Added to playlist always show.",
        "Accented letters: Show as is, and Cyrillic: Automatic, are right unless letters show as gaps. "
        "Send test text shows what your keyboard can display.",
        "Japanese, Korean, Chinese, Arabic, Greek and other scripts show as well, with Pepinot v0.8 or newer.",
    ]),
    ("Screen rest", [
        "On the Display tab. Screen off with the PC: when the PC sleeps or shuts down, and if you like also "
        "when the monitor turns off. If the PC puts USB to sleep, the screen goes dark in any case.",
        "Clock when nothing plays: after the chosen time without music the keyboard's screen shows the "
        "time. Music playing or any key press brings the song back.",
        "Screen off at night: between the two times the screen stays dark. Pop-ups for key presses still "
        "show. (The clock and night hours need Pepinot v0.7 or newer.)",
        "Green lights still on after the PC was shut down: it most likely goes on powering its USB ports, and neither "
        "the app nor the keyboard's software can switch these lights off. Many PCs have a setting for it in the BIOS: "
        "turn ErP on, or Always On USB off (the names vary). Or use the switch on the keyboard.",
    ]),
    ("Settings", [
        "The gear above the tabs opens them; click it again to go back.",
        "Keyboard version: RGB lights, or Green lights for the older keyboard. Those only have the switch on the "
        "keyboard: they aren't wired to its chip, so no app can dim or colour them. The Lights and Effects tabs go "
        "away then; your colours are kept.",
        "Calibrate: turn the volume knob fully down, then fully up. The app works out the middle; check it, and "
        "press Set as 50 % if you want it somewhere else. The keyboard stores it, so its own volume bar shows the "
        "right number.",
        f"Keyboard software: puts {brand.FIRMWARE} on the keyboard, or goes back to what was on it. It always saves "
        "what is on the keyboard first.",
        "Start with Windows: the app then starts hidden in the tray when you sign in (Task Manager > Startup apps "
        f"lists it as {brand.SLUG}).",
        "Animated tray icon: the icon moves with the music.",
        "New versions of the app: press Look for updates, or click Update to… at the bottom right when it shows. "
        "Your settings and login stay as they are.",
    ]),
    ("Status", [
        "The pin at the top right keeps the window in front of all others, until you click it again.",
        "Without a mouse: Tab goes from one control to the next, and the arrow keys, space and Return use it. "
        "Page Up and Page Down scroll this Guide.",
        "Hover over Keyboard or Spotify at the top for details: firmware, lights, knob, "
        "account, what is playing.",
        "Audio graph: the moving bars under Now Playing. The small graph button in the card's top "
        "right shows or hides them; hiding also stops listening to the PC's sound for it (unless "
        "the animated tray icon or Music lights need it).",
    ]),
    ("Running in the background", [
        "Closing the window hides it to the system tray (bottom right, maybe under ^). "
        "Right-click the tray icon > Quit to exit.",
        "When the app isn't running, the keyboard shows the time and 'App not running' and dims its "
        "lights; after 30 minutes lights and screen go off. It wakes up as soon as the app is back "
        "(Pepinot v0.7 or newer).",
    ]),
    ("If something is wrong", [
        "Could not like, or keys that act twice: the keyboard's original driver is running as well. Uninstall "
        "FlowPlaylist in Windows Settings > Apps > Installed apps, then restart the PC.",
        f"Logs: %APPDATA%\\{brand.SLUG}\\app.log (and crash.log after a crash).",
        "Login problems: press Connect in the Spotify account card again (Log out first if it still shows "
        "your name).",
        "If the keyboard's own software ever freezes, it restarts itself within 8 seconds "
        "(Pepinot v0.7 or newer); the log notes it.",
    ]),
]


IDLE_TIMES = {0: "Never", 2: "After 2 min", 5: "After 5 min", 15: "After 15 min", 30: "After 30 min"}
REST_LOOKS = {("dim", True): "Dim lights, show clock", ("off", True): "Lights off, show clock",
              ("dim", False): "Dim lights", ("off", False): "Lights off", ("keep", True): "Only show clock"}
NIGHT_MODES = {"dim": "Dim lights", "off": "Lights off", "dark": "Lights and screen off"}
# keyboards without RGB: (off when the PC sleeps, off when the monitor turns off); the last one isn't offered
SCREEN_OFF = {(False, False): "Never", (True, False): "When it sleeps", (True, True): "Sleep or monitor off",
              (False, True): "Only monitor off"}
HOURS = [f"{h:02d}:00" for h in range(24)]
CYRILLIC_MODES = {"auto": "Automatic", "latin": "Convert to Latin (Ж → Ž)", "keep": "Send as is"}
from .service import Service
from .spotify_client import LoginStopped, in_words
from .spectrum import fold
from .visualizer import Bars, tray_frame, tray_heights

log = logging.getLogger(__name__)

C = {
    "bg": "#121212", "card": "#181818", "border": "#262626", "outline": "#3A3A3A",
    "field": "#242424", "field_hover": "#2E2E2E", "drop": "#282828", "drop_hover": "#3E3E3E",
    "green": brand.ACCENT, "green_hover": brand.ACCENT_HOVER,  # the accent (orange in the public edition)
    "text": "#FFFFFF", "sub": "#B3B3B3", "muted": "#8E8E8E", "disabled": "#727272", "idle": "#3A3A3A",
    "amber": brand.WARN, "red": "#F15E6C",
}
COVER = 92  # px (logical)
DRAWER_PAGES = {"guide": "Guide", "changes": "Version changes", **({"about": "About"} if brand.PUBLIC else {})}
SWATCHES = [brand.ACCENT, "#FFFFFF", "#FF3B30", "#FF9500", "#FFD60A", "#30D5C8", "#0A84FF", "#BF5AF2"]
DASHBOARD_URL = "https://developer.spotify.com/dashboard"
PIN, PINNED = "\uE718", "\uE840"  # Segoe Fluent Icons / MDL2
GEAR = "\uE713"
FORM_NAME = "My desk keys"  # for Spotify's Create app form; the name must not start with "Spot"
FORM_ABOUT = "Shows and controls my music from the small keyboard on my desk."


def _load_font() -> str:
    """Lexend is the design system's typeface. Its bold here is weight 600, as the system asks.
    The files' line height is set to Segoe UI's, or every line of text would be 4 px taller."""
    folder = Path(__file__).resolve().parent / "assets" / "fonts"
    ok = [ctk.FontManager.load_font(str(folder / f"Lexend-{w}.ttf")) for w in (400, 600)]
    return "Lexend" if all(ok) else "Segoe UI"


FAMILY = _load_font()


def font(size: int, bold: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=FAMILY, size=size, weight="bold" if bold else "normal")


# Windows 11's icon font; Windows 10 has the same signs in the older one
ICON_FAMILY = ("Segoe Fluent Icons" if (Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "SegoeIcons.ttf").exists()
               else "Segoe MDL2 Assets")


def icon_font(size: int = 15) -> ctk.CTkFont:
    return ctk.CTkFont(family=ICON_FAMILY, size=size)


KEYS_FAMILY = "Melopee Keys"  # our own font: two signs that Windows' icon font doesn't have
KEYS_FONT = ctk.FontManager.load_font(str(Path(__file__).resolve().parent / "assets" / "fonts" / "keys.ttf"))
MULTI_KEY, PLAYLIST_KEY = ("\uE001", "\uE002") if KEYS_FONT else ("\uE945", "\uE710")
KEY_SIGNS = ("\uEB52", MULTI_KEY, PLAYLIST_KEY, "\uE892", "\uE769", "\uE893")  # as printed on the keys


def key_font(sign: str, size: int) -> ctk.CTkFont:
    return ctk.CTkFont(family=KEYS_FAMILY if KEYS_FONT and sign in (MULTI_KEY, PLAYLIST_KEY) else ICON_FAMILY, size=size)


ICONS = {  # Segoe Fluent Icons / MDL2 code points
    "like": "", "play": "",
    "volume": "",
}


def shorten(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


_fitted: dict = {}


def fit(text: str, f: ctk.CTkFont, width: int) -> str:
    """text shortened with … to at most `width` px. Letters differ a lot in width: 30 of them can be
    150 px or, in Japanese, 540, which used to push the window wider."""
    key = (text, f.cget("size"), f.cget("weight"), width)
    if key not in _fitted:
        if len(_fitted) > 5000:  # two menus with a thousand playlists each, measured once
            _fitted.clear()
        lo, hi = 0, len(text)
        while f.measure(text) > width and lo < hi - 1:  # the longest beginning that fits
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if f.measure(text[:mid].rstrip() + "…") <= width else (lo, mid)
        _fitted[key] = text if lo == 0 else text[:lo].rstrip() + "…"
    return _fitted[key]


# ---- generated images ------------------------------------------------------

def _draw_note(d: ImageDraw.ImageDraw, x0: float, y0: float, s: float, fill) -> None:
    """Eighth note inside the square (x0, y0, s)."""
    P = lambda u, v: (x0 + u * s, y0 + v * s)  # noqa: E731
    d.ellipse([P(0.26, 0.60), P(0.53, 0.80)], fill=fill)
    d.rectangle([P(0.47, 0.20), P(0.53, 0.70)], fill=fill)
    d.polygon([P(0.53, 0.20), P(0.74, 0.32), P(0.74, 0.46), P(0.53, 0.35)], fill=fill)


ART_RADIUS = 8 if brand.PUBLIC else 16  # of a cover drawn twice as large; Spotify asks others for 4 px corners


def _round(img: Image.Image, px: int, radius: int) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    img = img.resize((px, px), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (px, px), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, px - 1, px - 1], radius=radius, fill=255)
    img.putalpha(mask)
    return img


def _circle(img: Image.Image, px: int) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    img = img.resize((px, px), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (px * 4, px * 4), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, px * 4 - 1, px * 4 - 1], fill=255)
    img.putalpha(mask.resize((px, px), Image.LANCZOS))
    return img


def placeholder_cover() -> Image.Image:
    px = COVER * 2
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, px - 1, px - 1], radius=ART_RADIUS, fill="#282828")
    _draw_note(d, px * 0.2, px * 0.2, px * 0.6, "#535353")
    return img


def dark_titlebar(win) -> None:
    """Windows 10/11: dark title bar for a Toplevel (customtkinter only does it for the main window)."""
    try:
        import ctypes

        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new / old Windows 10 builds)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
    except Exception:  # noqa: BLE001
        pass


def _top(win) -> int:
    return motion.user32.GetAncestor(win.winfo_id(), 2)


def fade(win, showing: bool = True, seconds: float = 0.13, done=None) -> None:
    """A popup fades in (made with -alpha 0) or out."""
    t0 = time.perf_counter()
    motion.fine_timer_for(win.master, seconds)
    try:
        first = float(win.attributes("-alpha"))
    except tk.TclError:  # already gone (Alt+F4)
        return
    token = win._fade = object()

    def step() -> None:
        if win._fade is not token:  # closed while it was still coming in: only the newest one goes on
            return
        t = min(1.0, (time.perf_counter() - t0) / seconds) if motion.animations_on() else 1.0
        try:
            win.attributes("-alpha", t if showing else first * (1 - t))
        except tk.TclError:  # closed meanwhile
            return
        if t < 1:
            win.after(6, step)
        elif done:
            done()

    step()


def repeat(widget, step, said: str = "") -> None:
    """Calls step() again and again; it returns the ms until the next time, or None when it is done. An error is
    reported, once, and doesn't end it: what it moves would stand still until the app is restarted."""
    try:
        wait = step()
    except Exception as e:  # noqa: BLE001
        wait = 250
        if repr(e) != said:
            said = repr(e)
            widget.nametowidget(".").report_callback_exception(type(e), e, e.__traceback__)
    if wait is not None:
        widget.after(wait, lambda: repeat(widget, step, said))


def place_over(win, root, width: int, height: int) -> None:
    """Open a dialog centred over the main window (positions are real pixels, sizes logical)."""
    root.update_idletasks()
    sc = ctk.ScalingTracker.get_window_scaling(root)
    x = root.winfo_rootx() + (root.winfo_width() - width * sc) / 2
    y = root.winfo_rooty() + max(0, (root.winfo_height() - height * sc) / 3)
    left, top, right, bottom = motion.work_area(_top(root))
    x, y = max(left, min(x, right - width * sc)), max(top, min(y, bottom - height * sc))
    win.geometry(f"{width}x{height}+{int(x)}+{int(y)}")
    win.attributes("-topmost", root.attributes("-topmost"))  # or it would open behind a pinned window


def dim_preview(col: str, pct) -> str:
    """How a key colour looks at a per-key brightness (for the on-screen keys)."""
    p = max(0, min(100, pct)) / 100
    bg = 0x2A
    return "#%02X%02X%02X" % tuple(round(int(col[i:i + 2], 16) * p + bg * (1 - p)) for i in (1, 3, 5))


FIRE_PREVIEW = ["#E63200", "#FF7A00", "#FF4A00", "#FF9A10", "#FF6000", "#D92800"]
BUTTON_NAMES = {"like": "Like", "multi": "Multifunction", "playlist": "Playlist", "previous": "Previous",
                "pause": "Play/Pause", "next": "Next"}
FX_EDIT = {"Pressed keys": "reactive_color", "Music starts": "play_color", "Music pauses": "pause_color"}
EFFECT_KIND = {"reactive_color": "reactive", "play_color": "play", "pause_color": "pause"}
FX_COLOR_MODES = {"One colour": "single", "Per key": "perkey", "Opposite": "invert"}
DRAWER_W = 440  # Guide drawer width (logical px)
DRAWER_SLIDE_S = 0.22
SONG_W = 400  # px for the title and the artists
MENU_W = 185  # px for a playlist name in its menu
TICK_MS = 100  # how often the window looks for news (costs ~0.1 ms when there is none)
BARS_S = 1 / 60  # the audio graph's frame time
LOCKUP_H = 52  # the logo with the name, at the top of the window
TRAY_S = 0.12  # ... and the tray icon's
GRAPH_SLIDE_S = 0.28  # opening / closing the audio graph
KEY_LIGHTS = {True: "RGB lights", False: "Green lights"}
GUIDE_TAB = {"Keyboard buttons": "Buttons", "Lights": "Lights", "Effects": "Effects", "Display": "Display",
             "Screen rest": "Display", "Settings": "Settings"}  # Guide section -> the tab a click on it opens
TAB_GUIDE = {"Buttons": "Keyboard buttons", "Lights": "Lights", "Effects": "Effects", "Display": "Display",
             "Settings": "Settings"}
FX_SCOPE_LABELS = {"none": "Off", "key": "Play/Pause key", "all": "All keys"}
PRESS_SCOPE_LABELS = {"none": "Off", "key": "Pressed key", "all": "All keys"}
FX_WAVE = {"reactive_color": "reactive_wave", "play_color": "play_wave", "pause_color": "pause_wave"}  # music starts / pauses
FX_NAMES = {"reactive_color": "Pressed keys", "play_color": "Music starts", "pause_color": "Music pauses",
            "like_on_color": "Like key: song is liked", "like_off_color": "Like key: song not liked"}


def guide_sections(rgb: bool) -> list:
    """The Guide for this kind of keyboard."""
    skip = ("Screen rest",) if rgb else ("Lights", "Effects")
    sections = [(title, items) for title, items in GUIDE_SECTIONS if title not in skip]
    if rgb:
        return sections
    green = (("firmware, lights, knob", "firmware, knob"), ("tray icon or Music lights need it", "tray icon needs it"),
             (" and dims its lights; after 30 minutes lights and screen go off. It wakes",
              "; after 30 minutes the screen goes off. It wakes"))
    out = []
    for title, items in sections:
        for old, new in green:
            items = [t.replace(old, new) for t in items]
        out.append((title, items))
    return out


def app_icon(px: int = 256) -> Image.Image:
    """The boy with headphones, for the tray."""
    from .logo import logo
    return logo(px)


# ---- small widgets ---------------------------------------------------------

class Pill(Box):
    def __init__(self, master) -> None:
        super().__init__(master, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        self.dot = ctk.CTkLabel(self, text="●", font=font(11), text_color=C["muted"], width=10, height=22)
        self.dot.grid(row=0, column=0, padx=(10, 5), pady=2)
        self.lbl = ctk.CTkLabel(self, text="", font=font(12), text_color=C["sub"], height=22)
        self.lbl.grid(row=0, column=1, padx=(0, 12), pady=2)
        self._state = None

    def set(self, color: str, text: str) -> None:
        if self._state != (color, text):
            self._state = (color, text)
            self.dot.configure(text_color=color)
            self.lbl.configure(text=text)


class Tooltip:
    """Small info box under a widget while the mouse is over it. text_fn gives fresh text
    (it is refreshed every half second while the box is shown)."""

    def __init__(self, widget, text_fn) -> None:
        self.widget, self.text_fn = widget, text_fn
        self.tip = None
        self._show_job = self._hide_job = self._refresh_job = None
        for w in [widget] + list(widget.winfo_children()):
            w.bind("<Enter>", self._enter, add="+")
            w.bind("<Leave>", self._leave, add="+")

    def _enter(self, _e=None) -> None:
        if self._hide_job:
            self.widget.after_cancel(self._hide_job)
            self._hide_job = None
        if self.tip is None and self._show_job is None:
            self._show_job = self.widget.after(300, self._show)

    def _leave(self, _e=None) -> None:
        if self._show_job:
            self.widget.after_cancel(self._show_job)
            self._show_job = None
        if self._hide_job is None:
            self._hide_job = self.widget.after(80, self.hide)

    def _show(self) -> None:
        self._show_job = None
        text = self.text_fn()
        if not text:
            return
        t = self.tip = tk.Toplevel(self.widget)
        t.overrideredirect(True)
        t.attributes("-topmost", True, "-alpha", 0.0)
        t.configure(bg=C["outline"])
        sc = ctk.ScalingTracker.get_widget_scaling(self.widget)
        self.lbl = tk.Label(t, text=text, justify="left", bg=C["drop"], fg="#E6E6E6", wraplength=round(420 * sc),
                            font=(FAMILY, -round(13 * sc)), padx=round(12 * sc), pady=round(8 * sc))
        edge = 0 if motion.soft_corners(t, C["outline"]) else 1
        self.lbl.pack(padx=edge, pady=edge)
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        left, _, right, bottom = motion.work_area(_top(self.widget))
        x = max(left + 4, min(self.widget.winfo_rootx() + self.widget.winfo_width() - w, right - w - 4))
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        if y + h > bottom:  # no room below
            y = self.widget.winfo_rooty() - h - 6
        t.geometry(f"+{x}+{y}")
        fade(t)
        self._refresh_job = self.widget.after(500, self._refresh)

    def _refresh(self) -> None:
        if self.tip is not None:
            text = self.text_fn()
            if not text:  # nothing to say about the next song
                self.hide()
                return
            self.lbl.configure(text=text)
            self._refresh_job = self.widget.after(500, self._refresh)

    def hide(self) -> None:
        self._hide_job = None
        if self._refresh_job:
            self.widget.after_cancel(self._refresh_job)
            self._refresh_job = None
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


class DocView(ctk.CTkFrame):
    """A Guide / Version changes page drawn on ONE canvas (cards, bullets and text are canvas items).

    The drawer slides by moving its frame; every separate widget inside it would have to repaint on
    each step, and a page built from ~200 labels stalls the slide. One canvas repaints in a few ms.
    Smooth, coalesced wheel scrolling (fast wheel spins only move the target, never jump)."""

    PAD = 6

    def __init__(self, master) -> None:
        super().__init__(master, fg_color=C["bg"], corner_radius=0)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=C["bg"], highlightthickness=0, bd=0, yscrollincrement=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar = ctk.CTkScrollbar(self, command=self._bar_scroll, button_color=C["field_hover"],
                                    button_hover_color=C["drop_hover"], fg_color=C["bg"])
        self.bar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self._doc = None
        self._width = 0
        self.rescale()
        self.sections: dict[str, tuple[int, int, float]] = {}  # title -> (card item, title item, top y)
        self._target: float | None = None
        self._job = None
        self._real = 0.0  # the scroll position between whole pixels
        self._clock = 0.0
        self._hl: str | None = None       # highlighted section
        self._pending: str | None = None  # section to show once the page is drawn
        self.links: dict[str, str] = {}  # section title -> tab; clicking such a section calls on_link
        self.on_link = None
        self.canvas.bind("<Configure>", self._resized)

    def rescale(self) -> None:
        """Also when the window has moved to a screen with another scale."""
        sc = self.sc = ctk.ScalingTracker.get_widget_scaling(self)
        px = lambda n: -round(n * sc)  # noqa: E731  (negative = pixels, like customtkinter's fonts)
        self.f_head, self.f_title, self.f_text = (FAMILY, px(18), "bold"), (FAMILY, px(15), "bold"), \
            (FAMILY, px(13))
        self._width = 0
        self._resized()

    def show(self, heading: str, sections) -> None:
        self._doc = (heading, sections)
        self._width = 0
        self._resized()

    def _resized(self, e=None) -> None:
        w = self.canvas.winfo_width()
        if self._doc is None or w < 50 or w == self._width:
            return
        self._width = w
        self._render(w)

    def _round_rect(self, x0, y0, x1, y1, r, **kw) -> int:
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _render(self, w: int) -> None:
        c, s = self.canvas, self.sc
        c.delete("all")
        self.sections.clear()
        heading, sections = self._doc
        x0, x1 = self.PAD * s, w - self.PAD * s
        y = 2 * s
        t = c.create_text(12 * s, y, text=heading, font=self.f_head, fill=C["text"], anchor="nw")
        y = c.bbox(t)[3] + 10 * s
        for title, items in sections:
            top = y + 6 * s
            ti = c.create_text(x0 + 18 * s, top + 14 * s, text=title, font=self.f_title, fill=C["text"], anchor="nw")
            y = c.bbox(ti)[3] + 8 * s
            for text in items:
                step = re.match(r"(\d+\.) ", text)  # a numbered step has its number for a bullet
                if step:
                    text = text[step.end():]
                c.create_text(x0 + 18 * s, y, text=step[1] if step else "•", font=self.f_text, fill=C["green"], anchor="nw")
                it = c.create_text(x0 + 36 * s, y, text=text, font=self.f_text, fill=C["sub"], anchor="nw",
                                   width=x1 - x0 - 54 * s)
                y = c.bbox(it)[3] + 4 * s
            bottom = y + 12 * s
            box = self._round_rect(x0, top, x1, bottom, 14 * s, fill=C["card"], outline=C["border"])
            c.tag_lower(box)
            if title in self.links:
                hit = f"link{len(self.sections)}"
                for it in c.find_overlapping(x0 + 1, top + 1, x1 - 1, bottom - 1):
                    c.addtag_withtag(hit, it)
                c.tag_bind(hit, "<Enter>", lambda e, t=title: self._hover(t))
                c.tag_bind(hit, "<Leave>", lambda e: self._hover(None))
                c.tag_bind(hit, "<Button-1>", lambda e, t=title: self.on_link and self.on_link(t))
            self.sections[title] = (box, ti, top)
            y = bottom + 6 * s
        c.configure(scrollregion=(0, 0, w, y + 6 * s))
        self.highlight(self._hl)
        if self._pending in self.sections:  # asked for before it was drawn: jump straight there
            self.update_idletasks()
            self.canvas.yview_moveto(min(self._max_y(), self.sections[self._pending][2] - 6 * s) / max(1.0, y))
        self._pending = None

    def _hover(self, title: str | None) -> None:
        self.highlight(self._hl)
        self.canvas.configure(cursor="hand2" if title else "")
        if title and title != self._hl:
            self.canvas.itemconfigure(self.sections[title][0], outline=C["disabled"])

    def highlight(self, title: str | None) -> None:
        self._hl = title
        for name, (box, ti, _top) in self.sections.items():
            on = name == title
            self.canvas.itemconfigure(ti, fill=C["green"] if on else C["text"])
            self.canvas.itemconfigure(box, outline=brand.ACCENT_DIM if on else C["border"])

    def glide_to(self, title: str | None, now: bool = False) -> None:
        if not self.sections:
            self._pending = title
        elif title in self.sections and now:
            self._stop()
            y = max(0.0, min(self._max_y(), self.sections[title][2] - 6 * self.sc))
            self.canvas.yview_moveto(y / max(1.0, self._content_h()))
        elif title in self.sections:
            self._target = max(0.0, min(self._max_y(), self.sections[title][2] - 6 * self.sc))
            self._glide()

    # ---- scrolling ----
    def _content_h(self) -> float:
        sr = self.canvas.cget("scrollregion").split()
        return float(sr[3]) if len(sr) == 4 else 0.0

    def _max_y(self) -> float:
        return max(0.0, self._content_h() - self.canvas.winfo_height())

    def _bar_scroll(self, *args) -> None:
        self._stop()
        self.canvas.yview(*args)

    def _stop(self) -> None:
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        self._target = None

    def wheel(self, e) -> str:
        self._scroll(-e.delta * 0.75)
        return "break"

    def turn(self, by: int) -> None:
        """A page down (1) or up (-1)."""
        self._scroll(by * 0.85 * self.canvas.winfo_height())

    def _scroll(self, px: float) -> None:
        top = self._max_y()
        if top > 0:
            base = self._target if self._target is not None else self.canvas.canvasy(0)
            self._target = max(0.0, min(top, base + px))
            self._glide()

    def _glide(self) -> None:
        if self._job is None:
            self._clock = time.perf_counter()
            motion.fine_timer_for(self, 0.6)
            self._job = self.after(4, self._step)

    def _step(self) -> None:
        self._job = None
        if self._target is None:
            return
        now = time.perf_counter()
        share, self._clock = 1 - math.exp(-(now - self._clock) * 27), now  # of the way that is left
        if not motion.animations_on():
            share = 1
        h = max(1.0, self._content_h())
        cur = self.canvas.canvasy(0)
        d = self._target - cur
        if abs(d) < 1:
            self.canvas.yview_moveto(self._target / h)
            self._target = None
            return
        self._real = cur + d * share if abs(self._real - cur) > 1 else self._real + (self._target - self._real) * share
        self.canvas.yview_moveto(self._real / h)
        self._job = self.after(4, self._step)


def no_resize(win) -> None:
    """Fixed-size window. Calls Tk directly: customtkinter's resizable() hides and re-shows the
    window 10 ms later to recolour the title bar, and that re-show flashes white."""
    tk.Toplevel.resizable(win, False, False)


class SubWindow(ctk.CTkToplevel):
    """A dialog or popup over the app's window, with the scale of the screen that one is on. Windows makes new windows
    on the main screen, and what was measured in them for its scale didn't fit on the other."""

    _making = False

    def __init__(self, root) -> None:
        self._making = True
        super().__init__(root)
        self._making = False
        ByKeyboard(self, C["green"])
        tk.Wm.wm_geometry(self, f"+{root.winfo_rootx() + 40}+{root.winfo_rooty() + 40}")
        self.update_idletasks()
        tracker = ctk.ScalingTracker
        if tracker.window_dpi_scaling_dict[self] != tracker.window_dpi_scaling_dict[root]:
            tracker.window_dpi_scaling_dict[self] = tracker.window_dpi_scaling_dict[root]
            tracker.update_scaling_callbacks_for_window(self)
            self._set_scaled_min_max()  # or it keeps the size of the empty window for a second ...
            tk.Wm.wm_geometry(self, "")  # ... and this one for good: from here on it is as large as what is in it

    def focus_get(self):
        """On Windows customtkinter notes who has the focus while it makes a window, and gives it back 10 ms later: Esc
        and Tab went to the main window instead of the new one."""
        return None if self._making else super().focus_get()

    def bind_all(self, *_args, **_kw) -> None:
        """customtkinter adds a handler for every click in the app with each new window, for good. The main window has
        done that for all of them."""

    def _windows_set_titlebar_icon(self) -> None:
        """customtkinter's own icon. All windows have the app's already, and Tk never frees one set for a single window."""


def at_least(box, width: int) -> None:
    """The first column is this wide or wider, on any screen: a column's own minimum is in real pixels."""
    ctk.CTkFrame(box, width=width - 24, height=1, fg_color="transparent").grid(row=0, column=0, padx=12)


def open_without_flash(win, delay: int = 180) -> None:
    """New windows flash white before customtkinter paints them dark: keep the window invisible
    until it is drawn and has its dark title bar. Also set its size limits straight away
    (see no_resize), since changing those after it shows repaints it white."""
    try:
        win.attributes("-alpha", 0.0)
    except Exception:  # noqa: BLE001
        return

    def reveal() -> None:
        try:
            dark_titlebar(win)
            win.update_idletasks()
            win.attributes("-alpha", 1.0)
        except Exception:  # noqa: BLE001
            pass

    win.after(delay, reveal)


def read_notes(name: str, first: str) -> list[tuple[str, list[str]]]:
    """CHANGELOG.md or ABOUT.md -> [(section title, [item text])]; text above the first title goes under `first`."""
    path = Path(__file__).resolve().parent.parent / name
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return [(first, [f"{name} was not found next to the app ({path})."])]
    sections: list[tuple[str, list[str]]] = [(first, [])]
    para: list[str] = []

    def flush_para() -> None:
        if para:
            sections[-1][1].append(" ".join(para))
            para.clear()

    for raw in lines:
        line = raw.replace("**", "").replace("`", "")
        st = line.strip()
        if st.startswith("# "):
            continue
        if st.startswith("## "):
            flush_para()
            sections.append((st[3:], []))
        elif not st:
            flush_para()
        elif st.startswith("- "):
            flush_para()
            if raw.startswith("  ") and sections[-1][1]:  # nested bullet: part of the item above
                sections[-1][1][-1] += "\n– " + st[2:]
            else:
                sections[-1][1].append(st[2:])
        elif raw.startswith("  ") and sections[-1][1] and not para:  # continuation of a bullet
            sections[-1][1][-1] += " " + st
        else:
            para.append(st)
    flush_para()
    return [(t, items) for t, items in sections if items]


def card(master, title: str | None = None) -> ctk.CTkFrame:
    f = Box(master, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
    f.grid_columnconfigure(1, weight=1)
    if title:
        ctk.CTkLabel(f, text=title, font=font(15, True), text_color=C["text"], anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(14, 6))
    return f


PILL_H = 28               # every outlined pill button has this height
PILL_BORDER = C["outline"]
_pill_cache: dict = {}


def _pill_image(w: int, h: int, border: str, fill: str | None, line: int) -> Image.Image:
    """A pill outline of w x h real pixels with a `line` px border, anti-aliased (4x supersampled,
    box-filtered so straight edges stay exactly `line` px)."""
    key = (w, h, border, fill, line)
    if key not in _pill_cache:
        s = 4
        big = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        ImageDraw.Draw(big).rounded_rectangle([0, 0, w * s - 1, h * s - 1], radius=h * s / 2, fill=fill,
                                              outline=border, width=line * s)
        _pill_cache[key] = big.resize((w, h), Image.BOX)
    return _pill_cache[key]


class PillButton(ctk.CTkLabel):
    """Outlined, round-ended button (Guide, Log out, Copy, Reload ...).

    Drawn as one anti-aliased image so every pill has the same even 1 px outline: CTkButton draws
    the round ends visibly thicker than the straight top and bottom, differently at each height."""

    def __init__(self, master, text: str, command, width: int = 0, text_color: str | None = None,
                 border_color: str = PILL_BORDER, font_: ctk.CTkFont | None = None) -> None:
        self._cmd, self._border, self._hover, self._fixed_w = command, border_color, False, width
        self._pfont = font_ or font(12)
        self._imgs: dict = {}
        self._resize_job = None
        self._stretch = 0  # width given by the layout when it's wider than the text needs
        super().__init__(master, text=text, font=self._pfont, text_color=text_color or C["sub"],
                         fg_color="transparent", compound="center", height=PILL_H, width=width or 40)
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Button-1>", lambda e: self.invoke())
        tk.Misc.bind(self, "<Configure>", self._resized, add="+")
        self._paint()

    def invoke(self) -> None:
        if self._cmd:
            self._cmd()

    def _resized(self, _e=None) -> None:
        if not self._resize_job:  # look once the layout has settled
            self._resize_job = self.after(1, self._fit)

    def _set_scaling(self, *args, **kw) -> None:  # the window moved to a screen with another scale
        super()._set_scaling(*args, **kw)
        self._imgs.clear()
        self._stretch = 0
        self._paint()

    def _fit(self) -> None:
        self._resize_job = None
        # Only a width the layout chose counts. Reacting to the button's own width made it grow by
        # a rounded pixel, redraw, grow again ... forever, after going from a 150 % to a 100 % screen.
        if abs(self.winfo_width() - self.winfo_reqwidth()) <= 1:
            return
        w = round(self.winfo_width() / ctk.ScalingTracker.get_widget_scaling(self))
        if w != self._stretch:
            self._stretch = w
            self._paint()

    def _set_hover(self, on: bool) -> None:
        if on != self._hover:
            self._hover = on
            self._paint()

    def _paint(self) -> None:
        w = self._fixed_w or (self._pfont.measure(self.cget("text")) + 30)
        dw = max(w, self._stretch)  # drawn width
        key = (dw, self._border, self._hover)
        if key not in self._imgs:
            sc = ctk.ScalingTracker.get_widget_scaling(self)
            img = _pill_image(round(dw * sc), round(PILL_H * sc), self._border,
                              C["field_hover"] if self._hover else None, max(1, round(sc)))
            self._imgs[key] = ctk.CTkImage(img, size=(dw, PILL_H))
        ctk.CTkLabel.configure(self, image=self._imgs[key], width=w)

    def configure(self, require_redraw=False, **kw) -> None:
        repaint = "text" in kw
        if "border_color" in kw:
            self._border = kw.pop("border_color")
            repaint = True
        if "command" in kw:
            self._cmd = kw.pop("command")
        if kw:
            super().configure(require_redraw, **kw)
        if repaint:
            self._paint()


def ghost_button(master, text: str, command, width: int = 0, **kw) -> PillButton:
    return PillButton(master, text, command, width=width, **kw)


def _no_full_repaint(*widgets) -> None:
    """Tk registers its windows so that Windows repaints all of a window whenever its size changes.
    With some 500 widgets that takes ~170 ms (the graph button felt slow). Without it Windows moves
    what is already drawn, and Tk redraws the widgets whose own size changed (~25 ms)."""
    import ctypes

    try:
        u = ctypes.WinDLL("user32")
        get = getattr(u, "GetClassLongPtrW", u.GetClassLongW)  # the Ptr names exist in 64-bit Windows only
        put = getattr(u, "SetClassLongPtrW", u.SetClassLongW)
        get.restype = put.restype = ctypes.c_size_t
        get.argtypes = [ctypes.c_void_p, ctypes.c_int]
        put.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        u.GetParent.restype, u.GetParent.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        for w in widgets:  # applies to every window of the same class: Tk's top levels, and the parts in them
            h = u.GetParent(w.winfo_id()) if isinstance(w, (tk.Tk, tk.Toplevel)) else w.winfo_id()
            put(h, -26, get(h, -26) & ~3)  # GCL_STYLE without CS_VREDRAW | CS_HREDRAW
    except Exception:
        log.warning("Full repaints stay on", exc_info=True)


def clickable(label: ctk.CTkLabel, do) -> None:
    """A click on it does something, and so do the keys (see by_keyboard.py)."""
    label.bind("<Button-1>", lambda e: do(), add="+")
    label.invoke = do


def no_wheel(slider: ctk.CTkSlider) -> ctk.CTkSlider:
    """The wheel moved a slider the mouse just happened to be over, even a disabled one, and that wasn't saved."""
    slider._canvas.unbind("<MouseWheel>")
    return slider


def option_menu(master, command) -> Dropdown:
    return Dropdown(master, values=["-"], command=command, width=240, height=32, font=font(13), colors={
        "field": C["field"], "field_hover": C["field_hover"], "text": C["text"], "disabled": C["disabled"],
        "drop": C["drop"], "drop_hover": C["drop_hover"], "outline": C["outline"], "accent": C["green"]})


# ---- main window -----------------------------------------------------------

class App:
    def __init__(self, root: ctk.CTk, service: Service) -> None:
        self.root = root
        self.service = service
        self.cfg = service.config.copy()
        self._results: queue.Queue = queue.Queue()
        self.all_playlists: list[dict] = []
        self.edit_playlists: list[dict] = []
        self._add_map: dict[str, dict] = {}
        self._play_map: dict[str, dict] = {}
        self._shown: dict = {}  # widget -> what _set() gave it last
        self._logged_in: bool | None = None
        self._account_known: bool | None = None  # its card shows the login, not the form
        self._art_url: str | None = "-"
        self._art_cache: dict[str, ctk.CTkImage] = {}
        self._msg_job = None
        self._login_stop: threading.Event | None = None  # set it to stop waiting for the browser
        self._login_no = 0  # one more with each log out: what was asked for before it counts for nothing
        self._loading_playlists = False
        self._playlists_loaded = False
        self._playlists_job = None
        self._dialog = None  # Calibrate, Keyboard software, ...
        self._opening = False  # a dialog or popup is being made; customtkinter handles waiting clicks meanwhile
        self._tick_error = ""
        self._scale = ctk.ScalingTracker.get_widget_scaling(root)
        self._screen = self._fitted_for = None  # (work area, scale) of the screen it is on, and was last fitted for
        self._screen_since = 0.0
        self._around = None  # the same, with all the PC's screens
        self.tray: Tray | None = None

        root.title(brand.NAME)
        root.configure(fg_color=C["bg"])
        root.resizable(False, False)
        self._set_icon()

        self._stage = motion.Stage(root)  # pages slide and fade in here
        wrap = self._wrap = ctk.CTkFrame(root, fg_color="transparent")
        wrap.grid(padx=20, pady=(18, 14), sticky="nsew")
        self.release: appupdate.Release | None = None  # a newer version of the app
        self.updating = False        # the keyboard's software is being saved or replaced
        self._drawer = None          # Guide / Version changes panel, built on first open
        self._drawer_open = False
        self._drawer_page_name = "guide"
        self._slide_job = None
        # grid minsize is in raw pixels (not scaled by customtkinter), so scale it for high-DPI screens
        wrap.grid_columnconfigure(0, weight=1, minsize=round(470 * self._scale))

        self._build_header(wrap).grid(row=0, column=0, sticky="ew", pady=(0, 14))
        self._build_now_playing(wrap).grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self._build_account(wrap).grid(row=2, column=0, sticky="ew", pady=(0, 12))
        self._build_keyboard(wrap).grid(row=3, column=0, sticky="ew")

        foot = ctk.CTkFrame(wrap, fg_color="transparent")
        foot.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        foot.grid_columnconfigure(0, weight=1)
        self.f_msg = font(12)
        self.msg = ctk.CTkLabel(foot, text="", font=self.f_msg, text_color=C["sub"], anchor="w", height=20)
        self.msg.grid(row=0, column=0, sticky="w")
        self.ver_lbl = ctk.CTkLabel(foot, text=f"v{__version__}", font=font(11), text_color=C["muted"], height=20)
        self.ver_lbl.grid(row=0, column=1, sticky="e")
        self.ver_lbl.configure(cursor="hand2")
        clickable(self.ver_lbl, lambda: self.app_update() if self.release else self.toggle_changes())
        root.bind("<Escape>", lambda e: self._drawer_close() if self._drawer_open else None)
        ByKeyboard(root, C["green"])
        root.bind("<MouseWheel>", self._drawer_wheel, add="+")  # an open list closes by it, too
        root.bind("<Next>", lambda e: self._drawer_scroll(1))  # page down, page up
        root.bind("<Prior>", lambda e: self._drawer_scroll(-1))
        wrap.bind("<Configure>", lambda e: self._drawer_follow_soon(), add=True)

        self._bars = Bars(32)  # fallback when the real spectrum isn't available
        self._spec = service.spectrum
        self._viz_levels = [0.0] * 32
        self._following = False
        self._follow_job = None
        self._focus_job = None
        self._meter = None
        self._tray_frame_at = self._bars_at = 0.0
        self._told_old_driver = False
        self._ask_kind = False  # which keyboard it is: True once the window is there, None once asked
        self._fine = False  # the graph is running and needs the fine timer
        self._tray_animating = False
        self._fill_playlists()
        self._tick()
        repeat(self.root, self._animate)
        _no_full_repaint(self.root, self.viz)
        self.load_playlists(quiet=True)
        self.root.after(1500, self._after_update)
        self.root.after(50, lambda: self.root.after(700, lambda: setattr(self, "_ask_kind", True)))  # 700 ms after it runs
        self.root.after(15_000, self._daily_look)
        if self.cfg.guide_open:  # it was open last time: open it again, without the slide
            self.root.after(500, lambda: self._drawer_show("guide", animate=False))

    # ---- layout -----------------------------------------------------------

    def _set_icon(self) -> None:
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            from .logo import ensure_ico
            ico = ensure_ico(APP_DIR / "icon.ico")
            # customtkinter sets its own icon shortly after start; override it afterwards.
            def apply_icon():
                self.root.iconbitmap(str(ico))
                self.root.iconbitmap(default=str(ico))  # dialogs such as the colour picker too
                try:  # exact-size icons, so the taskbar one isn't a blurry shrunk copy
                    import ctypes
                    from .logo import set_window_icon
                    set_window_icon(ctypes.windll.user32.GetParent(self.root.winfo_id()), ico)
                except Exception as e:  # noqa: BLE001
                    log.debug("window icon: %s", e)
            self.root.after(250, apply_icon)
        except Exception as e:  # noqa: BLE001
            log.debug("icon: %s", e)

    def _build_header(self, master) -> ctk.CTkFrame:
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.grid_columnconfigure(1, weight=1)
        from .logo import LOCKUP_PNG
        lockup = Image.open(LOCKUP_PNG).convert("RGBA")  # the icon with the drawn name
        lockup = ctk.CTkImage(lockup, size=(round(LOCKUP_H * lockup.width / lockup.height), LOCKUP_H))
        ctk.CTkLabel(f, image=lockup, text="", height=LOCKUP_H).grid(row=0, column=0)
        sc = ctk.ScalingTracker.get_widget_scaling(f)  # drawn: a label this small gets uneven corners
        tag = ctk.CTkImage(_pill_image(round(46 * sc), round(16 * sc), C["amber"], C["amber"], 1), size=(46, 16))
        ctk.CTkLabel(f, text="ALPHA", image=tag, compound="center", font=font(9, True), text_color="#000000",
                     fg_color="transparent", width=46, height=16).grid(row=0, column=1, sticky="w", padx=(12, 0))
        pills = ctk.CTkFrame(f, fg_color="transparent")
        pills.grid(row=0, column=2, sticky="e")
        self.pill_kb = Pill(pills)
        self.pill_kb.grid(row=0, column=0, padx=(0, 6))
        self.pill_sp = Pill(pills)
        self.pill_sp.grid(row=0, column=1)
        self.guide_btn = ghost_button(pills, "Guide", self.toggle_guide)
        self.guide_btn.grid(row=0, column=2, padx=(6, 0))
        self.pin_btn = ghost_button(pills, PIN, self.toggle_pin, width=PILL_H, font_=icon_font(13))
        self.pin_btn.grid(row=0, column=3, padx=(6, 0))
        self._pin_show()
        Tooltip(self.pin_btn, lambda: ("Always in front – click to unpin" if self.cfg.on_top
                                       else "Keep the window in front of all others"))
        self.pill_kb.set(C["muted"], "Keyboard")
        self.pill_sp.set(C["muted"], "Spotify")
        Tooltip(self.pill_kb, self._kb_info)
        Tooltip(self.pill_sp, self._sp_info)
        return f

    def _pin_show(self) -> None:
        on = self.cfg.on_top
        self.pin_btn.configure(text=PINNED if on else PIN, text_color=C["green"] if on else C["muted"],
                               border_color=brand.ACCENT_DIM if on else PILL_BORDER)
        self._topmost(on)

    def _topmost(self, on: bool) -> None:
        """For the window and what is open in front of it: alone, it would cover its own dialogs, and those that
        hold the mouse then make the app look frozen."""
        self.root.attributes("-topmost", on)
        for w in self.root.winfo_children():
            if isinstance(w, ctk.CTkToplevel):
                if not w.overrideredirect():  # the colour popup always is
                    w.attributes("-topmost", on)
                w.lift()

    def toggle_pin(self) -> None:
        self.cfg.on_top = not self.cfg.on_top
        self._apply()
        self._pin_show()
        self.say("The window stays in front." if self.cfg.on_top else "The window no longer stays in front.")

    def _kb_info(self) -> str:
        s, c = self.service.status, self.cfg
        if not s["keyboard"]:
            return ("Keyboard not found\n"
                    "Plug it in with a USB data cable;\nthe app looks for it every 2 seconds.")
        fw = s.get("fw") or 0
        lines = ["Keyboard connected"]
        if s.get("old_driver"):
            lines.append("The original driver is running too:\nuninstall FlowPlaylist in Windows Settings > Apps")
        lines.append("Firmware: " + (f"{brand.FIRMWARE} {updater.version_name(fw)}" if fw else
                                     "original (one colour for all keys)" if c.rgb else "original"))
        lines.append("Lights: green only" if not c.rgb else f"Lights: {LED_MODES.get(c.led_mode, c.led_mode)}"
                     + ("" if c.led_mode == "off" else f", {c.led_brightness}%"))
        if getattr(self.service, "_dark", False):
            lines.append(("Lights and screen are" if c.rgb else "Screen is") + " off (PC asleep or screen off)")
        elif s.get("resting"):
            lines.append("Resting (no music for a while, or night hours)")
        knob = s.get("knob")
        if knob is not None:
            lines.append(f"Volume knob: {knob}%  ({VOLUME_MODES.get(c.volume_mode, '')})")
        lines.append(f"Progress bar: {PROGRESS_STYLES.get(c.progress_style, '')}")
        st = s.get("kb_stats")
        if fw >= 6:
            self.service.refresh_stats()  # the keyboard sends fresh numbers about once a second
        if st:
            used = st["total_kb"] - st["free_kb"]
            up = st["uptime"]
            up_txt = (f"{up // 86400} d {up % 86400 // 3600} h" if up >= 86400 else
                      f"{up // 3600} h {up % 3600 // 60} min" if up >= 3600 else f"{up // 60} min {up % 60} s")
            lines += ["",
                      f"Keyboard chip: {st['busy']} % busy (mostly drawing the screen)",
                      f"Keyboard chip: {st['mhz']} MHz · {st['temp']} °C · {st['loops_k']}k loops/s",
                      f"Keyboard memory: {used} of {st['total_kb']} KB used",
                      f"Keyboard running for {up_txt}"]
        elif fw:
            lines += ["", "Keyboard usage needs Pepinot v0.6 or newer"]
        lines += self._pc_usage()
        last = s.get("last_button")
        if last:
            ago = int(time.monotonic() - s["last_button_at"])
            when = (f"{ago} s ago" if ago < 120 else f"{ago // 60} min ago" if ago < 7200
                    else f"{ago // 3600} h ago")
            lines.append(f"Last key: {BUTTON_NAMES.get(last, last)}  ({when})")
        return "\n".join(lines)

    def _pc_usage(self) -> list[str]:
        """PC and app CPU / memory for the Keyboard tooltip (psutil)."""
        try:
            import psutil
        except ImportError:
            return []
        if getattr(self, "_proc", None) is None:
            self._proc = psutil.Process()
            self._proc.cpu_percent(None)  # the first reading is always 0: prime it
            psutil.cpu_percent(None)
        vm = psutil.virtual_memory()
        app_cpu = self._proc.cpu_percent(None) / (psutil.cpu_count() or 1)
        return [f"PC: CPU {psutil.cpu_percent(None):.0f} % · RAM {vm.used / 2**30:.1f} of {vm.total / 2**30:.1f} GB",
                f"This app: CPU {app_cpu:.1f} % · RAM {self._proc.memory_info().rss / 2**20:.0f} MB",
                ""]

    def _sp_info(self) -> str:
        s, c = self.service.status, self.cfg
        st = s["spotify"]
        if not s["user"]:
            return {
                "No Client ID": "Spotify is not set up\nPaste your Client ID below and press Connect.",
                "Not set up": ("Connecting to Spotify" if c.client_id else
                               "Spotify is not set up\nPaste your Client ID below and press Connect."),
                "Refused": "Spotify refuses the login\nIs this account under User Management in your Spotify app, and does "
                           "the app's owner have Premium? Then press Connect.",
                "Not logged in": "Not logged in\nPress Connect to log in to Spotify.",
                "Login expired": "Login expired\nPress Connect to log in again.",
                "Offline": "Spotify can't be reached\nCheck the internet connection; the app keeps retrying.",
            }.get(st, f"Spotify: {st}")
        lines = [f"Logged in as {s['user']}"]
        if st != "Connected":
            lines.append(f"Status: {st}")
        if s["title"]:
            lines.append(("Playing: " if s["playing"] else "Paused: ") + f"{s['title']} – {s['artist']}")
            liked = s.get("liked")
            if liked is not None:
                lines.append("In your Liked Songs" if liked else "Not in your Liked Songs")
        else:
            lines.append("Nothing playing – start Spotify on any device")
        lines.append(f"Playlist key adds to: {c.add_playlist_name or 'not chosen'}")
        return "\n".join(lines)

    def _build_now_playing(self, master) -> ctk.CTkFrame:
        f = self._np_card = card(master)
        self._np_shown: tuple | None = None
        self._np_full = ("", "")  # title and artist, uncut
        self.placeholder = ctk.CTkImage(placeholder_cover(), size=(COVER, COVER))
        self.cover = ctk.CTkLabel(f, image=self.placeholder, text="", width=COVER, height=COVER)
        self.cover.grid(row=0, column=0, rowspan=3, padx=16, pady=(16, 10))
        self.np_kicker = ctk.CTkLabel(f, text="", font=font(11, True), text_color=C["green"], anchor="w",
                                      height=18)
        self.np_kicker.grid(row=0, column=1, sticky="sw", padx=(0, 16), pady=(18, 0))
        # spectrum strip across the bottom of the card (bass left, treble right)
        scale = ctk.ScalingTracker.get_window_scaling(self.root)
        self._viz_scale = scale
        self._viz_h = int(66 * scale)
        self.viz = ctk.CTkCanvas(f, height=self._viz_h, bg=C["card"], highlightthickness=0, bd=0)
        self.viz.grid(row=3, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))
        if not self.cfg.audio_graph:
            self.viz.grid_remove()
        self._viz_item = self.viz.create_polygon(0, 0, 0, 0, 0, 0, outline="", fill=C["idle"])
        self._viz_drawn: tuple | None = None  # width, height, playing, the top of each bar
        self._viz_fold = 1.0 if self.cfg.audio_graph else 0.0  # 0..1: bars sink away / rise when the graph is switched off / on
        self._fold_job = None
        # show / hide the graph: a small button in the card's top-right corner
        self.graph_btn = ghost_button(f, "\uE9D2", self._toggle_graph, width=PILL_H, font_=icon_font(13))
        self.graph_btn.place(relx=1.0, x=-14, y=14, anchor="ne")
        self._graph_btn_state()
        Tooltip(self.graph_btn, lambda: ("Audio graph on – click to hide it" if self.cfg.audio_graph
                                         else "Audio graph off – click to show it"))
        self.f_title, self.f_title_u = font(18, True), ctk.CTkFont(family=FAMILY, size=18, weight="bold",
                                                                   underline=True)
        self.f_artist, self.f_artist_u = font(13), ctk.CTkFont(family=FAMILY, size=13, underline=True)
        self.np_title = ctk.CTkLabel(f, text="", font=self.f_title, text_color=C["text"], anchor="w", height=28)
        self.np_title.grid(row=1, column=1, sticky="w", padx=(0, 16))
        self._link(self.np_title, lambda: self._np_links.get("track"), self.f_title, self.f_title_u)
        self.np_title._enabled = False  # Tab leaves it out while there is nothing to open
        # artists: one link per artist, rebuilt when the song changes
        self.np_artist = ctk.CTkFrame(f, fg_color="transparent", height=20)
        self.np_artist.grid(row=2, column=1, sticky="nw", padx=(0, 16), pady=(0, 6))
        self._np_links: dict = {}
        self._np_artist_key = None
        self._artists_cut = False
        for w in (self.np_title, self.np_artist):  # the whole names when they don't fit
            Tooltip(w, lambda: "\n".join(self._np_full) if self._artists_cut or fit(
                self._np_full[0], self.f_title, SONG_W) != self._np_full[0] else "")
        if brand.PUBLIC:  # song names and covers must be shown with Spotify's logo (at least 70 px wide)
            logo_img = Image.open(Path(__file__).resolve().parent / "assets" / "spotify_logo.png")
            w = 74
            mark = ctk.CTkLabel(f, text="", image=ctk.CTkImage(logo_img, size=(w, round(w * logo_img.height / logo_img.width))),
                                height=22, cursor="hand2")
            mark.place(relx=1.0, x=-58, y=28, anchor="e")
            clickable(mark, lambda: self._open_spotify(
                *(self._np_links.get("track") or ("spotify:", "https://open.spotify.com"))))
            Tooltip(mark, lambda: "Open Spotify")
        return f

    def _build_account(self, master) -> ctk.CTkFrame:
        f = card(master, "Spotify account")

        # logged out
        out = self.acc_out = ctk.CTkFrame(f, fg_color="transparent")
        out.grid_columnconfigure(0, weight=1)
        hint = ctk.CTkFrame(out, fg_color="transparent")
        hint.grid(row=0, column=0, sticky="w", pady=(0, 8))
        ctk.CTkLabel(hint, text="Paste the Client ID of your app from", font=font(12), text_color=C["sub"],
                     height=18).grid(row=0, column=0)
        link = ctk.CTkLabel(hint, text="developer.spotify.com", font=font(12), text_color=C["green"],
                            height=18, cursor="hand2")
        link.grid(row=0, column=1, padx=(4, 0))
        clickable(link, lambda: webbrowser.open(DASHBOARD_URL))
        steps = ctk.CTkLabel(out, text="Step by step", font=font(12), text_color=C["green"], height=18, cursor="hand2")
        steps.grid(row=0, column=1, sticky="e", pady=(0, 8))
        clickable(steps, self.connect_guide)

        self.client_entry = ctk.CTkEntry(out, placeholder_text="Client ID", height=38, corner_radius=8,
                                         fg_color=C["field"], border_color=C["outline"], border_width=1,
                                         text_color=C["text"], placeholder_text_color=C["muted"], font=font(13))
        self.client_entry.grid(row=1, column=0, sticky="ew", padx=(0, 10))
        if self.cfg.client_id:
            self.client_entry.insert(0, self.cfg.client_id)
        self._client_menu = tk.Menu(self.client_entry, tearoff=0, bg=C["field"], fg=C["text"], bd=0,
                                    activebackground=C["field_hover"], activeforeground=C["text"],
                                    disabledforeground=C["muted"])
        self.client_entry.bind("<Button-3>", self._entry_menu)
        self.client_entry.bind("<Return>", lambda e: self._login_stop or self.login())  # no second one cancels it
        self.btn_login = ctk.CTkButton(out, text="Connect", command=self.login, width=116, height=38,
                                       corner_radius=19, fg_color=C["green"], hover_color=C["green_hover"],
                                       text_color="#000000", text_color_disabled=brand.ACCENT_OFF, font=font(14, True))
        self.btn_login.grid(row=1, column=1)

        redir = ctk.CTkFrame(out, fg_color="transparent")
        redir.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        redir.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(redir, text="Copy for the form", font=font(12), text_color=C["muted"], height=24).grid(
            row=0, column=0, sticky="w")
        for col, (name, text) in enumerate((("App name", FORM_NAME), ("App description", FORM_ABOUT),
                                            ("Redirect URI", self.cfg.redirect_uri)), 1):
            b = ghost_button(redir, name, lambda n=name, t=text: self.copy_text(n, t))
            b.grid(row=0, column=col, padx=(8, 0))
            Tooltip(b, lambda t=text: t)
        if brand.PUBLIC:
            terms = ctk.CTkFrame(out, fg_color="transparent")
            terms.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
            ctk.CTkLabel(terms, text="By connecting you accept the", font=font(12), text_color=C["muted"], height=18).grid(
                row=0, column=0)
            link = ctk.CTkLabel(terms, text="terms of use and privacy notes", font=font(12), text_color=C["green"],
                                height=18, cursor="hand2")
            link.grid(row=0, column=1, padx=(4, 0))
            clickable(link, lambda: self._drawer_show("about"))

        # logged in
        inn = self.acc_in = ctk.CTkFrame(f, fg_color="transparent")
        inn.grid_columnconfigure(1, weight=1)
        av = Box(inn, width=40, height=40, corner_radius=20, fg_color=C["green"])
        av.grid(row=0, column=0, rowspan=2, padx=(0, 12))
        av.grid_propagate(False)
        self.avatar = ctk.CTkLabel(av, text="?", text_color="#000000", font=font(16, True), fg_color="transparent",
                                   width=20, height=20)
        self.avatar.place(relx=0.5, rely=0.5, anchor="center")
        self.avatar_frame = av
        self.avatar_pic = ctk.CTkLabel(inn, text="", width=40, height=40)
        self._avatar_url: str | None = None
        self.user_cap = ctk.CTkLabel(inn, text="", font=font(11), text_color=C["muted"], anchor="w", height=16)
        self.user_cap.grid(row=0, column=1, sticky="sw")
        self.f_user = font(15, True)
        self.user_lbl = ctk.CTkLabel(inn, text="", font=self.f_user, text_color=C["text"], anchor="w", height=22)
        self.user_lbl.grid(row=1, column=1, sticky="nw")
        ghost_button(inn, "Log out", self.logout).grid(row=0, column=2, rowspan=2)
        return f

    def _build_keyboard(self, master) -> ctk.CTkFrame:
        f = card(master, "Keyboard")
        self.gear_btn = ghost_button(f, GEAR, self.toggle_settings, width=PILL_H, font_=icon_font(13))
        self.gear_btn.grid(row=0, column=2, sticky="e", padx=18, pady=(14, 6))
        Tooltip(self.gear_btn, lambda: "Back to the tabs" if self._tab_now == "Settings" else "Settings")
        self.tabs = SegmentedButton(
            f, values=self._tab_names(), command=self._switch_tab, height=38,
            font=font(15), corner_radius=10,
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.tabs.grid(row=1, column=0, columnspan=3, sticky="ew", padx=18, pady=(2, 12))
        ctk.CTkFrame(f, height=2, fg_color=C["border"]).grid(row=2, column=0, columnspan=3, sticky="ew",
                                                             padx=0, pady=(0, 8))
        self.tabs.set("Buttons")
        host = ctk.CTkFrame(f, fg_color=C["card"], corner_radius=0)
        host.grid(row=3, column=0, columnspan=3, sticky="nsew", padx=2, pady=(0, 7))  # clear of the round corners
        host.grid_rowconfigure(0, weight=1)
        host.grid_columnconfigure(0, weight=1)
        self.tab_buttons = self._build_buttons_tab(host)
        self.tab_lights = self._build_lights_tab(host)
        self.tab_display = self._build_display_tab(host)
        self._refresh_rest()
        self.tab_effects = self._build_effects_tab(host)
        self.tab_settings = self._build_settings(host)
        self._tabs = {"Buttons": self.tab_buttons, "Lights": self.tab_lights, "Effects": self.tab_effects,
                      "Display": self.tab_display, "Settings": self.tab_settings}
        # All tabs share one grid cell and are simply raised: switching is instant and the window
        # keeps its size (the cell is as tall as the tallest tab).
        for t in self._tabs.values():
            t.grid(row=0, column=0, sticky="nsew")
        self.tab_buttons.tkraise()
        self._tab_host, self._tab_now, self._tab_back = host, "Buttons", "Buttons"
        return f

    def _tab_names(self) -> list[str]:
        return ["Buttons", "Lights", "Effects", "Display"] if self.cfg.rgb else ["Buttons", "Display"]

    def _pick_key_lights(self, label: str) -> None:
        """RGB, or the older keyboard with green lights that nothing but its own switch can change."""
        rgb = next(k for k, t in KEY_LIGHTS.items() if t == label)
        if not self.cfg.kind_chosen:
            self.cfg.kind_chosen = True
            self._save()
        if rgb == self.cfg.rgb:
            return
        self.cfg.rgb = rgb
        self.m_lights.set(label)
        self._save()
        self.service.config = self.cfg.copy()
        self._refresh_rest()
        self._rest_box_show()
        self.tabs.change_values(self._tab_names())
        if self._tab_back not in self._tab_names():
            self._tab_back = "Buttons"
        if hasattr(self, "_drawer_pages"):
            page = self._drawer_pages["guide"]

            def rewrite() -> None:
                page.show(page._doc[0], guide_sections(rgb))

            if self._drawer_open and self._drawer_page_name == "guide":
                self._stage.fade(page, rewrite)
                self._guide_focus(self._tab_now)
            else:
                rewrite()
        self.say("Saved." if rgb else "Saved. The lights only have the switch on the keyboard.")

    def _switch_tab(self, name: str) -> None:
        """The pages slide past, like swiping on a phone, in the direction the highlight moves."""
        old, self._tab_now = self._tab_now, name
        if name != old:
            on = name == "Settings"
            self.gear_btn.configure(text_color=C["green"] if on else C["sub"],
                                    border_color=C["green"] if on else PILL_BORDER)
            if on:
                self._tab_back = old
            order = list(self._tabs)

            def change() -> None:
                if name == "Display":
                    self._refresh_oled()
                self._tabs[name].tkraise()

            self._push(self._tab_host, change, 1 if order.index(name) > order.index(old) else -1, C["card"])
        if self._drawer_open and self._drawer_page_name == "guide":
            if self._focus_job:
                self.root.after_cancel(self._focus_job)
            self._focus_job = self.root.after(40, self._guide_follow, name)  # let the tab draw first

    def _go_tab(self, name: str) -> None:
        self.tabs.set(name if name != "Settings" else "")  # the settings aren't one of the tabs
        self._switch_tab(name)

    def toggle_settings(self) -> None:
        self._close_popup()
        self._go_tab(self._tab_back if self._tab_now == "Settings" else "Settings")

    def _push(self, area, change, side: int, back: str) -> None:
        self._stage.push(area, change, side, ctk.ScalingTracker.get_window_scaling(self.root), back)

    def _flow(self, area, change, options: SegmentedButton, before: str, slots, below) -> None:
        """Another option of a page: what differs slides, in the direction the highlight moves."""
        order = options.cget("values")
        side = 1 if before not in order or order.index(options.get()) >= order.index(before) else -1

        def go() -> None:
            with still():
                change()

        self._stage.flow(area, go, side, ctk.ScalingTracker.get_window_scaling(self.root), C["card"], slots, below)

    def _slot(self, master, height: int) -> ctk.CTkFrame:
        """A place of fixed height for whatever an option needs, so nothing below it moves."""
        f = ctk.CTkFrame(master, fg_color="transparent", height=height)
        f.grid_propagate(False)
        f.grid_rowconfigure(0, weight=1)
        f.grid_columnconfigure(0, weight=1)
        return f

    def _guide_follow(self, tab: str) -> None:
        self._focus_job = None
        if self._drawer_open and self._drawer_page_name == "guide":
            self._guide_focus(tab)

    def _build_buttons_tab(self, master) -> ctk.CTkFrame:
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.grid_columnconfigure(1, weight=1)
        self.f_row, self.f_row_b = font(13), font(13, True)

        self.m_add = option_menu(f, self._pick_add)
        self.m_multi = option_menu(f, self._pick_mode)
        self.m_multi.configure(values=list(MULTI_MODES.values()))
        self.m_multi.set(MULTI_MODES[self.cfg.multi_mode])
        self.m_play = option_menu(f, self._pick_play)
        self.m_vol = option_menu(f, self._pick_volume)
        self.m_vol.configure(values=list(VOLUME_MODES.values()))
        self.m_vol.set(VOLUME_MODES[self.cfg.volume_mode])

        rows = [  # in the keyboard's order: (key for the live press highlight, icon, label, widget or text)
            ("like", ICONS["like"], "Like", "Saves to Liked Songs, twice to unlike"),
            ("multi", MULTI_KEY, "Multifunction", self.m_multi),
            (None, ICONS["play"], "Playlist to play", self.m_play),
            ("playlist", PLAYLIST_KEY, "Playlist", self.m_add),
            ("previous", "", "Previous", "Previous song"),
            ("pause", "", "Play/Pause", "Play or pause"),
            ("next", "", "Next", "Next song"),
            ("knob", ICONS["volume"], "Volume knob", self.m_vol),
        ]
        self._play_row: list = []
        self._rows: dict = {}
        for i, (key, icon, name, what) in enumerate(rows):
            ic = ctk.CTkLabel(f, text=icon, font=key_font(icon, 15), text_color=C["green"], width=22, height=32)
            ic.grid(row=i, column=0, padx=(18, 10), pady=4)
            lb = ctk.CTkLabel(f, text=name, font=self.f_row, text_color=C["text"], anchor="w", height=32)
            lb.grid(row=i, column=1, sticky="w", pady=4)
            if isinstance(what, str):
                w = ctk.CTkLabel(f, text=what, font=font(12), text_color=C["muted"], anchor="e", height=32)
                w.grid(row=i, column=2, sticky="e", padx=(8, 18), pady=4)
            else:
                w = what
                w.grid(row=i, column=2, sticky="e", padx=(8, 18), pady=4)
            if key:
                self._rows[key] = lb
            else:
                ic.configure(text_color=C["muted"], font=icon_font(12))
                lb.configure(text_color=C["sub"])
                self._play_row = [ic, lb, w]
        reload = ghost_button(f, "Reload", self.load_playlists)
        reload.grid(row=3, column=1, sticky="e")
        Tooltip(reload, lambda: "Look for new playlists on Spotify")
        return f

    def _build_settings(self, master) -> ctk.CTkFrame:
        """Behind the gear: what is set once, for the keyboard and for the app."""
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.grid_columnconfigure(1, weight=1)

        def caption(row: int, text: str, top: int) -> None:
            ctk.CTkLabel(f, text=text, font=font(11, True), text_color=C["muted"], anchor="w", height=18).grid(
                row=row, column=0, columnspan=3, sticky="w", padx=18, pady=(top, 2))

        def line(row: int, text: str, widget, right: int = 18) -> ctk.CTkLabel:
            """A name, a grey note that _refresh fills in, and what it is set with."""
            ctk.CTkLabel(f, text=text, font=font(13), text_color=C["text"], anchor="w", height=32).grid(
                row=row, column=0, sticky="w", padx=(18, 10), pady=4)
            note = ctk.CTkLabel(f, text="", font=font(12), text_color=C["muted"], anchor="e", height=32)
            note.grid(row=row, column=1, sticky="e", padx=(0, 2), pady=4)
            widget.grid(row=row, column=2, sticky="e", padx=(10, right), pady=4)
            return note

        def switch(on: bool, command) -> Switch:
            sw = Switch(f, text="", width=46, progress_color=C["green"], button_color="#FFFFFF",
                        button_hover_color="#E6E6E6", fg_color=C["field_hover"], command=command)
            if on:
                sw.select()
            return sw

        caption(0, "KEYBOARD", 6)
        self.m_lights = option_menu(f, self._pick_key_lights)
        self.m_lights.configure(values=list(KEY_LIGHTS.values()), width=150)
        self.m_lights.set(KEY_LIGHTS[self.cfg.rgb])
        line(1, "Keyboard version", self.m_lights)
        self.set_knob = line(2, "Volume knob", ghost_button(f, "Calibrate", self.calibrate_knob))
        self.set_fw = line(3, "Keyboard software", ghost_button(f, "Update or restore", self.keyboard_software))

        ctk.CTkFrame(f, height=1, fg_color=C["border"]).grid(row=4, column=0, columnspan=3, sticky="ew",
                                                             padx=18, pady=(8, 4))
        caption(5, "APP", 4)
        self.sw_autostart = switch(False, self._toggle_autostart)
        try:
            from . import autostart
            if autostart.is_enabled():
                self.sw_autostart.select()
        except Exception:  # noqa: BLE001
            self.sw_autostart.configure(state="disabled")
        line(6, "Start with Windows", self.sw_autostart, 6)
        self.sw_tray = switch(self.cfg.tray_animation, self._toggle_tray_anim)
        line(7, "Animated tray icon", self.sw_tray, 6)
        self.sw_updates = switch(self.cfg.update_check, self._toggle_update_check)
        if appupdate.home():  # a copy that runs from its source can't update itself
            line(8, "Look for updates once a day", self.sw_updates, 6)
        self.btn_updates = ghost_button(f, "Look for updates", self.app_update)
        self.set_ver = line(9, f"{brand.NAME} version", self.btn_updates)
        self.set_ver.configure(text=f"v{__version__}")
        return f

    def _swatch_row(self, master, current_fn, on_pick) -> ctk.CTkFrame:
        """A row of colour dots (the 8 colours, up to 4 saved ones, +) right in the tab.
        fr.rebuild() redraws it (selected colour, saved colours)."""
        fr = ctk.CTkFrame(master, fg_color="transparent")
        fr._state = None
        fr._dots = {}

        def ring(col: str, cur: str) -> str:
            return C["card"] if col.upper() != cur else C["green"] if cur == "#FFFFFF" else "#FFFFFF"

        def chosen(col: str) -> None:
            on_pick(col.upper())
            build()

        def build() -> None:
            cur = (current_fn() or "").upper()
            saved = [c for c in self.cfg.custom_colors if c not in SWATCHES][:4]
            if fr._state == (cur, tuple(saved)):
                return
            same_dots = fr._state is not None and fr._state[1] == tuple(saved)
            fr._state = (cur, tuple(saved))
            if same_dots:  # only the ring moves; making the row anew takes long enough to be felt
                for col, b in fr._dots.items():
                    self._set(b, border_color=ring(col, cur))
                return
            for w in fr.winfo_children():
                w.destroy()
            fr._dots = {}
            for k, col in enumerate(SWATCHES + saved):
                b = RoundButton(fr, text="", width=26, height=26, corner_radius=13, fg_color=col, hover_color=col,
                                  border_width=2,
                                  border_color=ring(col, cur), command=lambda col=col: chosen(col))
                fr._dots[col] = b
                if k >= len(SWATCHES):
                    b.bind("<Button-3>", lambda e, col=col: (self._remove_saved(col), self._rebuild_swatches()))
                b.grid(row=0, column=k, padx=2)
            ctk.CTkButton(fr, text="+", width=26, height=26, corner_radius=13, fg_color=C["field"],
                          hover_color=C["field_hover"], text_color=C["sub"], font=font(15),
                          command=lambda: self._ask_custom(current_fn(), chosen)).grid(
                row=0, column=len(SWATCHES) + len(saved), padx=(6, 0))

        fr.rebuild = build
        self.__dict__.setdefault("_swatch_rows", []).append(fr)
        build()
        return fr

    def _rebuild_swatches(self) -> None:
        for fr in getattr(self, "_swatch_rows", []):
            fr.rebuild()

    # ---- effect editor -------------------------------------------------------------------------
    # One effect is edited at a time: its colour mode (one colour / per key / opposite), the colour
    # row (one colour), and six keys showing what each key flashes. Clicking a key sets its
    # brightness, whether it keeps its own colour, and (per key) its colour.

    def _fx_mode(self) -> str:
        v = getattr(self.cfg, self._fx_field)
        return "perkey" if v == "perkey" else "invert" if v == "invert" else "single"

    def _fx_select(self, label: str) -> None:
        self._close_popup()
        before = next(k for k, v in FX_EDIT.items() if v == self._fx_field)
        self._fx_field = FX_EDIT[label]
        self._flow(self.tab_effects, self._fx_refresh, self.fx_seg, before, [(self._fx_show, self._fx_hint_slot)],
                   self.fx_seg)

    def _fx_set_mode(self, label: str) -> None:
        f = self._fx_field
        mode = FX_COLOR_MODES[label]
        before = next(k for k, v in FX_COLOR_MODES.items() if v == self._fx_mode())
        cur = getattr(self.cfg, f)
        if cur.startswith("#"):
            setattr(self.cfg, f + "_one", cur)
        if mode == "single":
            self._set_fx(f, getattr(self.cfg, f + "_one"))
        else:
            self._set_fx(f, mode)
        self._flow(self.tab_effects, self._fx_refresh, self.fx_mode_seg, before, [self._fx_slot], self.fx_mode_seg)

    def _fx_pick_one(self, col: str) -> None:
        f = self._fx_field
        setattr(self.cfg, f + "_one", col)
        self._set_fx(f, col)
        self._fx_refresh()

    def _fx_key_colors(self) -> list[str]:
        """What each key flashes in the effect being edited (for the on-screen keys)."""
        f, cfg = self._fx_field, self.cfg
        base = self._preview_colors(raw=True)
        mode = self._fx_mode()
        if mode == "perkey":
            cols = list(getattr(cfg, f + "_keys"))
        elif mode == "invert":
            from .service import opposite
            cols = ["#%02X%02X%02X" % opposite(tuple(int(b[i:i + 2], 16) for i in (1, 3, 5))) for b in base]
        else:
            cols = [getattr(cfg, f)] * 6
        skip, bright = getattr(cfg, f + "_skip"), getattr(cfg, f + "_bright")
        return [dim_preview(base[k] if skip[k] else cols[k], bright[k]) for k in range(6)]

    def _fx_refresh(self) -> None:
        if not hasattr(self, "_fx_btns"):
            return
        f = self._fx_field
        mode = self._fx_mode()
        self.fx_mode_seg.set(next(k for k, v in FX_COLOR_MODES.items() if v == mode))
        (self.fx_swatches.grid if mode == "single" else self.fx_swatches.grid_remove)()
        (self.fx_note.grid if mode != "single" else self.fx_note.grid_remove)()
        self._set(self.fx_note, text="Each key flashes the opposite of its light" if mode == "invert"
                  else "Every key flashes in its own colour")
        self.fx_swatches.rebuild()
        skip = getattr(self.cfg, f + "_skip")
        for i, (b, col) in enumerate(zip(self._fx_btns, self._fx_key_colors())):
            editing = self._popup is not None and self._popup_key == 10 + i
            self._set(b, fg_color=col, hover_color=col, text_color=text_on(col),
                      border_color="#FFFFFF" if editing else ("#5A5A5A" if skip[i] else C["card"]))
        self._set(self.fx_keys_hint, text={
            "single": "Click a key for its brightness, or to keep its own colour",
            "perkey": "Click a key to choose its colour and brightness",
            "invert": "Click a key for its brightness",
        }[mode])
        self._fx_show_refresh()

    def _fx_show_refresh(self) -> None:
        """The 'when does it show' row: a plain question, its switch or choices, and a sentence
        saying exactly what will happen."""
        f, cfg = self._fx_field, self.cfg
        wave = getattr(cfg, FX_WAVE[f])
        if f == "reactive_color":
            scope = cfg.reactive_scope if cfg.reactive_keys else "none"
            labels = PRESS_SCOPE_LABELS
            self._set(self.fx_show_lbl, text="Light up when a key is pressed")
            desc = {
                ("key", False): "The key you press flashes in the colour below, then goes back to its normal light.",
                ("key", True): "The key you press flashes, and a smaller ripple spreads to the keys next to it.",
                ("all", False): "Pressing any key flashes all keys at once in the colour below.",
                ("all", True): "Pressing a key sends a wave of light from that key across all keys.",
            }.get((scope, wave), "Off: pressing a key doesn't change the lights.")
        else:
            when = "starts" if f == "play_color" else "pauses"
            scope = getattr(cfg, "play_effect" if f == "play_color" else "pause_effect")
            labels = FX_SCOPE_LABELS
            self._set(self.fx_show_lbl, text=f"Flash when music {when}")
            desc = {
                ("key", False): f"When music {when}, only the Play/Pause key flashes in the colour below.",
                ("key", True): f"When music {when}, the Play/Pause key flashes and a smaller ripple spreads "
                               "to the keys next to it.",
                ("all", False): f"When music {when}, all keys flash at once in the colour below.",
                ("all", True): f"When music {when}, a wave of light runs from the Play/Pause key across "
                               "all keys.",
            }.get((scope, wave), f"Off: the lights don't react when music {when}.")
        on = scope != "none"
        if self.fx_scope.cget("values") != list(labels.values()):  # only when switching effect
            self.fx_scope.configure(values=list(labels.values()))
        self.fx_scope.set(labels.get(scope, labels["key"]))
        (self.sw_wave.select if wave else self.sw_wave.deselect)()
        self.sw_wave.configure(state="normal" if on else "disabled")
        self._set(self.fx_wave_lbl, text_color=C["text"] if on else C["muted"])
        self._set(self.fx_show_desc, text=desc, text_color=C["sub"] if on else C["muted"])

    def _fx_key_clicked(self, i: int) -> None:
        f, cfg = self._fx_field, self.cfg
        mode = self._fx_mode()

        def pick(col: str) -> None:
            keys = list(getattr(cfg, f + "_keys"))
            keys[i] = col
            setattr(cfg, f + "_keys", keys)
            lst = list(getattr(cfg, f + "_skip"))
            lst[i] = False  # choosing a colour means: this key does flash in it
            setattr(cfg, f + "_skip", lst)
            self._set_fx(f, "perkey")
            self._fx_refresh()

        def bright(v: int) -> None:
            lst = list(getattr(cfg, f + "_bright"))
            lst[i] = v
            setattr(cfg, f + "_bright", lst)
            self.service.config = cfg.copy()
            self._fx_refresh()

        def keep(on: bool) -> None:
            lst = list(getattr(cfg, f + "_skip"))
            lst[i] = on
            setattr(cfg, f + "_skip", lst)
            self._save_lights()
            self._fx_refresh()

        skip = getattr(cfg, f + "_skip")[i]
        self._color_popup(self._fx_btns[i], KEY_NAMES[i], getattr(cfg, f + "_keys")[i], pick,
                          colors=mode == "perkey",
                          bright=(getattr(cfg, f + "_bright")[i], bright,
                                  "Brightness in this effect" + ("  (100 % = unchanged)" if skip else "")),
                          skip=(skip, keep), reopen=lambda: self._fx_key_clicked(i), key=10 + i)

    def _on_fx_brightness(self, value: float) -> None:
        self.cfg.fx_brightness = int(round(value))
        self.fx_bright_lbl.configure(text=f"{self.cfg.fx_brightness}%")
        self.service.config = self.cfg.copy()

    def _fx_brightness_done(self) -> None:
        self._save_lights()
        color = self.service.fx_color("reactive_color")
        self.service.flash(range(6), "#FFFFFF" if color == "invert" else color, 0.8)  # show the new level

    def _build_effects_tab(self, master) -> ctk.CTkFrame:
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.grid_columnconfigure(1, weight=1)
        self._fx_field = "reactive_color"

        def label(row, text, pady=4):
            ctk.CTkLabel(f, text=text, font=font(13), text_color=C["text"], anchor="w", height=32).grid(
                row=row, column=0, sticky="w", padx=(18, 12), pady=pady)

        # which effect
        self.fx_seg = SegmentedButton(
            f, values=list(FX_EDIT), command=self._fx_select, height=30, font=font(12),
            fg_color=C["field"], selected_color=C["idle"], selected_hover_color="#444444",
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.fx_seg.set(next(iter(FX_EDIT)))
        self.fx_seg.grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(6, 6))
        self._fx_try = ghost_button(f, "\uE768  Try", lambda: self._try_fx(EFFECT_KIND[self._fx_field]),
                                    text_color=C["green"])
        self._fx_try.grid(row=0, column=2, sticky="e", padx=18, pady=(6, 6))

        # when it shows: on/off (pressed keys) or which keys (music starts / pauses), and what that does
        show = self._fx_show = ctk.CTkFrame(f, fg_color="transparent")
        show.grid(row=1, column=0, columnspan=3, sticky="ew")
        show.grid_columnconfigure(0, weight=1)
        self.fx_show_lbl = ctk.CTkLabel(show, text="", font=font(13), text_color=C["text"], anchor="w", height=32)
        self.fx_show_lbl.grid(row=0, column=0, sticky="w", padx=(18, 12), pady=(4, 0))

        def set_scope(lbl: str) -> None:
            if self._fx_field == "reactive_color":
                scope = next(k for k, v in PRESS_SCOPE_LABELS.items() if v == lbl)
                if scope != "none":
                    self.cfg.reactive_scope = scope
                self._set_fx("reactive_keys", scope != "none")
            else:
                self._set_fx("play_effect" if self._fx_field == "play_color" else "pause_effect",
                             next(k for k, v in FX_SCOPE_LABELS.items() if v == lbl))
            self._stage.fade(self._fx_show, self._fx_show_refresh, below=self.fx_scope)

        self.fx_scope = SegmentedButton(
            show, values=list(FX_SCOPE_LABELS.values()), command=set_scope, height=30, font=font(12),
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.fx_scope.grid(row=0, column=1, sticky="e", padx=18, pady=(4, 0))
        self.fx_wave_lbl = ctk.CTkLabel(show, text="Wave", font=font(13), text_color=C["text"], anchor="w",
                                        height=30)
        self.fx_wave_lbl.grid(row=1, column=0, sticky="w", padx=(18, 12))

        def set_wave() -> None:
            self._set_fx(FX_WAVE[self._fx_field], bool(self.sw_wave.get()))
            self._fx_show_refresh()

        self.sw_wave = Switch(show, text="", width=46, progress_color=C["green"], button_color="#FFFFFF",
                                     button_hover_color="#E6E6E6", fg_color=C["field_hover"], command=set_wave)
        self.sw_wave.grid(row=1, column=1, sticky="e", padx=(0, 6))
        self.fx_show_desc = ctk.CTkLabel(show, text="", font=font(12), text_color=C["sub"], anchor="nw",
                                         justify="left", wraplength=430, height=36)  # always room for two lines
        self.fx_show_desc.grid(row=2, column=0, columnspan=2, sticky="w", padx=18, pady=(0, 6))

        # colour mode, then the colour row (one colour) and the keys
        label(2, "Colour")
        self.fx_mode_seg = SegmentedButton(
            f, values=list(FX_COLOR_MODES), command=self._fx_set_mode, height=30, font=font(12),
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.fx_mode_seg.grid(row=2, column=1, columnspan=2, sticky="e", padx=18, pady=4)
        slot = self._fx_slot = self._slot(f, 34)
        slot.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(2, 0))
        self.fx_swatches = self._swatch_row(slot, lambda: getattr(self.cfg, self._fx_field + "_one"),
                                            self._fx_pick_one)
        self.fx_swatches.grid(row=0, column=0)
        self.fx_note = ctk.CTkLabel(slot, text="", font=font(12), text_color=C["sub"], height=26)
        self.fx_note.grid(row=0, column=0)
        keys = ctk.CTkFrame(f, fg_color="transparent")
        keys.grid(row=4, column=0, columnspan=3, pady=(6, 0))
        self._fx_btns = []
        for i, ic in enumerate(KEY_SIGNS):
            b = RoundButton(keys, text=ic, font=key_font(ic, 18), width=56, height=46, corner_radius=10,
                              border_width=3, command=lambda i=i: self._fx_key_clicked(i))
            b.grid(row=0, column=i, padx=4)
            self._fx_btns.append(b)
        slot = self._fx_hint_slot = self._slot(f, 24)
        slot.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(2, 4))
        self.fx_keys_hint = ctk.CTkLabel(slot, text="", font=font(12), text_color=C["muted"], height=22)
        self.fx_keys_hint.grid(row=0, column=0)

        # settings for all effects
        ctk.CTkFrame(f, height=1, fg_color=C["border"]).grid(row=6, column=0, columnspan=3, sticky="ew",
                                                             padx=18, pady=(6, 6))
        label(7, "Like key shows liked songs")
        lk = ctk.CTkFrame(f, fg_color="transparent")
        lk.grid(row=7, column=1, columnspan=2, sticky="e", padx=(0, 6), pady=4)
        for col, (fld, tip) in enumerate((("like_on_color", "liked"), ("like_off_color", "not"))):
            self._plain_chip(lk, fld).grid(row=0, column=col * 2, padx=(0 if col == 0 else 8, 3))
            ctk.CTkLabel(lk, text=tip, font=font(11), text_color=C["muted"]).grid(row=0, column=col * 2 + 1)
        self.sw_like = Switch(lk, text="", width=46, progress_color=C["green"], button_color="#FFFFFF",
                                     button_hover_color="#E6E6E6", fg_color=C["field_hover"],
                                     command=lambda: self._set_fx("like_light", bool(self.sw_like.get())))
        if self.cfg.like_light:
            self.sw_like.select()
        self.sw_like.grid(row=0, column=4, padx=(14, 0))

        label(8, "Effect brightness", (4, 11))
        br = ctk.CTkFrame(f, fg_color="transparent")
        br.grid(row=8, column=1, columnspan=2, sticky="e", padx=18, pady=(4, 11))
        self.fx_bright = ctk.CTkSlider(br, from_=5, to=100, number_of_steps=95, width=160, height=16,
                                       command=self._on_fx_brightness, button_color=C["green"],
                                       button_hover_color=C["green_hover"], progress_color=C["green"],
                                       fg_color=C["field_hover"])
        no_wheel(self.fx_bright).set(self.cfg.fx_brightness)
        self.fx_bright.bind("<ButtonRelease-1>", lambda e: self._fx_brightness_done())
        self.fx_bright.grid(row=0, column=0)
        self.fx_bright_lbl = ctk.CTkLabel(br, text=f"{self.cfg.fx_brightness}%", font=font(13),
                                          text_color=C["sub"], width=44, anchor="e")
        self.fx_bright_lbl.grid(row=0, column=1)
        self._fx_refresh()
        return f

    def _plain_chip(self, master, field: str) -> ctk.CTkButton:
        """Colour dot with the same colour popup as the Lights keys."""
        chip = RoundButton(master, text="", width=24, height=24, corner_radius=12, border_width=2,
                             border_color=C["outline"])

        def set_color(value: str) -> None:
            self._set_fx(field, value)
            chip.configure(fg_color=value, hover_color=value)

        def open_popup() -> None:
            self._color_popup(chip, FX_NAMES[field], getattr(self.cfg, field), set_color, reopen=open_popup)

        chip.configure(command=open_popup, fg_color=getattr(self.cfg, field), hover_color=getattr(self.cfg, field))
        return chip

    def _try_fx(self, kind: str) -> None:
        c = self.cfg
        off = {"reactive": not c.reactive_keys, "play": c.play_effect == "none", "pause": c.pause_effect == "none"}
        if not self.service.status["keyboard"]:
            self.say("Keyboard not connected.", C["amber"])
            return
        if self._needs(2, "Effects need Pepinot: install it in the settings, Keyboard software."):
            return
        if off[kind]:
            self.say("This effect is off. Choose which keys show it first.", C["amber"])
            return
        self.service.try_effect(kind)
        self.say({"reactive": "Showing a few key presses…", "play": "Showing the 'music starts' effect…",
                  "pause": "Showing the 'music pauses' effect…"}[kind])

    def _set_fx(self, field: str, value) -> None:
        setattr(self.cfg, field, value)
        self._save_lights()
        self.say("Saved.")

    def _build_display_tab(self, master) -> ctk.CTkFrame:
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.grid_columnconfigure(1, weight=1)

        def label(row, text):
            ctk.CTkLabel(f, text=text, font=font(13), text_color=C["text"], anchor="w", height=32).grid(
                row=row, column=0, columnspan=2, sticky="w", padx=18, pady=4)

        label(3, "Accented letters")
        self.m_accents = option_menu(f, lambda v: self._pick_text("text_accents", ACCENT_MODES, v))
        self.m_accents.configure(values=list(ACCENT_MODES.values()), width=200)
        self.m_accents.set(ACCENT_MODES.get(self.cfg.text_accents, ACCENT_MODES["keep"]))
        self.m_accents.grid(row=3, column=2, sticky="e", padx=18, pady=4)

        label(4, "Cyrillic")
        self.m_cyr = option_menu(f, lambda v: self._pick_text("text_cyrillic", CYRILLIC_MODES, v))
        self.m_cyr.configure(values=list(CYRILLIC_MODES.values()), width=200)
        self.m_cyr.set(CYRILLIC_MODES.get(self.cfg.text_cyrillic, CYRILLIC_MODES["auto"]))
        self.m_cyr.grid(row=4, column=2, sticky="e", padx=18, pady=4)

        label(2, "Show what was pressed")
        self.sw_actions = Switch(f, text="", width=46, command=self._toggle_actions,
                                        font=font(12), text_color=C["muted"], progress_color=C["green"],
                                        button_color="#FFFFFF", button_hover_color="#E6E6E6",
                                        fg_color=C["field_hover"])
        if self.cfg.show_actions:
            self.sw_actions.select()
        self.sw_actions.grid(row=2, column=2, sticky="e", padx=(0, 6), pady=4)

        label(0, "Progress bar")
        self.m_progress = option_menu(f, self._pick_progress)
        self.m_progress.configure(values=list(PROGRESS_STYLES.values()), width=200)
        self.m_progress.set(PROGRESS_STYLES.get(self.cfg.progress_style, PROGRESS_STYLES["framed"]))
        self.m_progress.grid(row=0, column=2, sticky="e", padx=18, pady=4)
        prev = self._oled_box = ctk.CTkFrame(f, fg_color="transparent")
        prev.grid(row=1, column=0, columnspan=3, sticky="ew", padx=18, pady=(4, 4))
        prev.grid_columnconfigure(1, weight=1)
        prev.grid_rowconfigure(0, minsize=round(80 * self._scale))
        self.oled = ctk.CTkLabel(prev, text="")
        self.oled.grid(row=0, column=0, sticky="w")
        # options for the "Times + bar" layout
        self.times_opts = ctk.CTkFrame(prev, fg_color="transparent")
        self.times_opts.grid(row=0, column=1, sticky="e")

        def opt_switch(text, attr, row):
            def changed():
                setattr(self.cfg, attr, bool(sw.get()))
                self._apply()
                self._refresh_oled()
            sw = Switch(self.times_opts, text=text, font=font(12), text_color=C["sub"],
                               progress_color=C["green"], button_color="#FFFFFF", button_hover_color="#E6E6E6",
                               fg_color=C["field_hover"], command=changed, switch_width=34, switch_height=17)
            if getattr(self.cfg, attr):
                sw.select()
            sw.grid(row=row, column=0, sticky="w", pady=1)
            return sw

        self.sw_alt = opt_switch("Show artist", "progress_alt", 0)
        self.sw_elapsed = opt_switch("Elapsed", "progress_elapsed", 1)
        right = ctk.CTkFrame(self.times_opts, fg_color="transparent")
        right.grid(row=2, column=0, sticky="w", pady=(4, 0))
        ctk.CTkLabel(right, text="Right", font=font(12), text_color=C["sub"]).grid(row=0, column=0, padx=(2, 8))
        self.seg_right = SegmentedButton(
            right, values=["-2:22", "3:45", "Off"], command=self._pick_right_time, height=24, font=font(11),
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.seg_right.set("Off" if not self.cfg.progress_remaining else "3:45" if self.cfg.progress_whole
                           else "-2:22")
        self.seg_right.grid(row=0, column=1)
        self.oled_hint = ctk.CTkLabel(prev, text="", font=font(11), text_color=C["muted"], anchor="e",
                                      justify="right", wraplength=140)
        self.oled_hint.grid(row=0, column=1, sticky="e")
        self._oled_key = None
        self._refresh_oled()
        self.root.after(500, self._oled_loop)

        ctk.CTkLabel(f, text="Test “čšž Жж” on the keyboard",
                     font=font(12), text_color=C["muted"], anchor="w", height=28).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=18, pady=4)
        ghost_button(f, "Send test text", self._send_test_text).grid(row=5, column=2, sticky="e", padx=18, pady=4)
        self._build_screen_rest(f, 6)
        return f

    # ---- the screen's rest, for keyboards without RGB (otherwise it is in the Lights tab) ----

    def _build_screen_rest(self, master, row: int) -> None:
        f = self._rest_box = ctk.CTkFrame(master, fg_color="transparent")
        f.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(0, 2))
        f.grid_columnconfigure(1, weight=1)
        self.m_off = option_menu(f, self._pick_screen_off)
        self.m_off.configure(values=list(SCREEN_OFF.values())[:3], width=200)
        self.m_off.grid(row=1, column=1, columnspan=2, sticky="e", padx=18, pady=2)
        for r, text in ((1, "Screen off with the PC"), (2, "Clock when nothing plays"), (3, "Screen off at night")):
            ctk.CTkLabel(f, text=text, font=font(13), text_color=C["text"], anchor="w", height=32).grid(
                row=r, column=0, sticky="w", padx=18, pady=2)
        self.m_clock = option_menu(f, self._pick_clock)
        self.m_clock.configure(values=list(IDLE_TIMES.values()), width=200)
        self.m_clock.grid(row=2, column=1, columnspan=2, sticky="e", padx=18, pady=2)
        night = ctk.CTkFrame(f, fg_color="transparent")
        night.grid(row=3, column=1, columnspan=2, sticky="e", padx=(0, 6), pady=2)
        self.m_nstart2, self.m_nend2, self.sw_night2 = self._night_row(
            night, lambda on: self._rest_cfg(night_on=on, **({"night_mode": "dark"} if on else {})))
        self._rest_box_show()

    def _rest_box_show(self) -> None:
        (self._rest_box.grid_remove if self.cfg.rgb else self._rest_box.grid)()

    def _night_row(self, f, on_toggle) -> tuple:
        """from - to, and a switch"""
        start = option_menu(f, lambda v: self._rest_cfg(night_start=HOURS.index(v)))
        end = option_menu(f, lambda v: self._rest_cfg(night_end=HOURS.index(v)))
        for col, m in ((0, start), (2, end)):
            m.configure(values=HOURS, width=80)
            m.grid(row=0, column=col)
        ctk.CTkLabel(f, text="–", font=font(13), text_color=C["sub"], width=16).grid(row=0, column=1, padx=2)
        sw = Switch(f, text="", width=46, progress_color=C["green"], button_color="#FFFFFF",
                    button_hover_color="#E6E6E6", fg_color=C["field_hover"], command=lambda: on_toggle(bool(sw.get())))
        sw.grid(row=0, column=3, padx=(14, 0))
        return start, end, sw

    def _pick_screen_off(self, label: str) -> None:
        sleep, monitor = next(k for k, t in SCREEN_OFF.items() if t == label)
        self._rest_cfg(off_on_sleep=sleep, off_on_screen_off=monitor)

    def _pick_clock(self, label: str) -> None:
        minutes = next(k for k, t in IDLE_TIMES.items() if t == label)
        if minutes:
            self._rest_cfg(idle_minutes=minutes, idle_clock=True)
        elif self.cfg.idle_lights == "keep":  # resting did nothing but show the clock
            self._rest_cfg(idle_minutes=0)
        else:
            self._rest_cfg(idle_clock=False)

    # ---- progress bar preview ------------------------------------------------

    def _pick_progress(self, label: str) -> None:
        self.cfg.progress_style = next(k for k, v in PROGRESS_STYLES.items() if v == label)
        self._apply()
        self._stage.fade(self._oled_box, self._refresh_oled)
        if not self._needs(4, "The progress bar needs Pepinot v0.4 or newer."):
            self.say("Saved – the keyboard shows it now." if self.service.status["keyboard"] else "Saved.")

    def _oled_song(self) -> tuple[str, str, int, int]:
        """Title, artist, position and length (ms) of the song playing now, or a sample song."""
        s = self.service.status
        length = s.get("duration_ms") or 0
        if not (s.get("title") and length):
            return "Golden Hour Drive", "The Demo Band", 83_000, 225_000
        pos = s.get("progress_ms") or 0
        if s.get("playing"):
            pos += (time.monotonic() - s.get("progress_at", time.monotonic())) * 1000
        return s["title"], s.get("artist") or "", int(min(max(pos, 0), length)), length

    def _oled_loop(self) -> None:
        """Keeps the preview in step with the song while the Display tab is in view."""
        self.root.after(500, self._oled_loop)  # first: an error below must not end it
        if self.root.state() not in ("withdrawn", "iconic") and self._tab_now == "Display":
            self._refresh_oled()

    def _refresh_oled(self) -> None:
        """Preview of the keyboard screen with the current song and its position (or a sample)."""
        title, artist, pos, length = self._oled_song()
        style = self.cfg.progress_style
        times = style == "times"
        phase = times and self.cfg.progress_alt and int(time.monotonic() / 4) % 3 == 0  # like the keyboard
        img = oled_preview.render(style, self.cfg.progress_alt, title, artist,
                                  pos, length, show_artist_phase=phase,
                                  elapsed=self.cfg.progress_elapsed, remaining=self.cfg.progress_remaining,
                                  whole=self.cfg.progress_whole, accents=self.cfg.text_accents,
                                  cyrillic="latin" if self.cfg.text_cyrillic == "latin" else "keep")
        key = img.tobytes()
        if key != self._oled_key:  # only swap the picture when it changed
            self._oled_key = key
            self._oled_img = ctk.CTkImage(oled_preview.to_rgb(img, 4), size=(256, 64))
            self.oled.configure(image=self._oled_img)
        (self.times_opts.grid if times else self.times_opts.grid_remove)()
        (self.oled_hint.grid_remove if times else self.oled_hint.grid)()
        self.oled_hint.configure(text={
            "off": "Title and artist only",
            "hairline": "1 px line along the bottom",
            "framed": "4 px bar in a frame",
            "times": "",
            "dotted": "Solid bar over a dotted track",
        }.get(style, ""))

    def _pick_right_time(self, value: str) -> None:
        """Right-hand time: remaining (-2:22), whole length (3:45) or nothing."""
        self.cfg.progress_remaining = value != "Off"
        self.cfg.progress_whole = value == "3:45"
        self._apply()
        self._refresh_oled()

    def _build_lights_tab(self, master) -> ctk.CTkFrame:
        f = ctk.CTkFrame(master, fg_color="transparent")
        f.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(f, text="Mode", font=font(13), text_color=C["text"], height=32).grid(
            row=1, column=0, sticky="w", padx=(18, 12), pady=(10, 5))
        self.led_seg = SegmentedButton(
            f, values=list(LED_MODES.values()), command=self._pick_led_mode, height=32, font=font(13),
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.led_seg.grid(row=1, column=1, columnspan=2, sticky="e", padx=18, pady=(10, 5))

        # what the mode offers: colours, music styles or just a word about it
        ctk.CTkLabel(f, text="Colour", font=font(13), text_color=C["text"], height=32).grid(
            row=2, column=0, sticky="w", padx=(18, 12), pady=3)
        slot = self._light_slot = self._slot(f, 34)
        slot.grid(row=2, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=3)
        self.light_swatches = self._swatch_row(slot, lambda: self.cfg.led_color, self._pick_one_color)
        self.light_swatches.grid(row=0, column=0, sticky="e")
        self.light_note = ctk.CTkLabel(slot, text="", font=font(12), text_color=C["muted"], height=26)
        self.light_note.grid(row=0, column=0, sticky="e")
        self.music_seg = SegmentedButton(
            slot, values=list(MUSIC_STYLES.values()), command=self._pick_music_style, height=30, font=font(12),
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self.music_seg.grid(row=0, column=0, sticky="e")

        # the six keys, coloured like the keyboard; click one to choose its colour
        self.keys_row = ctk.CTkFrame(f, fg_color="transparent")
        self.keys_row.grid(row=3, column=0, columnspan=3, pady=(8, 4))
        self._key_btns = []
        for i, ic in enumerate(KEY_SIGNS):
            b = RoundButton(self.keys_row, text=ic, font=key_font(ic, 22), width=62, height=58, corner_radius=12,
                              border_width=3, command=lambda i=i: self._key_clicked(i))
            b.grid(row=0, column=i, padx=4)
            self._key_btns.append(b)
        slot = self._light_hint_slot = self._slot(f, 34)
        slot.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.keys_hint = ctk.CTkLabel(slot, text="", font=font(12), text_color=C["muted"], height=24)
        self.keys_hint.grid(row=0, column=0)
        self.pulse_swatches = self._swatch_row(slot, lambda: self.cfg.led_color, self._pick_one_color)
        self.pulse_swatches.grid(row=0, column=0)  # one colour for the music: the styles take the other place
        self._sel_key = 0
        self._popup = None
        self._popup_key = None
        # the colour popup closes when the main window moves, is clicked elsewhere or the app loses focus
        self.root.bind("<Configure>", lambda e: self._close_popup()
                       if self._popup is not None and e.widget is self.root
                       and (self.root.winfo_rootx(), self.root.winfo_rooty()) != self._popup_at else None, add="+")
        self.root.bind("<Button-1>", lambda e: self._close_popup() if self._popup is not None else None, add="+")
        self.root.bind("<FocusOut>", lambda e: self.root.after(150, self._close_popup_if_app_inactive), add="+")

        ctk.CTkLabel(f, text="Brightness", font=font(13), text_color=C["text"], height=32).grid(
            row=5, column=0, sticky="w", padx=(18, 12), pady=5)
        self.bright = ctk.CTkSlider(f, from_=0, to=100, number_of_steps=100, command=self._on_brightness,
                                    height=16, button_color=C["green"], button_hover_color=C["green_hover"],
                                    progress_color=C["green"], fg_color=C["field_hover"])
        self.bright.grid(row=5, column=1, columnspan=2, sticky="ew", padx=(0, 70), pady=5)
        self.bright.bind("<ButtonRelease-1>", lambda e: self._save_lights())
        self.bright_lbl = ctk.CTkLabel(f, text="", font=font(13), text_color=C["sub"], width=44, anchor="e")
        self.bright_lbl.grid(row=5, column=2, sticky="e", padx=(0, 18), pady=5)
        no_wheel(self.bright).set(self.cfg.led_brightness)

        ctk.CTkFrame(f, height=1, fg_color=C["border"]).grid(row=6, column=0, columnspan=3, sticky="ew",
                                                             padx=18, pady=(10, 6))
        self.sw_sleep = self._switch(f, 7, "Go dark when the PC sleeps or shuts down", "off_on_sleep")
        self.sw_screen = self._switch(f, 8, "Also when the monitor turns off", "off_on_screen_off")
        self._build_rest_rows(f, 9)
        self._refresh_lights()
        return f

    # ---- resting and night hours (firmware v7) ------------------------------

    def _build_rest_rows(self, f, row: int) -> None:
        def label(r, text, last=False):
            ctk.CTkLabel(f, text=text, font=font(13), text_color=C["text"], anchor="w", height=32).grid(
                row=r, column=0, columnspan=2, sticky="w", padx=18, pady=(4, 11 if last else 4))

        label(row, "Rest when nothing plays")
        self.m_idle = option_menu(f, lambda v: self._rest_cfg(
            idle_minutes=next(k for k, t in IDLE_TIMES.items() if t == v)))
        self.m_idle.configure(values=list(IDLE_TIMES.values()), width=200)
        self.m_idle.grid(row=row, column=2, sticky="e", padx=18, pady=4)

        label(row + 1, "While resting")
        self.m_rest = option_menu(f, self._pick_rest_look)
        self.m_rest.configure(values=list(REST_LOOKS.values()), width=200)
        self.m_rest.grid(row=row + 1, column=2, sticky="e", padx=18, pady=4)

        label(row + 2, "Night hours")
        night = ctk.CTkFrame(f, fg_color="transparent")
        night.grid(row=row + 2, column=1, columnspan=2, sticky="e", padx=(0, 6), pady=4)
        self.m_nstart, self.m_nend, self.sw_night = self._night_row(night, lambda on: self._rest_cfg(night_on=on))

        label(row + 3, "At night", last=True)
        self.m_nmode = option_menu(f, lambda v: self._rest_cfg(
            night_mode=next(k for k, t in NIGHT_MODES.items() if t == v)))
        self.m_nmode.configure(values=list(NIGHT_MODES.values()), width=200)
        self.m_nmode.grid(row=row + 3, column=2, sticky="e", padx=18, pady=(4, 11))

    def _pick_rest_look(self, label: str) -> None:
        lights, clock = next(k for k, t in REST_LOOKS.items() if t == label)
        self._rest_cfg(idle_lights=lights, idle_clock=clock)

    def _rest_cfg(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self.cfg, k, v)
        self._save()
        self.service.config = self.cfg.copy()
        self._refresh_rest()
        rest = any(not k.startswith("off_on") for k in kw)  # going dark with the PC works with any firmware
        if not (rest and self._needs(7, "Resting and night hours need Pepinot v0.7 or newer.")):
            self.say("Saved.")

    def _refresh_rest(self) -> None:
        c = self.cfg
        self.m_idle.set(IDLE_TIMES.get(c.idle_minutes, f"After {c.idle_minutes} min"))
        look = (c.idle_lights, c.idle_clock if c.idle_lights != "keep" else True)
        self.m_rest.set(REST_LOOKS.get(look, REST_LOOKS[("dim", True)]))
        self.m_rest.configure(state="normal" if c.idle_minutes else "disabled")
        self.m_nstart.set(HOURS[c.night_start % 24])
        self.m_nend.set(HOURS[c.night_end % 24])
        self.m_nmode.set(NIGHT_MODES.get(c.night_mode, NIGHT_MODES["dim"]))
        on = "normal" if c.night_on else "disabled"
        for m in (self.m_nstart, self.m_nend, self.m_nmode):
            m.configure(state=on)
        (self.sw_night.select if c.night_on else self.sw_night.deselect)()
        # the same settings as the Display tab shows them without RGB
        dark = c.night_on and c.night_mode == "dark"
        self.m_clock.set(IDLE_TIMES.get(c.idle_minutes, f"After {c.idle_minutes} min") if c.idle_clock else IDLE_TIMES[0])
        self.m_nstart2.set(HOURS[c.night_start % 24])
        self.m_nend2.set(HOURS[c.night_end % 24])
        for m in (self.m_nstart2, self.m_nend2):
            m.configure(state="normal" if dark else "disabled")
        self.m_off.set(SCREEN_OFF[c.off_on_sleep, c.off_on_screen_off])
        for sw, on in ((self.sw_night2, dark), (self.sw_sleep, c.off_on_sleep), (self.sw_screen, c.off_on_screen_off)):
            (sw.select if on else sw.deselect)()

    def _switch(self, master, row: int, text: str, field: str, last: bool = False) -> ctk.CTkSwitch:
        ctk.CTkLabel(master, text=text, font=font(13), text_color=C["text"], anchor="w", height=30).grid(
            row=row, column=0, columnspan=2, sticky="w", padx=18, pady=(2, 16 if last else 2))
        sw = Switch(master, text="", width=46, progress_color=C["green"], button_color="#FFFFFF",
                           button_hover_color="#E6E6E6", fg_color=C["field_hover"],
                           command=lambda: self._toggle_field(field, sw))
        if getattr(self.cfg, field):
            sw.select()
        sw.grid(row=row, column=2, sticky="e", padx=(0, 6), pady=(2, 16 if last else 2))
        return sw

    def _toggle_field(self, field: str, sw: ctk.CTkSwitch) -> None:
        setattr(self.cfg, field, bool(sw.get()))
        self._save()
        self.service.config = self.cfg.copy()
        self.say("Saved.")

    # ---- helpers ----------------------------------------------------------

    def _set(self, widget, **kw) -> None:
        """configure() only when something changed (avoids flicker)."""
        if self._shown.get(widget) != kw:
            self._shown[widget] = kw
            widget.configure(**kw)

    def _needs(self, version: int, text: str) -> bool:
        """Says text if a keyboard with older firmware is connected (0: the original one)."""
        s = self.service.status
        old = bool(s["keyboard"]) and s.get("fw") is not None and s["fw"] < version
        if old:
            self.say(text, C["amber"])
        return old

    def _bg(self, fn, on_done=None, on_error=None) -> None:
        def run():
            try:
                res = fn()
            except Exception as e:  # noqa: BLE001
                log.warning("Background task failed: %s", e)
                if on_error:
                    self._results.put(lambda err=e: on_error(err))  # Python clears e after the except
                return
            if on_done:
                self._results.put(lambda: on_done(res))
        threading.Thread(target=run, daemon=True).start()

    def say(self, text: str, color: str | None = None, stay: bool = False) -> None:
        """In the lowest line, for 5 seconds or until something else is said."""
        # Both side by side must never be wider than the window: it would be laid out anew, which is felt.
        # So the version makes room for a long message.
        beside = 530 - self.ver_lbl.winfo_reqwidth() / ctk.ScalingTracker.get_window_scaling(self.root)
        if self.f_msg.measure(text) > beside:
            self.ver_lbl.grid_remove()
        else:
            self.ver_lbl.grid()
        self.msg.configure(text=fit(text, self.f_msg, 530), text_color=color or C["sub"])
        if self._msg_job:
            self.root.after_cancel(self._msg_job)
        self._msg_job = None if stay else self.root.after(5000, self._say_done)

    def _say_done(self) -> None:
        self._msg_job = None
        self.msg.configure(text="")
        self.ver_lbl.grid()

    def _save(self) -> None:
        """What can't be saved still counts until the app is quit, and nothing waits for it."""
        try:
            self.cfg.save()
        except OSError as e:
            text = f"The settings can't be saved: {e.strerror or e}"
            self.root.after(1, self.say, text, C["amber"])  # after the "Saved." that comes next

    def _apply(self) -> None:
        self._save()
        self.service.set_config(self.cfg.copy())

    # ---- equalizer bars ---------------------------------------------------

    def _animate(self) -> int:
        """The bars here and in the tray. Returns the ms until their next picture."""
        s = self.service.status
        now = time.perf_counter()
        ticks, self._bars_at = min(8.0, (now - self._bars_at) / 0.033), now  # the speeds below are per 33 ms
        playing = bool(s.get("user") and s.get("title") and s.get("playing"))
        visible = self.cfg.audio_graph and self.root.state() not in ("withdrawn", "iconic")  # graph on screen
        tray_on = bool(self.tray and self.cfg.tray_animation)
        wanted = playing and (visible or tray_on)
        self._spec.want("window", wanted)
        if self._spec.available:
            target = self._spec.get() if playing else [0.0] * 32
        else:  # no loopback capture: follow the overall level instead
            peak = None
            if wanted:
                if self._meter is None:
                    from .volume import PeakMeter
                    self._meter = PeakMeter()
                peak = self._meter.get()
            target = self._bars.update(peak, playing)
        rise, fall = 1 - 0.1 ** ticks, 1 - 0.7 ** ticks  # fast rise: no visible lag
        levels = self._viz_levels = [v + (t - v) * (rise if t > v else fall)
                                     for v, t in zip(self._viz_levels, target)]
        if visible:
            self._draw_bars(levels, playing)
        if (visible and playing) != self._fine:
            self._fine = not self._fine
            motion.fine_timer(self._fine)
        if tray_on and playing:
            if now - self._tray_frame_at >= TRAY_S:
                self._tray_frame_at = now
                self.tray.set_bars(fold(levels, 5))
                self._tray_animating = True
        elif self._tray_animating:
            self._tray_animating = False
            self.tray.set_logo()

        if (not playing and max(levels) < 0.01) or not (visible or tray_on):
            wait = 0.25  # nothing moves
        else:
            wait = (BARS_S if self._spec.available else 0.033) if visible else TRAY_S
        return max(1, round((now + wait - time.perf_counter()) * 1000))

    def _draw_bars(self, levels: list[float], playing: bool) -> None:
        """All bars are one shape: a quarter of the work of 32 rectangles, for the same picture."""
        c = self.viz
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20:
            return
        n = len(levels)
        low = max(2.0, 2 * self._viz_scale) * self._viz_fold
        look = (w, h, playing, [h - round(max(low, v * h)) for v in levels])
        if look == self._viz_drawn:
            return
        self._viz_drawn = look
        bw = w / (n * 1.45)
        step = bw + (w - n * bw) / (n - 1)
        points: list[int] = []
        for i, top in enumerate(look[3]):
            x0, x1 = round(i * step), round(i * step + bw)
            points += (x0, h, x0, top, x1, top, x1, h)  # along the bottom edge from bar to bar
        c.coords(self._viz_item, *points)
        c.itemconfigure(self._viz_item, fill=C["green"] if playing else C["idle"])

    # ---- periodic refresh -------------------------------------------------

    def _tick(self) -> None:
        """Whatever goes wrong here, the window keeps up with the news, and Open and Quit in the tray work."""
        for part in (self._follow_screen, self._follow_scale, self._refresh, self._take_results):
            try:
                part()
            except Exception as e:  # noqa: BLE001
                if repr(e) != self._tick_error:  # not ten times a second
                    self._tick_error = repr(e)
                    self.root.report_callback_exception(type(e), e, e.__traceback__)
        self.root.after(TICK_MS, self._tick)

    def _follow_screen(self) -> None:
        """Moved to another screen, or undocked: see _fit_to_screen. Not before it has settled there."""
        if self.root.state() != "normal":
            return
        screen, now = (motion.work_area(_top(self.root)), ctk.ScalingTracker.window_dpi_scaling_dict[self.root]), time.monotonic()
        # A screen that is switched on gets its windows back from Windows. The Guide was white then, and stayed so.
        around = screen, motion.screens()
        if around != self._around:
            self._around = around
            for ms in (300, 1500):  # it can take a moment
                self.root.after(ms, motion.repaint, self.root)
        if screen != self._screen or motion.mouse_down():
            self._screen, self._screen_since = screen, now
        # customtkinter holds the window's size for a while after a new scale
        if screen == self._fitted_for or now - self._screen_since < 1.8 or self._slide_job or self._fold_job:
            return
        self._fitted_for = screen
        size = _size_on(*screen)
        if abs(size - ctk.ScalingTracker.widget_scaling) > 0.005:
            _draw_at(size)
            self._follow_scale()
            self._into_view(screen[0])  # wholly: in its new size it could belong to the next one, and change again

    def _into_view(self, area: tuple[int, int, int, int]) -> None:
        """Moves the window onto the screen with this work area."""
        x, y = self._position()
        left, top, right, bottom = area
        sc = ctk.ScalingTracker.get_window_scaling(self.root)
        w, h = (round(v * sc) for v in self._natural_size())
        h += round(TITLE_H * ctk.ScalingTracker.window_dpi_scaling_dict[self.root])
        w += 2 * (self.root.winfo_rootx() - self.root.winfo_x())  # the frame Windows doesn't draw at its sides
        x, y = max(left, min(x, right - w)), max(top, min(y, bottom - h))
        tk.Wm.wm_geometry(self.root, f"+{x}+{y}")
        self.root.update_idletasks()  # now, together with a new size

    def _position(self) -> list[int]:
        """Its upper left corner, with the title bar."""
        return [int(v) for v in re.findall(r"-?\d+", tk.Wm.wm_geometry(self.root))[2:4]]

    def _follow_scale(self) -> None:
        """The window has moved to a screen with another scale: what is measured in real pixels follows."""
        sc = ctk.ScalingTracker.get_widget_scaling(self.root)
        if sc == self._scale:
            return
        self._scale = sc
        self._wrap.grid_columnconfigure(0, minsize=round(470 * sc))
        self._oled_box.grid_rowconfigure(0, minsize=round(80 * sc))
        self._viz_scale, self._viz_h = sc, int(66 * sc)
        self.viz.configure(height=max(1, round(self._viz_h * self._viz_fold)))
        for page in getattr(self, "_drawer_pages", {}).values():
            page.rescale()

        def refit() -> None:  # customtkinter holds the window's size for a second
            if self._drawer_open:
                self._drawer_slot_at = None
                self._drawer_follow()
            else:
                tk.Tk.wm_geometry(self.root, "")

        self.root.after(1100, refit)

    def _account_text(self, state: str) -> tuple[str, str, str]:
        """For the Now Playing card while nobody is logged in."""
        if self._login_stop:
            return "CONNECTING", "Finish the login in your browser", "An error there? Press Cancel and check the Client ID"
        again = "Trying again by itself"
        texts = {"Offline": ("OFFLINE", "Spotify can't be reached", again),
                 "Rate limited": ("WAITING", "Spotify is busy", again),
                 "Not set up": ("SPOTIFY", "Connecting…", "Just a moment"),
                 "Refused": ("NOT CONNECTED", "Spotify refuses the login", "Press Connect, or see the Guide"),
                 "Login expired": ("NOT CONNECTED", "Connect Spotify", "The login has expired: press Connect")}
        if not self.cfg.client_id:
            return "NOT CONNECTED", "Connect Spotify", "Paste your Client ID below to get started"
        return texts.get(state, ("NOT CONNECTED", "Connect Spotify", "Press Connect to log in"))

    def _refresh(self) -> None:
        s = self.service.status
        # fixed names (the window stays narrow); the dot shows the state, hovering shows details
        twice = s.get("old_driver")
        self.pill_kb.set((C["amber"] if twice else C["green"]) if s["keyboard"] else C["muted"], "Keyboard")
        ask = not self.cfg.kind_chosen and self._ask_kind is not None
        free = self.root.state() == "normal" and self.root.grab_current() is None  # no other question open
        if ask and self._ask_kind and free:
            self._ask_kind = None  # once per start
            self._open(WhichKeyboard)
        elif twice and not ask and not self._told_old_driver and free:
            self._told_old_driver = True
            self._open(OldDriver)
        sp_state = s["spotify"]
        if s["user"]:
            self.pill_sp.set(C["amber"] if sp_state in ("Offline", "Rate limited") else C["green"], "Spotify")
        elif sp_state in ("Offline", "Login expired", "Refused"):
            self.pill_sp.set(C["red"], "Spotify")
        else:
            self.pill_sp.set(C["amber"], "Spotify")

        user = s["user"]  # once: another thread writes it
        logged_in = bool(user)
        # The login is there, only not checked yet: nothing to fill in
        known = logged_in or bool(self.cfg.client_id) and sp_state in ("Not set up", "Offline", "Rate limited")
        if known != self._account_known:
            self._account_known = known
            (self.acc_out.grid_remove if known else self.acc_in.grid_remove)()
            (self.acc_in if known else self.acc_out).grid(row=1, column=0, columnspan=2, sticky="ew",
                                                          padx=18, pady=(0, 16))
            self._fill_playlists()
        if logged_in != self._logged_in:
            self._logged_in = logged_in
            if logged_in and not self.all_playlists:
                self.load_playlists(quiet=True)
            self._fill_playlists()
        self._set(self.user_cap, text="Connected as" if logged_in else "Your login is saved")
        self._set(self.user_lbl, text=fit(user, self.f_user, 330) if logged_in else "Waiting for Spotify")
        self._set(self.avatar, text=user[0].upper() if logged_in else "…")
        self._update_avatar(s.get("avatar_url") if logged_in else None)

        if not logged_in:
            k, t, a = self._account_text(sp_state)
        elif s["title"]:
            k = {"Offline": "OFFLINE", "Rate limited": "WAITING FOR SPOTIFY"}.get(  # the last song it heard of
                sp_state, "NOW PLAYING" if s["playing"] else "PAUSED")
            t, a = s["title"], s["artist"]
        else:
            k, t, a = "IDLE", "Nothing playing", "Start Spotify on any device"
        playing_song = logged_in and bool(s["title"])
        self._np_links["track"] = (s.get("track_uri"), s.get("track_url")) if playing_song else None
        self.np_title._enabled = playing_song
        artists = s.get("artists") or [] if playing_song else []

        def show_song() -> None:
            self._set(self.np_kicker, text=k, text_color=C["green"] if k == "NOW PLAYING" else C["muted"])
            self._np_full = t, a
            self._set(self.np_title, text=fit(t, self.f_title, SONG_W))
            self._set_artists(artists, a)

        if (t, a) != self._np_shown and self._np_shown and not self._stage.moving():
            self._stage.fade(self._np_card, show_song, above=self.viz if self.cfg.audio_graph else None)
        else:
            show_song()
        self._np_shown = (t, a)
        self._update_art(s["image_url"] if logged_in else None)

        # Live feedback: the row of a pressed button lights up briefly.
        recent = s["last_button"] if time.monotonic() - s["last_button_at"] < 0.8 else None
        for key, lb in self._rows.items():
            if key != "knob":
                on = key == recent
                self._set(lb, text_color=C["green"] if on else C["text"], font=self.f_row_b if on else self.f_row)
        fw = s.get("fw")
        fw_txt = "" if not s["keyboard"] or fw is None else (f"  ·  {brand.FIRMWARE} {updater.version_name(fw)}" if fw else "  ·  original firmware")
        self._set(self.set_fw, text=fw_txt.strip(" ·") or "not connected")
        self._set(self.set_knob, text=f"{s['knob']}%" if s["keyboard"] and s.get("knob") is not None else "")
        self._set(self.btn_updates, text=f"Update to v{self.release.version}" if self.release else "Look for updates")
        if self.release:
            self._set(self.ver_lbl, text=f"Update to v{self.release.version}", text_color=C["green"])
        else:
            self._set(self.ver_lbl, text=f"v{__version__}{fw_txt}", text_color=C["muted"])
        knob = s.get("knob") if s["keyboard"] else None
        self._set(self._rows["knob"], text="Volume knob" + (f"  ·  {knob}%" if knob is not None else ""))
        if self.tray:
            tip = brand.NAME
            if logged_in and s["title"]:
                tip += f"\n{s['artist']} – {s['title']}"
            elif not s["keyboard"]:
                tip += "\nKeyboard not connected"
            self.tray.set_tooltip(tip)

    def _take_results(self) -> None:
        """What the background threads have for the window."""
        while True:
            try:
                self._results.get_nowait()()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001  one bad result must not stop the window's updates
                log.exception("Could not show a background result")

    # ---- links (now playing) -------------------------------------------------

    def _link(self, label, target_fn, f_normal, f_hover) -> None:
        """Make a label open target_fn() -> (spotify: uri, https url) when clicked (underline on hover)."""
        def enter(_e=None):
            if target_fn():
                label.configure(font=f_hover, cursor="hand2")

        def leave(_e=None):
            label.configure(font=f_normal, cursor="")

        def click():
            t = target_fn()
            if t:
                self._open_spotify(*t)

        label.bind("<Enter>", enter, add="+")
        label.bind("<Leave>", leave, add="+")
        clickable(label, click)

    def _open_spotify(self, uri: str | None, url: str | None) -> None:
        """Open in the Spotify app if it is installed (spotify: link), otherwise in the browser."""
        if uri:
            try:
                os.startfile(uri)
                return
            except OSError:
                pass
        if url:
            webbrowser.open(url)

    def _set_artists(self, artists: list, plain: str) -> None:
        key = (tuple(tuple(x) for x in artists), plain)
        if key == self._np_artist_key:
            return
        self._np_artist_key = key
        for w in self.np_artist.winfo_children():
            w.destroy()
        self._artists_cut = not artists and fit(plain, self.f_artist, SONG_W) != plain
        if not artists:
            ctk.CTkLabel(self.np_artist, text=fit(plain, self.f_artist, SONG_W), font=self.f_artist, text_color=C["sub"],
                         anchor="w", height=20).grid(row=0, column=0)
            return
        used = 0
        for k, (name, uri, url) in enumerate(artists):
            w = self.f_artist.measure(name)
            self._artists_cut = used + w > SONG_W - 24  # here, or in this name
            if self._artists_cut and k > 0:
                ctk.CTkLabel(self.np_artist, text=" …", font=self.f_artist, text_color=C["sub"], height=20,
                             width=0).grid(row=0, column=2 * k)
                break
            if k:
                ctk.CTkLabel(self.np_artist, text=",", font=self.f_artist, text_color=C["sub"], height=20,
                             width=0).grid(row=0, column=2 * k - 1, padx=(0, 4))
            lb = ctk.CTkLabel(self.np_artist, text=fit(name, self.f_artist, SONG_W - 24), font=self.f_artist, text_color=C["sub"],
                              height=20, width=0)
            lb.grid(row=0, column=2 * k)
            self._link(lb, lambda t=(uri, url): t if (uri or url) else None, self.f_artist, self.f_artist_u)
            used += w + 10

    def _update_art(self, url: str | None) -> None:
        if url == self._art_url:
            return
        self._art_url = url
        if not url or url in self._art_cache:
            self._show_art(url)
            return

        def fetch():
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            return _round(Image.open(io.BytesIO(r.content)).convert("RGB"), COVER * 2, ART_RADIUS)

        def done(img):
            if len(self._art_cache) > 30:
                self._art_cache.clear()
            self._art_cache[url] = ctk.CTkImage(img, size=(COVER, COVER))
            self._show_art(url)

        def failed(_e):
            if self._art_url == url:  # the old song's cover would be wrong; try again in a while
                self._show_art(None)
                self.root.after(15000, lambda: self._art_url == url and self._update_art_again())

        self._bg(fetch, done, failed)

    def _update_art_again(self) -> None:
        url, self._art_url = self._art_url, "-"
        self._update_art(url)

    def _show_art(self, url: str | None) -> None:
        if url and self._art_url != url:
            return  # another song by now
        if self._stage.moving():  # let that finish first
            self.root.after(120, self._show_art, url)
            return
        img = self._art_cache.get(url) or self.placeholder
        self._stage.fade(self.cover, lambda: self._set(self.cover, image=img))

    # ---- window / tray ----------------------------------------------------

    def show(self) -> None:
        x, y = self._position()
        if not motion.on_a_screen(x + self.root.winfo_width() // 2, y + 16):  # its monitor is gone
            self._into_view(motion.work_area(_top(self.root)))  # the nearest one's
        if self.root.winfo_viewable():
            self.root.deiconify()
        else:
            with motion.unseen(self.root):
                self.root.deiconify()
                motion.paint(self.root)
        self.root.lift()
        self._topmost(True)
        self.root.after(200, lambda: self._topmost(self.cfg.on_top))
        (self.root.grab_current() or self.root).focus_force()

    def _keep_position(self) -> None:
        if self.root.state() == "normal":
            pos = self._position()
            if pos != self.cfg.window_pos:
                self.cfg.window_pos = pos
                self._save()

    def hide(self) -> None:
        if isinstance(self._dialog, KnobCalibration):  # out of sight too, it would keep the knob from working
            self._dialog.close()
        self._keep_position()
        self._close_popup()
        self.root.withdraw()
        if self.tray:
            self.tray.hint_once()

    def quit(self) -> None:
        if self.updating:  # not halfway through
            self.show()
            return
        self._keep_position()
        self._stage.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # ---- account ----------------------------------------------------------

    def copy_text(self, name: str, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.say(f"{name} copied. Paste it into Spotify's form.")

    def connect_guide(self) -> None:
        """The Guide at its steps for connecting."""
        self._drawer_show("guide")
        page = self._drawer_pages["guide"]
        page.highlight("Connect Spotify")
        page.glide_to("Connect Spotify")

    def _entry_menu(self, e) -> str:
        """Right-click in the Client ID box. Tk's entries have no menu of their own."""
        box = self.client_entry
        box.focus()
        try:
            has_text = bool(self.root.clipboard_get().strip())
        except tk.TclError:  # empty, or a picture
            has_text = False
        m = self._client_menu
        m.delete(0, "end")
        m.add_command(label="Paste", command=self.paste_client_id, state="normal" if has_text else "disabled")
        m.add_command(label="Copy", command=self.copy_client_id, state="normal" if box.get() else "disabled")
        m.add_command(label="Clear", command=lambda: box.delete(0, "end"), state="normal" if box.get() else "disabled")
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()
        return "break"

    def paste_client_id(self) -> None:
        """Replaces what is in the box, so nothing old is left around it."""
        try:
            text = "".join(self.root.clipboard_get().split())
        except tk.TclError:
            return
        self.client_entry.delete(0, "end")
        self.client_entry.insert(0, text)

    def copy_client_id(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.client_entry.get().strip())

    def login(self) -> None:
        if self._login_stop:  # the button says Cancel while it waits for the browser
            self._login_stop.set()
            return
        cid = self.client_entry.get().strip()
        if not cid:
            self.say("Paste your Client ID first.", C["amber"])
            self.client_entry.focus()
            return
        if not re.fullmatch(r"[0-9A-Za-z]{20,64}", cid):  # Spotify would only show an error in the browser
            self.say("That isn't a Client ID: it is 32 letters and numbers, on your app's page at Spotify.", C["amber"])
            self.client_entry.focus()
            return
        if cid != self.cfg.client_id:
            self.cfg.client_id = cid
            self._apply()
        stop = self._login_stop = threading.Event()
        self.btn_login.configure(text="Cancel")
        self.say("Finish the login in your browser…")

        def done(name):
            self._login_stop = None
            self.btn_login.configure(text="Connect")
            self.service.status.update(user=name, spotify="Connected")
            self.say(f"Connected as {name}.", C["green"])
            self.load_playlists()

        def failed(e):
            self._login_stop = None
            self.btn_login.configure(text="Connect")
            if isinstance(e, LoginStopped):
                self.say("Login cancelled." if stop.is_set() else "The login wasn't finished in the browser. Try again.")
            else:
                text = in_words(e)
                self.say(text if text != str(e) else f"Login failed: {shorten(text, 60)}", C["red"], stay=True)

        self._bg(lambda: self.service.login(stop), done, failed)

    def logout(self) -> None:
        text, color = "Logged out.", None
        self._login_no += 1
        self._loading_playlists = False
        try:
            self.service.logout()
        except OSError as e:
            text, color = f"Logged out until the next start: the login can't be deleted. ({e.strerror or e})", C["amber"]
        self.service.status.update(user=None, spotify="Not logged in", title="", artist="", image_url=None)
        self.all_playlists, self.edit_playlists = [], []
        self._playlists_loaded = False
        if brand.PUBLIC:  # Spotify's terms: what came from the account goes when it is disconnected
            self._art_cache.clear()
            for name in ("add", "play"):
                setattr(self.cfg, name + "_playlist_id", "")
                setattr(self.cfg, name + "_playlist_name", "")
            self._save()
            self.service.config = self.cfg.copy()
        self._fill_playlists()
        self.say(text, color)

    # ---- playlists / modes ------------------------------------------------

    def load_playlists(self, quiet: bool = False) -> None:
        if self._loading_playlists:
            return
        wait = self.service.paused_for()
        if wait:  # asking now would only make Spotify's block longer
            if not quiet:
                self.say(f"Spotify can't be asked right now. Trying again in {max(1, round(wait / 60))} min.", C["amber"])
            self._playlists_later(wait + 2, asked=not quiet)
            return
        self._loading_playlists = True
        self._fill_playlists()
        login_no = self._login_no

        def done(lists):
            if login_no != self._login_no:
                return
            self._loading_playlists = False
            self._playlists_loaded = lists is not None
            if lists is None:
                self._fill_playlists()
                if not quiet:
                    self.say("Connect Spotify to load your playlists.", C["amber"])
                return
            self.all_playlists = lists
            self.edit_playlists = [p for p in lists if p["editable"]]
            self._fill_playlists()
            if not quiet:
                self.say(f"Loaded {len(lists)} playlists.")

        def failed(e):
            if login_no != self._login_no:
                return
            self._loading_playlists = False
            self._fill_playlists()
            if not quiet:
                self.say(f"No playlists: {shorten(in_words(e), 65)}", C["red"])
            self._playlists_later(60)

        self._bg(self.service.playlists, done, failed)

    def _playlists_later(self, seconds: float, asked: bool = False) -> None:
        """asked: with the button, so also when there are some already."""
        if not self.all_playlists or asked:
            if self._playlists_job:
                self.root.after_cancel(self._playlists_job)

            def run() -> None:
                self._playlists_job = None
                if not self.all_playlists or asked:
                    self.load_playlists(quiet=True)

            self._playlists_job = self.root.after(int(seconds * 1000), run)

    def _labels(self, items: list[dict]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for p in items:
            name = fit(p["name"], self.f_row, MENU_W)
            label, n = name, 2
            while label in out:
                label, n = f"{name} ({n})", n + 1
            out[label] = p
        return out

    def _fill_menu(self, menu: Dropdown, items: list[dict], pid: str, pname: str) -> dict[str, dict]:
        mapping = self._labels(items)
        if mapping:
            menu.configure(values=list(mapping), state="normal")
            current = next((lbl for lbl, p in mapping.items() if p["id"] == pid), None)
            menu.set(current or "Choose a playlist…")
        else:
            menu.configure(values=[pname] if pname else ["-"], state="disabled")
            menu.set(fit(pname, self.f_row, MENU_W) if pname else "Connect to choose" if not self._account_known
                     else "No playlist of your own" if self._playlists_loaded
                     else "Loading…" if self._loading_playlists or not self._logged_in else "Press Reload")
        return mapping

    def _fill_playlists(self) -> None:
        c = self.cfg
        self._add_map = self._fill_menu(self.m_add, self.edit_playlists, c.add_playlist_id, c.add_playlist_name)
        self._play_map = self._fill_menu(self.m_play, self.all_playlists, c.play_playlist_id, c.play_playlist_name)
        used = c.multi_mode == "play_playlist"  # otherwise dimmed: a row that comes and goes moves the others
        icon, label, menu = self._play_row
        self._set(icon, text_color=C["muted"] if used else C["idle"])
        self._set(label, text_color=C["sub"] if used else C["disabled"])
        if not used:
            menu.configure(state="disabled")

    def _pick_add(self, label: str) -> None:
        p = self._add_map.get(label)
        if p:
            self.cfg.add_playlist_id, self.cfg.add_playlist_name = p["id"], p["name"]
            self._apply()
            self.say(f"Playlist button now adds to “{shorten(p['name'], 30)}”.")

    def _pick_play(self, label: str) -> None:
        p = self._play_map.get(label)
        if p:
            self.cfg.play_playlist_id, self.cfg.play_playlist_name = p["id"], p["name"]
            self._apply()
            self.say(f"Multifunction button plays “{shorten(p['name'], 30)}”.")

    def _pick_mode(self, label: str) -> None:
        self.cfg.multi_mode = next(k for k, v in MULTI_MODES.items() if v == label)
        self._fill_playlists()
        self._apply()
        self.say("Saved.")

    # ---- guide ------------------------------------------------------------

    # The Guide and Version changes open in a drawer on the right of the main window. The drawer is
    # built once at its full width and placed just past the window's right edge; opening it only
    # widens the window in small eased steps, so nothing re-lays out while it slides (that's what
    # makes Tk stutter). It always opens to the right, even past the edge of the screen.

    def toggle_guide(self) -> None:
        if self._drawer_open and self._drawer_page_name == "guide":
            self._drawer_close()
        else:
            self._drawer_show("guide")

    def toggle_changes(self) -> None:
        if self._drawer_open and self._drawer_page_name == "changes":
            self._drawer_close()
        else:
            self._drawer_show("changes")

    def _drawer_build(self) -> None:
        if self._drawer is not None:
            return
        # The drawer moves inside a fixed "slot" right of the main content; the slot clips it, so it
        # appears to come out from behind the window's edge (left to right).
        self._drawer_slot = tk.Frame(self.root, bg=C["bg"], highlightthickness=0, bd=0)
        self._drawer_slot_at = None
        d = self._drawer = ctk.CTkFrame(self._drawer_slot, fg_color=C["bg"], corner_radius=0)
        d.grid_columnconfigure(1, weight=1)
        d.grid_rowconfigure(1, weight=1)
        self._drawer_line = tk.Frame(self._drawer_slot, bg=C["border"], highlightthickness=0, bd=0)
        head = ctk.CTkFrame(d, fg_color="transparent")
        head.grid(row=0, column=1, sticky="ew", padx=(18, 20), pady=(18, 10))
        head.grid_columnconfigure(0, weight=1)
        self._drawer_seg = SegmentedButton(
            head, values=list(DRAWER_PAGES.values()), height=32, font=font(13), corner_radius=10,
            command=self._drawer_turn,
            fg_color=C["field"], selected_color=C["green"], selected_hover_color=C["green_hover"],
            unselected_color=C["field"], unselected_hover_color=C["field_hover"], text_color=C["text"])
        self._drawer_seg.grid(row=0, column=0, sticky="w")
        ghost_button(head, "\uE711", self._drawer_close, width=PILL_H, font_=icon_font(11)).grid(
            row=0, column=1, sticky="e")
        body = self._drawer_body = ctk.CTkFrame(d, fg_color="transparent")
        body.grid(row=1, column=1, sticky="nsew", padx=(6, 6))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(d, text="Esc closes this panel", font=font(11), text_color=C["muted"],
                     height=18).grid(row=2, column=1, sticky="w", padx=20, pady=(6, 14))
        self._drawer_pages: dict[str, DocView] = {}
        for name in DRAWER_PAGES:
            heading, sections = {
                "guide": lambda: ("How to use your keyboard", guide_sections(self.cfg.rgb)),
                "changes": lambda: (f"Version changes · now {__version__}", read_notes("CHANGELOG.md", "About versions")),
                "about": lambda: (f"About {brand.NAME}", read_notes("ABOUT.md", brand.NAME))}[name]()
            page = DocView(body)
            if name == "guide":
                page.links, page.on_link = GUIDE_TAB, self._guide_open
            page.grid(row=0, column=0, sticky="nsew")
            page.show(heading, sections)
            self._drawer_pages[name] = page

    def _drawer_turn(self, label: str) -> None:
        names = list(DRAWER_PAGES)
        name = next(k for k, v in DRAWER_PAGES.items() if v == label)
        side = 1 if names.index(name) >= names.index(self._drawer_page_name) else -1
        self._push(self._drawer_body, lambda: self._drawer_page(name), side, C["bg"])

    def _drawer_page(self, name: str) -> None:
        turned = name != self._drawer_page_name or not self._drawer_open
        self._drawer_page_name = name
        self._drawer_seg.set(DRAWER_PAGES[name])
        for n, page in self._drawer_pages.items():  # only the page in view is mapped (less to repaint)
            (page.grid if n == name else page.grid_remove)()
        if name == "guide":
            self._guide_focus(self._tab_now, now=turned)  # it slides in where it will stay
        self._guide_btn_state()

    def _guide_open(self, title: str) -> None:
        """A section of the Guide was clicked: open its tab. The Guide stays where you were reading."""
        self._go_tab(GUIDE_TAB[title])
        if self._focus_job:
            self.root.after_cancel(self._focus_job)
            self._focus_job = None
        self._drawer_pages["guide"].highlight(title)

    def _guide_focus(self, tab: str, now: bool = False) -> None:
        """Highlight the Guide section for the tab in use and glide to it."""
        page = self._drawer_pages["guide"]
        page.update_idletasks()
        page._resized()
        title = TAB_GUIDE.get(tab) if self.cfg.client_id else "Connect Spotify"  # first things first
        page.highlight(title)
        page.glide_to(title, now)

    def _guide_btn_state(self) -> None:
        on = self._drawer_open and self._drawer_page_name == "guide"
        self.guide_btn.configure(text_color=C["green"] if on else C["sub"],
                                 border_color=C["green"] if on else C["idle"])

    def _drawer_wheel(self, e):
        """Wheel over the drawer scrolls its page; elsewhere in the window nothing scrolls."""
        if not self._drawer_open:
            return None
        w = self.root.winfo_containing(e.x_root, e.y_root)
        while w is not None:
            if w is self._drawer:
                return self._drawer_pages[self._drawer_page_name].wheel(e)
            w = w.master
        return None

    def _drawer_scroll(self, by: int) -> None:
        if self._drawer_open:
            self._drawer_pages[self._drawer_page_name].turn(by)

    def _natural_size(self) -> tuple[float, float]:
        """The main window's own size (without the drawer), in logical px."""
        r = self.root
        r.update_idletasks()
        sc = ctk.ScalingTracker.get_window_scaling(r)
        return r.winfo_reqwidth() / sc, r.winfo_reqheight() / sc

    def _drawer_show(self, page: str, animate: bool = True) -> None:
        if self.root.state() == "withdrawn":
            animate = False
        self._drawer_build()
        self._drawer_page(page)
        if self._drawer_open:
            return
        self._drawer_open = True
        self._guide_btn_state()
        if not self.cfg.guide_open:
            self.cfg.guide_open = True
            self._save()
        self._slide(True, animate)

    def _drawer_close(self) -> None:
        if not self._drawer_open:
            return
        self._drawer_open = False
        self._guide_btn_state()
        self._slide(False, True)
        self.cfg.guide_open = False
        self._save()

    def _drawer_place(self, base_w: float, h: float, offset: float = 0.0) -> None:
        """Pin the drawer's slot right of the main content and the drawer in it, `offset` px to the
        left, hidden behind the main content (0 = fully in view, DRAWER_W = hidden).
        Tk's own place (real pixels): customtkinter's place() refuses width/height."""
        sc = ctk.ScalingTracker.get_window_scaling(self.root)
        w, hh = round(DRAWER_W * sc), round(h * sc)
        slot = (round(base_w * sc), w, hh)
        if slot != self._drawer_slot_at:  # only when it changes: placing costs a relayout
            self._drawer_slot_at = slot
            tk.Place.place_configure(self._drawer_slot, x=slot[0], y=0, width=w, height=hh)
            tk.Place.place_configure(self._drawer_line, x=0, y=0, width=max(1, round(sc)), height=hh)
        tk.Place.place_configure(self._drawer, x=-round(offset * sc), y=0, width=w, height=hh)
        self._drawer_line.lift()

    def _drawer_hide(self) -> None:
        tk.Place.place_forget(self._drawer_slot)
        self._drawer_slot_at = None

    def _slide(self, opening: bool, animate: bool) -> None:
        """Resizing the window repaints every widget in it (~100 ms in Tk), far too slow to animate.
        Moving the drawer inside the window is cheap (~15 ms). So the window widens once (the new
        strip is the same dark as the background) and then the drawer slides out from behind the
        main content, left to right; closing slides it back, then narrows the window."""
        r = self.root
        self._stage.end(self._drawer_body)
        halfway = self._slide_job is not None
        if halfway:
            r.after_cancel(self._slide_job)
            self._slide_job = None
        base_w, h = self._natural_size()
        full = f"{round(base_w + DRAWER_W)}x{round(h)}"
        if opening and not halfway:
            self._drawer_place(base_w, h, DRAWER_W)  # hidden behind the main content
            r.geometry(full)
            r.update_idletasks()
            r.update()  # take the one slow repaint now, before the slide starts
            if not self._drawer_open:  # that handled another click, which closed it again
                return
        if not animate or not motion.animations_on():
            if opening:
                self._drawer_place(base_w, h)
            else:
                self._drawer_hide()
                tk.Tk.wm_geometry(r, "")
            return
        cur = -self._drawer.winfo_x() / ctk.ScalingTracker.get_window_scaling(r)  # current offset
        start, end = (cur if halfway or not opening else DRAWER_W), (0.0 if opening else DRAWER_W)
        t0 = time.perf_counter()
        motion.fine_timer_for(r, DRAWER_SLIDE_S)

        def step() -> None:
            t = min(1.0, (time.perf_counter() - t0) / DRAWER_SLIDE_S)
            if opening:
                e = 1 - (1 - t) ** 3  # ease out: arrives softly
            else:  # ease in-out: starts gently instead of vanishing in the first frames
                e = 4 * t ** 3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2
            self._drawer_place(base_w, h, start + (end - start) * e)
            if t < 1:
                self._slide_job = r.after(1, step)
                return
            self._slide_job = None
            if not opening:
                self._drawer_hide()
                tk.Tk.wm_geometry(r, "")  # back to sizing itself from its contents

        step()

    def _drawer_follow_soon(self) -> None:
        """Once per burst of size changes: a new screen scale resizes every widget in turn."""
        if self._drawer_open and not self._follow_job:
            def run() -> None:
                self._follow_job = None
                self._drawer_follow()
            self._follow_job = self.root.after(1, run)

    def _drawer_follow(self) -> None:
        """Keep the window and drawer the right height while it's open (e.g. audio graph switched)."""
        if not self._drawer_open or self._slide_job or self._drawer is None or self._following:
            return
        self._following = True  # measuring finishes the layout, which calls this again
        try:
            base_w, h = self._natural_size()
        finally:
            self._following = False
        sc = ctk.ScalingTracker.get_window_scaling(self.root)
        if abs(self.root.winfo_height() / sc - h) > 1 or abs(self.root.winfo_width() / sc - base_w - DRAWER_W) > 1:
            self._drawer_place(base_w, h)
            self.root.geometry(f"{round(base_w + DRAWER_W)}x{round(h)}")

    # ---- knob calibration -------------------------------------------------

    def calibrate_knob(self) -> None:
        if not self.service.status["keyboard"] or self.service.status.get("knob_raw") is None:
            self.say("Connect the keyboard first.", C["amber"])
            return
        self._open(KnobCalibration)

    def keyboard_software(self) -> None:
        self._open(KeyboardSoftware)

    # ---- a new version of the app ------------------------------------------

    def app_update(self) -> None:
        self.show()
        self._open(AppUpdate)

    def look_for_update(self, done=lambda ok: None) -> None:
        """Asks GitHub in the background; done(True) when it has answered."""
        def found(release) -> None:
            if release and release != self.release:
                log.info("version %s is available", release.version)
            self.release = release
            self.cfg.update_checked_at = time.time()
            self.cfg.update_found = release.version if release else ""
            self._save()
            done(True)
        self._bg(appupdate.newest, found, lambda e: done(False))

    def _daily_look(self) -> None:
        since = time.time() - self.cfg.update_checked_at
        waiting = not self.release and appupdate.number(self.cfg.update_found) > appupdate.number(__version__)
        if self.cfg.update_check and appupdate.home() and (waiting or not 0 <= since < appupdate.ASK_EVERY_S):
            self.look_for_update()
        self.root.after(3600_000, self._daily_look)

    def _after_update(self) -> None:
        if done := appupdate.result():
            version, error = done
            if error:
                self.say(f"The update didn't work, so this is still v{__version__}. ({error})", C["amber"])
            else:
                self.say(f"Updated to v{version}. Click the version number to see what's new.", C["green"])
        elif Config.lost:
            self.say("Your settings couldn't be read. They are kept in config.damaged.json.", C["amber"], stay=True)
        appupdate.tidy()

    def _open(self, dialog) -> None:
        """One at a time: a double click opened two on top of each other."""
        if self._opening:
            return
        if self._dialog is not None and self._dialog.win.winfo_exists():
            self._dialog.win.lift()
            self._dialog.win.focus()
            return
        self._opening = True
        try:
            self._dialog = dialog(self)
        finally:
            self._opening = False

    # ---- display ----------------------------------------------------------

    def _pick_text(self, field: str, modes: dict, label: str) -> None:
        setattr(self.cfg, field, next(k for k, v in modes.items() if v == label))
        self._apply()  # resends the current song with the new conversion
        self.say("Saved.")

    def _graph_btn_state(self) -> None:
        on = self.cfg.audio_graph
        self.graph_btn.configure(text_color=C["green"] if on else C["muted"],
                                 border_color=brand.ACCENT_DIM if on else PILL_BORDER)

    def _toggle_graph(self) -> None:
        """The strip and the bars in it grow or shrink together, and the window glides along."""
        on = self.cfg.audio_graph = not self.cfg.audio_graph
        self._graph_btn_state()
        self._apply()
        if self._fold_job:
            self.root.after_cancel(self._fold_job)
        start, end, t0 = self._viz_fold, (1.0 if on else 0.0), time.perf_counter()
        s = self.service.status
        playing = bool(s.get("user") and s.get("title") and s.get("playing"))
        motion.fine_timer_for(self.root, GRAPH_SLIDE_S)

        def step() -> None:
            t = min(1.0, (time.perf_counter() - t0) / GRAPH_SLIDE_S) if motion.animations_on() else 1.0
            f = self._viz_fold = start + (end - start) * (1 - (1 - t) ** 3)
            if t == 1 and not on:
                self.viz.grid_remove()
            else:
                self.viz.configure(height=max(1, round(self._viz_h * f)))
                self.viz.grid(pady=(0, round(14 * f)))
                self.root.update_idletasks()  # lay out now: Tk would wait for a pause between the steps
                self._drawer_follow()
                self.root.update_idletasks()
                self._draw_bars(self._viz_levels, playing)
            self._fold_job = self.root.after(2, step) if t < 1 else None

        step()
        heard = self.cfg.tray_animation or (self.cfg.rgb and self.cfg.led_mode == "music")
        self.say("Audio graph on." if on else "Audio graph off." + ("" if heard else " Its audio capture stops too."))

    def _toggle_tray_anim(self) -> None:
        self.cfg.tray_animation = bool(self.sw_tray.get())
        self._apply()
        self.say("Saved.")

    def _toggle_update_check(self) -> None:
        self.cfg.update_check = bool(self.sw_updates.get())
        self._save()
        self.say("Saved.")

    def _toggle_autostart(self) -> None:
        from . import autostart

        on = bool(self.sw_autostart.get())
        try:
            autostart.enable() if on else autostart.disable()
        except OSError as e:
            log.exception("Start with Windows")
            self.say(f"Couldn't change Start with Windows: {e}", C["red"])
            (self.sw_autostart.deselect if on else self.sw_autostart.select)()
            return
        self.say("Starts hidden in the tray when you sign in to Windows." if on
                 else "Won't start with Windows any more.")

    def _toggle_actions(self) -> None:
        self.cfg.show_actions = bool(self.sw_actions.get())
        self._apply()
        self.say("Saved.")

    def _send_test_text(self) -> None:
        if not self.service.status["keyboard"]:
            self.say("Keyboard not connected.", C["amber"])
            return
        self._bg(self.service.show_test_text)
        self.say("Look at the keyboard: missing letters show as gaps.")

    def _update_avatar(self, url: str | None) -> None:
        if url == self._avatar_url:
            return
        self._avatar_url = url
        if not url:
            self.avatar_pic.grid_remove()
            self.avatar_frame.grid()
            return

        def fetch():
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            return _circle(Image.open(io.BytesIO(r.content)).convert("RGB"), 80)

        def done(img):
            if self._avatar_url != url:
                return
            self._avatar_img = ctk.CTkImage(img, size=(40, 40))
            self.avatar_pic.configure(image=self._avatar_img)
            self.avatar_frame.grid_remove()
            self.avatar_pic.grid(row=0, column=0, rowspan=2, padx=(0, 12))

        self._bg(fetch, done)

    # ---- lights -----------------------------------------------------------

    def _keys_active(self) -> bool:
        """Is the key picker in use (Per key mode, or Music with per-key colours)?"""
        c = self.cfg
        return c.led_mode == "per_key" or (c.led_mode == "music" and c.music_style == "keys")

    def _current_color(self) -> str:
        c = self.cfg
        if self._keys_active():
            return c.led_keys[self._sel_key]
        if c.led_mode in ("rainbow", "fire", "off") or (c.led_mode == "music" and c.music_style == "rainbow"):
            return ""  # no single colour to mark in the popup
        return c.led_color

    def _one_color(self) -> bool:
        c = self.cfg
        return c.led_mode == "static" or (c.led_mode == "music" and c.music_style == "single")

    def _pick_one_color(self, color: str) -> None:
        """Colour row of Static / Music one colour: every key at once."""
        self.cfg.led_color = color.upper()
        self._save_lights()
        self._refresh_lights()

    def _pick_music_style(self, label: str) -> None:
        before = MUSIC_STYLES.get(self.cfg.music_style, "")
        self.cfg.music_style = next(k for k, v in MUSIC_STYLES.items() if v == label)
        self._save_lights()
        self._flow(self.tab_lights, self._refresh_lights, self.music_seg, before, [self._light_hint_slot], self._light_slot)

    def _refresh_lights(self) -> None:
        c = self.cfg
        self.led_seg.set(LED_MODES[c.led_mode])
        music = c.led_mode == "music"
        one = self._one_color()
        for w, on in ((self.music_seg, music), (self.light_swatches, one and not music),
                      (self.light_note, not one and not music), (self.pulse_swatches, one and music),
                      (self.keys_hint, not (one and music))):
            (w.grid if on else w.grid_remove)()
        self.music_seg.set(MUSIC_STYLES.get(c.music_style, MUSIC_STYLES["rainbow"]))
        self.light_swatches.rebuild()
        self.pulse_swatches.rebuild()
        self._set(self.light_note, text={"rainbow": "Cycles through every colour", "per_key": "Every key has its own",
                                         "fire": "Flickers like a fireplace", "off": "Lights are off"}.get(c.led_mode, ""))
        self._fx_refresh()  # the effect keys show colours based on the lights
        for i, (b, col) in enumerate(zip(self._key_btns, self._preview_colors())):
            self._set(b, fg_color=col, hover_color=col, text_color=text_on(col),
                      border_color="#FFFFFF" if self._popup is not None and self._popup_key == i else C["card"])
        self._set(self.keys_hint, text={
            "static": "Click a key for its brightness",
            "per_key": "Click a key to choose its colour and brightness",
            "rainbow": "Click a key for its brightness or colour",
            "fire": "Click a key for its brightness or colour",
            "off": "Click a key to colour the keys yourself",
        }.get(c.led_mode) if not music else {
            "rainbow": "Bass is red, treble is violet · Like = bass … Next = treble",
            "keys": "Click a key to choose the colour it pulses in",
        }.get(c.music_style, ""))
        off = c.led_mode == "off"
        self._set(self.bright, state="disabled" if off else "normal",
                  button_color=C["muted"] if off else C["green"], progress_color=C["muted"] if off else C["green"])
        self.bright_lbl.configure(text=f"{c.led_brightness}%")

    def _save_lights(self) -> None:
        self._save()
        self.service.config = self.cfg.copy()  # the keyboard thread sends it; no display reset

    def _pick_led_mode(self, label: str) -> None:
        before = LED_MODES[self.cfg.led_mode]
        self.cfg.led_mode = next(k for k, v in LED_MODES.items() if v == label)
        self._save_lights()
        self._flow(self.tab_lights, self._refresh_lights, self.led_seg, before,
                   [self._light_slot, self._light_hint_slot], self.led_seg)
        if self.cfg.led_mode == "per_key":
            self._needs(2, "Per-key colours need Pepinot; using the first colour for all keys.")
        elif self.cfg.led_mode == "music":
            if not self._needs(2, "Music mode needs Pepinot: install it in the settings, Keyboard software."):
                self.say("Each key follows part of the music: Like = bass … Next = treble.")

    def _pick_color(self, color: str) -> None:
        color = color.upper()
        c = self.cfg
        if c.led_mode in ("rainbow", "fire", "off"):  # colouring a key means: per-key colours
            if c.led_mode != "off":
                c.led_keys = self._preview_colors(raw=True)
            c.led_mode = "per_key"
            self.say("Switched to Per key colours.")
        elif c.led_mode == "music" and c.music_style == "rainbow":
            c.led_keys = self._preview_colors(raw=True)
            c.music_style = "keys"
        if self._keys_active():
            c.led_keys = list(c.led_keys)
            c.led_keys[self._sel_key] = color
        else:
            c.led_color = color  # Static, or one colour for the music pulse
        self._save_lights()
        self._refresh_lights()

    def _preview_colors(self, raw: bool = False) -> list[str]:
        """What each key shows in the current mode (for the key buttons). raw: without the
        per-key brightness."""
        import colorsys

        c = self.cfg
        hue = lambda h: "#%02X%02X%02X" % tuple(int(v * 255) for v in colorsys.hsv_to_rgb(h, 1, 1))  # noqa: E731
        if c.led_mode == "off":
            return ["#2A2A2A"] * 6
        if c.led_mode == "rainbow":
            cols = [hue(k / 6) for k in range(6)]
        elif c.led_mode == "fire":
            cols = list(FIRE_PREVIEW)
        elif c.led_mode == "music" and c.music_style == "rainbow":
            cols = [hue(k / 6 * 0.8) for k in range(6)]
        elif self._keys_active():
            cols = list(c.led_keys)
        else:
            cols = [c.led_color] * 6
        if raw:
            return cols
        return [dim_preview(col, c.led_key_bright[k]) for k, col in enumerate(cols)]

    def _key_clicked(self, i: int) -> None:
        self._sel_key = i
        c = self.cfg
        one = self._one_color()

        def bright(v: int) -> None:
            c.led_key_bright = list(c.led_key_bright)
            c.led_key_bright[i] = v
            self.service.config = c.copy()  # live on the keyboard; saved when the slider is let go
            self._refresh_lights()

        self._color_popup(self._key_btns[i], KEY_NAMES[i], self._current_color(),
                          self._pick_color, colors=not one,
                          bright=(c.led_key_bright[i], bright, f"{KEY_NAMES[i]} brightness") if c.led_mode != "off" else None,
                          reopen=lambda: self._key_clicked(i), key=i)

    # ---- colour popup (Lights keys, effect colours, Like colours) ----------------------------

    def _close_popup_if_app_inactive(self) -> None:
        if self._popup is not None and self.root.focus_get() is None:
            self._close_popup()

    def _close_popup(self) -> None:
        if self._popup is not None:
            pop, self._popup = self._popup, None
            fade(pop, showing=False, seconds=0.09, done=pop.destroy)
            self._popup_key = None
            self._refresh_lights()

    def _color_popup(self, anchor, title: str, current: str, on_pick, *, extras=(), bright=None, skip=None,
                     reopen=None, key: int | None = None, colors: bool = True) -> None:
        """Floating panel under `anchor`: the 8 colours, saved colours, Custom… and optional extra
        choices (label, command, selected), a brightness slider (value, on_change, label) and a
        'leave this key alone' switch (value, on_change)."""
        if self._opening:
            return
        self._close_popup()
        top = anchor.winfo_toplevel()
        self._opening = True
        try:
            pop = SubWindow(top)
        finally:
            self._opening = False
        pop.withdraw()
        pop.overrideredirect(True)
        pop.attributes("-topmost", True, "-alpha", 0.0)
        self._popup, self._popup_key = pop, key
        soft = motion.soft_corners(pop, C["outline"])
        box = ctk.CTkFrame(pop, fg_color=C["field"], corner_radius=0 if soft else 12, border_width=0 if soft else 1,
                           border_color=C["outline"])
        box.pack(fill="both", expand=True)
        box.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(box, text=title, font=font(12, True), text_color=C["text"], height=20).grid(
            row=0, column=0, sticky="w", padx=12, pady=(8, 2))
        cur = (current or "").upper()

        def pick(col: str) -> None:
            self._close_popup()
            on_pick(col)

        def dots(row: int, colors: list[str], saved: bool = False) -> None:
            fr = ctk.CTkFrame(box, fg_color="transparent")
            fr.grid(row=row, column=0, sticky="w", padx=9)
            for k, col in enumerate(colors):
                sel = col.upper() == cur
                b = RoundButton(fr, text="", width=28, height=28, corner_radius=14, fg_color=col, hover_color=col,
                                  border_width=2,
                                  border_color=(C["green"] if col.upper() == "#FFFFFF" else "#FFFFFF") if sel
                                  else C["field"],
                                  command=lambda col=col: pick(col))
                if saved and reopen:
                    b.bind("<Button-3>", lambda e, col=col: (self._remove_saved(col), reopen()))
                b.grid(row=0, column=k, padx=3, pady=3)

        r = 1
        if colors:
            dots(1, SWATCHES)
            r = 2
        if colors and self.cfg.custom_colors:
            ctk.CTkLabel(box, text="Saved  (right-click removes)", font=font(11), text_color=C["muted"],
                         height=18).grid(row=r, column=0, sticky="w", padx=12, pady=(4, 0))
            dots(r + 1, self.cfg.custom_colors[:8], saved=True)
            r += 2
        btns = ctk.CTkFrame(box, fg_color="transparent")
        if colors or extras:
            btns.grid(row=r, column=0, sticky="ew", padx=10, pady=(6, 4))
        else:
            ctk.CTkFrame(box, width=230, height=1, fg_color="transparent").grid(row=r, column=0)
        items = ([("Custom…", lambda: self._ask_custom(current, on_pick), False)] if colors else []) + list(extras)
        for k, (text, cmd, on) in enumerate(items):
            b = ghost_button(btns, text, lambda cmd=cmd: (self._close_popup(), cmd()))
            if on:
                b.configure(border_color=C["green"], text_color=C["green"])
            b.grid(row=0, column=k, sticky="ew", padx=(0 if k == 0 else 6, 0))
            btns.grid_columnconfigure(k, weight=1)
        r += 1
        if bright is not None:
            value, on_change, text = bright
            fr = ctk.CTkFrame(box, fg_color="transparent")
            fr.grid(row=r, column=0, sticky="ew", padx=12, pady=(6, 0))
            fr.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(fr, text=text, font=font(11), text_color=C["sub"], height=18).grid(
                row=0, column=0, columnspan=2, sticky="w")
            pct = ctk.CTkLabel(fr, text=f"{value}%", font=font(12), text_color=C["sub"], width=40, anchor="e")
            sl = ctk.CTkSlider(fr, from_=0, to=100, number_of_steps=20, height=16, button_color=C["green"],
                               button_hover_color=C["green_hover"], progress_color=C["green"],
                               fg_color=C["field_hover"],
                               command=lambda v: (pct.configure(text=f"{int(round(v))}%"), on_change(int(round(v)))))
            no_wheel(sl).set(value)
            sl.bind("<ButtonRelease-1>", lambda e: self._save_lights())
            sl.grid(row=1, column=0, columnspan=2, sticky="ew")
            pct.grid(row=1, column=2, padx=(6, 0))
            r += 1
        if skip is not None:
            value, on_change = skip
            sw = Switch(box, text="Keep its own colour", font=font(12), text_color=C["sub"], width=46,
                               progress_color=C["green"], button_color="#FFFFFF", button_hover_color="#E6E6E6",
                               fg_color=C["field_hover"])
            sw.configure(command=lambda: on_change(bool(sw.get())))
            if value:
                sw.select()
            sw.grid(row=r, column=0, sticky="w", padx=12, pady=(8, 0))
            r += 1
        ctk.CTkFrame(box, height=8, fg_color="transparent").grid(row=r, column=0)

        pop.update_idletasks()
        w, h = pop.winfo_reqwidth(), pop.winfo_reqheight()
        x = anchor.winfo_rootx() + anchor.winfo_width() // 2 - w // 2
        x = max(top.winfo_rootx() + 8, min(x, top.winfo_rootx() + top.winfo_width() - w - 8))
        y = anchor.winfo_rooty() + anchor.winfo_height() + 6
        if y + h > motion.work_area(_top(top))[3]:  # no room below: open above
            y = anchor.winfo_rooty() - h - 6
        pop.geometry(f"+{x}+{y}")
        self._popup_at = (self.root.winfo_rootx(), self.root.winfo_rooty())
        pop.deiconify()
        pop.focus_force()
        fade(pop)
        self._refresh_lights()  # outline the key being edited

        pop.bind("<Escape>", lambda e: self._close_popup())
        pop.bind("<FocusOut>", lambda e: self.root.after(150, self._close_popup_if_app_inactive))

    def _ask_custom(self, current: str, on_pick) -> None:
        from tkinter.colorchooser import askcolor

        start = current if current and current.startswith("#") else "#FFFFFF"
        _, hexcol = askcolor(color=start, parent=self.root, title="Choose colour")
        if hexcol:
            hexcol = hexcol.upper()
            if hexcol not in SWATCHES:  # keep it in the Saved list (newest first, max 8)
                self.cfg.custom_colors = ([hexcol] + [c for c in self.cfg.custom_colors if c != hexcol])[:8]
            on_pick(hexcol)
            self._rebuild_swatches()

    def _remove_saved(self, color: str) -> None:
        self.cfg.custom_colors = [c for c in self.cfg.custom_colors if c != color]
        self._save()
        self.say("Removed the saved colour.")

    def _on_brightness(self, value: float) -> None:
        v = int(round(value))
        if v != self.cfg.led_brightness:
            self.cfg.led_brightness = v
            self.service.config = self.cfg.copy()  # live on the keyboard; saved on release
            self.bright_lbl.configure(text=f"{v}%")

    def _pick_volume(self, label: str) -> None:
        self.cfg.volume_mode = next(k for k, v in VOLUME_MODES.items() if v == label)
        self._apply()
        self.say("Saved.")


class KnobCalibration:
    """Knob fully down, fully up; the middle follows from those, and can be checked and moved."""

    STEPS = [
        ("Turn the knob all the way down", "The volume won't change while you calibrate."),
        ("Turn the knob all the way up", "The volume won't change while you calibrate."),
        ("Check the middle", "Turn the knob to where you want 50 %. If it says something else there, press "
                             "Set as 50 %."),
    ]

    def __init__(self, app: "App") -> None:
        self.app = app
        self.lo = self.mid = self.hi = 0
        self.step = 0
        self.fw3 = app.service.status.get("fw", 0) >= 3  # keyboard calibrates itself, 12-bit readings

        w = self.win = SubWindow(app.root)
        open_without_flash(w)
        w.title("Calibrate volume knob")
        w.configure(fg_color=C["bg"])
        no_resize(w)
        w.transient(app.root)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())
        box = Box(w, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        box.grid(padx=20, pady=20)
        box.grid_columnconfigure(0, weight=1)
        at_least(box, 360)
        self.lbl_step = ctk.CTkLabel(box, text="", font=font(11, True), text_color=C["green"], height=18)
        self.lbl_step.grid(row=0, column=0, sticky="w", padx=20, pady=(18, 0))
        self.lbl_text = ctk.CTkLabel(box, text="", font=font(17, True), text_color=C["text"], height=28)
        self.lbl_text.grid(row=1, column=0, sticky="w", padx=20)
        self.lbl_hint = ctk.CTkLabel(box, text="\n", font=font(12), text_color=C["muted"], height=36, justify="left",
                                     anchor="nw", wraplength=320)
        self.lbl_hint.grid(row=2, column=0, sticky="ew", padx=20, pady=(2, 6))
        self.lbl_raw = ctk.CTkLabel(box, text="", font=font(40, True), text_color=C["text"], height=52)
        self.lbl_raw.grid(row=3, column=0, pady=(4, 0))
        self.lbl_unit = ctk.CTkLabel(box, text="", font=font(11), text_color=C["muted"], height=16)
        self.lbl_unit.grid(row=4, column=0, pady=(0, 14))
        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 18))
        btns.grid_columnconfigure(1, weight=1)
        ghost_button(btns, "Use default", self.reset).grid(row=0, column=0)
        self.btn_mid = ghost_button(btns, "Set as 50 %", self.set_middle)
        self.btn_next = ctk.CTkButton(btns, text="Next", command=self.next, width=110, height=36, corner_radius=18,
                                      fg_color=C["green"], hover_color=C["green_hover"], text_color="#000000",
                                      font=font(14, True))
        self.btn_next.grid(row=0, column=2)
        self._show_step()
        w.update_idletasks()  # as large as its content
        sc = ctk.ScalingTracker.get_window_scaling(w)
        place_over(w, app.root, math.ceil(box.winfo_reqwidth() / sc) + 40, math.ceil(box.winfo_reqheight() / sc) + 40)
        repeat(w, self._tick)
        w.after(100, w.grab_set)
        app.service.calibrating = True

    def _show_step(self) -> None:
        text, hint = self.STEPS[self.step]
        last = self.step == 2
        self.lbl_step.configure(text=f"STEP {self.step + 1} OF 3")
        self.lbl_text.configure(text=text)
        self.lbl_hint.configure(text=hint)
        self.lbl_unit.configure(text="volume here" if last else "knob reading")
        self.btn_next.configure(text="Save" if last else "Next")
        if last:
            self.btn_mid.grid(row=0, column=1, sticky="e", padx=(0, 10))
        else:
            self.btn_mid.grid_remove()

    def _raw(self) -> int | None:
        return self.app.service.status.get("knob_raw")

    def _tick(self) -> int | None:
        if not self.win.winfo_exists():
            return None
        if self.fw3:
            self.app.service.request_state()  # the keyboard only reports on change otherwise
        raw = self._raw()
        if raw is None:
            text = "-"
        elif self.step == 2:
            rest = REST_V8 if self.app.service.status.get("fw") == 8 else REST
            text = f"{percent(raw, self.lo, self.mid, self.hi, rest)} %"
        else:
            text = str(raw)
        if self.lbl_raw.cget("text") != text:
            self.lbl_raw.configure(text=text, text_color=C["green"] if text == "50 %" else C["text"])
        return 120

    def set_middle(self) -> None:
        raw = self._raw()
        if raw is None:
            return
        margin = 0.02 * abs(self.hi - self.lo)
        if min(self.lo, self.hi) + margin < raw < max(self.lo, self.hi) - margin:
            self.mid = raw
            self.lbl_hint.configure(text="Set. Press Save.")
        else:
            self.lbl_hint.configure(text="That is one of the ends. Turn the knob to the middle first.")

    def next(self) -> None:
        raw = self._raw()
        if raw is None:
            return
        if self.step == 0:
            self.lo = raw
        elif self.step == 1:
            if abs(raw - self.lo) < (800 if self.fw3 else 20):
                self.lbl_hint.configure(text="The knob has barely moved. Turn it all the way up, then press Next.")
                return
            self.hi, self.mid = raw, suggest_middle(self.lo, raw)
        else:
            self._save(self.lo, self.mid, self.hi)
            self.app.say("Knob calibrated.", C["green"])
            self.close()
            return
        self.step += 1
        self._show_step()

    def reset(self) -> None:
        cfg = self.app.cfg
        cfg.knob_lo, cfg.knob_mid, cfg.knob_hi = 0, 50, 100
        cfg.knob_fw = [0, 0, 0] if self.fw3 else None  # 0,0,0 tells the keyboard: default
        self.app._save()
        self.app.service.config = cfg.copy()
        self.app.say("Knob calibration reset.")
        self.close()

    def _save(self, lo: int, mid: int, hi: int) -> None:
        cfg = self.app.cfg
        if self.fw3:
            cfg.knob_fw = [lo, mid, hi]
        else:
            cfg.knob_lo, cfg.knob_mid, cfg.knob_hi = lo, mid, hi
        self.app._save()
        self.app.service.config = cfg.copy()

    def close(self) -> None:
        self.app.service.calibrating = False
        try:
            self.win.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.win.destroy()


def keyboard_picture(rgb: bool, width: int, height: int) -> Image.Image:
    """The six keys with their lights, for choosing between the two keyboards."""
    k = 4  # drawn larger, for smooth edges
    img = Image.new("RGBA", (width * k, height * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, width * k - 1, height * k - 1], radius=height * k * 0.22, fill="#0E0E0E", outline=C["outline"],
                        width=k)
    colors = ["#FF3B30", "#FF9500", "#FFD60A", "#30D5C8", "#0A84FF", "#BF5AF2"] if rgb else ["#2BD15A"] * 6
    gap = width * k * 0.035
    side = (width * k - 7 * gap) / 6
    top = (height * k - side) / 2
    for i, col in enumerate(colors):
        x = gap + i * (side + gap)
        d.rounded_rectangle([x, top, x + side, top + side], radius=side * 0.24, fill=col)
    return img.resize((width, height), Image.LANCZOS)


class WhichKeyboard:
    """The first question of a new installation: with RGB or with green lights. Asked again next time if it is closed."""

    TILE_W, PIC = 200, (160, 44)
    TEXTS = {True: ("RGB lights", "Any colour, set in the app"), False: ("Green lights", "The older one, always green")}

    def __init__(self, app: "App") -> None:
        self.app = app
        w = self.win = SubWindow(app.root)
        open_without_flash(w)
        w.title("Your keyboard")
        w.configure(fg_color=C["bg"])
        no_resize(w)
        w.transient(app.root)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())
        box = Box(w, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        box.grid(padx=20, pady=20)
        ctk.CTkLabel(box, text="Which keyboard do you have?", font=font(17, True), text_color=C["text"], anchor="w",
                     height=28).grid(row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(18, 0))
        ctk.CTkLabel(box, text="Look at the lights under its keys. You can change this later in the settings.", font=font(12),
                     text_color=C["sub"], anchor="w", height=18).grid(row=1, column=0, columnspan=2, sticky="w", padx=20,
                                                                      pady=(2, 14))
        self.tiles = {}
        for col, (rgb, texts) in enumerate(self.TEXTS.items()):
            self.tiles[rgb] = self._tile(box, rgb, *texts)
            self.tiles[rgb].grid(row=2, column=col, padx=(20, 6) if col == 0 else (6, 20), pady=(0, 20))
        w.update_idletasks()
        sc = ctk.ScalingTracker.get_window_scaling(w)
        place_over(w, app.root, math.ceil(box.winfo_reqwidth() / sc) + 40, math.ceil(box.winfo_reqheight() / sc) + 40)
        w.after(100, w.grab_set)

    def _tile(self, master, rgb: bool, name: str, text: str) -> Box:
        t = Box(master, fg_color=C["field"], corner_radius=12, border_width=1, border_color=C["outline"], cursor="hand2")
        t.grid_columnconfigure(0, weight=1)
        at_least(t, self.TILE_W)
        sc = ctk.ScalingTracker.get_widget_scaling(master)
        pic = keyboard_picture(rgb, *(round(v * sc) for v in self.PIC))
        parts = [ctk.CTkLabel(t, text="", image=ctk.CTkImage(pic, size=self.PIC)),
                 ctk.CTkLabel(t, text=name, font=font(14, True), text_color=C["text"], height=22),
                 ctk.CTkLabel(t, text=text, font=font(12), text_color=C["sub"], height=18)]
        for row, (p, pady) in enumerate(zip(parts, ((18, 12), 0, (0, 16)))):
            p.grid(row=row, column=0, padx=12, pady=pady)

        def hover(on: bool) -> None:
            t.configure(fg_color=C["field_hover"] if on else C["field"], border_color=C["green"] if on else C["outline"])

        t.invoke = lambda: self.pick(rgb)
        for p in (t, *parts):
            p.bind("<Button-1>", lambda e: self.pick(rgb))
            p.bind("<Enter>", lambda e: hover(True))
            p.bind("<Leave>", lambda e: hover(False))
        return t

    def pick(self, rgb: bool) -> None:
        self.close()
        self.app._pick_key_lights(KEY_LIGHTS[rgb])

    def close(self) -> None:
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()


class OldDriver:
    """The keyboard's original driver runs as well, so both answer every key press. Said once per start."""

    def __init__(self, app: "App") -> None:
        w = self.win = SubWindow(app.root)
        open_without_flash(w)
        w.title("Two drivers")
        w.configure(fg_color=C["bg"])
        no_resize(w)
        w.transient(app.root)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())
        box = Box(w, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        box.grid(padx=20, pady=20)
        for row, (text, size, bold, color, pady) in enumerate((
                ("The original driver is running too", 17, True, C["text"], (18, 4)),
                ("Both answer every key, so a like can say \"Could not like\" and Play/Pause can run twice.\n\n"
                 "In the list of apps, find FlowPlaylist and choose Uninstall. Then restart the PC. "
                 f"{brand.NAME} does everything it did.", 12, False, C["sub"], (0, 14)))):
            ctk.CTkLabel(box, text=text, font=font(size, bold), text_color=color, justify="left", anchor="w",
                         wraplength=360).grid(row=row, column=0, columnspan=2, sticky="ew", padx=20, pady=pady)
        box.grid_columnconfigure(0, weight=1)
        ghost_button(box, "Later", self.close).grid(row=2, column=0, sticky="e", padx=(20, 10), pady=(0, 18))
        ctk.CTkButton(box, text="Open list of apps", command=self.open_apps, height=36, corner_radius=18,
                      fg_color=C["green"], hover_color=C["green_hover"], text_color="#000000",
                      font=font(14, True)).grid(row=2, column=1, padx=(0, 20), pady=(0, 18))
        w.update_idletasks()
        sc = ctk.ScalingTracker.get_window_scaling(w)
        place_over(w, app.root, math.ceil(box.winfo_reqwidth() / sc) + 40, math.ceil(box.winfo_reqheight() / sc) + 40)

    def open_apps(self) -> None:
        os.startfile("ms-settings:appsfeatures")
        self.close()

    def close(self) -> None:
        self.win.destroy()


class ShareBar(ctk.CTkFrame):
    """How much is done, as a bar and in %. The number has its place: the digits aren't equally wide, and behind the
    name of the step they made the line too long for the window now and then, which moved all below it."""

    def __init__(self, master) -> None:
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        self.bar = ctk.CTkProgressBar(self, height=6, corner_radius=3, fg_color=C["field"], progress_color=C["green"])
        self.bar.grid(row=0, column=0, sticky="ew")
        self.number = ctk.CTkLabel(self, text="", font=font(13, True), text_color=C["text"], width=48, height=18,
                                   anchor="e")
        self.number.grid(row=0, column=1)

    def show(self, share: float | None, unknown: float = 0) -> None:
        text = "" if share is None else f"{share:.0%}"
        if self.number.cget("text") != text:
            self.number.configure(text=text)
        self.bar.set(unknown if share is None else share)


class AppUpdate:
    """A new version of the app: what there is, and the button that installs it. The work is in appupdate.py."""

    WIDTH = 400

    def __init__(self, app: "App") -> None:
        self.app, self.job, self.home = app, None, appupdate.home()
        w = self.win = SubWindow(app.root)
        open_without_flash(w)
        w.title(f"{brand.NAME} update")
        w.configure(fg_color=C["bg"])
        no_resize(w)
        w.transient(app.root)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())
        box = self.box = Box(w, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        box.grid(padx=20, pady=20)
        box.grid_columnconfigure(0, weight=1)
        at_least(box, self.WIDTH)
        self.lines = []
        for row, (size, color, bold, pady, height) in enumerate((
                (11, C["green"], True, (18, 0), 18), (17, C["text"], True, 0, 28), (12, C["sub"], False, (2, 12), 18))):
            lb = ctk.CTkLabel(box, text="", font=font(size, bold), text_color=color, height=height, justify="left",
                              anchor="w", wraplength=self.WIDTH - 40)
            lb.grid(row=row, column=0, sticky="ew", padx=20, pady=pady)
            self.lines.append(lb)
        self.bar = ShareBar(box)
        self.bar.grid(row=3, column=0, sticky="ew", padx=20, pady=(2, 20))
        btns = self.btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 18))
        btns.grid_columnconfigure(1, weight=1)
        self.btn_new = ghost_button(btns, "What's new", self.whats_new)
        self.btn_new.grid(row=0, column=0)
        self.btn_main = ctk.CTkButton(btns, text="", command=lambda: self._do(), height=36, corner_radius=18,
                                      fg_color=C["green"], hover_color=C["green_hover"], text_color="#000000",
                                      font=font(14, True))
        self.btn_main.grid(row=0, column=2)
        self._placed = False
        self._do = self.close
        if app.release:
            self._offer()
        else:
            self._look()
        w.after(100, w.grab_set)

    def _say(self, head: str, title: str, text: str, button: str = "", do=None, color: str | None = None,
             bar: bool = False) -> None:
        for lb, t in zip(self.lines, (head, title, text)):
            lb.configure(text=t)
        self.lines[0].configure(text_color=color or C["green"])
        for w, on in ((self.btns, bool(button)), (self.bar, bar), (self.btn_new, bool(self.app.release))):
            (w.grid if on else w.grid_remove)()
        if button:
            self.btn_main.configure(text=button)
            self._do = do
        self.win.update_idletasks()  # as large as its content
        sc = ctk.ScalingTracker.get_window_scaling(self.win)
        w, h = (math.ceil(v / sc) + 40 for v in (self.box.winfo_reqwidth(), self.box.winfo_reqheight()))
        if self._placed:  # it stays where it was moved to
            self.win.geometry(f"{w}x{h}")
        else:
            self._placed = True
            place_over(self.win, self.app.root, w, h)

    def _look(self) -> None:
        self._say("ONE MOMENT", "Looking for a new version", "Asking GitHub…", "Close", self.close)

        def done(ok: bool) -> None:
            if not self.win.winfo_exists():
                return
            if self.app.release:
                self._offer()
            elif ok:
                self._say("UP TO DATE", f"{brand.NAME} v{__version__}", "This is the newest version.", "Close", self.close)
            else:
                self._say("OFFLINE", "GitHub can't be reached", "Check your internet connection and try again.",
                          "Try again", self._look, C["amber"])

        self.app.look_for_update(done)

    def _offer(self) -> None:
        r = self.app.release
        text = f"You have v{__version__}. Your settings and login stay as they are."
        if self.home:
            self._say("UPDATE AVAILABLE", f"{brand.NAME} v{r.version}", text + f" The download is {r.size / 1e6:.0f} MB; "
                      "then the app closes for a few seconds and starts again.", "Update", self._install)
        else:  # nothing here that could be replaced
            why = (f" The program isn't called {appupdate.EXE} any more, so it can't replace itself: get"
                   if getattr(sys, "frozen", False) else " This copy runs from its source code, so get")
            self._say("UPDATE AVAILABLE", f"{brand.NAME} v{r.version}", text + why + " the new one from GitHub.",
                      "Open GitHub", self.whats_new)

    def _install(self) -> None:
        self.job = appupdate.Job(self.app.release, self.home)
        self.app.updating = True
        self.bar.show(None)
        self._say("PLEASE WAIT", "Downloading", "The app goes on working meanwhile.", bar=True)
        self.job.start()
        repeat(self.win, self._tick)

    def _tick(self) -> int | None:
        job = self.job
        if job is None or not self.win.winfo_exists():
            return None
        if not job.done:
            step, share = job.step, job.share
            self.lines[1].configure(text=step)
            self.bar.show(share, unknown=1)
            return 120
        self.job, self.app.updating = None, False
        if job.error:
            self._say("NOT DONE", "That didn't work", f"{job.error}\n\nNothing has changed: you still have v{__version__}.",
                      "Back", self._offer, C["amber"])
        else:
            self.app.quit()
        return None

    def whats_new(self) -> None:
        webbrowser.open(self.app.release.page)

    def close(self) -> None:
        if self.job:  # not halfway through
            return
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()


class KeyboardSoftware:
    """Update the keyboard, save what is on it, or put a saved one back. The work is in updater.py."""

    WIDTH = 400

    def __init__(self, app: "App") -> None:
        self.app, self.job = app, None
        w = self.win = SubWindow(app.root)
        open_without_flash(w)
        w.title("Keyboard software")
        w.configure(fg_color=C["bg"])
        no_resize(w)
        w.transient(app.root)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())
        box = self.box = Box(w, fg_color=C["card"], corner_radius=14, border_width=1, border_color=C["border"])
        box.grid(padx=20, pady=20)
        box.grid_columnconfigure(0, weight=1)
        at_least(box, self.WIDTH)

        def line(row: int, size: int, color: str, bold: bool = False, pady=0, height: int = 18) -> ctk.CTkLabel:
            lb = ctk.CTkLabel(box, text="", font=font(size, bold), text_color=color, height=height, justify="left",
                              anchor="w", wraplength=self.WIDTH - 40)
            lb.grid(row=row, column=0, sticky="ew", padx=20, pady=pady)
            return lb

        self.lbl_head = line(0, 11, C["green"], True, (18, 0))
        self.lbl_title = line(1, 17, C["text"], True, height=28)
        self.lbl_text = line(2, 12, C["sub"], pady=(2, 12))
        self.bar = ShareBar(box)
        self.bar.grid(row=3, column=0, sticky="ew", padx=20, pady=(2, 20))
        btns = self.btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 18))
        btns.grid_columnconfigure(1, weight=1)
        self.btn_save = ghost_button(btns, "Back up now", self.save)
        self.btn_save.grid(row=0, column=0)
        self.btn_main = ctk.CTkButton(btns, text="", command=self.update, height=36, corner_radius=18,
                                      fg_color=C["green"], hover_color=C["green_hover"], text_color="#000000",
                                      font=font(14, True))
        self.btn_main.grid(row=0, column=2)
        old = self.old = ctk.CTkFrame(box, fg_color="transparent")
        old.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 18))
        old.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(old, text="Go back to a backup", font=font(13), text_color=C["text"], anchor="w", height=24).grid(
            row=0, column=0, sticky="w", pady=(0, 4))
        ghost_button(old, "Open folder", self.open_folder).grid(row=0, column=1, sticky="e", pady=(0, 4))
        self.m_old = option_menu(old, lambda v: None)
        self.m_old.grid(row=1, column=0, sticky="ew", padx=(0, 10))
        self.btn_old = ghost_button(old, "Restore", self.restore)
        self.btn_old.grid(row=1, column=1, sticky="e")
        self.files: dict[str, Path] = {}  # by what the menu calls them
        self._placed = False
        self.ask = None          # what the next click on the main button does, when it is asked for confirmation
        self._shown = None
        self.best, self.look = updater.BUNDLED, "looking"  # the newest firmware known; looking, found or offline
        self._looked: updater.Firmware | Exception | None = None
        threading.Thread(target=self._look, name="firmware", daemon=True).start()
        self._idle()
        self._place()
        repeat(w, self._tick)
        w.after(100, w.grab_set)

    def _look(self) -> None:
        """Asks GitHub for a newer firmware, only while this window is open. _tick picks up the answer."""
        try:
            self._looked = updater.newest()
        except Exception as e:  # noqa: BLE001
            log.info("no answer from GitHub about the firmware: %s", e)
            self._looked = e

    # ---- what it shows ----

    def on_it(self) -> str:
        """What is on the keyboard, or nothing if it isn't connected."""
        s = self.app.service.status
        if not s["keyboard"]:
            return ""
        return f"{brand.FIRMWARE} {updater.version_name(s['fw'])}" if s.get("fw") else "original firmware"

    def _say(self, head: str, title: str, text: str, color: str | None = None) -> None:
        self.lbl_head.configure(text=head, text_color=color or C["green"])
        self.lbl_title.configure(text=title)
        self.lbl_text.configure(text=text)

    def _buttons(self, main: str, left: str = "", old: bool = False, bar: bool = False) -> None:
        for w, on in ((self.btns, bool(main)), (self.old, old and bool(self.files)), (self.bar, bar),
                      (self.btn_save, bool(left))):
            (w.grid if on else w.grid_remove)()
        if main:
            self.btn_main.configure(text=main)
        if left:
            self.btn_save.configure(text=left)

    @staticmethod
    def _names(files: list[Path]) -> dict[str, Path]:
        """Short enough for the menu: "2026-12-28 13.39.34 Pepinot v0.7.0-alpha" is "2026-12-28 13:39  v0.7.0-alpha"."""
        out: dict[str, Path] = {}
        for p in files:
            m = re.fullmatch(rf"([\d-]+) (\d\d)\.(\d\d)\.(\d\d) (?:{brand.FIRMWARE} )?(.+)", p.stem)
            name = f"{m[1]} {m[2]}:{m[3]}  {m[5]}" if m else p.stem
            if name in out and m:
                name = f"{m[1]} {m[2]}:{m[3]}:{m[4]}  {m[5]}"
            name = fit(name, font(13), 250)
            out[name if name not in out else p.stem] = p
        return out

    def _idle(self) -> None:
        """The start page. Redrawn when the keyboard comes or goes."""
        self.ask = None
        now, new = self.on_it(), f"{brand.FIRMWARE} {updater.version_name(self.best.version)}"
        self._shown = now
        self.files = self._names(updater.backups())
        self.m_old.configure(values=list(self.files) or ["-"])
        if self.files and self.m_old.get() not in self.files:
            self.m_old.set(next(iter(self.files)))
        fw = self.app.service.status.get("fw") if now else None
        if not now:
            self._say("NOT CONNECTED", "Plug in the keyboard",
                      "If it is plugged in and stays dark, open it, hold B on the small board, tap R and let go of B. "
                      "Then press the button.", C["amber"])
            self._buttons(f"Install {new}", old=True)
        elif fw == self.best.version:
            self._say("UP TO DATE", now, {
                "looking": "Looking on GitHub for a newer version…",
                "found": "This is the newest version.",
            }.get(self.look, "GitHub can't be reached now, so there may be a newer version."))
            self._buttons("Install again", "Back up now", old=True)
        elif fw and fw > self.best.version:
            self._say("UP TO DATE", now, f"This is newer than {updater.version_name(self.best.version)}, "
                      + ("the newest on GitHub." if self.look == "found" else "which comes with the app."))
            self._buttons(f"Install {new}", "Back up now", old=True)
        else:
            self._say("UPDATE AVAILABLE", f"Update to {new}",
                      f"On the keyboard now: {now}. It is saved first, so you can always go back to it. "
                      "This takes about half a minute."
                      + (" The new version is downloaded from GitHub." if self.best.url else "")
                      + ("" if self.app.cfg.rgb else " It hasn't been tried on the keyboard with only green lights yet; "
                                                     "if something is wrong, restore the backup."))
            self._buttons("Update", "Back up now", old=True)

    def _place(self) -> None:
        self.win.update_idletasks()  # as large as its content
        sc = ctk.ScalingTracker.get_window_scaling(self.win)
        w, h = (math.ceil(v / sc) + 40 for v in (self.box.winfo_reqwidth(), self.box.winfo_reqheight()))
        if self._placed:  # it stays where it was moved to
            self.win.geometry(f"{w}x{h}")
        else:
            self._placed = True
            place_over(self.win, self.app.root, w, h)

    # ---- what it does ----

    def update(self) -> None:
        if self.ask:
            self.ask()
        elif self.app.service.status.get("fw", 0) < self.best.version and self.on_it():
            self._install()
        else:  # not the plain update: say what happens first
            self._confirm(f"Install {brand.FIRMWARE} {updater.version_name(self.best.version)}?",
                          "What is on the keyboard is saved first.", "Install", self._install)

    def _confirm(self, title: str, text: str, button: str, go) -> None:
        self.ask = go
        self._say("KEYBOARD SOFTWARE", title, text)
        self._buttons(button, "Cancel")
        self._place()

    def _install(self) -> None:
        self._start(self.best, self.best.version)

    def restore(self) -> None:
        path = self.files.get(self.m_old.get())
        if path is None:
            return

        def go() -> None:
            try:
                uf2 = path.read_bytes()
            except OSError:
                uf2 = b""
            self._start(uf2, None)

        self._confirm("Restore this backup?", f"{path.stem}\n\nWhat is on the keyboard now is saved first. "
                      "This takes about a minute.", "Restore", go)

    def save(self) -> None:
        if self.ask:  # the button says Cancel
            self._idle()
            self._place()
        else:
            self._start(None, None)

    def open_folder(self) -> None:
        updater.BACKUPS.mkdir(parents=True, exist_ok=True)
        os.startfile(updater.BACKUPS)

    def _start(self, uf2: updater.Firmware | bytes | None, expect: int | None) -> None:
        if self.job:
            return
        self.ask = None
        self.job = updater.Job(self.app.service, self.on_it() or "unknown firmware", uf2, expect)
        self.app.updating = True
        self.bar.show(None)
        self._say("PLEASE WAIT", "Starting", "Leave the keyboard plugged in. It goes dark for a while.")
        self._buttons("", bar=True)
        self._place()
        self.job.start()

    def _tick(self) -> int | None:
        if not self.win.winfo_exists():
            return None
        job = self.job
        if job and job.done:
            self._finish(job)
        elif job:
            if self.lbl_title.cget("text") != job.step:
                self.lbl_title.configure(text=job.step)
            self.bar.show(job.share)
        elif self.ask is None and self._shown is not None and (self._looked is not None
                                                               or self.on_it() != self._shown):
            if self._looked is not None:
                ok = isinstance(self._looked, updater.Firmware)
                self.best, self.look = (self._looked if ok else self.best), "found" if ok else "offline"
                self._looked = None
            self._idle()
            self._place()
        return 120

    def _finish(self, job) -> None:
        self.job, self.app.updating, self._shown = None, False, None
        kept = f"\n\nBackup: {job.saved.stem}" if job.saved else ""
        if job.error:
            self._say("NOT DONE", "That didn't work", job.error + kept, C["amber"])
            self.ask = self._back
            self._buttons("Back")
        else:
            now = self.on_it() or "The keyboard is back"
            if job.uf2 is None:
                text = "What is on the keyboard is saved." if job.saved else "The keyboard's chip is empty."
            elif job.expect:
                text = "The keyboard is updated. If the volume knob is off, press Calibrate in the settings."
            else:
                text = "The backup is on the keyboard again."
            self._say("DONE", now, text + kept)
            self.ask = self.close
            self._buttons("Close")
        self._place()

    def _back(self) -> None:
        self._idle()
        self._place()

    def close(self) -> None:
        if self.job:  # not halfway through
            return
        try:
            self.win.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.win.destroy()


class Tray:
    """System tray icon. Closing the window hides it here; Quit really exits."""

    def __init__(self, app: "App") -> None:
        import pystray

        self.app = app
        self._tip = ""
        self._hinted = False
        post = app._results.put  # run callbacks on the Tk thread
        menu = pystray.Menu(
            pystray.MenuItem(f"Open {brand.NAME}", lambda: post(app.show), default=True),
            pystray.MenuItem("Look for updates", lambda: post(app.app_update)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: post(app.quit)),
        )
        self._px = max(16, motion.user32.GetSystemMetrics(49))  # the size of small icons here
        self._bars: tuple | None = None
        icon = self.icon = pystray.Icon(brand.SLUG, app_icon(self._px), brand.NAME, menu)
        if hasattr(icon, "_assert_icon_handle"):  # it would write each picture to a temporary file and load that

            def make_handle() -> None:
                if not icon._icon_handle:
                    icon._icon_handle = motion.icon_handle(icon.icon)

            icon._assert_icon_handle = make_handle
        self._refused = self._noted = False  # Windows didn't take the last thing it was told about the icon
        self._listen()
        icon.run_detached()
        app.root.after(2000, self._watch)

    def _listen(self) -> None:
        """While Explorer is busy, at sign-in, it can refuse the icon. pystray doesn't look, and takes it for shown."""
        try:
            from pystray._util import win32
        except Exception:  # noqa: BLE001  not on Windows
            return
        tell = win32.Shell_NotifyIcon

        def notify(code, data):
            ok = tell(code, data)
            self._refused = not ok
            return ok

        win32.Shell_NotifyIcon = notify

    def _watch(self) -> None:
        if self._refused and self.icon.visible:
            if not self._noted:  # it can go on for hours, without Explorer
                self._noted = True
                log.info("The tray icon was refused; trying until it is there")
            try:
                self.icon._show()
                if self._refused:  # also if it is there after all, and only the answer was lost
                    self.icon._update_title()
            except Exception as e:  # noqa: BLE001
                log.debug("tray icon: %s", e)
        self.app.root.after(2000, self._watch)

    def set_bars(self, levels: list[float]) -> None:
        bars = tray_heights(levels, self._px)
        if bars != self._bars:
            self._bars = bars
            self._set_image(tray_frame(bars, self._px))

    def set_logo(self) -> None:
        self._bars = None
        self._set_image(app_icon(self._px))

    def _set_image(self, img) -> None:
        try:
            self.icon.icon = img
        except Exception as e:  # noqa: BLE001
            log.debug("tray icon: %s", e)

    def set_tooltip(self, text: str) -> None:
        text = text.encode("utf-16-le", "ignore")[:240].decode("utf-16-le", "ignore")  # Windows takes 127 units;
        if text != self._tip:                                                          # an emoji is two of them
            self._tip = text
            try:
                self.icon.title = text
            except Exception as e:  # noqa: BLE001
                log.debug("tray tooltip: %s", e)

    def hint_once(self) -> None:
        if not self._hinted:
            self._hinted = True
            try:
                self.icon.notify("Still running here. Right-click the icon to quit.", brand.NAME)
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:  # noqa: BLE001
            pass


def _guard_dpi_scaling() -> None:
    """While a monitor wakes up, Windows can briefly report a DPI of 0. customtkinter then scaled the
    whole window to nothing, and the error also ended its DPI check loop, so it never recovered."""
    tracker = ctk.ScalingTracker
    if getattr(tracker, "_dpi_guarded", False):
        return
    tracker._dpi_guarded = True
    real = tracker.get_window_dpi_scaling

    def safe(cls, window) -> float:
        value = real(window)
        return value if value > 0 else cls.window_dpi_scaling_dict.get(window) or 1.0  # keep the last good one

    tracker.get_window_dpi_scaling = classmethod(safe)

    # On a screen with another scale customtkinter puts every widget in its place again, also those hidden for now.
    base = ctk.CTkBaseClass
    scale = base._set_scaling

    def keep_hidden(self, *args, **kw) -> None:
        hidden = not self.winfo_manager()
        scale(self, *args, **kw)
        if hidden and self.winfo_manager() == "grid":
            self.grid_remove()

    base._set_scaling = keep_hidden


CONTENT_H = 1148 if brand.PUBLIC else 1118  # logical px the window needs at most, without the title bar
TITLE_H = 32  # ... and that, which Windows always draws in its full size


def _size_on(area: tuple[int, int, int, int], scale: float) -> float:
    """How large everything is drawn on a screen with this work area and scale: 1, or less if it is a low one."""
    room = (area[3] - area[1]) / scale - TITLE_H
    return min(1.0, max(0.6 / scale, room / CONTENT_H))  # any smaller, and the text couldn't be read


def _draw_at(size: float) -> None:
    log.info("Drawing the window at %d %%", size * 100)
    ctk.set_widget_scaling(size)
    ctk.set_window_scaling(size)


def _fit_to_screen(root, pos: list | None = None) -> None:
    """The window can't be made smaller by hand, so on a low screen everything in it is drawn smaller."""
    there = motion.screen_at(int(pos[0]) + 290, int(pos[1]) + 16) if pos else None  # where it will open
    size = _size_on(*(there or (motion.work_area(_top(root)), ctk.ScalingTracker.get_window_dpi_scaling(root))))
    if size < 1:
        _draw_at(size)


def _place_window(root, pos: list | None) -> None:
    """Where it was last time, or in the middle of the screen."""
    tk.Wm.wm_geometry(root, "")  # as large as its content: _fit_to_screen makes customtkinter hold the size
    root._set_scaled_min_max()   # it had while still empty
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    if not (pos and motion.on_a_screen(int(pos[0]) + w // 2, int(pos[1]) + 16)):
        left, top, right, bottom = motion.work_area(_top(root))
        pos = [left + (right - left - w) // 2, top + max(0, (bottom - top - h - 40) // 2)]
    tk.Wm.wm_geometry(root, f"+{int(pos[0])}+{int(pos[1])}")


def run(service: Service, start_hidden: bool = False, instance=None) -> None:
    try:
        # Without this, Windows groups the window under python(w).exe and shows Python's icon.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(brand.SLUG + ".Companion")
    except Exception:  # noqa: BLE001
        pass
    ctk.set_appearance_mode("dark")
    ctk.AppearanceModeTracker.update_loop_interval = 60_000  # ms; it looked 33 times a second for a light mode
    _guard_dpi_scaling()
    root = ctk.CTk()
    # Errors in button/menu callbacks are otherwise printed to a console pythonw doesn't have.
    root.report_callback_exception = lambda exc, val, tb: log.error("Error in the window", exc_info=(exc, val, tb))
    _fit_to_screen(root, service.config.window_pos)
    app = App(root, service)
    _place_window(root, service.config.window_pos)
    try:
        app.tray = Tray(app)
    except Exception:  # noqa: BLE001
        log.exception("Tray icon unavailable; closing the window will quit")
        app.tray = None
    root.protocol("WM_DELETE_WINDOW", app.hide if app.tray else app.quit)
    if instance is not None:
        instance.on_show = lambda: app._results.put(app.show)
    if start_hidden and app.tray and not (instance is not None and instance.asked):
        root.withdraw()
    root.mainloop()
    if app.tray:
        app.tray.stop()
