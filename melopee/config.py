"""Settings stored as JSON in %APPDATA%\\Melopee."""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import os
import re
import shutil
import threading
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from . import brand

log = logging.getLogger(__name__)

APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / brand.SLUG
CONFIG_PATH = APP_DIR / "config.json"
TOKEN_CACHE = APP_DIR / "token.json"
LOG_PATH = APP_DIR / "app.log"


_writing = threading.Lock()


def patiently(fn, *args, **kw):
    """Calls fn, and again for a moment while the file is in use: virus scanners and backup programs open files
    right after they change."""
    for wait in (0.02, 0.05, 0.1, 0.2, 0.4):
        try:
            return fn(*args, **kw)
        except PermissionError:
            time.sleep(wait)
    return fn(*args, **kw)


def _read_settings() -> str:
    """Waits up to 10 s for a program that has the file open: starting later is better than without the settings."""
    end = time.monotonic() + 10
    while True:
        try:
            return patiently(CONFIG_PATH.read_text, encoding="utf-8-sig")  # some editors put three bytes in front
        except PermissionError:
            if time.monotonic() > end:
                raise


def write_file(path: Path, text: str) -> None:
    """The old file stays until the new one is whole and on the disk, also when the power goes."""
    with _writing:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            patiently(os.replace, tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise


def bring_over() -> bool:
    """First start under a new name: copies settings and login from the old folder, which stays as a backup."""
    old = APP_DIR.with_name(brand.OLD_SLUG) if brand.OLD_SLUG else None
    if (old is None or not (old / CONFIG_PATH.name).exists()
            or CONFIG_PATH.exists() or CONFIG_PATH.with_suffix(".damaged.json").exists()):
        return False
    APP_DIR.mkdir(parents=True, exist_ok=True)
    for name in (TOKEN_CACHE.name, CONFIG_PATH.name):  # settings last: once they are there, it is done
        if (old / name).exists() and not (APP_DIR / name).exists():
            tmp = APP_DIR / (name + ".tmp")
            shutil.copy2(old / name, tmp)
            tmp.replace(APP_DIR / name)
    return True


DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"

# What the second button (labelled "recommend" in the firmware) does.
# Spotify removed the Recommendations API for new apps in Nov 2024, so it is not offered.
MULTI_MODES = {
    "play_playlist": "Play chosen playlist",
    "shuffle": "Toggle shuffle",
    "repeat": "Cycle repeat",
}

LED_MODES = {
    "rainbow": "Rainbow",
    "static": "Static",
    "per_key": "Per key",
    "music": "Music",
    "fire": "Fireplace",
    "off": "Off",
}
# Progress bar on the keyboard screen (firmware v4+); the index is what the firmware gets
PROGRESS_STYLES = {
    "off": "Off",
    "hairline": "Hairline",
    "framed": "Framed bar",
    "times": "Times + bar",
    "dotted": "Dotted track",
}

# Music mode: what colour each key has while it pulses with its part of the spectrum
MUSIC_STYLES = {
    "rainbow": "Rainbow",
    "keys": "Per-key colours",
    "single": "One colour",
}
KEY_NAMES = ["Like", "Multifunction", "Playlist", "Previous", "Play/Pause", "Next"]

VOLUME_MODES = {
    "system": "Windows volume",
    "spotify": "Spotify volume",
    "off": "Ignore knob",
}


CHOICES = {
    "multi_mode": MULTI_MODES, "volume_mode": VOLUME_MODES, "led_mode": LED_MODES, "music_style": MUSIC_STYLES,
    "progress_style": PROGRESS_STYLES, "text_accents": ("keep", "plain"), "text_cyrillic": ("auto", "latin", "keep"),
    "idle_lights": ("dim", "off", "keep"), "night_mode": ("dim", "off", "dark"), "reactive_scope": ("key", "all"),
    "play_effect": ("all", "key", "none"), "pause_effect": ("all", "key", "none"),
}


# The smallest and the largest number that makes sense; in a list: for each entry. Anything beyond goes to the nearer.
LIMITS = {
    "poll_seconds": (1, 60), "led_brightness": (0, 100), "fx_brightness": (0, 100), "led_key_bright": (0, 100),
    "reactive_color_bright": (0, 100), "play_color_bright": (0, 100), "pause_color_bright": (0, 100),
    "idle_minutes": (0, 24 * 60), "knob_lo": (0, 100), "knob_mid": (0, 100), "knob_hi": (0, 100),
    "knob_fw": (0, 4095), "window_pos": (-32768, 32767), "update_checked_at": (0, 1e11), "config_version": (1, 999),
}
SIZES = {"knob_fw": 3, "window_pos": 2}  # lists that can also be None; the others have one entry per key


def _number(v, kind: type, name: str):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or isinstance(v, float) and not math.isfinite(v):
        raise ValueError
    if name in ("night_start", "night_end"):
        return int(v) % 24
    low, high = LIMITS[name]
    return kind(max(low, min(high, v)))


def _color(v) -> str:
    if not (isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v)):
        raise ValueError
    return v


def _checked(name: str, v, default):
    """What to use for a value from the settings file; ValueError if it can't be right."""
    if name in SIZES:
        if v is None:
            return None
        if not isinstance(v, list) or len(v) != SIZES[name]:
            raise ValueError
        return [_number(x, int, name) for x in v]
    if isinstance(default, list):
        if not isinstance(v, list) or name != "custom_colors" and len(v) != len(default):
            raise ValueError
        return [_checked(name, x, default[0] if default else brand.ACCENT) for x in v]
    if isinstance(default, (int, float)) and not isinstance(default, bool):
        return _number(v, type(default), name)
    if type(v) is not type(default) or name in CHOICES and v not in CHOICES[name]:
        raise ValueError
    if name in ("reactive_color", "play_color", "pause_color") and v in ("invert", "perkey"):
        return v
    return _color(v) if isinstance(default, str) and default.startswith("#") else v


@dataclass
class Config:
    client_id: str = ""
    redirect_uri: str = DEFAULT_REDIRECT_URI
    add_playlist_id: str = ""
    add_playlist_name: str = ""
    play_playlist_id: str = ""
    play_playlist_name: str = ""
    multi_mode: str = "play_playlist"
    volume_mode: str = "system"
    poll_seconds: float = 1.0
    kind_chosen: bool = False       # which keyboard it is was asked (at the first start) or set
    rgb: bool = True                # False: the older keyboard, whose green lights no software can change
    led_mode: str = "rainbow"
    led_color: str = brand.ACCENT
    led_brightness: int = 50
    led_keys: list = dataclasses.field(default_factory=lambda: [brand.ACCENT] * 6)  # per-key colours
    text_accents: str = "keep"      # keep | plain   (č → c)
    text_cyrillic: str = "auto"     # auto | latin | keep  (auto: as-is if the firmware has the font)
    show_actions: bool = True       # pop-up on the keyboard for play/pause/next/previous
    off_on_sleep: bool = True       # lights + display off when the PC sleeps or shuts down
    off_on_screen_off: bool = False # ... and also whenever the screen turns off
    # Resting (firmware v7): after this many minutes without music (0 = never) ...
    idle_minutes: int = 5
    idle_lights: str = "dim"        # dim | off | keep
    idle_clock: bool = True         # ... the screen shows a clock
    # Night hours (firmware v7)
    night_on: bool = False
    night_start: int = 23           # hour the night starts
    night_end: int = 7              # hour it ends
    night_mode: str = "dim"         # dim | off (lights off) | dark (lights and screen off)
    config_version: int = 2
    # Effects (need firmware v2: the app animates per-key colours)
    reactive_keys: bool = False     # a key lights up when it is pressed
    reactive_scope: str = "key"     # key (only the pressed key) | all (every key)
    reactive_wave: bool = False     # the flash spreads out from the pressed key like a wave
    play_wave: bool = False         # same for the music-starts flash (from the Play/Pause key)
    pause_wave: bool = False
    reactive_color: str = "#FFFFFF"
    play_effect: str = "key"        # all | key | none
    play_color: str = brand.ACCENT
    pause_effect: str = "key"
    pause_color: str = "#FF3B30"
    # Volume-knob calibration: raw readings at the bottom, middle and top (see knob.py)
    knob_lo: int = 0
    knob_mid: int = 50
    knob_hi: int = 100
    # Firmware v3+ calibrates the knob itself; raw 12-bit readings [down, middle, up], None = not set
    knob_fw: list | None = None
    tray_animation: bool = True     # tray icon shows moving bars while music plays
    audio_graph: bool = True        # the window shows the music's spectrum under Now Playing
    update_check: bool = True       # look for a new version of the app once a day (the downloaded program only)
    update_found: str = ""          # a newer version that wasn't installed yet
    update_checked_at: float = 0.0  # when it last did (Unix time)
    on_top: bool = False            # the window stays in front of all others (the pin at the top)
    guide_open: bool = False        # the Guide drawer was open when the app last closed
    custom_colors: list = dataclasses.field(default_factory=list)  # colours picked with "Custom...", newest first
    fx_brightness: int = 80         # brightness of effect flashes (0..100)
    # An effect colour is "#RRGGBB", "invert" (opposite of the current light) or "perkey" (the list below)
    reactive_color_keys: list = dataclasses.field(default_factory=lambda: ["#FFFFFF"] * 6)
    play_color_keys: list = dataclasses.field(default_factory=lambda: [brand.ACCENT] * 6)
    pause_color_keys: list = dataclasses.field(default_factory=lambda: ["#FF3B30"] * 6)
    music_style: str = "rainbow"    # rainbow | keys | single  (led_mode "music")
    like_light: bool = False        # Like key colour shows whether the current song is liked
    like_on_color: str = "#FF3B30"
    like_off_color: str = "#FFFFFF"
    progress_style: str = "framed"  # see PROGRESS_STYLES
    progress_alt: bool = True       # "times" layout alternates with the artist name
    progress_elapsed: bool = True   # "times": show elapsed time on the left (firmware v5+)
    progress_remaining: bool = True  # "times": show the time on the right (firmware v5+)
    progress_whole: bool = False    # "times": right side shows the whole length instead of "-remaining"
    # Per-key brightness of the normal lights, % of the main brightness (100 = same as the others)
    led_key_bright: list = dataclasses.field(default_factory=lambda: [100] * 6)
    # Per effect (reactive / play / pause): brightness per key (%), and keys that keep their own colour
    # (only their brightness changes: 100 % = unchanged)
    reactive_color_bright: list = dataclasses.field(default_factory=lambda: [100] * 6)
    play_color_bright: list = dataclasses.field(default_factory=lambda: [100] * 6)
    pause_color_bright: list = dataclasses.field(default_factory=lambda: [100] * 6)
    # the single colour of each effect (kept while the effect is set to per key / opposite)
    reactive_color_one: str = "#FFFFFF"
    play_color_one: str = brand.ACCENT
    pause_color_one: str = "#FF3B30"
    reactive_color_skip: list = dataclasses.field(default_factory=lambda: [False] * 6)
    play_color_skip: list = dataclasses.field(default_factory=lambda: [False] * 6)
    pause_color_skip: list = dataclasses.field(default_factory=lambda: [False] * 6)
    window_pos: list | None = None  # where the window was last: [x, y] in real pixels

    _unread: ClassVar[bool] = False  # there is a file, but its settings aren't in here
    lost: ClassVar[bool] = False     # the same, for the window to tell; also after the file was put aside

    @classmethod
    def load(cls) -> "Config":
        Config._unread = Config.lost = False
        try:
            data = json.loads(_read_settings())
            if not isinstance(data, dict):
                raise ValueError("not a settings file")
        except FileNotFoundError:
            log.warning("No settings file at %s, using defaults", CONFIG_PATH)
            return cls()
        except (OSError, ValueError, RecursionError) as e:
            log.warning("Could not read %s (%s), using defaults", CONFIG_PATH, e)
            Config._unread = Config.lost = True
            if not isinstance(e, OSError):  # otherwise it may be fine, and is read at the next start
                try:
                    cls._put_aside()
                except OSError:
                    pass  # the next save tries it again
            return cls()
        known = {f.name for f in dataclasses.fields(cls)}
        cfg = cls(**{k: v for k, v in data.items() if k in known})
        cfg._repair()
        if "kind_chosen" not in data:  # set up with an older version: that keyboard has been working
            cfg.kind_chosen = bool(cfg.client_id)
        if "config_version" not in data or cfg.config_version < 2:
            cfg.text_cyrillic, cfg.config_version = "auto", 2  # 'latin' was the old default, not a choice
        return cfg

    def _repair(self) -> None:
        """Puts the default in place of anything that can't be right (file edited by hand, older app)."""
        fresh = Config()
        for f in dataclasses.fields(self):
            value, default = getattr(self, f.name), getattr(fresh, f.name)
            try:
                setattr(self, f.name, _checked(f.name, value, default))
            except ValueError:
                log.warning("Settings: %s was %.80r, using %r", f.name, value, default)
                setattr(self, f.name, default)

    @staticmethod
    def _put_aside() -> None:
        """A save would overwrite it: keep a copy to rescue settings from."""
        if CONFIG_PATH.exists():
            CONFIG_PATH.replace(CONFIG_PATH.with_suffix(".damaged.json"))
        Config._unread = False

    def save(self) -> None:
        try:
            if Config._unread:
                self._put_aside()
            write_file(CONFIG_PATH, json.dumps(dataclasses.asdict(self), indent=2))
        except Exception:
            log.exception("Could not save settings to %s", CONFIG_PATH)
            raise

    @property
    def shows_liked(self) -> bool:
        """The Like key's light tells whether the song is liked."""
        return self.like_light and self.rgb

    def copy(self) -> "Config":
        """Shares nothing with this one: the window changes its settings while the keyboard's thread reads its copy."""
        return deepcopy(self)
