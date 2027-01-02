"""Background service: keyboard I/O thread, Spotify worker thread and a stall watchdog."""

from __future__ import annotations

import colorsys
import dataclasses
import logging
import datetime
import queue
import random
import sys
import threading
import time
import traceback

import requests
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError

from . import brand, mediakeys, old_driver, spotify_window
from .knob import calibrate
from .spectrum import Spectrum
from . import picture
from .text import for_display
from .config import PROGRESS_STYLES, Config
from .device import Disconnected, Keyboard
from .spotify_client import NoDevice, Playback, SpotifyClient, Unsure

log = logging.getLogger(__name__)

REPEAT_CYCLE = {"off": "context", "context": "track", "track": "off"}
REPEAT_TEXT = {"off": "Repeat off", "context": "Repeat all", "track": "Repeat one"}
MEDIA_ACTIONS = ("pause", "next", "previous")
IDLE_POLL_S = 4.0       # poll slower when nothing is playing
PLAY_POLL_S = 5.0       # window and keyboard count the song's time themselves; polls only catch skips and seeks
WINDOW_POLL_S = 20.0    # playing on this PC: Spotify's window title shows changes, polls only catch seeks
TITLE_RETRY_S = (1.5, 3.0)  # Spotify's answer doesn't match its window yet: ask again after this long
IDLE_LONG_S = (300, 15.0, 3600, 60.0)  # nothing played for 5 min: every 15 s; for an hour: every 60 s
HEARTBEAT_S = 10.0      # firmware v7: clock + "the app is alive", at least this often
REST_DIM = 20           # resting / night "dim": % of the normal light level (firmware v7)
NET_BACKOFF_MAX_S = 60  # offline: wait 2, 4, 8 ... up to this long between polls
ASLEEP_MAX_S = 600      # no polling after a sleep event, unless no resume came for this long
STALL_S = 20.0          # watchdog: log a stack trace if a thread is stuck this long
MAX_BACKOFF_S = 24 * 3600  # honour Spotify's Retry-After (poking it early can make the block longer)
REFUSALS_MOST = 3       # so many polls refused in a row are no hiccup: what is shown isn't true any more
PRESS_KEEP_S = 5.0      # a key press that had to wait longer is dropped: by now another song may be playing
HANG_S = 3.5            # no answer takes this long: the network swallows what is sent
DEVICE_LETTERS = 14     # of a device's name: one line of a pop-up
KEYS_ONLY_S = 15.0      # Spotify's servers don't see this PC: so long, keys go to its program here without asking them
LOOK_AGAIN_S = 1.0      # after a command, Spotify's window shows the change within this time
OWN_TOGGLE_S = 1.5      # this soon after our own play/pause, trust it over Spotify's (slower) answer
VOLUME_GAP_S = 0.3      # Spotify volume: at most one request in this time while the knob turns
LOCKED_S = 60           # a device that has refused a volume isn't asked again for so long
LOCKED_TELL_S = 1.0     # "Volume locked" stays for 2.5 s: often enough to hide the volume bar while the knob turns
LOCKED_LOOK_S = 2.0     # the knob is turned on a locked device: is it still that one? Asked at most this often
VOLUME_KEEP_S = 20       # a knob turn that could not be sent is worth sending this long; later it would only surprise
VOLUME_HOLD_S = 5.0     # ... and none for this long after Spotify refused one
LIKE_DOUBLE_S = 0.6     # second Like press within this time on the same song = unlike
KEY_INDEX = {"like": 0, "multi": 1, "playlist": 2, "previous": 3, "pause": 4, "next": 5}
FX_FRAME_S = 0.04       # effect animation: ~25 frames per second
WAVE_STEP_S = 0.07      # wave effect: delay from one key to the next
WAVE_FALLOFF = (1.0, 0.5, 0.2)  # wave on one key: brightness at 0, 1 and 2 keys away
LIKED_RETRY_S = 60.0    # liked state: asked once per song (Spotify's quota is small); retry after a failure
# Music mode: key -> slice of the 32 spectrum bands (bass narrow, treble wide), like..next
MUSIC_GROUPS = [(0, 4), (4, 8), (8, 13), (13, 19), (19, 25), (25, 32)]
MUSIC_FLOOR = 0.05      # keys never go fully dark while music plays
MUSIC_PAUSED = 0.35     # calm level while paused
LED_GAMMA = 2.4         # LEDs are linear, screens are not: without this, colours look washed out


def uses_24h() -> bool:
    """Windows' short time format (Settings > Time & language): 'H' = 24-hour clock."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as k:
            return "H" in winreg.QueryValueEx(k, "sShortTime")[0]
    except OSError:
        return True


def led_gamma(hexcol: str) -> str:
    """Screen colour -> LED colour. Small amounts of the other channels (e.g. the blue in Spotify
    green, the green/blue in a red) look far stronger on an LED than on screen."""
    r, g, b = (int(hexcol[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02X%02X%02X" % tuple(round(255 * (v / 255) ** LED_GAMMA) for v in (r, g, b))


def opposite(rgb) -> tuple[int, int, int]:
    """'Reversed' colour: the complementary hue; for white/grey (no hue) the inverted colour."""
    r, g, b = (v / 255 for v in rgb)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.2:
        return tuple(255 - int(x) for x in rgb)  # type: ignore[return-value]
    r2, g2, b2 = colorsys.hsv_to_rgb((h + 0.5) % 1, s, max(v, 0.6))
    return round(r2 * 255), round(g2 * 255), round(b2 * 255)


def key_factor(pct) -> float:
    """Per-key brightness (% of the normal level, perceptual) -> factor for a screen colour,
    which goes through led_gamma afterwards (the firmware's brightness is perceptual: b squared)."""
    p = max(0.0, min(100.0, float(pct))) / 100
    return p ** (2 / LED_GAMMA)


def dim_hex(hexcol: str, pct) -> str:
    if pct >= 100:
        return hexcol
    f = key_factor(pct)
    return "#%02X%02X%02X" % tuple(round(int(hexcol[i:i + 2], 16) * f) for i in (1, 3, 5))


FIRE_FALLBACK = "#FF5A00"  # keyboards without per-key colours (firmware v1) just glow orange


MEDIA_TEXT = {"next": "Next", "previous": "Previous"}


class Service:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.kb = Keyboard()
        # Read by the GUI. "spotify" is a short state text; "user" is set when logged in.
        self.status: dict = {
            "keyboard": False, "spotify": "Not set up", "user": None,
            "title": "", "artist": "", "playing": False, "image_url": None,
            "old_driver": False, "knob": None, "last_button": None, "last_button_at": 0.0, "avatar_url": None,
        }

        self._client: SpotifyClient | None = None
        self._client_lock = threading.Lock()
        self._actions: queue.Queue[tuple[str, float | None]] = queue.Queue()
        self._stop = threading.Event()
        self._lent, self._let_go = threading.Event(), threading.Event()  # see lend_keyboard
        self._shown: tuple[str, str] | None = None
        self._next_poll = 0.0
        self._backoff_until = 0.0  # Spotify's rate limit
        self._net_until = 0.0      # no connection: next try
        self._hung_till = 0.0      # when the last request that hung was over
        self._counts: dict[str, float] = {}  # key -> the time of its newest press, or since when it has been done
        self._logged_out = False   # by the user: the next login asks for the account
        self._like_was = config.shows_liked
        self._stats_asked = 0.0
        self._ask_state = False
        self._wd_logged = False
        self._last_pb: Playback | None = None
        self._last_pb_at = 0.0
        self._window_title: str | None = None  # Spotify's window on this PC (see spotify_window)
        self._polled_title: str | None = None  # ... when Spotify last answered
        self._title_retries = 0
        self._toggled_at = float("-inf")  # when the app itself last played or paused
        self._pending_volume: int | None = None
        self._volume_at = float("-inf")   # last request
        self._volume_hold_until = 0.0
        self._volume_refused: tuple[str | None, float] = (None, 0.0)  # the device that takes none, and since when
        self._refused_at: float | None = None  # by a device that isn't known yet
        self._locked_told_at = float("-inf")
        self._volume_held: int | None = None  # what the knob says, for when a device is there again
        self._volume_held_at = 0.0
        self._volume_held_for: str | None = None  # the device it was meant for
        self._keys_only_until = 0.0  # see KEYS_ONLY_S
        self._playing_on: str | None = None  # the device that the keys are for, as far as it was told
        self._paused_by_key_at = float("-inf")  # see _stood_in
        self._volume_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._beats: dict[str, float] = {}
        self._lights_sent: tuple[str, int] | None = None
        self._last_like: tuple[float, str, str | None] | None = None  # when, the song, Spotify's window title
        self._fx: list[dict] = []  # running colour flashes
        self._fx_lock = threading.Lock()
        self._fx_frame_at = 0.0
        self._fx_running = False
        self._fx_level = 0  # brightness the keyboard has during an effect
        self.spectrum = Spectrum(32)  # shared with the window's visualizer
        self._music = [0.0] * 6
        self._mgain = [0.03] * 6
        self._fire_heat = [0.6] * 6     # Fireplace mode: per-key flame state
        self._fire_target = [0.6] * 6
        self._fire_next = [0.0] * 6
        self._last_frame: tuple | None = None
        self.calibrating = False  # while the calibration dialog is open the knob changes no volume
        self._last_knob: int | None = None
        self._knob_sent: tuple | None = None
        self._progress_style_sent: tuple | None = None
        self._liked_at: tuple = (None, 0.0)  # (track id, when it was checked)
        self._dark = False  # lights and display blanked (PC asleep / shutting down / screen off)
        self._screen_off = False  # the PC's monitor
        self._power = None
        self._idents: dict[str, int] = {}
        self._active_at = time.monotonic()  # last time music played or a key was pressed
        self._rest_sent: tuple | None = None
        self._clock_at = 0.0
        self._net_fail = 0                  # network errors in a row
        self._refusals = 0                  # polls in a row that Spotify refused
        self._asleep_at: float | None = None  # PC going to sleep: no Spotify polls

    # ---- lifecycle --------------------------------------------------------

    def start(self) -> None:
        for target, name in ((self._keyboard_loop, "keyboard"), (self._worker_loop, "spotify"),
                             (self._watchdog_loop, "watchdog")):
            t = threading.Thread(target=self._thread_main, args=(target, name), name=name, daemon=True)
            t.start()
            self._threads.append(t)
        try:
            from .power import PowerWatcher

            self._power = PowerWatcher(self.power_event)
            self._power.start()
        except Exception:
            log.exception("Power events unavailable")

    def _thread_main(self, target, name: str) -> None:
        self._idents[name] = threading.get_ident()
        self._beat(name)
        while not self._stop.is_set():
            try:
                target()
                return
            except Exception:
                log.exception("Thread %s crashed; restarting it", name)
                self._stop.wait(1.0)

    def stop(self) -> None:
        if self._power:
            self._power.stop()
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3)
        try:
            if self.kb.connected and not self._dark:  # not the last frame of an animation
                self._lights_sent = None
                self._sync_lights()
            if self.kb.connected and self.kb.fw_version >= 7:
                self.kb.goodbye()
        except Disconnected:
            pass
        self.kb.close()

    def lend_keyboard(self) -> bool:
        """The updater needs the keyboard for itself. True once it is free."""
        self._let_go.clear()
        self._lent.set()
        if self._let_go.wait(6):
            return True
        self._lent.clear()
        return False

    def take_keyboard_back(self) -> None:
        self._lent.clear()

    def set_config(self, config: Config) -> None:
        old, self.config = self.config, config
        if config.client_id != old.client_id:
            self._next_poll = 0.0
        if (config.text_accents, config.text_cyrillic) != (old.text_accents, old.text_cyrillic):
            self._shown = None  # the song goes to the keyboard again, from memory

    def paused_for(self) -> float:
        """Seconds until Spotify may be asked again (rate limit, or no connection); 0 = now."""
        return max(0.0, max(self._backoff_until, self._net_until) - time.monotonic())

    def _beat(self, name: str) -> None:
        self._beats[name] = time.monotonic()

    # ---- Spotify client ---------------------------------------------------

    def client(self) -> SpotifyClient | None:
        cid = self.config.client_id.strip()
        if not cid:
            return None
        with self._client_lock:
            if self._client is None or self._client.closed or self._client.client_id != cid:
                if self._client is not None and self._client.client_id != cid:
                    self._client.logout()  # token belongs to the old app
                    self._backoff_until = 0.0  # ... and so does its rate limit
                self._client = SpotifyClient(cid, self.config.redirect_uri)
            return self._client

    def login(self, stop: threading.Event | None = None) -> str:
        sp = self.client()
        if sp is None:
            raise RuntimeError("Enter a Client ID first")
        name = sp.login(stop, ask_who=self._logged_out)
        self._logged_out = False
        self._net_until = 0.0
        self._next_poll = 0.0
        return name

    def playlists(self) -> list[dict] | None:
        """For the window's menus. None = not logged in."""
        sp = self.client()
        if sp is None or not sp.has_token():
            return None
        try:
            return sp.playlists()
        except SpotifyException as e:
            if e.http_status == 429:
                self._rate_limited(e)
            raise

    def logout(self) -> None:
        self._logged_out = True
        sp = self.client()
        try:
            if sp:
                sp.logout()
        finally:
            self._next_poll = 0.0

    # ---- keyboard thread --------------------------------------------------

    def _keyboard_loop(self) -> None:
        volume = fw = None
        while not self._stop.is_set():
            self._beat("keyboard")
            if self._lent.is_set() or not self.kb.connected:
                self.spectrum.want("lights", False)
            if self._lent.is_set():  # the updater has it
                self.kb.close()
                self.status["keyboard"] = False
                self._let_go.set()
                self._stop.wait(0.1)
                continue
            if not self.kb.connected:
                self.status["keyboard"] = False
                try:
                    opened = self.kb.open()
                except Disconnected:  # unplugged again while it was being opened
                    opened = False
                if not opened:
                    self._stop.wait(2.0)
                    continue
                self.status["keyboard"] = True
                self._shown = None
                self._lights_sent = None
                self._knob_sent = None
                self._progress_style_sent = None
                self._rest_sent = None
                self._clock_at = 0.0
                self._wd_logged = False
                fw = None
                self._next_poll = 0.0
            try:
                self._sync_rest()
                self._render_lights()
                self._sync_knob()
                self._sync_progress_style()
                if self._ask_state:
                    self._ask_state = False
                    self.kb.send("1", "")
                events = self.kb.read_events(30)
            except Disconnected:
                continue
            pct = self.kb.volume
            self.status["knob_raw"] = self.kb.knob_raw if self.kb.fw_version >= 3 else pct
            self.status["knob"] = None if pct is None else self.knob_percent(pct)
            self.status["kb_stats"] = self.kb.stats
            if self.kb.watchdog_reset and not self._wd_logged:
                self._wd_logged = True
                log.warning("The keyboard was restarted by its watchdog (its firmware had stopped responding)")
            if fw != self.kb.fw_version:
                fw = self.status["fw"] = self.kb.fw_version
                self._shown = None  # re-send the song with the right text conversion
            for kind, value in events:
                if kind == "button":
                    self._pressed(value)  # type: ignore[arg-type]
                elif kind == "volume":
                    if self.calibrating:
                        continue
                    value = self.knob_percent(value)  # type: ignore[arg-type]
                    if value == self._last_knob:
                        continue
                    self._last_knob = value
                    mode = self.config.volume_mode
                    if mode == "system":
                        try:
                            if volume is None:
                                from .volume import SystemVolume
                                volume = SystemVolume()
                            volume.set(value)  # type: ignore[arg-type]
                        except Exception:
                            log.exception("Setting Windows volume failed")
                    elif mode == "spotify":
                        self._knob_turned(value)

    def _knob_turned(self, value: int) -> None:
        """The knob is for Spotify's volume, and has made a step."""
        now, pb = time.monotonic(), self._last_pb
        device, refused_at = self._volume_refused
        if pb and (pb.volume_locked or pb.device is not None and pb.device == device and now - refused_at < LOCKED_S):
            # The keyboard draws its volume bar by itself, and this takes its place. Asked first, Spotify would be late.
            if now - self._locked_told_at >= LOCKED_TELL_S:
                self._locked_told_at = now
                self._notify("Volume locked")
            if now - self._last_pb_at > LOCKED_LOOK_S:  # the music may be elsewhere by now
                self._next_poll = min(self._next_poll, now)
            return
        with self._volume_lock:
            first = self._pending_volume is None
            self._pending_volume = value
        if first:
            self._actions.put(("volume", now))

    def _pressed(self, key: str) -> None:
        now = time.monotonic()
        log.info("button %s", key)
        self.status.update(last_button=key, last_button_at=now)
        self._active_at = now  # a key press ends resting
        if self.config.reactive_keys:
            self.press_effect(KEY_INDEX[key])
        self._counts[key] = now
        self._actions.put((key, now))

    @staticmethod
    def lights_for(cfg: Config, fw_version: int = 0, like: str | None = None) -> tuple:
        """(kind, payload, brightness): kind 'mode' = '5' Rainbow/#colour, 'keys' = '8' per-key colours.

        like: colour for the Like key (liked / not liked), or None."""
        if not cfg.rgb:
            return "none", "", 0
        b = 0 if cfg.led_mode == "off" else cfg.led_brightness
        kb = list(cfg.led_key_bright)
        dimmed = any(v < 100 for v in kb)
        if cfg.led_mode in ("rainbow", "music"):  # music needs per-key frames; this is only the fallback
            return "mode", "Rainbow", b
        if cfg.led_mode == "fire":  # animated by the app; this is only the fallback
            return "mode", FIRE_FALLBACK, b
        if cfg.led_mode == "per_key":
            if fw_version >= 2:
                keys = [c.upper() for c in cfg.led_keys]
                if like:
                    keys[0] = like.upper()
                return "keys", tuple(dim_hex(c, kb[i]) for i, c in enumerate(keys)), b
            return "mode", cfg.led_keys[0], b  # original firmware: one colour for all keys
        if (like or dimmed) and fw_version >= 2 and cfg.led_mode == "static":
            keys = [(like or cfg.led_color).upper()] + [cfg.led_color.upper()] * 5
            return "keys", tuple(dim_hex(c, kb[i]) for i, c in enumerate(keys)), b
        return "mode", cfg.led_color, b

    def like_color(self) -> str | None:
        """Like key colour from the current song's liked state (None = normal light)."""
        cfg = self.config
        liked = self.status.get("liked")
        if not cfg.shows_liked or self.kb.fw_version < 2 or liked is None or cfg.led_mode == "off":
            return None
        return cfg.like_on_color if liked else cfg.like_off_color

    def _sync_lights(self) -> None:
        """Send LED settings whenever they differ from what the keyboard last got."""
        kind, payload, bright = self.lights_for(self.config, self.kb.fw_version, self.like_color())
        if self._dark:
            bright = 0
        want = (kind, payload, bright)
        if want != self._lights_sent:
            if self._fx_level > bright and kind != "none":  # an effect was brighter: down first, or the keys flare up for a moment
                self.kb.set_brightness(bright)
            self._fx_level = 0
            if kind == "keys":
                self.kb.set_key_colors([led_gamma(c) for c in payload])
                self.kb.set_brightness(bright)
            elif kind == "none":  # nothing to control; an RGB keyboard set to this by mistake goes dark
                self.kb.set_brightness(0)
            else:
                self.kb.set_lights(payload if payload == "Rainbow" else led_gamma(payload), bright)
            self._lights_sent = want
            if kind == "none":
                log.info("lights: green only, not controlled by the app")
            else:
                log.info("lights -> %s %s, brightness %s", kind, payload, bright)

    # ---- light effects (animated by the app with per-key colours) ----------

    def flash(self, keys, color: str, duration: float = 0.8, field: str | None = None,
              delays: dict | None = None, amp: dict | None = None, after: float = 0.0) -> None:
        """Briefly light the given key indexes in a colour, fading back to the normal lights.
        field: the effect's colour setting; its per-key brightness and kept-colour keys are used.
        delays / amp: per key, when its flash starts (s) and how strong it is (0..1), for waves;
        after: start the whole flash this many seconds from now."""
        bright, skip = [100] * 6, [False] * 6
        if field:
            skip = list(getattr(self.config, field + "_skip", skip))
            bright = list(getattr(self.config, field + "_bright", bright))
            # a key that keeps its own colour at 100 % would not change at all
            keys = [k for k in keys if not (skip[k] and bright[k] >= 100)]
        if self.kb.fw_version < 2 or self._dark or not keys or not self.config.rgb:
            return
        to_rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))  # noqa: E731
        per = None
        if isinstance(color, (list, tuple)):  # one colour per key
            per, rgb = [to_rgb(c) for c in color], None
        else:
            rgb = None if color == "invert" else to_rgb(color)
        with self._fx_lock:
            delays = dict(delays or {})
            self._fx.append({"keys": set(keys), "rgb": rgb, "per": per, "start": time.monotonic() + after,
                             "dur": duration, "bright": [key_factor(v) for v in bright], "skip": skip,
                             "delay": delays, "amp": dict(amp or {}),
                             "end": duration + max(delays.values(), default=0.0)})

    def ripple(self, origin: int, scope: str, wave: bool, color, duration: float, field: str,
               after: float = 0.0) -> None:
        """An effect starting at key `origin`: scope 'key' lights only that key, 'all' every key.
        wave: the light travels outwards from `origin` (on one key: a smaller ripple next to it)."""
        if scope == "all":
            keys = list(range(6))
        else:
            keys = [k for k in range(6) if abs(k - origin) < (len(WAVE_FALLOFF) if wave else 1)]
        if not wave:
            self.flash(keys, color, duration, field, after=after)
            return
        delays = {k: abs(k - origin) * WAVE_STEP_S for k in keys}
        amp = None if scope == "all" else {k: WAVE_FALLOFF[abs(k - origin)] for k in keys}
        self.flash(keys, color, duration, field, delays=delays, amp=amp, after=after)

    def press_effect(self, key: int, after: float = 0.0) -> None:
        """The 'pressed keys' effect for one key press."""
        cfg = self.config
        self.ripple(key, cfg.reactive_scope, cfg.reactive_wave, self.fx_color("reactive_color"),
                    0.55 if cfg.reactive_wave else 0.45, "reactive_color", after)

    def play_effect(self, playing: bool) -> None:
        cfg = self.config
        scope = cfg.play_effect if playing else cfg.pause_effect
        field = "play_color" if playing else "pause_color"
        color = self.fx_color(field)
        if scope in ("all", "key"):
            self.ripple(KEY_INDEX["pause"], scope, cfg.play_wave if playing else cfg.pause_wave, color, 0.9, field)

    def fx_color(self, field: str):
        """An effect's colour: '#hex', 'invert', or a list of six colours for 'perkey'."""
        value = getattr(self.config, field)
        return list(getattr(self.config, field + "_keys")) if value == "perkey" else value

    def try_effect(self, kind: str) -> None:
        """For the GUI's test buttons: 'reactive' runs a wave of key presses, 'play'/'pause' the flash."""
        if kind == "reactive":
            cfg = self.config
            if cfg.reactive_scope == "key" and not cfg.reactive_wave:
                presses = [(k, k * 0.12) for k in range(6)]  # every key in turn
            else:  # a few presses, far enough apart to see each one spread
                presses = [(0, 0.0), (5, 0.7), (2, 1.4)]
            for k, at in presses:
                self.press_effect(k, at)
        else:
            self.play_effect(kind == "play")

    def _base_colors(self) -> list[tuple[int, int, int]]:
        f = [key_factor(v) for v in self.config.led_key_bright]
        return [tuple(v * f[k] for v in c) for k, c in enumerate(self._raw_base_colors())]  # type: ignore[misc]

    def _fire_colors(self) -> list[tuple[int, int, int]]:
        """Flickering embers: each key wanders towards a new random heat every 60-220 ms,
        with the odd dip, and neighbours blend a little so the flame moves across the keys."""
        now = time.monotonic()
        heat, target, nxt = self._fire_heat, self._fire_target, self._fire_next
        for k in range(6):
            if now >= nxt[k]:
                target[k] = random.uniform(0.1, 0.35) if random.random() < 0.08 else random.uniform(0.45, 1.0)
                nxt[k] = now + random.uniform(0.06, 0.22)
            heat[k] += (target[k] - heat[k]) * 0.3
        out = []
        for k in range(6):
            h = (heat[max(0, k - 1)] + 2 * heat[k] + heat[min(5, k + 1)]) / 4
            hue = 0.01 + 0.11 * h ** 1.3             # deep red embers ... orange-yellow flames
            sat = 1.0 - 0.15 * max(0.0, h - 0.85) / 0.15
            val = 0.45 + 0.55 * h
            out.append(tuple(int(v * 255) for v in colorsys.hsv_to_rgb(hue, sat, val)))
        return out

    def _raw_base_colors(self) -> list[tuple[int, int, int]]:
        cfg = self.config
        if cfg.led_mode == "fire":
            return self._with_like(self._fire_colors())
        if cfg.led_mode == "rainbow":  # approximates the firmware's own animation (~6 s per cycle)
            t = time.monotonic() / 6.0
            return self._with_like([tuple(int(v * 255) for v in colorsys.hsv_to_rgb((t + k / 6) % 1, 1, 1)) for k in range(6)])
        if cfg.led_mode == "music" and cfg.music_style == "rainbow":  # red bass ... violet treble
            return self._with_like(
                [tuple(int(v * 255) for v in colorsys.hsv_to_rgb(k / 6 * 0.8, 1, 1)) for k in range(6)])
        per_key = cfg.led_mode == "per_key" or (cfg.led_mode == "music" and cfg.music_style == "keys")
        hexes = list(cfg.led_keys if per_key else [cfg.led_color] * 6)
        return self._with_like([tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in hexes])

    def _with_like(self, colors: list) -> list:
        like = self.like_color()
        if like:
            colors[0] = tuple(int(like[i:i + 2], 16) for i in (1, 3, 5))
        return colors

    def _music_levels(self) -> list[float]:
        """Per-key brightness factor 0..1 from the spectrum. Each key has its own slowly falling
        gain, so treble keys move as much as the bass keys do."""
        playing = bool(self.status.get("playing"))
        bands = self.spectrum.get() if playing else None
        out = []
        for k, (a, b) in enumerate(MUSIC_GROUPS):
            if bands is None:
                target = MUSIC_PAUSED
            else:
                v = sum(bands[a:b]) / (b - a)
                self._mgain[k] = max(v, self._mgain[k] * 0.996, 0.03)
                target = MUSIC_FLOOR + (1 - MUSIC_FLOOR) * (v / self._mgain[k]) ** 3.2  # steep: beats stand out
            cur = self._music[k]
            cur += (target - cur) * (0.75 if target > cur else 0.2)
            self._music[k] = cur
            out.append(cur)
        return out

    def _render_lights(self) -> None:
        now = time.monotonic()
        with self._fx_lock:
            self._fx = [f for f in self._fx if now - f["start"] < f["end"] and self.config.rgb]
            active = list(self._fx)
        animated = self.kb.fw_version >= 2 and self.config.rgb
        music = self.config.led_mode == "music" and animated and not self._dark
        self.spectrum.want("lights", music and bool(self.status.get("playing")))
        fire = self.config.led_mode == "fire" and animated
        dimmed = any(v < 100 for v in self.config.led_key_bright)
        cfg = self.config
        # The keyboard's own rainbow is somewhere else in its cycle than the app's, so changing over for each
        # effect made all keys jump: with effects on, the app draws the rainbow all the time.
        effects = cfg.reactive_keys or "none" not in (cfg.play_effect, cfg.pause_effect)
        effects = effects or cfg.play_effect != cfg.pause_effect
        animate = music or fire or (cfg.led_mode == "rainbow" and animated
                                    and (effects or self.like_color() is not None or dimmed))
        if (not active and not animate) or self._dark:
            if self._fx_running:  # an effect just ended: put the normal lights back
                self._fx_running = False
                self._lights_sent = None
            self._sync_lights()
            return
        if now - self._fx_frame_at < FX_FRAME_S:
            return
        self._fx_frame_at = now
        self._fx_running = True
        b = 0 if cfg.led_mode == "off" else cfg.led_brightness
        fx_b = max(1, cfg.fx_brightness)
        big_b = max(b, fx_b) if active else max(b, 1)  # raise the level only while an effect plays
        base_scale = (b * b) / (big_b * big_b)  # firmware brightness is perceptual (b squared)
        fx_scale = (fx_b * fx_b) / (big_b * big_b)
        mlev = self._music_levels() if music else [1.0] * 6
        colors = []
        for k, base in enumerate(self._base_colors()):
            # music level is applied so that it ends up linear on the LED (after led_gamma)
            m = mlev[k] ** (1 / LED_GAMMA)
            c = [v * base_scale * m for v in base]
            for f in active:
                if k in f["keys"]:
                    t = now - f["start"] - f["delay"].get(k, 0.0)
                    if not 0 <= t < f["dur"]:
                        continue  # this key's part hasn't started yet (wave) or is over
                    a = (1 - t / f["dur"]) ** 2 * f["amp"].get(k, 1.0)  # ease out
                    kf = f["bright"][k]
                    if f["skip"][k]:  # keeps its own colour: only the brightness changes
                        c = [c[i] * (1 - a) + c[i] * kf * a for i in range(3)]
                        continue
                    if f["per"] is not None:
                        target = f["per"][k]
                    else:
                        target = f["rgb"] if f["rgb"] is not None else opposite(base)
                    c = [c[i] * (1 - a) + target[i] * fx_scale * kf * a for i in range(3)]
            colors.append(led_gamma("#%02X%02X%02X" % tuple(int(max(0, min(255, v))) for v in c)))
        frame = (tuple(colors), big_b)
        if frame == self._last_frame and self._lights_sent == ("fx", big_b):
            return  # nothing changed: don't spam the USB link
        self._last_frame = frame
        down = self._fx_level > big_b  # an effect was brighter: down first, or the keys flare up for a moment
        if down:
            self.kb.set_brightness(big_b)
        self.kb.set_key_colors(colors)
        if self._lights_sent != ("fx", big_b) and not down:
            self.kb.set_brightness(big_b)
        self._fx_level, self._lights_sent = big_b, ("fx", big_b)

    def knob_percent(self, raw: int) -> int:
        if self.kb.fw_version >= 3:
            return raw  # the firmware already applied its own (finer) calibration
        cfg = self.config
        return calibrate(raw, cfg.knob_lo, cfg.knob_mid, cfg.knob_hi)

    def firmware_knob_calibration(self) -> tuple[int, int, int] | None:
        """Calibration to keep on a v3+ keyboard. Falls back to converting the older app-side
        calibration (made on the 0..100 scale) to raw 12-bit readings."""
        cfg = self.config
        if cfg.knob_fw is not None and len(cfg.knob_fw) == 3:
            return tuple(int(v) for v in cfg.knob_fw)  # type: ignore[return-value]
        if (cfg.knob_lo, cfg.knob_mid, cfg.knob_hi) != (0, 50, 100):
            to_raw = lambda p: round(4092 - p * 4088 / 100)  # noqa: E731  (inverse of the default mapping)
            return to_raw(cfg.knob_lo), to_raw(cfg.knob_mid), to_raw(cfg.knob_hi)
        return None

    def _sync_knob(self) -> None:
        if self.kb.fw_version < 3:
            return
        want = self.firmware_knob_calibration()
        if want is not None and want != self._knob_sent:
            self.kb.set_knob_calibration(*want)
            self._knob_sent = want
            log.info("knob calibration -> %s", want)

    def refresh_stats(self) -> None:
        """For the Keyboard tooltip: ask for a fresh report (with usage stats) at most once a second."""
        now = time.monotonic()
        if now - self._stats_asked >= 1.0:
            self._stats_asked = now
            self.request_state()

    def request_state(self) -> None:
        """Ask the keyboard for a fresh report (the calibration dialog uses this for live readings).
        The keyboard thread does it: the window would have to wait for the USB link."""
        self._ask_state = True

    def _cyrillic_mode(self) -> str:
        mode = self.config.text_cyrillic
        if mode == "auto":
            return "keep" if self.kb.fw_version >= 2 else "latin"
        return mode

    # ---- resting, night hours, heartbeat (firmware v7) ----------------------

    @staticmethod
    def is_night(cfg: Config, hour: int) -> bool:
        a, b = cfg.night_start % 24, cfg.night_end % 24
        if not cfg.night_on or a == b:
            return False
        return a <= hour < b if a < b else hour >= a or hour < b

    def rest_state(self) -> tuple[int, int]:
        """(light level %, screen mode 0 song / 1 clock / 2 off) for resting and night hours."""
        cfg = self.config
        now = time.monotonic()
        if self.status.get("playing"):
            self._active_at = now
        scale, screen = 100, 0
        if cfg.idle_minutes > 0 and now - self._active_at >= cfg.idle_minutes * 60:
            scale = {"dim": REST_DIM, "off": 0}.get(cfg.idle_lights, 100)
            screen = 1 if cfg.idle_clock else 0
        if self.is_night(cfg, datetime.datetime.now().hour):
            scale = min(scale, REST_DIM if cfg.night_mode == "dim" else 0)
            if cfg.night_mode == "dark":
                screen = 2
        if self._dark:
            screen = 2
        return (scale if cfg.rgb else 100), screen

    def _sync_rest(self) -> None:
        if self.kb.fw_version < 7:
            return
        now = time.monotonic()
        if now - self._clock_at >= HEARTBEAT_S:
            self._clock_at = now
            t = datetime.datetime.now()
            self.kb.set_clock(t.hour * 3600 + t.minute * 60 + t.second, uses_24h())
        want = self.rest_state()
        if want != self._rest_sent:
            self.kb.set_light_scale(want[0])
            self.kb.set_screen(want[1])
            if self._rest_sent is not None or want != (100, 0):
                log.info("%sscreen %s", f"lights {want[0]} %, " if self.config.rgb else "", ("song", "clock", "off")[want[1]])
            self._rest_sent = want
        self.status["resting"] = want != (100, 0)

    # ---- power events -----------------------------------------------------

    def power_event(self, event: str) -> None:
        """Runs on the power-watcher thread. For sleep/shutdown Windows waits for this to return,
        so the keyboard is switched off right here instead of on the next keyboard-thread loop."""
        cfg = self.config
        if event in ("sleep", "shutdown"):
            self._asleep_at = time.monotonic()
        elif event.startswith("resume"):
            self._asleep_at = None
            self._net_fail = 0
            self._net_until = 0.0  # a rate limit goes on: time passed while asleep counts for Spotify too
        elif event.startswith("display"):
            self._screen_off = event == "display_off"
        if (event in ("sleep", "shutdown") and cfg.off_on_sleep) or (event == "display_off" and cfg.off_on_screen_off):
            if not self._dark:
                self.go_dark(event)
        elif event in ("resume", "resume_user", "display_on") and self._dark:
            if event == "resume" and self._screen_off:
                return  # Windows woke up by itself and left the monitor off
            self.wake(event)

    def go_dark(self, reason: str = "") -> None:
        self._dark = True
        kind, payload, _ = self.lights_for(self.config, self.kb.fw_version)
        try:
            if self.kb.connected:
                self.kb.set_brightness(0)
                self.kb.set_track(" ", " ")
                if self.kb.fw_version >= 4:  # length 0 = no bar, no times, in every layout
                    self.kb.set_progress(0, 0, False)
                self._lights_sent = (kind, payload, 0)
                log.info("keyboard off (%s)", reason)
        except Disconnected:
            pass

    def wake(self, reason: str = "") -> None:
        self._dark = False
        self._lights_sent = None  # keyboard thread re-sends the real light settings
        self._shown = None        # ... and the worker re-sends the song
        self._rest_sent = None
        self._next_poll = 0.0
        log.info("keyboard on (%s)", reason)

    # ---- watchdog ---------------------------------------------------------

    def _watchdog_loop(self) -> None:
        reported: set[str] = set()
        now = time.monotonic()
        while True:
            self._look_for_old_driver()
            if self._stop.wait(5.0):
                return
            before, now = now, time.monotonic()
            if now - before > STALL_S:  # the PC slept, and no thread has had its turn yet
                continue
            for name in ("keyboard", "spotify"):
                stuck = now - self._beats.get(name, now)
                if stuck < STALL_S:
                    reported.discard(name)
                elif name not in reported:
                    reported.add(name)
                    frame = sys._current_frames().get(self._idents.get(name, -1))
                    stack = "".join(traceback.format_stack(frame)) if frame else "(no frame)"
                    log.error("Thread %s stuck for %.0f s. Stack:\n%s", name, stuck, stack)

    def _look_for_old_driver(self) -> None:
        there = old_driver.running()
        if there != self.status["old_driver"]:
            self.status["old_driver"] = there
            if there:
                log.warning("The original driver (FlowPlaylist, hid_control.exe) is running too: every key press "
                            "is handled twice. It should be uninstalled.")
            else:
                log.info("The original driver (hid_control.exe) is no longer running")

    # ---- Spotify thread ---------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            self._beat("spotify")
            self._watch_window()
            if self._shown is None:
                self._run(self._show_again)
            if self.config.shows_liked != self._like_was:
                self._like_was = self.config.shows_liked
                self._next_poll = min(self._next_poll, time.monotonic())  # is this song liked?
            wait = max(0.0, self._next_poll - time.monotonic())
            try:
                action = self._actions.get(timeout=min(wait, 0.5))
            except queue.Empty:
                action = None
            began = time.monotonic()
            if action:
                self._run(self._do_action, *action)
                if action[0] != "volume":  # the volume changes nothing that a poll would show
                    self._next_poll = min(self._next_poll, time.monotonic() + 0.5)
            elif began >= self._next_poll:
                self._next_poll = planned = self._in(self._poll_interval())
                asleep = self._asleep_at is not None and began - self._asleep_at < ASLEEP_MAX_S
                if not asleep and (not self.paused_for() or not self._has_login()):
                    self._run(self._poll)
                    if self._next_poll == planned:  # not asked for sooner meanwhile
                        self._next_poll = self._in(self._after_poll())
            if time.monotonic() - began > HANG_S:
                self._hung_till = time.monotonic()
                if action:
                    self._counts[action[0]] = self._hung_till

    def _has_login(self) -> bool:
        """Without one a poll asks Spotify nothing: it only clears the song."""
        sp = self.client()
        return sp is not None and sp.auth.cache_handler.get_cached_token() is not None

    def _in(self, seconds: float) -> float:
        """The time of the next poll: after so many seconds, or as soon as Spotify may be asked again."""
        return time.monotonic() + min(seconds, self.paused_for() or seconds)

    def _too_late(self, key: str, pressed_at: float) -> bool:
        """Whether a key press doesn't count any more. While a request hangs nothing happens, so people press the
        key again and again: that is one press, not five songs."""
        again = pressed_at < min(self._hung_till, self._counts.get(key, 0.0))
        return again or time.monotonic() - pressed_at > PRESS_KEEP_S

    def _watch_window(self) -> None:
        """Poll soon after Spotify's window title changes: a new song, play or pause on this PC."""
        try:
            title = spotify_window.read_title()
        except Exception as e:  # noqa: BLE001  the slower polls still work
            log.debug("reading Spotify's window failed: %s", e)
            title = None
        if title != self._window_title:
            self._window_title = title
            self._title_retries = 0
            self._next_poll = min(self._next_poll, time.monotonic() + 0.3)
        if title != self._polled_title and self.paused_for() and self._last_pb:
            # Spotify can't be asked, but the window shows music on this PC
            played, plays = (bool(spotify_window.state_from_title(t or "")) for t in (self._polled_title, title))
            self._polled_title = title
            if (played or plays) and plays != self.status["playing"]:
                self._note_playing(plays)

    def _after_poll(self) -> float:
        """Seconds to the next poll. The Web API can lag behind the window: then ask again, twice at most
        (they also differ for good reasons, such as music playing on a phone)."""
        playing = spotify_window.state_from_title(self._window_title or "")
        pb = self._last_pb
        matches = playing is None or (bool(pb and pb.is_playing) == playing and (
            not playing or pb.here and pb.title in self._window_title))  # not here: it has only just come back to this PC
        if not matches and self._title_retries < len(TITLE_RETRY_S):
            self._title_retries += 1
            return TITLE_RETRY_S[self._title_retries - 1]
        return self._poll_interval()

    def _poll_interval(self) -> float:
        """Seconds to the next background poll. Every call counts against Spotify's limits, so:
        while a song plays, every few seconds and right after it should end; with nothing playing,
        slower and slower."""
        pb, now = self._last_pb, time.monotonic()
        if pb and pb.is_playing:
            here = spotify_window.state_from_title(self._window_title or "")
            every = WINDOW_POLL_S if here and pb.here else PLAY_POLL_S
            left = (pb.duration_ms - pb.progress_ms) / 1000 - (now - self._last_pb_at)
            return max(1.0, min(every, left + 0.5)) if left > 0 else every
        idle = now - self._active_at
        if idle >= IDLE_LONG_S[2]:
            return IDLE_LONG_S[3]
        return IDLE_LONG_S[1] if idle >= IDLE_LONG_S[0] else IDLE_POLL_S

    def _rate_limited(self, e: SpotifyException) -> None:
        try:
            asked = int((e.headers or {}).get("Retry-After", 30))
        except (TypeError, ValueError):
            asked = 30
        wait = max(5, min(asked, MAX_BACKOFF_S))
        self._backoff_until = time.monotonic() + wait
        self.status["spotify"] = "Rate limited"
        log.warning("Spotify rate limit: pausing API calls for %d s (Spotify asked for %d s)", wait, asked)

    def _offline(self, e: Exception, key: bool) -> None:
        """No connection: Spotify is asked again after 2, 4, 8 ... s. Until then previous / pause / next go straight
        to Windows instead of waiting for it. Keys that fail meanwhile don't make that longer."""
        now = time.monotonic()
        if not key:
            self._net_fail += 1
            self._net_until = now + min(NET_BACKOFF_MAX_S, 2 ** self._net_fail)
        elif self._net_until <= now:
            self._net_until = now + 2
        self.status["spotify"] = "Offline"
        log.warning("Network error (%d polls in a row, next try in %d s): %s", self._net_fail, self._net_until - now, e)

    def _run(self, fn, *args) -> None:
        """Call fn, turning Spotify/network errors into a short keyboard message."""
        try:
            fn(*args)
        except Disconnected:
            pass
        except NoDevice:
            self._notify_no_device()
        except SpotifyOauthError as e:
            log.warning("Auth error: %s", e)
            self.status.update(spotify="Login expired", user=None)
            self._notify("Log in again")
        except SpotifyException as e:
            log.warning("Spotify error %s %s: %s", e.http_status, getattr(e, "reason", ""), e.msg)
            reason = (getattr(e, "reason", None) or "").upper()
            if not args and e.http_status != 429:
                self._refusals += 1
                if self._refusals == REFUSALS_MOST:
                    self.status["user"] = None
                    self._run(self._forget_song)
            if self.status.get("user") is None and e.http_status != 429:  # nothing works, at the start or for long now
                self.status["spotify"] = "Offline" if (e.http_status or 0) >= 500 else "Refused"
            if e.http_status == 429:
                self._rate_limited(e)
                if args:
                    self._notify("Spotify busy")
            elif reason == "PREMIUM_REQUIRED" or (e.http_status == 403 and "premium" in str(e).lower()):
                self._notify("Premium needed")
            elif reason == "NO_ACTIVE_DEVICE" and args:
                self._notify_no_device()
            elif reason == "VOLUME_CONTROL_DISALLOW" and args:
                # Which one? The music may have moved there since the last poll: the next one tells.
                self._refused_at, self._next_poll = time.monotonic(), time.monotonic()
                self._notify("Volume locked")  # this device (phone, TV...) doesn't allow it
            elif args:  # only pop up for button presses, not for background polls
                self._notify("Spotify error")
        except requests.RequestException as e:
            self._offline(e, key=bool(args))
            if args:
                self._notify("No connection")
        except Exception:
            log.exception("Unexpected error")
            if args:
                self._notify("Error")

    def _notify_no_device(self) -> None:
        """When it is open here, playing something in it makes it known to Spotify's servers again."""
        self._notify("Press Play in Spotify" if spotify_window.is_open() else "Open Spotify")

    def _ready_client(self) -> SpotifyClient | None:
        sp = self.client()
        if sp is None:
            self.status.update(spotify="No Client ID", user=None)
            return None
        if sp.has_token():
            sp.user_name()  # asks once, and then knows it
            if not sp.closed:  # logged out meanwhile
                return sp
        self.status.update(spotify="Login expired" if sp.expired else "Not logged in", user=None)
        return None

    def _check_liked(self, sp: SpotifyClient, pb: Playback | None) -> None:
        """Keeps status['liked'] (True / False / None) for the Like key light."""
        tid = pb.track_id if pb else None
        if not self.config.shows_liked or not tid:
            self.status["liked"] = None
            self._liked_at = (None, 0.0)
            return
        last_tid, at = self._liked_at
        if tid == last_tid and (self.status.get("liked") is not None or time.monotonic() - at < LIKED_RETRY_S):
            return
        self._liked_at = (tid, time.monotonic())
        if tid != last_tid:
            self.status["liked"] = None  # unknown until Spotify answers
        try:
            liked = sp.is_liked(tid)
            self.status["liked"] = None if sp.closed else liked
        except SpotifyException as e:
            if e.http_status == 429:
                self._rate_limited(e)  # the same app-wide limit: stop everything, not just this
            else:
                log.debug("liked check failed: %s", e)
        except Exception as e:  # noqa: BLE001
            log.debug("liked check failed: %s", e)

    def _set_liked(self, track_id: str, liked: bool) -> None:
        self.status["liked"] = liked
        self._liked_at = (track_id, time.monotonic())

    def _set_track(self, pb: Playback | None) -> None:
        self._last_pb, self._last_pb_at = pb, time.monotonic()
        if pb is None:
            self.status.update(title="", artist="", playing=False, image_url=None, track_uri=None, track_url=None,
                               artists=[])
        else:
            if pb.is_playing:
                self._active_at = time.monotonic()  # also without firmware v7 (slower idle polling)
            self.status.update(title=pb.title, artist=pb.artist, playing=pb.is_playing, image_url=pb.image_url,
                               track_uri=pb.uri, track_url=pb.url, artists=list(pb.artists),
                               progress_ms=pb.progress_ms, duration_ms=pb.duration_ms,
                               progress_at=time.monotonic())

    def _online(self, sp: SpotifyClient) -> None:
        """Spotify has answered: ask at the normal pace again."""
        if sp.closed:
            return
        if self._net_fail:
            log.info("Back online after %d failed tries", self._net_fail)
            if self._last_pb is None or self._last_pb.here:  # its servers may take minutes to see this PC again
                self._keys_only_until = time.monotonic() + KEYS_ONLY_S
        self._net_fail = self._refusals = 0
        self._net_until = 0.0
        self.status.update(spotify="Connected", user=sp.user_name(), avatar_url=sp.user_image)

    def _forget_song(self) -> None:
        self._set_track(None)
        self.status["liked"] = None
        self._show("", "")
        self._send_progress(0, 0, False)

    def _poll(self) -> None:
        sp = self._ready_client()
        if sp is None:
            self._set_track(None)
            self.status["liked"] = None
            self._show("Log in via the app", brand.NAME)
            self._send_progress(0, 0, False)
            return
        pb = sp.playback()
        if sp.closed:  # logged out meanwhile: the answer is about somebody who is gone
            return
        self._online(sp)
        self._polled_title = self._window_title
        if pb is not None and not pb.here:  # the user has chosen another device: the keys are for that one
            self._keys_only_until = 0.0
        self._say_where(pb)
        if self._refused_at is not None:
            if pb is not None and not pb.here:  # Spotify on this PC takes any volume
                self._volume_refused = pb.device, self._refused_at
            self._refused_at = None
        if self._volume_held is not None and time.monotonic() - self._volume_held_at > VOLUME_KEEP_S:
            self._volume_held = None
        if pb is not None and self._volume_held is not None:  # a device is there again
            self._volume_hold_until = 0.0
            meant = pb.here or pb.device is not None and pb.device == self._volume_held_for  # not for a TV that is on now
            with self._volume_lock:
                if meant and self._pending_volume is None and self.config.volume_mode == "spotify":
                    self._pending_volume = self._volume_held
                    self._actions.put(("volume", None))
            self._volume_held = None
        was = self._last_pb
        if (pb and was and pb.uri == was.uri and pb.is_playing != was.is_playing
                and time.monotonic() - self._toggled_at < OWN_TOGGLE_S):  # it hasn't noticed our own key press yet
            pb = dataclasses.replace(pb, is_playing=was.is_playing)
            self._next_poll = min(self._next_poll, time.monotonic() + OWN_TOGGLE_S)
        if pb is None or not (pb.title or pb.artist):
            self._forget_song()
        else:
            self._set_track(pb)
            self._show(pb.artist, pb.title)
            self._send_progress(pb.progress_ms, pb.duration_ms, pb.is_playing)
        self._check_liked(sp, pb)

    def _say_where(self, pb: Playback | None) -> None:
        """The music has moved to another device, and with it what the keys and the knob do."""
        device = pb and ("this PC" if pb.here else pb.device or pb.device_name)
        if not pb or not device or device == self._playing_on:
            return
        first, self._playing_on = self._playing_on is None, device
        if first:
            return
        name = for_display(pb.device_name, self.config.text_accents, self._cyrillic_mode()).strip()
        if not name or any(c > "ɏ" and not "Ѐ" <= c <= "џ" for c in name):  # not Latin or Cyrillic
            name = "another device"
        log.info("playing on another device now" if not pb.here else "playing on this PC again")
        self._notify("On this PC" if pb.here else f"On {name[:DEVICE_LETTERS].rstrip()}")

    def _send_progress(self, pos: int, length: int, playing: bool) -> None:
        """Firmware v4+ draws the progress bar and keeps counting by itself; each poll corrects it."""
        if self.kb.fw_version >= 4 and self.kb.connected and not self._dark:
            self.kb.set_progress(pos, length, playing)

    def _sync_progress_style(self) -> None:
        if self.kb.fw_version < 4:
            return
        styles = list(PROGRESS_STYLES)
        cfg = self.config
        style = styles.index(cfg.progress_style if cfg.progress_style in styles else "framed")
        flags = 1 if cfg.progress_alt else 0
        if self.kb.fw_version >= 5:
            flags |= (0 if cfg.progress_elapsed else 2) | (0 if cfg.progress_remaining else 4) \
                | (8 if cfg.progress_whole else 0)
        want = (style, flags)
        if want != self._progress_style_sent:
            self.kb.set_progress_style(*want)
            self._progress_style_sent = want
            log.info("progress bar style -> %s", cfg.progress_style)

    def _show(self, artist: str, title: str) -> None:
        if (artist, title) == self._shown or not self.kb.connected or self._dark:
            return
        self._shown = (artist, title)  # first: whoever resets it meanwhile wants it sent again
        cfg = self.config
        cyr = self._cyrillic_mode()
        artist_, title_ = (for_display(picture.without_emoji(t), cfg.text_accents, cyr) for t in (artist, title))
        self.kb.set_track(artist_, title_)
        if self.kb.fw_version >= 8:
            for text, rows in ((title_, picture.TITLE), (artist_, picture.ARTIST)):
                if picture.needed(text):
                    width, bits = picture.draw(text, rows)
                    if width:
                        self.kb.set_picture(rows == picture.TITLE, width, rows, bits)

    def _show_again(self) -> None:
        """What the keyboard shows is out of date (new text settings, just plugged in, PC awake again):
        send the song once more from memory. Costs no Spotify request."""
        pb = self._last_pb
        if pb and (pb.title or pb.artist):
            pos = pb.progress_ms + ((time.monotonic() - self._last_pb_at) * 1000 if pb.is_playing else 0)
            self._show(pb.artist, pb.title)
            self._send_progress(int(min(pos, pb.duration_ms)), pb.duration_ms, pb.is_playing)
        elif self.status["user"]:
            self._show("", "")
            self._send_progress(0, 0, False)

    def show_test_text(self) -> None:
        """Called from the GUI: pop-up with special letters so you can see what the display supports."""
        cfg = self.config
        self._notify(for_display("čšž ČŠŽ Жж", cfg.text_accents, self._cyrillic_mode()))

    def _action_text(self, text: str) -> None:
        if self.config.show_actions:
            self._notify(text)

    def _notify(self, text: str) -> None:
        if self.kb.connected and not self._dark:
            try:
                self.kb.notify(text)
            except Disconnected:
                pass

    # ---- button actions ---------------------------------------------------

    @staticmethod
    def _allowed(command, value) -> bool:
        """False if Spotify doesn't have it for what is playing now, such as shuffle for a radio."""
        try:
            command(value)
        except SpotifyException as e:
            if e.http_status != 403 or "restriction violated" not in str(e).lower():
                raise
            log.info("%s %s: not allowed for what is playing", command.__name__, value)
            return False
        return True

    def _media(self, action: str) -> None:
        """Previous / pause / next via the Web API, falling back to a Windows media key
        whenever the API can't do it (no active device, no Premium, rate limit, offline...)."""
        try:
            keys_only = time.monotonic() < self._keys_only_until and spotify_window.is_open()
            sp = None if keys_only or self.paused_for() else self._ready_client()
            if sp is None:
                self._media_key(action)
                return
            if action in MEDIA_TEXT:
                sp.next() if action == "next" else sp.previous()
                self._action_text(MEDIA_TEXT[action])
            else:
                self._play_pause(sp)
            self._online(sp)
        except requests.RequestException as e:
            self._offline(e, key=True)
            if self._still_to_do(action, unsure=isinstance(e, Unsure)):
                self._media_key(action)
                self._stood_in(action)
        except (NoDevice, SpotifyException, SpotifyOauthError) as e:
            log.info("API %s failed (%s); sending media key instead", action, e)
            if isinstance(e, SpotifyOauthError):
                self.status.update(spotify="Login expired", user=None)
            elif isinstance(e, SpotifyException) and e.http_status == 429:
                self._rate_limited(e)
            elif isinstance(e, NoDevice) or e.http_status == 404:
                self._keys_only_until = time.monotonic() + KEYS_ONLY_S
            self._media_key(action)
            self._stood_in(action)

    def _stood_in(self, action: str) -> None:
        """A media key did what Spotify hadn't. Whoever pressed Pause again meanwhile, because nothing happened, meant
        this one: each of them would toggle."""
        if action == "pause":
            self._paused_by_key_at = time.monotonic()

    def _still_to_do(self, action: str, unsure: bool) -> bool:
        """Spotify didn't answer. If it has done it all the same, the media key would make it two songs, or a pause
        that ends at once. That shows in Spotify's window, when the music is on this PC."""
        if unsure:
            self._stop.wait(LOOK_AGAIN_S)
        was, title = self._window_title, spotify_window.read_title()
        playing = spotify_window.state_from_title(title or "")
        if title != was if action in MEDIA_TEXT else playing != spotify_window.state_from_title(was or ""):
            log.info("%s is done already, says Spotify's window", action)  # or it was the mouse, while nothing happened
            return False
        if unsure and not (playing or title and self._last_pb and self._last_pb.here):
            self._notify("No connection")
            return False
        return True

    def _play_pause(self, sp: SpotifyClient) -> None:
        """Toggle. The music may have been paused or started elsewhere (mouse, another keyboard, phone)
        since the last poll, so ask Spotify first, unless its window on this PC confirms what we know
        (quicker, and one request less). Its answer can lag too: when it refuses because the music is
        already in that state, do the opposite, which is what the key press meant."""
        pb = self._last_pb
        own = pb is not None and time.monotonic() - self._toggled_at < OWN_TOGGLE_S
        sure = own or (pb is not None and spotify_window.is_playing() == bool(pb.is_playing))
        if not sure:
            pb = sp.playback()
        if not sure and pb is not None:
            self._last_pb, self._last_pb_at = pb, time.monotonic()
            self.status.update(progress_ms=pb.progress_ms, duration_ms=pb.duration_ms, playing=pb.is_playing,
                               progress_at=time.monotonic())
        if pb is None and spotify_window.is_open():  # nothing is active
            if spotify_window.is_playing():  # its servers don't see this PC: a media key reaches it
                raise NoDevice()
            sp.play_here()  # a media key could start a video in the browser instead
            self._played(True)
            return
        play = not (pb and pb.is_playing)
        try:
            sp.play() if play else sp.pause()
        except SpotifyException as e:
            if e.http_status != 403 or "restriction violated" not in str(e).lower():
                raise
            play = not play
            sp.play() if play else sp.pause()
        self._played(play)

    def _media_key(self, action: str) -> None:
        was = spotify_window.is_playing() if action not in MEDIA_TEXT else None  # before the key toggles it
        mediakeys.press(action)
        if action in MEDIA_TEXT:
            self._action_text(MEDIA_TEXT[action])
        elif was is not None:
            self._played(not was)
        elif self._last_pb is not None:
            self._played(not self._last_pb.is_playing)  # best guess: the key toggles
        else:
            self._action_text("Play/Pause")

    def _played(self, playing: bool) -> None:
        """A key press has played or paused the music."""
        self._note_playing(playing)
        self._toggled_at = time.monotonic()
        self._action_text("Playing" if playing else "Paused")
        self.play_effect(playing)

    def _note_playing(self, playing: bool) -> None:
        """Record the new state right away, so a quick second press toggles back
        instead of reusing the state from before the first press."""
        st = self.status
        if st.get("playing") and st.get("duration_ms"):  # keep the song position right across the toggle
            st["progress_ms"] = min(st["duration_ms"], st.get("progress_ms", 0)
                                    + int((time.monotonic() - st.get("progress_at", time.monotonic())) * 1000))
        st["progress_at"] = self._last_pb_at = time.monotonic()
        if self._last_pb is not None:
            self._last_pb = dataclasses.replace(self._last_pb, is_playing=playing,
                                                progress_ms=st.get("progress_ms") or self._last_pb.progress_ms)
            try:  # the time on the keyboard stops or goes on with the key press
                self._send_progress(self._last_pb.progress_ms, self._last_pb.duration_ms, playing)
            except Disconnected:
                pass
        self.status["playing"] = playing

    def _send_volume(self, again: bool) -> None:
        """The knob's newest value to Spotify. A quick turn makes dozens of steps a second and every request
        counts against Spotify's limit, also refused ones. again: a value kept from before."""
        self._stop.wait(max(0.0, self._volume_at + VOLUME_GAP_S - time.monotonic()))
        # Take the value before anything can return early: while one is left pending, the
        # keyboard thread queues no new volume action and the knob would stay dead.
        with self._volume_lock:
            value, self._pending_volume = self._pending_volume, None
        now = time.monotonic()
        if value is None:
            return
        if now < max(self._backoff_until, self._volume_hold_until):
            self._hold_volume(value)
            return
        try:
            sp = self._ready_client()
            if sp is None:
                return
            self._volume_at = now
            sp.set_volume(value)
            self._online(sp)
            self._volume_held = None
        except (NoDevice, SpotifyException, requests.RequestException) as e:
            self._volume_hold_until = now + VOLUME_HOLD_S
            locked = getattr(e, "http_status", None) == 403  # this device won't take any value
            self._hold_volume(None if again or locked else value)
            if self._volume_held is not None:
                self._next_poll = min(self._next_poll, self._volume_hold_until)
            raise

    def _hold_volume(self, value: int | None) -> None:
        self._volume_held, self._volume_held_at = value, time.monotonic()
        self._volume_held_for = self._last_pb.device if self._last_pb else None

    def _do_action(self, action: str, pressed_at: float | None = None) -> None:
        if action != "volume" and pressed_at is not None and self._too_late(action, pressed_at):
            log.info("%s dropped: it was pressed %.1f s ago", action, time.monotonic() - pressed_at)
            self._notify("No connection")
            return
        if action == "pause" and pressed_at is not None and pressed_at < self._paused_by_key_at:
            log.info("pause dropped: pressed again before the one before it had worked")
            return
        if action in MEDIA_ACTIONS:  # these work whatever state Spotify's side is in
            if action != "pause":
                self._last_like = None  # another song: the next Like is for that one
            self._media(action)
            return
        if action == "volume":
            self._send_volume(again=pressed_at is None)
            return
        if time.monotonic() < self._backoff_until:
            self._notify("Spotify busy")
            return
        sp = self._ready_client()
        if sp is None:
            self._notify("Log in first")
            return
        cfg = self.config

        if action == "multi" and cfg.multi_mode == "play_playlist":
            if not cfg.play_playlist_id:
                self._notify("No playlist set")
                return
            sp.play_context(f"spotify:playlist:{cfg.play_playlist_id}")
            self._online(sp)
            self._notify("Playing playlist")
            return

        now = pressed_at or time.monotonic()  # time of the key press, not of handling it
        if action == "like" and self._last_like and now - self._last_like[0] < LIKE_DOUBLE_S \
                and self._last_like[2] == self._window_title:
            _, tid, _ = self._last_like  # pressed twice quickly: undo, without asking first what is playing
            self._last_like = None
            sp.unlike(tid)
            self._online(sp)
            self._set_liked(tid, False)
            log.info("unliked")
            self._notify("Unliked")
            return

        # The rest need to know what is playing right now.
        pb: Playback | None = sp.playback()
        self._online(sp)
        nothing = "Songs only" if pb and pb.title else "Nothing playing"  # a podcast, one's own file, an ad
        if action == "multi":
            if pb is None:
                self._notify("Nothing playing")
            elif cfg.multi_mode == "shuffle":
                done = self._allowed(sp.set_shuffle, not pb.shuffle)
                self._notify(("Shuffle off" if pb.shuffle else "Shuffle on") if done else "Shuffle not allowed")
            elif cfg.multi_mode == "repeat":
                new = REPEAT_CYCLE.get(pb.repeat, "off")
                self._notify(REPEAT_TEXT[new] if self._allowed(sp.set_repeat, new) else "Repeat not allowed")
        elif action == "like":
            if pb is None or not pb.track_id:
                self._notify(nothing)
            else:
                new = sp.like(pb.track_id)
                self._set_liked(pb.track_id, True)
                self._last_like = (now, pb.track_id, self._window_title)
                log.info("liked" if new else "was liked already")
                self._notify("Liked" if new else "Already liked")
        elif action == "playlist":
            if not cfg.add_playlist_id:
                self._notify("No playlist set")
            elif pb is None or not pb.track_id or not pb.uri:
                self._notify(nothing)
            else:
                try:
                    sp.add_to_playlist(cfg.add_playlist_id, pb.uri)
                except SpotifyException as e:
                    if e.http_status == 404:
                        self._notify("Playlist not found")
                    elif e.http_status == 403 and "scope" not in str(e).lower():  # somebody else's
                        self._notify("Can't add to this playlist")
                    else:
                        raise
                    log.warning("Adding to the playlist: %s", e)
                else:
                    self._notify("Added to playlist")
