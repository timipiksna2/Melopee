"""The app's window, for real, but on made-up screens and with nothing behind it.

It opens windows, so it runs only when asked for: MELOPEE_WINDOW_TESTS=1, on Linux with a screen of its own (xvfb-run).
"""

import errno
import math
import queue
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

tk = pytest.importorskip("tkinter")  # a package of its own on Linux

import customtkinter as ctk  # noqa: E402
from fake_desktop import Desktop, Screen  # noqa: E402

from melopee import gui, motion, updater  # noqa: E402
from melopee.config import Config  # noqa: E402
from melopee.service import Service  # noqa: E402
from melopee.spotify_client import LoginStopped, SpotifyException  # noqa: E402

pytestmark = pytest.mark.gui
SET_ICON = gui.App._set_icon  # the desktop fixture takes it away


class Window:
    """The window as gui.run() makes it, running only when a test lets it."""

    def __init__(self, cfg: Config, at: tuple[int, int] | None = None) -> None:
        self.service = Service(cfg)
        self.errors: list[BaseException] = []
        for tries_left in (4, 3, 2, 1, 0):
            try:
                self.root = ctk.CTk()
                break
            except tk.TclError:  # on Windows Tk now and then doesn't find one of its own files, from the second window on
                if not tries_left:
                    raise
                time.sleep(0.3)
        self.root.report_callback_exception = lambda _type, e, _tb: self.errors.append(e)
        gui._fit_to_screen(self.root, at)
        self.app = gui.App(self.root, self.service)
        gui._place_window(self.root, at)
        self.run(0.3)

    def run(self, seconds: float = 0.05, until=None) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            if until is not None and until():
                return
            time.sleep(0.002)
        assert until is None, "it doesn't happen"

    def press(self, widget: tk.Misc, *keys: str) -> None:
        widget.focus_force()
        self.run(0.1)
        for key in keys:
            widget.event_generate(key)
            self.run(0.05)

    def press_on(self, *keys: str) -> None:
        """Where the focus is, as on a real keyboard."""
        for key in keys:
            (self.root.focus_get() or self.root).event_generate(key)
            self.run(0.03)

    def move(self, x: int, y: int) -> None:
        tk.Wm.wm_geometry(self.root, f"+{x}+{y}")

    @property
    def message(self) -> str:
        return self.app.msg.cget("text")

    def dialogs(self) -> list[tk.Toplevel]:
        return [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]


@pytest.fixture(autouse=True)
def fresh_customtkinter():
    """It keeps lists of windows for the whole program, and its clocks end with the window they run in."""
    yield
    scale, mode = ctk.ScalingTracker, ctk.AppearanceModeTracker
    scale.window_widgets_dict.clear()
    scale.window_dpi_scaling_dict.clear()
    scale.widget_scaling = scale.window_scaling = 1
    scale.update_loop_running = mode.update_loop_running = False
    mode.callback_list.clear()
    mode.app_list.clear()
    gui.Dropdown._open = None


@pytest.fixture
def desktop(monkeypatch) -> Desktop:
    d = Desktop(Screen(0, 0, 2560, 1440))
    d.install(monkeypatch)
    return d


@pytest.fixture
def open_window(desktop, monkeypatch):
    windows = []
    ctk.set_appearance_mode("dark")
    gui._guard_dpi_scaling()

    def make(cfg: Config | None = None, at=None, **status) -> Window:
        w = Window(cfg or Config(kind_chosen=True), at)
        windows.append(w)
        w.service.status.update(status)
        w.run(0.15)
        return w

    yield make
    for w in windows:
        try:
            w.root.destroy()
        except tk.TclError:
            pass
        assert not w.errors, w.errors


LOGGED_IN = {"user": "Somebody", "spotify": "Connected"}


# ---- settings that can't be saved ----

@pytest.fixture(params=[PermissionError(errno.EACCES, "Access is denied"), OSError(errno.ENOSPC, "No space left on device")],
                ids=["file in use", "disk full"])
def no_saving(request, monkeypatch) -> str:
    def save(_cfg) -> None:
        raise request.param

    monkeypatch.setattr(Config, "save", save)
    return request.param.strerror


def other(menu) -> str:
    return next(v for v in menu.cget("values") if v != menu.get())


CHOICES = {  # what the user does, and the setting it changes
    "function of a button": (lambda a: a._pick_mode(other(a.m_multi)), "multi_mode"),
    "what the volume knob does": (lambda a: a._pick_volume(other(a.m_vol)), "volume_mode"),
    "effect": (lambda a: a._pick_led_mode(other(a.led_seg)), "led_mode"),
    "rest": (lambda a: a._rest_cfg(idle_minutes=30), "idle_minutes"),
    "in front": (lambda a: a.toggle_pin(), "on_top"),
    "audio graph": (lambda a: a._toggle_graph(), "audio_graph"),
    "RGB keyboard or not": (lambda a: a._pick_key_lights(gui.KEY_LIGHTS[not a.cfg.rgb]), "rgb"),
}


@pytest.mark.parametrize("choice", CHOICES)
def test_a_choice_counts_although_it_cannot_be_saved(open_window, no_saving, choice):
    """The window showed the new choice, the keyboard never got it, and nobody was told."""
    choose, setting = CHOICES[choice]
    w = open_window(keyboard=True, fw=8)
    before = getattr(w.service.config, setting)
    choose(w.app)
    assert getattr(w.service.config, setting) != before
    w.run(0.3)
    assert no_saving in w.message and "can't be saved" in w.message


def test_said_where_nothing_else_is_said(open_window, no_saving):
    w = open_window()
    w.app.toggle_guide()
    w.run(0.3)
    assert "can't be saved" in w.message
    w.app.toggle_guide()
    w.run(0.3)
    assert not w.app._drawer_open


def test_one_click_on_the_x_is_enough(open_window, no_saving):
    """The first one did nothing: the window's new place couldn't be saved."""
    w = open_window()
    w.move(700, 80)
    w.run(0.1)
    w.app.hide()
    assert w.root.state() == "withdrawn"


def test_one_click_on_quit_is_enough(open_window, no_saving):
    w = open_window()
    w.move(700, 80)
    w.run(0.1)
    w.app.quit()
    with pytest.raises(tk.TclError):
        w.root.winfo_exists()


def test_the_look_for_updates_comes_to_an_end(open_window, no_saving, monkeypatch):
    """"Looking…" stayed for good, with a button that couldn't be pressed."""
    monkeypatch.setattr(gui.appupdate, "newest", lambda: None)
    w, answers = open_window(), []
    w.app.look_for_update(answers.append)
    w.run(2, until=lambda: answers)
    assert answers == [True]


def test_the_calibration_of_the_knob_counts_too(open_window, no_saving):
    w = open_window(keyboard=True, fw=8, knob_raw=100)
    w.app.calibrate_knob()
    d = w.app._dialog
    for raw in (100, 4000, 2000):
        w.service.status["knob_raw"] = raw
        d.next()
    assert w.service.config.knob_fw[0] == 100 and w.service.config.knob_fw[2] == 4000
    assert not d.win.winfo_exists() and not w.service.calibrating


def test_logging_out_while_the_login_file_is_in_use(open_window, monkeypatch):
    """The window went on showing the account and its playlists."""
    def in_use() -> None:
        raise PermissionError(errno.EACCES, "Access is denied")

    w = open_window(**LOGGED_IN)
    w.app.all_playlists = [{"id": "1", "name": "Mine", "editable": True}]
    monkeypatch.setattr(w.service, "logout", in_use)
    w.app.logout()
    w.run(0.3)
    assert w.service.status["user"] is None and not w.app.all_playlists
    assert "Access is denied" in w.message


@pytest.fixture
def public(monkeypatch):
    """The public edition has a line more, and Spotify's logo."""
    monkeypatch.setattr(gui.brand, "PUBLIC", True)
    here, real = Path(gui.__file__).parent / "assets" / "spotify_logo.png", gui.Image.open
    logo = here if here.exists() else Path(gui.__file__).parents[1] / "tools" / "public" / "spotify_logo.png"
    monkeypatch.setattr(gui.Image, "open", lambda f, *a: real(logo if str(f) == str(here) else f, *a))


# ---- screens of all sizes ----

TITLE_BAR = 31  # px at 100 %; it doesn't follow the window's own scale

LAPTOPS = [Screen(0, 0, 1920, 1080, 1.5), Screen(0, 0, 1920, 1080, 1.75), Screen(0, 0, 1366, 768, 1.25),
           Screen(0, 0, 1366, 768, 1.0), Screen(0, 0, 2560, 1440, 2.0), Screen(0, 0, 3840, 2160, 3.0),
           Screen(0, 0, 1920, 1080, 1.0), Screen(0, 0, 1920, 1080, 1.25)]


def fits(w: Window, screen: Screen) -> None:
    left, top, right, bottom = screen.area
    title = round(TITLE_BAR * screen.scale)
    height = w.root.winfo_height()
    assert height + title <= bottom - top, f"{height + title - bottom + top} px too high"
    inside = w.app.msg.winfo_rooty() + w.app.msg.winfo_height() - w.root.winfo_rooty()
    assert inside <= height, "the line with the messages is cut off"


@pytest.mark.parametrize("screen", LAPTOPS, ids=lambda s: f"{s.width}x{s.height} at {s.scale:.0%}")
@pytest.mark.parametrize("edition", ["private", "public"])
def test_the_window_fits_the_screen(open_window, desktop, request, screen, edition):
    """On a laptop at 150 % the lowest line was below the screen: all the messages, also "Finish the login in your
    browser". Pressing Connect seemed to do nothing."""
    if edition == "public":
        request.getfixturevalue("public")
    desktop.screens = [screen]
    w = open_window()
    fits(w, screen)
    w.service.status.update(LOGGED_IN)
    w.run(0.3)
    fits(w, screen)


@pytest.mark.parametrize("guide", [False, True])
def test_moved_to_a_smaller_screen_and_back(open_window, desktop, guide):
    """Undocked, or dragged to the laptop's own screen: the lower third was out of reach until a restart."""
    big, small = Screen(0, 0, 2560, 1440), Screen(2560, 0, 1920, 1080, 1.5)
    desktop.screens = [big, small]
    w = open_window(at=(300, 60), **LOGGED_IN)
    if guide:
        w.app.toggle_guide()
    w.run(0.3)
    before = w.root.winfo_width(), w.root.winfo_height()
    for _ in range(2):
        w.move(2700, 40)
        w.run(6, until=lambda: w.root.winfo_height() + 47 <= 1008 and w.app._fitted_for == (small.area, 1.5))
        w.run(1.5)
        fits(w, small)
        w.move(300, 60)
        w.run(6, until=lambda: w.app._fitted_for == (big.area, 1.0))
        w.run(1.5)
        assert (w.root.winfo_width(), w.root.winfo_height()) == before


def test_a_window_that_fits_is_left_alone(open_window, desktop):
    big, other = Screen(0, 0, 2560, 1440), Screen(2560, 0, 2560, 1440)
    desktop.screens = [big, other]
    w = open_window()
    w.run(0.2)
    before = w.root.winfo_width(), w.root.winfo_height()
    w.move(2700, 40)
    w.run(2)
    assert (w.root.winfo_width(), w.root.winfo_height()) == before
    assert ctk.ScalingTracker.widget_scaling == 1


def test_opened_from_the_tray_after_its_monitor_is_gone(open_window, desktop):
    """The taskbar showed the app, but no window was to be seen."""
    desktop.screens = [Screen(0, 0, 2560, 1440), Screen(2560, 0, 1920, 1080)]
    w = open_window(at=(2700, 40))
    w.app.hide()
    w.run(0.1)
    desktop.screens.pop()
    w.app.show()
    w.run(0.4)
    assert desktop.at(w.root.winfo_rootx() + w.root.winfo_width() // 2, w.root.winfo_rooty()) is not None
    left, top, right, bottom = desktop.screens[0].area
    assert left <= w.root.winfo_rootx() and w.root.winfo_rootx() + w.root.winfo_width() <= right
    assert top <= w.root.winfo_rooty() and w.root.winfo_rooty() + w.root.winfo_height() <= bottom


@pytest.mark.windows
def test_the_window_has_its_icon(open_window):
    import ctypes

    w = open_window()
    w.run(0.3)  # customtkinter has set its own by then
    send = ctypes.windll.user32.SendMessageW
    send.argtypes, send.restype = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p], ctypes.c_void_p

    def icons() -> list:  # WM_GETICON: in the title bar, in the taskbar
        return [send(int(w.root.wm_frame(), 16), 0x7F, size, 0) for size in (0, 1)]

    before = icons()
    SET_ICON(w.app)
    w.run(0.8)
    assert all(new and new != old for new, old in zip(icons(), before))


@pytest.mark.windows
@pytest.mark.parametrize("window_moves", [True, False])
def test_drawn_again_when_a_screen_is_switched_on(open_window, desktop, monkeypatch, window_moves):
    """Windows put the window back onto the screen, and the Guide stayed white until it was closed and opened."""
    import ctypes
    from ctypes import wintypes as wt

    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    user32.GetDC.restype, user32.GetDC.argtypes = wt.HDC, [wt.HWND]
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HANDLE]
    gdi32.GetStockObject.restype = wt.HANDLE
    gdi32.GetPixel.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    w = open_window(at=(300, 60))
    w.app._drawer_show("guide", animate=False)
    w.run(2)
    guide = w.app._drawer_pages["guide"].canvas.winfo_id()

    def is_white(paint: bool = False) -> bool:
        dc = user32.GetDC(guide)
        if paint:
            user32.FillRect(dc, wt.RECT(0, 0, 3000, 3000), gdi32.GetStockObject(0))
        color = gdi32.GetPixel(dc, 3, 3)
        user32.ReleaseDC(guide, dc)
        return color == 0xFFFFFF

    assert not is_white()
    assert is_white(paint=True)
    w.run(0.5)
    assert is_white(), "nothing else draws it again"
    if window_moves:
        desktop.screens[0] = Screen(0, 0, 2560, 1400)
    else:
        monkeypatch.setattr(motion, "screens", lambda: (0, 0, 9999, 1440, 9))
    w.run(0.8)
    assert not is_white()


DIALOGS = [gui.KnobCalibration, gui.WhichKeyboard, gui.OldDriver, gui.AppUpdate, gui.KeyboardSoftware]


@pytest.fixture
def no_github(monkeypatch):
    def offline():
        raise OSError("offline")

    monkeypatch.setattr(updater, "newest", offline)
    monkeypatch.setattr(gui.appupdate, "newest", offline)


@pytest.mark.parametrize("main, here", [(1.5, 1.0), (1.25, 1.0), (1.0, 1.5), (1.0, 1.0)])
@pytest.mark.parametrize("dialog", DIALOGS)
def test_nothing_of_a_dialog_is_cut_off(open_window, desktop, no_github, dialog, main, here):
    """A laptop at 150 %, and the window on a monitor at 100 %: Next, Save and Update were outside of the dialogs, which
    can't be made larger."""
    desktop.screens = [Screen(0, 0, 1920, 1080, main), Screen(1920, 0, 2560, 1440, here)]
    w = open_window(at=(2400, 60), keyboard=True, fw=8, knob_raw=100, **LOGGED_IN)
    d = dialog(w.app)
    for _ in range(3):
        w.run(0.8)
        box = d.win.winfo_children()[0]
        margins = 2 * math.floor(20 * here * ctk.ScalingTracker.widget_scaling)
        assert d.win.winfo_rootx() >= 1920, "it is on the other screen"
        assert box.winfo_reqwidth() + margins <= d.win.winfo_width()
        assert box.winfo_reqheight() + margins <= d.win.winfo_height()
    d.close()


@pytest.mark.parametrize("main, here", [(1.5, 1.0), (1.0, 1.5), (2.0, 1.25), (1.0, 1.0)])
def test_nothing_of_the_colour_popup_is_cut_off(open_window, desktop, main, here):
    """It had the size of an empty window: two of the eight colours, and no brightness."""
    desktop.screens = [Screen(0, 0, 1920, 1080, main), Screen(1920, 0, 2560, 1440, here)]
    w = open_window(Config(kind_chosen=True, led_mode="per_key"), at=(2400, 60), keyboard=True, fw=8)
    w.app._go_tab("Lights")
    w.run(0.8)
    w.app._key_clicked(1)
    for _ in range(3):
        w.run(0.6)
        pop = w.app._popup
        assert pop.winfo_width() >= pop.winfo_reqwidth() > 200 * here
        assert pop.winfo_height() >= pop.winfo_reqheight() > 100 * here
    w.app._close_popup()


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0])
def test_tooltips_are_as_large_as_the_rest(open_window, desktop, scale):
    """At 200 % their text was half as large as the window's. They tell what to do when something is wrong."""
    desktop.screens = [Screen(0, 0, 3840, 2160, scale)]
    w = open_window()
    tip = gui.Tooltip(w.app.pill_sp, lambda: "One line")
    tip._show()
    w.run(0.3)
    line = tk.font.Font(font=tip.lbl.cget("font")).metrics("linespace")
    window = w.app.pill_sp.lbl._label
    assert line == pytest.approx(tk.font.Font(font=window.cget("font")).metrics("linespace"), abs=4 * scale)
    tip.hide()


def test_a_long_tooltip_is_wrapped(open_window, desktop):
    desktop.screens = [Screen(0, 0, 3840, 2160, 2.0)]
    w = open_window()
    tip = gui.Tooltip(w.app.pill_sp, lambda: "word " * 60)
    tip._show()
    w.run(0.3)
    assert tip.tip.winfo_width() <= 900
    tip.hide()


def test_a_window_across_two_screens_comes_to_rest(open_window, desktop):
    """Drawn smaller for the one it was more on, it can be more on the other: it must not go back and forth."""
    big, small = Screen(0, 0, 2560, 1440), Screen(2560, 0, 1920, 1080, 1.5)
    desktop.screens = [big, small]
    w = open_window(at=(300, 60), **LOGGED_IN)
    w.move(2560 - 270, 40)
    w.run(8)
    seen = set()
    for _ in range(12):
        w.run(0.5)
        seen.add(w.root.winfo_width())
    assert len(seen) == 1, seen


def test_not_while_it_is_being_dragged(open_window, desktop, monkeypatch):
    big, small = Screen(0, 0, 2560, 1440), Screen(2560, 0, 1920, 1080, 1.5)
    desktop.screens = [big, small]
    w = open_window(at=(300, 60), **LOGGED_IN)
    w.run(2)
    monkeypatch.setattr(gui.motion, "mouse_down", lambda: True)
    w.move(2700, 40)
    w.run(3)
    assert ctk.ScalingTracker.widget_scaling == 1
    monkeypatch.setattr(gui.motion, "mouse_down", lambda: False)
    w.run(3)
    assert ctk.ScalingTracker.widget_scaling < 1


def test_a_dialog_moved_to_another_screen_stays_whole(open_window, desktop, no_github):
    """From a laptop at 150 % to a monitor at 100 %: the dialog shrank, but not the space its text took."""
    desktop.screens = [Screen(0, 0, 1920, 1080, 1.5), Screen(1920, 0, 2560, 1440, 1.0)]
    w = open_window(at=(40, 10), keyboard=True, fw=8, **LOGGED_IN)
    d = gui.KeyboardSoftware(w.app)
    w.run(0.5)
    tk.Wm.wm_geometry(d.win, "+2500+300")
    w.run(2)
    box = d.win.winfo_children()[0]
    assert box.winfo_reqwidth() + 20 <= d.win.winfo_width()
    d.close()


def test_nothing_is_left_of_a_closed_dialog(open_window, desktop):
    """Each one added a handler for every click in the app, for as long as it ran."""
    w = open_window()
    clicks = w.root.tk.call("bind", "all", "<Button-1>")
    for _ in range(3):
        d = gui.WhichKeyboard(w.app)
        w.run(0.2)
        d.close()
    assert w.root.tk.call("bind", "all", "<Button-1>") == clicks


# ---- logging in and out ----

@pytest.fixture
def slow_login(monkeypatch):
    """A login that waits for the browser until told what comes of it."""
    answer: queue.Queue = queue.Queue()

    def login(_service, stop):
        while not stop.is_set():
            try:
                what = answer.get(timeout=0.01)
            except queue.Empty:
                continue
            if isinstance(what, Exception):
                raise what
            return what
        raise LoginStopped("cancelled")

    monkeypatch.setattr(Service, "login", login)
    return answer


CLIENT_ID = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize("text", ["https://developer.spotify.com/dashboard hello", "0123456789abcdef", CLIENT_ID * 3,
                                  "Client ID " + CLIENT_ID, CLIENT_ID + "\N{EN DASH}"])
def test_what_cannot_be_a_client_id_is_refused(open_window, monkeypatch, text):
    """Spotify showed an error page in the browser, and the app waited five minutes for an answer."""
    monkeypatch.setattr(Service, "login", lambda *_a: pytest.fail("it asked Spotify"))
    w = open_window()
    w.app.client_entry.insert(0, text)
    w.app.login()
    assert "32 letters and numbers" in w.message
    assert not w.service.config.client_id


def test_the_window_says_that_it_waits_for_the_browser(open_window, slow_login):
    """It said "Press Connect to log in" for five minutes, and that button cancelled the login."""
    w = open_window(spotify="Not logged in")
    before = w.app.np_title.cget("text")
    w.app.client_entry.insert(0, CLIENT_ID)
    w.press(w.app.client_entry._entry, "<Return>")
    w.run(0.3)
    assert w.app.np_title.cget("text") == "Finish the login in your browser"
    w.app.login()  # the button says Cancel now
    w.run(0.5)
    assert w.app.np_title.cget("text") == before and w.message == "Login cancelled."


def test_why_a_login_failed_stays_to_be_read(open_window, slow_login):
    """The browser is in front then: after 5 seconds the message was gone."""
    w = open_window()
    w.app.client_entry.insert(0, CLIENT_ID)
    w.app.login()
    slow_login.put(SpotifyException(403, -1, "https://api.spotify.com/v1/me: the user may not be registered"))
    w.run(5.6)
    assert "Guide" in w.message and "http" not in w.message
    w.app.say("Something else")
    w.run(5.3)
    assert w.message == ""


@pytest.mark.parametrize("again", [False, True], ids=["logged out", "somebody else logged in"])
def test_playlists_that_arrive_after_logging_out_are_dropped(open_window, monkeypatch, again):
    """The old account's lists filled the menus again, and could be chosen for the next account."""
    first, lists = threading.Event(), [{"id": "1", "name": "OLD ACCOUNT", "editable": True}]
    answers = [lambda: first.wait(5) and lists, lambda: [{"id": "2", "name": "New one", "editable": True}]]
    w = open_window()
    monkeypatch.setattr(w.service, "playlists", lambda: answers.pop(0)())
    monkeypatch.setattr(w.service, "logout", lambda: None)
    w.app.load_playlists(quiet=True)
    w.run(0.2)
    w.app.logout()
    if again:
        w.service.status.update(LOGGED_IN)
        w.run(2, until=lambda: w.app.all_playlists)
    first.set()
    w.run(0.4)
    assert [p["name"] for p in w.app.all_playlists] == (["New one"] if again else [])
    assert not any("OLD" in v for v in w.app.m_play.cget("values"))


@pytest.mark.parametrize("state, says", [("Connected", "NOW PLAYING"), ("Offline", "OFFLINE"),
                                         ("Rate limited", "WAITING FOR SPOTIFY")])
def test_an_old_song_is_not_shown_as_playing_now(open_window, state, says):
    w = open_window(user="Somebody", spotify=state, title="A song", artist="An artist", playing=True)
    w.run(0.3)
    assert w.app.np_kicker.cget("text") == says and w.app.np_title.cget("text") == "A song"


# ---- what moves, and what opens ----

SONG = LOGGED_IN | {"title": "A song", "artist": "An artist", "playing": True}


def test_the_bars_go_on_after_an_error(open_window):
    """One error, and the bars and the tray icon stood still until the app was restarted."""
    w = open_window(**SONG)
    drawn, real = [], w.app._draw_bars

    def draw(levels, playing) -> None:
        drawn.append(levels)
        if len(drawn) in (3, 4):
            raise ValueError("cannot convert float NaN to integer")
        real(levels, playing)

    w.app._draw_bars = draw
    w.run(3, until=lambda: len(drawn) > 10)
    assert [str(e) for e in w.errors] == ["cannot convert float NaN to integer"]  # told once
    w.errors.clear()


@pytest.mark.parametrize("dialog, part", [(gui.KnobCalibration, "_raw"), (gui.KeyboardSoftware, "on_it")])
def test_a_dialog_goes_on_after_an_error(open_window, no_github, dialog, part):
    """During an update, an error there would have left a dialog that can't be closed in front of everything."""
    w = open_window(keyboard=True, fw=8, knob_raw=100, **LOGGED_IN)
    w.app._open(dialog)
    d = w.app._dialog
    calls, real = [], getattr(d, part)

    def once():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("once")
        return real()

    setattr(d, part, once)
    w.run(3, until=lambda: len(calls) > 3)
    w.errors.clear()
    d.close()


def test_the_knob_works_after_closing_the_window_while_calibrating(open_window):
    """The dialog went out of sight with the window, and until it was found again the knob did nothing."""
    w = open_window(keyboard=True, fw=8, knob_raw=100)
    w.app.calibrate_knob()
    w.run(0.3)
    assert w.service.calibrating
    w.app.hide()
    assert not w.service.calibrating and not w.dialogs()


def test_a_calibration_that_does_not_open_leaves_the_knob_alone(open_window, monkeypatch):
    w = open_window(keyboard=True, fw=8, knob_raw=100)
    monkeypatch.setattr(gui, "place_over", lambda *_a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        w.app.calibrate_knob()
    assert not w.service.calibrating


@pytest.fixture
def clicks_wait(monkeypatch):
    """On Windows customtkinter handles waiting clicks while it makes a new window."""
    real = gui.SubWindow.__init__

    def init(self, root) -> None:
        real(self, root)
        self.update()

    monkeypatch.setattr(gui.SubWindow, "__init__", init)


def test_two_clicks_at_once_open_one_dialog(open_window, clicks_wait):
    w = open_window(keyboard=True, fw=8, knob_raw=100)
    for _ in range(2):
        w.root.after(1, w.app.calibrate_knob)
    w.run(0.5)
    assert len(w.dialogs()) == 1
    w.app._dialog.close()
    w.run(0.1)
    assert not w.dialogs()


def test_two_clicks_at_once_open_one_colour_popup(open_window, clicks_wait):
    """The second stayed in front of all windows until the app was quit."""
    w = open_window(Config(kind_chosen=True, led_mode="per_key"), keyboard=True, fw=8)
    w.app._go_tab("Lights")
    w.run(0.2)
    for key in (1, 2):
        w.root.after(1, w.app._key_clicked, key)
    w.run(0.5)
    assert len(w.dialogs()) == 1
    w.app._close_popup()
    w.run(0.5)
    assert not w.dialogs()


def test_nothing_slides_when_windows_has_animations_off(open_window, desktop):
    w = open_window()
    places, heights = set(), set()
    w.app.toggle_guide()
    w.run(0.6, until=lambda: places.add(w.app._drawer.winfo_x()) or len(places) > 2 or not w.app._slide_job)
    assert w.app._slide_job is None and places == {0}
    w.app._toggle_graph()
    for _ in range(40):
        w.run(0.01)
        heights.add(w.app.viz.winfo_height() if w.app.viz.winfo_ismapped() else 0)
    assert len(heights) <= 2, heights


def test_a_thousand_playlists_are_measured_once(open_window, monkeypatch):
    """With more than 500 each new look at the menus froze the window, for seconds with long names."""
    w = open_window(**LOGGED_IN)
    w.app.all_playlists = w.app.edit_playlists = [{"id": str(n), "name": f"My playlist number {n}", "editable": True}
                                                  for n in range(1000)]
    w.app._fill_playlists()
    measured, real = [], ctk.CTkFont.measure
    monkeypatch.setattr(ctk.CTkFont, "measure", lambda f, text: measured.append(text) or real(f, text))
    w.app._fill_playlists()
    assert not measured


def test_a_list_that_does_not_open_is_not_taken_for_open(open_window, monkeypatch):
    """Each move of the window then logged an error."""
    w = open_window()
    monkeypatch.setattr("melopee.controls._List", lambda _field: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        w.app.m_vol.open()
    assert gui.Dropdown._open is None


def test_the_right_click_menu_is_made_once(open_window, monkeypatch):
    w = open_window()
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda *_a: None)
    before = len(w.app.client_entry.winfo_children())
    for _ in range(5):
        w.app._entry_menu(SimpleNamespace(x_root=100, y_root=100))
    assert len(w.app.client_entry.winfo_children()) == before


# ---- the tray ----

class Explorer:
    """Takes tray icons, but at first it is too busy."""

    def __init__(self, refuses: int) -> None:
        self.refuses, self.icons, self.said = refuses, 0, []

    def Shell_NotifyIcon(self, code: str, _data) -> bool:  # noqa: N802
        self.said.append(code)
        if self.refuses:
            self.refuses -= 1
            return False
        if code == "add":
            self.icons += 1
        return self.icons > 0


@pytest.fixture
def explorer(monkeypatch):
    win32 = Explorer(3)

    class Icon:
        visible = False

        def __init__(self, *_a) -> None:
            pass

        def run_detached(self) -> None:
            self.visible = True
            self._show()

        def _show(self) -> None:
            win32.Shell_NotifyIcon("add", None)

        def _update_title(self) -> None:
            win32.Shell_NotifyIcon("change", None)

        def stop(self) -> None:
            pass

    pystray, util = ModuleType("pystray"), ModuleType("pystray._util")
    pystray.Icon, pystray.MenuItem = Icon, lambda *_a, **_kw: None
    pystray.Menu = type("Menu", (), {"SEPARATOR": None, "__init__": lambda *_a: None})
    util.win32 = win32
    monkeypatch.setitem(sys.modules, "pystray", pystray)
    monkeypatch.setitem(sys.modules, "pystray._util", util)
    return win32


def test_a_refused_tray_icon_comes_later(open_window, explorer):
    """Started with Windows, while Explorer was still busy: the app ran without any sign of it."""
    w = open_window()
    w.app.tray = gui.Tray(w.app)
    w.run(9, until=lambda: explorer.icons)
    said = len(explorer.said)
    w.run(2.5)
    assert explorer.icons == 1 and len(explorer.said) == said


def test_an_icon_that_is_refused_for_hours_does_not_fill_the_log(open_window, explorer, caplog):
    explorer.refuses = 1000
    w = open_window()
    w.app.tray = gui.Tray(w.app)
    with caplog.at_level("INFO"):
        w.run(7)
    assert len(explorer.said) >= 4 and len([r for r in caplog.records if "refused" in r.message]) == 1


# ---- without a mouse ----

def around(w: Window, win: tk.Misc) -> list:
    """Every control that Tab comes to, once round."""
    seen: list = []
    keys = win._keys
    for _ in range(80):
        w.press_on("<Tab>")
        if keys.at in seen:
            return seen
        seen.append(keys.at)
    raise AssertionError("no end")


@pytest.mark.parametrize("tab", ["Buttons", "Lights", "Effects", "Display", "Settings"])
def test_tab_comes_to_all_there_is_to_click(open_window, tab):
    """It came to one of 66: the box for the Client ID."""
    w = open_window(keyboard=True, fw=8)
    w.app._go_tab(tab)
    w.root.focus_force()
    w.run(0.3)
    seen = around(w, w.root)
    page = w.app._tabs[tab]
    assert not [c for c in seen if any(f"{c}".startswith(f"{t}.") for t in w.app._tabs.values() if t is not page)]
    kinds = gui.PillButton, gui.Switch, gui.Dropdown, gui.SegmentedButton, gui.RoundButton, ctk.CTkSlider, ctk.CTkButton

    def all_in(widget):
        for c in widget.winfo_children():
            if isinstance(c, kinds) and c.winfo_viewable() and getattr(c, "_enabled", True) and getattr(
                    c, "_state", "normal") != "disabled":
                yield c
            yield from all_in(c)

    assert set(all_in(page)) <= set(seen)
    assert {w.app.client_entry, w.app.btn_login, w.app.guide_btn, w.app.gear_btn, w.app.tabs} <= set(seen)


@pytest.mark.windows
def test_the_percentage_moves_nothing(open_window):
    """Behind the step's name it made the line wrap at some numbers only, and all below it jumped."""
    w = open_window(keyboard=True, fw=8)
    d = gui.KeyboardSoftware(w.app)
    d.job = SimpleNamespace(done=False, step="Backing up what's on the keyboard", share=None, error=None)
    d._say("PLEASE WAIT", "Starting", "Leave the keyboard plugged in. It goes dark for a while.")
    d._buttons("", bar=True)
    d._place()
    sizes = set()
    for n in range(101):
        d.job.share = n / 100
        d._tick()
        d.win.update_idletasks()
        sizes.add((d.box.winfo_reqwidth(), d.box.winfo_reqheight(), d.bar.bar.winfo_width(), d.bar.winfo_y()))
        assert d.bar.number.cget("text") == f"{n}%"
    d.job = None
    assert len(sizes) == 1


@pytest.mark.windows
def test_tab_stays_on_the_page_behind_another_programs_window(open_window, monkeypatch):
    """It came to the controls of all pages, also those out of sight."""
    w = open_window(keyboard=True, fw=8)
    w.app._go_tab("Lights")
    w.root.focus_force()
    w.run(0.3)
    in_front = set(around(w, w.root))
    monkeypatch.setattr(tk.Misc, "winfo_containing", lambda *_a, **_kw: None)
    assert set(around(w, w.root)) == in_front


def tab_to(w: Window, win: tk.Misc, control) -> None:
    for _ in range(80):
        if win._keys.at is control:
            return
        w.press_on("<Tab>")
    raise AssertionError("Tab doesn't come to it")


def test_the_keys_work_the_controls(open_window):
    w = open_window(Config(kind_chosen=True, led_mode="static", led_brightness=50), keyboard=True, fw=8)
    a = w.app
    w.root.focus_force()
    tab_to(w, w.root, a.tabs)
    w.press_on("<Right>")
    assert a._tab_now == "Lights"
    tab_to(w, w.root, a.bright)
    w.press_on("<Right>", "<KeyRelease-Right>")
    assert w.service.config.led_brightness == 55 and Config.load().led_brightness == 55
    w.press_on("<Down>", "<KeyRelease-Down>")
    assert w.service.config.led_brightness == 50
    tab_to(w, w.root, a.m_idle)
    before = a.cfg.idle_minutes
    w.press_on("<space>", "<Down>", "<Return>")
    assert a.cfg.idle_minutes != before and gui.Dropdown._open is None
    tab_to(w, w.root, a.gear_btn)
    w.press_on("<Return>")
    assert a._tab_now == "Settings"
    tab_to(w, w.root, a.sw_tray)
    before = a.cfg.tray_animation
    w.press_on("<space>")
    assert a.cfg.tray_animation != before


def test_a_dialog_without_a_mouse(open_window, no_github):
    w = open_window(Config(kind_chosen=False), keyboard=True, fw=8)
    w.run(2, until=lambda: w.app._dialog is not None)
    d = w.app._dialog
    d.win.focus_force()
    w.run(0.2)
    tab_to(w, d.win, d.tiles[False])
    w.press_on("<Return>")
    assert w.service.config.rgb is False and not w.dialogs()


def test_the_ring_is_gone_with_the_first_click(open_window):
    w = open_window()
    w.root.focus_force()
    w.press_on("<Tab>")
    assert all(p.winfo_ismapped() for p in w.root._keys._ring)
    w.app.np_title._label.event_generate("<Button-1>")
    w.run(0.1)
    assert not any(p.winfo_ismapped() for p in w.root._keys._ring)


def test_writing_in_the_client_id_box_still_works(open_window):
    w = open_window()
    w.root.focus_force()
    tab_to(w, w.root, w.app.client_entry)
    w.press_on("<a>", "<space>", "<b>")
    assert w.app.client_entry.get() == "a b"


def test_the_song_opens_in_spotify_without_a_mouse(open_window, monkeypatch):
    opened = []
    monkeypatch.setattr(gui.App, "_open_spotify", lambda _self, uri, _url: opened.append(uri))
    w = open_window(**LOGGED_IN)
    w.root.focus_force()
    w.run(0.3)
    assert w.app.np_title not in around(w, w.root), "nothing plays"
    w.service.status.update(title="Song", artist="A, B", track_uri="spotify:track:1", artists=[
        ("A", "spotify:artist:a", None), ("B", "spotify:artist:b", None)])
    w.run(1)
    links = [c for c in around(w, w.root) if f"{c}".startswith((f"{w.app.np_title}", f"{w.app.np_artist}."))]
    assert len(links) == 3
    for _ in range(80):
        w.press_on("<Tab>")
        if w.root._keys.at in links:
            w.press_on("<Return>")
    assert set(opened) == {"spotify:track:1", "spotify:artist:a", "spotify:artist:b"}
    w.service.status.update(title="Other", artist="C", artists=[("C", "spotify:artist:c", None)])
    w.run(1)  # the chosen one may be gone
    assert len([c for c in around(w, w.root) if f"{c}".startswith(f"{w.app.np_artist}.")]) == 1


@pytest.mark.parametrize("lost", [True, False])
def test_settings_that_could_not_be_read_are_not_lost_in_silence(open_window, monkeypatch, lost):
    """All settings were back to the start, and nothing said where the old ones are."""
    monkeypatch.setattr(Config, "lost", lost)
    w = open_window()
    w.run(2)
    assert ("config.damaged.json" in w.app.msg.cget("text")) is lost


def test_a_click_on_the_tabs_beside_the_window_turns_the_page(open_window):
    w = open_window()
    w.app._drawer_show("guide", animate=False)
    w.run(0.4)
    seg = w.app._drawer_seg
    for i, name in [(1, "changes"), (0, "guide")]:
        left, right = seg._edges[i]
        x = round((left + right) / 2)
        seg._cv.event_generate("<ButtonPress-1>", x=x, y=10)
        seg._cv.event_generate("<ButtonRelease-1>", x=x, y=10)
        w.run(0.6)
        assert w.app._drawer_page_name == name
        assert [n for n, page in w.app._drawer_pages.items() if page.winfo_viewable()] == [name]
    assert not w.errors


def test_the_guide_can_be_read_without_a_mouse(open_window):
    w = open_window()
    a = w.app
    w.root.focus_force()
    w.press_on("<Next>")  # it isn't open yet: nothing happens
    a._drawer_show("guide", animate=False)
    w.run(0.4)
    page = a._drawer_pages["guide"]
    w.press_on("<Next>")
    w.run(1)
    first = page.canvas.canvasy(0)
    assert page.canvas.winfo_height() * 0.7 < first < page.canvas.winfo_height()
    w.press_on(*["<Next>"] * 30)
    w.run(1)
    assert page.canvas.yview()[1] == 1
    w.press_on(*["<Prior>"] * 40)
    w.run(1)
    assert page.canvas.canvasy(0) == 0


@pytest.mark.parametrize("what", ["dialog", "popup"])
def test_a_new_window_keeps_the_keyboard(open_window, no_github, monkeypatch, what):
    """On Windows customtkinter gave the focus back to the main window: Esc closed the Guide behind the dialog."""
    import customtkinter.windows.ctk_toplevel as toplevel

    class Windows:
        platform = "win32"

        def __getattr__(self, name):
            return getattr(sys, name)

    monkeypatch.setattr(toplevel, "sys", Windows())
    w = open_window()
    w.app._go_tab("Lights")
    w.root.focus_force()
    w.run(0.3)
    if what == "popup":
        w.app._key_clicked(0)
        new = w.app._popup
    else:
        w.app.keyboard_software()
        new = w.app._dialog.win
        show = new.deiconify

        def with_the_focus() -> None:  # as Tk does on Windows
            show()
            w.root.update_idletasks()
            tk.Misc.focus_force(new)
        new.deiconify = with_the_focus
    w.run(0.6)
    w.press_on("<Escape>")
    w.run(0.5)
    assert not new.winfo_exists()


def test_the_wheel_beside_an_open_list_closes_it(open_window):
    w = open_window()
    w.app.m_vol.open()
    w.run(0.3)
    assert gui.Dropdown._open is not None
    w.app.np_title._label.event_generate("<MouseWheel>", delta=-120)
    w.run(0.3)
    assert gui.Dropdown._open is None
