"""What happens between the keyboard and Spotify: key presses, polls, trouble with the connection, sleep.

Nothing really waits: the service runs on a clock that is moved along, see fakes.Clock."""

import logging
import socket
import threading
import time

import pytest
import requests
from fakes import SONG, Clock, ClockEvent, ClockQueue
from spotipy.exceptions import SpotifyException

from melopee import brand, mediakeys, power, spotify_client, spotify_window
from melopee import service as service_module
from melopee.config import Config
from melopee.service import Service
from melopee.spotify_client import SpotifyClient

NEXT, PAUSE, PLAY = "POST /v1/me/player/next", "PUT /v1/me/player/pause", "PUT /v1/me/player/play"
PLAYER, ME, LIKED = "GET /v1/me/player", "GET /v1/me", "GET /v1/me/library/contains"
LIKE, ADD, TOKEN = "PUT /v1/me/library", "POST /v1/playlists/mine/items", "POST /api/token"
NO_ANSWER = requests.ReadTimeout("no answer")
NO_NETWORK = requests.ConnectTimeout("no connection")


class SpotifyHere:
    """Spotify's program on this PC. It is told what to do by Spotify's servers and by media keys, and its window
    shows what it plays."""

    def __init__(self, spotify, keys: list[str]) -> None:
        self.spotify, self.keys = spotify, keys
        self.song, self.playing, self.is_open = 1, True, True
        spotify.done = self.do
        self._show()

    def do(self, what: str) -> None:
        if what in ("next", "previous"):
            self.song += 1 if what == "next" else -1
        self.playing = what != "pause"
        self._show()

    def media_key(self, action: str) -> bool:
        self.keys.append(action)
        self.do(("pause" if self.playing else "play") if action == "pause" else action)
        return True

    def _show(self) -> None:
        song = SONG | {"id": f"s{self.song}", "uri": f"spotify:track:s{self.song}", "name": f"Song {self.song}"}
        self.spotify.player = (self.spotify.player or {}) | {
            "is_playing": self.playing, "item": song, "device": {"name": socket.gethostname(), "type": "Computer"}}

    def title(self) -> str | None:
        if not self.is_open:
            return None
        return f"Band - Song {self.song}" if self.playing else "Spotify Premium"


class FakeSpectrum:
    available = True

    def __init__(self) -> None:
        self.wanted: dict[str, bool] = {}

    def want(self, user: str, on: bool) -> None:
        self.wanted[user] = on

    def get(self) -> list[float]:
        return [0.5] * 32


class Simulated(Service):
    clock: Clock

    def press(self, *keys: str, at: float = 0.0) -> None:
        for key in keys:
            self.clock.at(at, lambda key=key: self._pressed(key))

    def run(self, seconds: float) -> None:
        """The Spotify thread at work for so long."""
        self.clock.at(seconds, self._stop.set)
        self._worker_loop()
        self._stop.clear()

    def run_keyboard(self, seconds: float) -> None:
        self.clock.at(seconds, self._stop.set)
        self._keyboard_loop()
        self._stop.clear()


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clock = Clock()
    for module in (service_module, spotify_client):
        monkeypatch.setattr(module, "time", clock)
    return clock


@pytest.fixture
def here(spotify, media_keys, monkeypatch) -> SpotifyHere:
    """Music plays on this PC."""
    program = SpotifyHere(spotify, media_keys)
    monkeypatch.setattr(mediakeys, "press", program.media_key)
    monkeypatch.setattr(spotify_window, "read_title", program.title)
    return program


def log_in(service: Service, spotify, expired: bool = False) -> SpotifyClient:
    client = service.client()
    spotify.scope = client.auth.scope
    client.auth.cache_handler.save_token_to_cache(
        spotify.token() | {"scope": spotify.scope, "expires_at": 0 if expired else int(time.time()) + 3600})
    return client


@pytest.fixture
def service(spotify, keyboard, clock) -> Simulated:
    """Logged in, with the keyboard connected."""
    s = Simulated(Config(client_id="id", add_playlist_id="mine"))
    s.clock = keyboard.clock = clock
    s._stop, s._actions, s.spectrum = ClockEvent(clock), ClockQueue(clock), FakeSpectrum()
    log_in(s, spotify)
    assert s.kb.open()
    s.kb.read_events()
    return s


def takes(clock: Clock, seconds: float, *calls: str):
    """How long the answers to these calls take (to all, if none is named)."""
    return lambda call: clock.sleep(seconds) if not calls or call in calls else None


def error(status: int, reason: str = "", message: str = "no"):
    return status, {"error": {"status": status, "message": message, "reason": reason}}


# ---- an answer that got lost ----

LOST = [NO_ANSWER, requests.ConnectionError("Connection aborted.", ConnectionResetError(10054, "reset")), 502, 504]


@pytest.mark.parametrize("answer", LOST)
@pytest.mark.parametrize("key, call, song, playing", [("next", NEXT, 2, True), ("pause", PAUSE, 1, False)])
def test_a_command_is_not_done_twice(service, spotify, here, media_keys, answer, key, call, song, playing):
    """Spotify had done it, but the app pressed the media key as well: two songs further, or paused and at once on again."""
    service.run(1)
    spotify.lost[call] = answer
    service.press(key)
    service.run(5)
    assert (here.song, here.playing, media_keys) == (song, playing, [])


@pytest.mark.parametrize("answer", LOST)
@pytest.mark.parametrize("key, call, song, playing", [("next", NEXT, 2, True), ("pause", PAUSE, 1, False)])
def test_the_media_key_does_what_spotify_did_not(service, spotify, here, media_keys, answer, key, call, song, playing):
    """The same trouble, but this time nothing happened: the window still shows the song playing."""
    service.run(1)
    spotify.answers[call] = lambda sent: answer
    service.press(key)
    service.run(5)
    assert (here.song, here.playing, media_keys) == (song, playing, [key])


def test_music_that_is_paused_here_goes_on(service, spotify, here, media_keys):
    here.do("pause")
    service.run(1)
    spotify.answers[PLAY] = lambda sent: 503
    service.press("pause")
    service.run(5)
    assert here.playing and media_keys == ["pause"]


def test_music_elsewhere_can_not_be_looked_at(service, spotify, keyboard, media_keys):
    """On a phone: whether it was done can't be seen here, so nothing is pressed. The next press goes to Windows."""
    service.run(1)
    spotify.lost[NEXT] = NO_ANSWER
    service.press("next")
    service.run(1.5)
    assert media_keys == [] and keyboard.popups[-1] == "No connection"
    service.press("next")
    service.run(0.2)
    assert media_keys == ["next"]


@pytest.mark.parametrize("answer", [
    NO_NETWORK, requests.exceptions.SSLError(), error(403, "PREMIUM_REQUIRED"), error(429)])
def test_what_was_certainly_not_done_goes_to_windows(service, spotify, here, media_keys, answer):
    service.run(1)
    spotify.answers[NEXT] = lambda sent: answer
    service.press("next")
    service.run(3)
    assert here.song == 2 and media_keys == ["next"]


@pytest.mark.parametrize("hanging", [PAUSE, PLAYER, ME])
def test_paused_with_the_mouse_when_the_key_did_nothing(service, spotify, clock, here, media_keys, hanging):
    """The media key that was pressed for it 8 s later started the music again."""
    service.run(1)
    service.client()._user_name = None  # so that it asks for the name again
    here.is_open = hanging != PLAYER  # it asks what is playing when the window doesn't tell
    service.run(0.1)
    spotify.answers[hanging] = lambda sent: clock.sleep(8) or NO_ANSWER
    service.press("pause")
    clock.at(3, lambda: (setattr(here, "is_open", True), here.do("pause")))
    service.run(12)
    assert not here.playing and media_keys == []


def test_the_song_ends_while_pause_hangs(service, spotify, clock, here, media_keys):
    """Another title, but the music still plays: the pause is still to be done."""
    service.run(1)
    spotify.answers[PAUSE] = lambda sent: clock.sleep(4) or NO_NETWORK
    service.press("pause")
    clock.at(2, lambda: here.do("next"))
    service.run(6)
    assert (here.song, here.playing, media_keys) == (2, False, ["pause"])


def test_the_song_ends_while_next_hangs(service, spotify, clock, here, media_keys):
    service.run(1)
    spotify.answers[NEXT] = lambda sent: clock.sleep(4) or NO_NETWORK
    service.press("next")
    clock.at(2, lambda: here.do("next"))
    service.run(6)
    assert (here.song, media_keys) == (2, [])


# ---- a slow network ----

def hangs(spotify, clock, seconds: float = 8.0, times: float = float("inf"), answer=NO_ANSWER) -> None:
    """The network takes what is sent and brings nothing back."""
    left = [times]

    def answer_(call: str) -> None:
        if left[0] > 0:
            left[0] -= 1
            clock.sleep(seconds)
            raise answer

    spotify.on_the_way = answer_


@pytest.mark.parametrize("seconds, answer", [(4, NO_NETWORK), (8, NO_ANSWER)])
def test_a_key_pressed_again_because_nothing_happens(service, spotify, clock, here, seconds, answer):
    """Next, five times in three seconds. The songs then jumped one by one for the next 40 s."""
    service.run(1)
    hangs(spotify, clock, seconds, answer=answer)
    for k in range(5):
        service.press("next", at=0.1 + k * 0.7)
    service.run(60)
    assert here.song == 2


@pytest.mark.parametrize("again", [1.5, 3.9, 7.5])
@pytest.mark.parametrize("seconds, answer", [(4, NO_NETWORK), (8, NO_ANSWER)])
def test_pause_pressed_twice_because_nothing_happens(service, spotify, clock, here, seconds, answer, again):
    """It paused after 8 s and went on again after 16."""
    service.run(1)
    hangs(spotify, clock, seconds, answer=answer)
    service.press("pause", at=0.1)
    service.press("pause", at=min(again, seconds - 0.1))
    service.run(30)
    assert not here.playing


@pytest.mark.parametrize("seconds, answer", [(4, NO_NETWORK), (8, NO_ANSWER)])
def test_pause_pressed_twice_while_a_poll_hangs(service, spotify, clock, here, seconds, answer):
    service.run(1)
    hangs(spotify, clock, seconds, answer=answer)
    service._next_poll = 0.0
    service.press("pause", at=seconds - 2)
    service.press("pause", at=seconds - 1)
    service.run(30)
    assert not here.playing


def test_only_the_first_answer_takes_long(service, spotify, clock, here):
    service.run(1)
    hangs(spotify, clock, times=1)
    for k in range(4):
        service.press("next", at=0.1 + k * 0.7)
    service.run(30)
    assert here.song == 2


def test_other_keys_pressed_meanwhile_still_count(service, spotify, clock, here, media_keys):
    service.run(1)
    hangs(spotify, clock, 4, answer=NO_NETWORK)
    service.press("next", at=0.1)
    service.press("pause", at=2)
    service.run(10)
    assert media_keys == ["next", "pause"]


def test_five_quick_presses_are_five_songs(service, spotify, clock, here, media_keys):
    service.run(1)
    spotify.on_the_way = takes(clock, 0.15)
    for k in range(5):
        service.press("next", at=0.1 + k * 0.1)
    service.run(5)
    assert here.song == 6 and media_keys == []


def test_a_slow_connection_is_not_a_dead_one(service, spotify, clock, here, media_keys):
    service.run(1)
    spotify.on_the_way = takes(clock, 1.2)
    service.press("next", at=0.1)
    service.press("next", at=0.4)
    service.press("next", at=0.7)
    service.run(10)
    assert here.song == 4 and media_keys == []


def test_after_a_failed_press_the_next_one_goes_straight_to_windows(service, spotify, clock, here, media_keys):
    """It waited for its own 8 s first."""
    service.run(1)
    spotify.answers[NEXT] = lambda sent: clock.sleep(4) or NO_NETWORK
    service.press("next", at=0.1)
    service.run(4.3)
    service.press("next", at=0.1)
    service.run(0.5)
    assert media_keys == ["next", "next"] and spotify.count(NEXT) == 1


def test_a_late_like_is_not_for_the_next_song(service, spotify, clock, here, keyboard):
    """Pressed near the end of a song while a poll was waiting for its answer: the next one was liked."""
    service.run(1)
    hangs(spotify, clock, 8, times=1)
    service._next_poll = 0.0
    service.press("like", at=1)
    clock.at(2, lambda: here.do("next"))
    service.run(20)
    assert spotify.liked == set() and "No connection" in keyboard.popups and "Liked" not in keyboard.popups


def test_a_like_that_waited_a_little_counts(service, spotify, clock, here, keyboard):
    service.run(1)
    spotify.on_the_way = takes(clock, 1.5, PLAYER)
    service._next_poll = 0.0
    service.press("like", at=0.2)
    service.run(20)
    assert spotify.liked == {"spotify:track:s1"} and keyboard.popups == ["Liked"]


# ---- how often Spotify is asked ----

@pytest.mark.parametrize("version", [0, 3, 8, None])
@pytest.mark.parametrize("music_here, most", [(True, 4), (False, 13)])
def test_polls_are_rare_while_a_song_plays(service, spotify, here, version, music_here, most):
    """Once a second, all day, with the original firmware or without a keyboard: Spotify then blocked the app for hours."""
    here.is_open = music_here
    if version is None:
        service.kb.close()
    service.kb.fw_version = version or 0
    service.run(60)
    assert 2 <= spotify.count(PLAYER) <= most


@pytest.mark.parametrize("quiet_for", [0, 3600])
def test_a_failed_poll_is_repeated_soon(service, spotify, clock, here, quiet_for):
    """The PC wakes up and the Wi-Fi needs a moment. "Next try in 2 s" said the log, but it came 20 to 60 s later."""
    if quiet_for:
        here.do("pause")
    service.run(1)
    service._active_at -= quiet_for
    asked = []
    spotify.on_the_way = lambda call: asked.append(clock.now)
    spotify.answers[PLAYER] = lambda sent: NO_NETWORK if len(asked) == 1 else (200, spotify.player)
    service._next_poll = 0.0
    service.run(4)
    assert len(asked) == 2 and 2 <= asked[1] - asked[0] < 2.6
    assert service.status["spotify"] == "Connected"


@pytest.mark.parametrize("key", ["none", "like", "playlist", "next", "knob"])
def test_keys_pressed_offline_do_not_make_it_longer(service, spotify, clock, here, key):
    """Each press that failed doubled the wait: after six likes the song display stood still for another minute."""
    service.config.volume_mode = "spotify"
    service.run(1)
    back, polls, poll = clock.now + 20, [], service._poll
    service._poll = lambda: (polls.append(clock.now), poll())

    def on_the_way(call: str) -> None:
        if clock.now < back:
            raise NO_NETWORK

    spotify.on_the_way = on_the_way
    service._next_poll = 0.0
    for at in range(1, 19, 2):
        if key == "knob":
            clock.at(at, lambda at=at: turn(service, 30 + at))
        elif key != "none":
            service.press(key, at=at)
    service.run(60)
    assert next(t for t in polls if t >= back) - back < 14
    assert len([t for t in polls if t < back]) <= 5, "and it isn't asked more often either"
    assert service.status["spotify"] == "Connected"


@pytest.mark.parametrize("key", ["like", "playlist"])
def test_after_a_key_that_failed_the_next_goes_to_windows_at_once(service, spotify, clock, here, media_keys, key):
    """The Like key has just found out that there is no network: Next doesn't have to wait for the same answer."""
    service.run(1)
    hangs(spotify, clock, 4, answer=NO_NETWORK)
    service.press(key, at=0.1)
    service.press("next", at=4.3)
    service.run(4.5)
    assert service.status["spotify"] == "Offline"
    assert media_keys == ["next"] and NEXT not in spotify.calls


def test_waking_up_starts_with_short_waits(service, spotify, clock, here):
    """The evening's failed tries counted: in the morning the first miss was followed by a minute without the song."""
    service.run(1)
    spotify.answers[PLAYER] = lambda sent: NO_NETWORK
    service._next_poll = 0.0
    service.run(120)
    service.power_event("sleep")
    service.power_event("resume")
    asked = []
    spotify.on_the_way = lambda call: asked.append(clock.now)
    service._next_poll = 0.0
    service.run(4)
    assert len(asked) == 2


def test_a_new_song_during_the_pause_is_not_missed(service, spotify, clock, here, keyboard):
    service.run(1)
    service._net_until = clock.now + 2
    clock.at(0.5, lambda: here.do("next"))
    service.run(3)
    assert keyboard.shows == ("Band", "Song 2")


@pytest.mark.parametrize("asked_for, seconds", [("68167", 68167), ("30", 30), ("1", 5), ("tomorrow", 30), (None, 30)])
def test_spotify_says_how_long_to_wait(service, spotify, here, asked_for, seconds):
    """Its blocks can last 19 hours. The app asked again every hour, which may make them longer."""
    headers = {"Retry-After": asked_for} if asked_for else {}
    spotify.answers[PLAYER] = lambda sent: (429, ({"error": {"status": 429, "message": "busy"}}, headers))
    service.run(1)
    assert service.paused_for() == pytest.approx(seconds, abs=1.5)
    assert service.status["spotify"] == "Rate limited"


def test_nothing_is_asked_while_spotify_is_busy(service, spotify, clock, here, media_keys, keyboard):
    service.run(1)
    service._backoff_until = clock.now + 3600
    asked = len(spotify.calls)
    service.press("next", at=10)
    service.press("like", at=20)
    service.run(600)
    assert len(spotify.calls) == asked
    assert media_keys == ["next"] and keyboard.popups[-1] == "Spotify busy"


@pytest.mark.parametrize("pause", ["_net_until", "_backoff_until"])
def test_pausing_while_spotify_can_not_be_asked(service, clock, here, pause):
    """The song counted as playing until Spotify answered again: the keyboard never went to rest."""
    service.run(1)
    setattr(service, pause, clock.now + 3600)
    clock.at(5, lambda: here.do("pause"))
    service.run(10)
    assert service.status["playing"] is False
    clock.at(5, lambda: here.do("play"))
    service.run(10)
    assert service.status["playing"] is True


def test_closing_spotify_while_it_can_not_be_asked(service, clock, here):
    service.run(1)
    service._net_until = clock.now + 3600
    clock.at(5, lambda: setattr(here, "is_open", False))
    service.run(10)
    assert service.status["playing"] is False


def test_music_on_the_phone_goes_on_when_spotify_is_opened_here(service, clock, here):
    here.is_open = False
    service.run(1)
    here.playing = False  # what the window will show: nothing plays on this PC
    service._net_until = clock.now + 3600
    clock.at(5, lambda: setattr(here, "is_open", True))
    service.run(10)
    assert service.status["playing"] is True


def test_no_polls_while_the_pc_sleeps(service, spotify, here):
    service.run(1)
    service.power_event("sleep")
    asked = len(spotify.calls)
    service.run(300)
    assert len(spotify.calls) == asked
    service.power_event("resume")
    service.run(1)
    assert len(spotify.calls) > asked


# ---- when Spotify refuses for long ----

@pytest.mark.parametrize("status, says", [(403, "Refused"), (503, "Offline")])
def test_a_lasting_refusal_shows(service, spotify, here, keyboard, status, says):
    """The window said Connected and showed the old song as playing, for days."""
    service.run(1)
    assert keyboard.shows == ("Band", "Song 1")
    spotify.answers[PLAYER] = lambda sent: error(status)
    service._next_poll = 0.0
    service.run(1)  # once is nothing
    assert service.status["user"] == "Me" and keyboard.shows == ("Band", "Song 1")
    service.run(90)
    assert (service.status["spotify"], service.status["user"], service.status["title"]) == (says, None, "")
    assert service.status["playing"] is False and keyboard.shows == (" ", " ")
    del spotify.answers[PLAYER]
    service.run(60)
    assert (service.status["spotify"], service.status["user"], service.status["title"]) == ("Connected", "Me", "Song 1")
    assert keyboard.shows == ("Band", "Song 1")


# ---- logging in and out ----

def test_connecting_after_logging_out_asks_for_the_account(service, monkeypatch):
    """The browser remembers the account and would take the same one again."""
    asked = []
    monkeypatch.setattr(SpotifyClient, "login", lambda self, stop=None, ask_who=False: asked.append(ask_who) or "Me")
    service.login()
    service.logout()
    service.login()
    service.login()
    assert asked == [False, True, False]


def test_a_login_that_failed_after_logging_out_still_asks_next_time(service, monkeypatch):
    asked = []

    def login(self, stop=None, ask_who=False):
        asked.append(ask_who)
        raise OSError("Port 8888 is in use by another program")

    monkeypatch.setattr(SpotifyClient, "login", login)
    service.logout()
    for _ in range(2):
        with pytest.raises(OSError):
            service.login()
    assert asked == [True, True]


def test_a_login_that_spotify_ended_says_so(service, spotify, here, keyboard):
    """It does that after six months. "Not logged in" looked like a fault of the app."""
    log_in(service, spotify, expired=True)
    spotify.refresh_tokens.clear()
    service.run(20)
    assert (service.status["spotify"], service.status["user"]) == ("Login expired", None)
    assert keyboard.shows == ("Log in via the app", brand.NAME)
    log_in(service, spotify)
    service.client().expired = False  # as login() does
    service._next_poll = 0.0
    service.run(1)
    assert service.status["spotify"] == "Connected"


@pytest.mark.parametrize("call", [ME, PLAYER, LIKED])
def test_an_answer_after_logging_out_does_not_count(service, spotify, here, keyboard, call):
    """Logged out while a poll waited for its answer: the song came back."""
    service.config.like_light = True
    seen: list[dict] = []
    service.status = Watched(service.status, seen)

    def log_out(called: str) -> None:
        if called == call and not service.client().closed:
            service.logout()
            seen[:] = [dict(service.status)]

    spotify.on_the_way = log_out
    service.run(1)
    assert spotify.count(call) == 1
    nobody = {"user": None, "title": "", "liked": None}
    assert all(s[k] in (seen[0][k], empty) for s in seen for k, empty in nobody.items())
    assert service.status["spotify"] == "Not logged in" and nobody.items() <= service.status.items()


class Watched(dict):
    """The status, with every state it was in."""

    def __init__(self, status: dict, seen: list[dict]) -> None:
        super().__init__(status, liked=None)
        self._seen = seen

    def update(self, *args, **kw) -> None:
        super().update(*args, **kw)
        self._seen.append(dict(self))

    def __setitem__(self, key, value) -> None:
        super().__setitem__(key, value)
        self._seen.append(dict(self))


# ---- the other keys ----

@pytest.mark.parametrize("item", [
    {"type": "episode", "id": "e", "uri": "spotify:episode:e", "name": "One", "show": {"name": "Talk"}, "duration_ms": 1},
    {"type": "track", "id": None, "uri": "spotify:local:x", "name": "Mine", "artists": [{"name": "Me"}], "duration_ms": 1}])
@pytest.mark.parametrize("key", ["like", "playlist"])
def test_podcasts_and_own_files_can_not_be_saved(service, spotify, keyboard, item, key):
    """The keyboard shows its name, but said "Nothing playing"."""
    spotify.player = spotify.player | {"item": item}
    service.press(key)
    service.run(1)
    assert keyboard.popups == ["Songs only"]
    assert not {c for c in spotify.calls if not c.startswith("GET")}


@pytest.mark.parametrize("key", ["like", "playlist"])
def test_nothing_is_playing(service, spotify, keyboard, key):
    spotify.player = None
    service.press(key)
    service.run(1)
    assert keyboard.popups == ["Nothing playing"]


def test_the_playlist_key_twice_adds_the_song_once(service, spotify, here, keyboard):
    """The first answer took a moment, and Spotify adds a song as often as it is told to."""
    service.press("playlist", at=0.1)
    service.press("playlist", at=0.4)
    service.run(2)
    assert spotify.count(ADD) == 1 and keyboard.popups == ["Added to playlist"] * 2
    here.do("next")
    service.press("playlist")
    service.run(2)
    assert spotify.count(ADD) == 2
    service.press("playlist", at=30)  # much later it is meant
    service.run(31)
    assert spotify.count(ADD) == 3


def test_a_song_that_was_not_added_can_be_added_again(service, spotify, here, keyboard):
    spotify.answers[ADD] = lambda sent: error(500)
    service.press("playlist")
    service.run(1)
    del spotify.answers[ADD]
    service.press("playlist")
    service.run(1)
    assert keyboard.popups == ["Spotify error", "Added to playlist"] and spotify.count(ADD) == 2


def test_like_twice_quickly_takes_it_back(service, spotify, clock, here, keyboard):
    """The time between the presses counts, not how long the answers take."""
    spotify.on_the_way = takes(clock, 0.7)
    service.press("like", at=0.1)
    service.press("like", at=0.4)
    service.run(10)
    assert spotify.liked == set() and keyboard.popups == ["Liked", "Unliked"]


# ---- the volume knob ----

def test_the_knob_for_spotifys_volume(service, spotify, clock, keyboard, here):
    service.config.volume_mode = "spotify"
    for k in range(40):
        clock.at(0.1 + k * 0.01, lambda k=k: turn(service, 50 + k))
    service.run(5)
    sent = [int(b["volume_percent"]) for c, b in zip(spotify.calls, spotify.bodies) if c == "PUT /v1/me/player/volume"]
    assert sent[-1] == 89 and len(sent) <= 4


def turn(service: Service, value: int) -> None:
    """What the keyboard's thread does with a step of the knob."""
    with service._volume_lock:
        first = service._pending_volume is None
        service._pending_volume = value
    if first:
        service._actions.put(("volume", service_module.time.monotonic()))


# ---- the keyboard's thread ----

def test_a_song_in_cyrillic_after_plugging_in_again(service, spotify, keyboard, here, monkeypatch):
    """The song was sent in the moment before the keyboard had said which letters it can show, and stayed in Latin."""
    here.song = "Песня"
    here._show()
    service.run(1)
    service.run_keyboard(1)
    assert keyboard.shows[1] == "Song Песня"
    service.kb.close()
    keyboard.got.clear()
    read = service.kb.read_events
    monkeypatch.setattr(service.kb, "read_events", lambda ms: (service._run(service._show_again), read(ms))[1])
    service.run_keyboard(1)
    titles = keyboard.commands("3")
    assert "Песня" not in titles[0] and titles[-1] == "Song Песня"


@pytest.mark.parametrize("gone", ["unplugged", "lent"])
def test_nothing_listens_to_the_sound_for_lights_that_are_gone(service, keyboard, here, gone):
    service.config.led_mode = "music"
    service.run(1)
    service.run_keyboard(1)
    assert service.spectrum.wanted["lights"] is True
    if gone == "unplugged":
        keyboard.unplug()
    else:
        service._lent.set()
    service.run_keyboard(5)
    assert service.spectrum.wanted["lights"] is False


# ---- sleep ----

@pytest.mark.parametrize("wakes", ["resume_user", "display_on"])
def test_the_keyboard_stays_dark_while_windows_works_at_night(service, keyboard, wakes):
    """Windows wakes up by itself for its updates and leaves the monitor off, but the keyboard lit up."""
    for event in ("display_off", "sleep", "resume"):
        service.power_event(event)
    assert service._dark
    service.power_event(wakes)
    assert not service._dark


def test_the_keyboard_lights_up_with_the_pc(service):
    for event in ("sleep", "resume"):
        service.power_event(event)
    assert not service._dark


def test_a_night_of_sleep_is_no_stuck_thread(service, clock, caplog):
    """The log said that both threads had been stuck for 28800 s."""
    service._beats = {"keyboard": clock.now, "spotify": clock.now}

    def wake() -> None:
        clock.now += 8 * 3600
        clock.at(1, lambda: service._beats.update(keyboard=clock.now, spotify=clock.now))

    clock.at(7, wake)
    clock.at(15, service._stop.set)
    with caplog.at_level(logging.ERROR):
        service._watchdog_loop()
    assert not caplog.records


def test_a_stuck_thread_is_reported_once(service, clock, caplog):
    service._beats = {"keyboard": clock.now, "spotify": clock.now}
    for k in range(100):
        clock.at(k, lambda: service._beats.update(spotify=clock.now))
    clock.at(90, service._stop.set)
    with caplog.at_level(logging.ERROR):
        service._watchdog_loop()
    assert len(caplog.records) == 1 and "Thread keyboard stuck" in caplog.text


# ---- all of it, with its own threads and in real time ----

@pytest.fixture
def running(spotify, keyboard, here, monkeypatch):
    class NoPower:
        def __init__(self, on_event) -> None:
            pass

        def start(self) -> None:
            pass

        stop = start

    monkeypatch.setattr(power, "PowerWatcher", NoPower)
    s = Service(Config(client_id="id"))
    s.spectrum = FakeSpectrum()
    log_in(s, spotify)
    s.start()
    wait_for(lambda: keyboard.shows == ("Band", "Song 1"))
    yield s
    s.stop()


def wait_for(what, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it doesn't happen"
        time.sleep(0.01)


def test_a_key_press(running, keyboard, here):
    keyboard.tap("next")
    wait_for(lambda: keyboard.shows == ("Band", "Song 2"))
    keyboard.tap("pause")
    wait_for(lambda: not here.playing)


def test_unplugged_and_plugged_in_again(running, keyboard, here):
    keyboard.unplug()
    wait_for(lambda: not running.status["keyboard"])
    keyboard.got.clear()
    keyboard.plug_in()
    wait_for(lambda: keyboard.shows == ("Band", "Song 1"))


def test_the_updater_borrows_the_keyboard(running, keyboard):
    assert running.lend_keyboard()
    assert not keyboard.is_open
    running.take_keyboard_back()
    wait_for(lambda: keyboard.is_open and running.status["keyboard"])


def test_an_error_in_a_thread_is_not_its_end(running, keyboard, here, monkeypatch, caplog):
    broken = threading.Event()

    def fail() -> None:
        monkeypatch.undo()
        broken.set()
        raise RuntimeError("boom")

    monkeypatch.setattr(running, "_sync_rest", fail)
    wait_for(broken.is_set)
    monkeypatch.setattr(spotify_window, "read_title", here.title)
    monkeypatch.setattr(mediakeys, "press", here.media_key)
    monkeypatch.setattr(requests.Session, "get_adapter", lambda self, url: here.spotify)
    keyboard.tap("next")
    wait_for(lambda: here.song == 2)
    assert "restarting it" in caplog.text


def test_closing_the_app_leaves_the_keyboard_in_order(running, keyboard):
    running.stop()
    assert keyboard.commands("Q") and not keyboard.is_open
    assert keyboard.got[-1][:1] == b"Q"


def test_a_spotify_error_has_a_status():
    """The service sorts them by it."""
    assert SpotifyException(403, -1, "no").http_status == 403


# ---- found while it was tried on Windows ----

@pytest.mark.parametrize("why", ["asked too often", "offline"])
def test_logging_out_while_spotify_can_not_be_asked(service, spotify, clock, here, keyboard, why):
    """The keyboard went on showing the song until Spotify could be asked again, after up to a day."""
    service.run(1)
    if why == "offline":
        hangs(spotify, clock, 0.1, answer=NO_NETWORK)
        service._next_poll = 0
        service.run(100)
    else:
        service._backoff_until = clock.now + 3600
    assert service.paused_for() and keyboard.shows[1]
    service.logout()
    service.run(3)
    assert service.status["user"] is None and service.status["spotify"] == "Not logged in"
    assert service.status["title"] == ""


def test_logging_out_while_spotify_does_not_answer(service, spotify, clock, here):
    """The late failure said "Offline", and the window then hid Connect."""
    service.run(1)
    hangs(spotify, clock, 4, answer=NO_NETWORK)
    service._net_fail = 5  # the network has been gone for a while
    service._next_poll = 0
    clock.at(2, service.logout)
    service.run(30)
    assert service.status["spotify"] == "Not logged in"


@pytest.mark.parametrize("asleep", [False, True])
def test_paused_in_spotify_just_as_the_network_goes(service, spotify, clock, here, asleep):
    """The progress bar ran on until the network was back: nobody looked at Spotify's window again."""
    service.run(1)
    if asleep:
        service.power_event("sleep")
    hangs(spotify, clock, 0.1, answer=NO_NETWORK)
    here.do("pause")
    if asleep:
        clock.now += 3600
        service.power_event("resume_user")
    service.run(100)
    assert service.status["playing"] is False


def test_a_text_setting_changed_while_a_song_is_sent(service, clock, here, keyboard, monkeypatch):
    """It counted from the next song on."""
    here.song = "Č"
    here._show()
    send = service.kb.set_track

    def and_then_the_setting(artist: str, title: str) -> None:
        send(artist, title)
        if service.config.text_accents == "keep":
            changed = service.config.copy()
            changed.text_accents = "plain"
            service.set_config(changed)

    monkeypatch.setattr(service.kb, "set_track", and_then_the_setting)
    service.run(30)
    assert keyboard.shows[1] == "Song C"


# ---- the network is back, but Spotify's servers don't see this PC yet ----

DEVICES = "GET /v1/me/player/devices"
TV = {"id": "tv", "name": "Living room", "type": "TV"}
PHONE = {"id": "phone", "name": "Phone", "type": "Smartphone"}


def unseen(spotify, clock, seconds: float = 0.8, *devices: dict) -> None:
    """Commands reach nothing, and the list has other devices only."""
    spotify.devices = list(devices)
    spotify.on_the_way = lambda call: clock.sleep(seconds)
    for call in (NEXT, PAUSE, PLAY):
        spotify.answers[call] = lambda sent: 204 if sent.get("device_id") else error(404, "", "Not found.")


def elsewhere(spotify, device: dict, playing: bool = True) -> None:
    """The user has chosen this device in Spotify."""
    spotify.player = spotify.player | {"device": device, "is_playing": playing}


@pytest.mark.parametrize("devices", [(TV,), (TV, PHONE)])
@pytest.mark.parametrize("known", [True, False])
def test_five_quick_presses_of_pause_after_a_network_loss(service, spotify, clock, here, media_keys, devices, known):
    """The first took 3 s, each of the five toggled, and the music began on the TV."""
    service.run(1)
    if not known:
        service._last_pb = spotify.player = None
    unseen(spotify, clock, 0.8, *devices)
    service.press("pause", at=0.1)
    for k in range(4):
        service.press("pause", at=0.2 + k * 0.1)
    service.run(4)
    assert media_keys == ["pause"] and not here.playing
    assert not any("device_id" in sent for sent in spotify.bodies)


def test_the_next_press_does_not_wait_for_spotify_again(service, spotify, clock, here, media_keys):
    service.run(1)
    unseen(spotify, clock, 0.8, TV)
    service.press("pause")
    service.run(3)
    asked = [spotify.count(c) for c in (PAUSE, PLAY, DEVICES)]
    service.press("pause")
    service.press("next")
    service.run(0.4)
    assert media_keys == ["pause", "pause", "next"] and [spotify.count(c) for c in (PAUSE, PLAY, DEVICES)] == asked
    service.run(service_module.KEYS_ONLY_S)
    spotify.answers.clear()
    service.press("next")
    service.run(3)
    assert spotify.count(NEXT) == 1 and len(media_keys) == 3, "after a while Spotify is asked again"


def test_the_first_press_after_a_network_loss_is_quick(service, spotify, clock, here, media_keys):
    service.run(1)
    spotify.answers[PLAYER] = lambda sent: NO_NETWORK
    service._next_poll = 0
    service.run(5)
    spotify.answers.clear()
    service._next_poll = service._net_until = 0
    service.run(1)
    assert service.status["spotify"] == "Connected"
    unseen(spotify, clock, 0.8, TV)
    service.press("pause")
    service.run(0.3)
    assert media_keys == ["pause"] and not here.playing and PAUSE not in spotify.calls


@pytest.mark.parametrize("after", ["nothing", "a network loss", "a 404"])
def test_a_tv_that_the_user_has_chosen_is_controlled(service, spotify, clock, here, media_keys, after):
    here.do("pause")
    service.run(1)
    if after == "a network loss":
        service._net_fail = 3
    elif after == "a 404":
        service._keys_only_until = clock.now + 10
    elsewhere(spotify, TV)
    service._next_poll = 0
    service.run(1)
    spotify.done = lambda what: None  # this PC has no part in it
    service.press("pause")
    service.run(1)
    assert spotify.count(PAUSE) == 1 and media_keys == []


def test_play_after_a_long_pause_is_for_spotify(service, spotify, clock, here, keyboard, media_keys):
    """Spotify had no active device any more, and Windows gave the media key to a video in the browser."""
    here.do("pause")
    spotify.player = None
    spotify.devices = [TV, {"id": "pc", "name": socket.gethostname(), "type": "Computer"}]
    service.run(1)
    service.press("pause")
    service.run(1)
    assert here.playing and media_keys == [] and keyboard.popups[-1] == "Playing"
    assert [sent["device_id"] for sent in spotify.bodies if "device_id" in sent] == ["pc"]


def test_play_when_spotify_is_open_but_not_in_the_list(service, spotify, clock, here, media_keys):
    here.do("pause")
    spotify.player, spotify.devices = None, [TV]
    service.run(1)
    service.press("pause")
    service.run(1)
    assert media_keys == ["pause"] and not any("device_id" in sent for sent in spotify.bodies)


def test_likes_are_for_the_song_that_was_chosen(service, spotify, here, keyboard):
    """Spotify may play another copy of it, which isn't the one in Liked Songs."""
    spotify.player["item"] = spotify.player["item"] | {
        "id": "copy", "uri": "spotify:track:copy", "linked_from": {"id": "chosen", "uri": "spotify:track:chosen"}}
    spotify.liked = {"spotify:track:chosen"}
    service.press("like")
    service.run(1)
    assert keyboard.popups == ["Already liked"] and spotify.liked == {"spotify:track:chosen"}


def test_a_playlist_while_this_pc_is_not_seen(service, spotify, clock, here, keyboard, media_keys):
    """There is no media key for a playlist, so the keyboard says what helps."""
    service.config.multi_mode, service.config.play_playlist_id = "play_playlist", "p1"
    service.run(1)
    unseen(spotify, clock, 0.1, TV, PHONE)
    service.press("multi")
    service.run(1)
    assert keyboard.popups == ["Press Play in Spotify"] and media_keys == []
    assert not any("device_id" in sent for sent in spotify.bodies)


@pytest.mark.parametrize("known", [True, False])
def test_a_locked_volume_is_told_at_once(service, spotify, clock, here, keyboard, known):
    """The keyboard's own volume bar came first, and again with every further turn."""
    volume = "PUT /v1/me/player/volume"
    service.config.volume_mode = "spotify"
    service.run(1)
    spotify.answers[volume] = lambda _sent: error(403, "VOLUME_CONTROL_DISALLOW")
    at_home = spotify.player["device"]
    elsewhere(spotify, PHONE | {"supports_volume": not known})
    clock.sleep(21)
    service.run(1)
    if not known:  # Spotify says so only when it is asked to change it
        service._knob_turned(50)
        service.run(1)
    asked = spotify.count(volume)
    assert asked == (0 if known else 1)
    told = len(keyboard.popups)
    for step in range(40):  # 4 s
        clock.sleep(0.1)
        service._knob_turned(40 - step)
    assert keyboard.popups[told:] == ["Volume locked"] * 4 and spotify.count(volume) == asked
    elsewhere(spotify, at_home)
    spotify.answers.pop(volume)
    clock.sleep(21)
    service.run(1)
    service._knob_turned(70)
    service.run(1)
    assert spotify.count(volume) == asked + 1


def test_this_pc_isnt_locked_because_a_phone_was(service, spotify, clock, here, keyboard):
    """The phone refused before it was known that the music had moved there, and the PC's volume counted as locked."""
    volume = "PUT /v1/me/player/volume"
    service.config.volume_mode = "spotify"
    at_home = spotify.player["device"]
    service.run(1)
    elsewhere(spotify, PHONE)
    spotify.answers[volume] = lambda _sent: error(403, "VOLUME_CONTROL_DISALLOW")
    service._knob_turned(50)
    service.run(1)
    assert keyboard.popups == ["Volume locked", "On Phone"]
    assert service._volume_refused[0] == "phone"
    elsewhere(spotify, at_home)
    spotify.answers.pop(volume)
    clock.sleep(6)
    service.run(1)
    assert keyboard.popups[-1] == "On this PC"
    asked = spotify.count(volume)
    service._knob_turned(40)
    service.run(1)
    assert keyboard.popups[-1] == "On this PC" and spotify.count(volume) == asked + 1


def test_a_refusal_that_cant_be_placed_locks_nothing(service, spotify, clock, here, keyboard):
    """Spotify still says this PC just after the music has moved."""
    service.config.volume_mode = "spotify"
    service.run(1)
    spotify.answers["PUT /v1/me/player/volume"] = lambda _sent: error(403, "VOLUME_CONTROL_DISALLOW")
    service._knob_turned(50)
    service.run(1)
    assert service._volume_refused[0] is None and service._refused_at is None


def test_the_same_song_back_on_this_pc_is_noticed_soon(service, spotify, clock, here, keyboard):
    """Its window already showed the right song, so Spotify wasn't asked again for 20 s."""
    at_home = spotify.player["device"]
    service.run(1)
    elsewhere(spotify, PHONE)
    clock.sleep(21)
    service.run(1)
    assert keyboard.popups == ["On Phone"]
    service.run(3)  # Spotify's answer is behind: it still says the phone
    elsewhere(spotify, at_home)
    service.run(6)
    assert keyboard.popups == ["On Phone", "On this PC"]


@pytest.mark.parametrize("name, shown", [
    ("Living Room TV", "On Living Room TV"), ("Bluetooth speaker upstairs", "On Bluetooth spea"),
    ("", "On another device"), ("\u5c45\u9593", "On another device"), ("TV \U0001f4fa", "On another device")])
def test_the_keyboard_says_where_the_music_went(service, spotify, clock, here, keyboard, name, shown):
    """The keys and the knob seemed dead: they were for a TV."""
    def polls() -> None:
        for _ in range(3):
            clock.sleep(21)
            service.run(1)

    service.run(1)
    polls()
    assert keyboard.popups == [], "it is on this PC since the start"
    at_home = spotify.player["device"]
    elsewhere(spotify, TV | {"name": name})
    polls()
    assert keyboard.popups == [shown], "once"
    spotify.player, was = None, spotify.player  # nothing is active for a while
    polls()
    spotify.player = was
    elsewhere(spotify, TV | {"name": name})
    polls()
    assert keyboard.popups == [shown]
    elsewhere(spotify, at_home)
    polls()
    assert keyboard.popups == [shown, "On this PC"]


@pytest.mark.parametrize("status, shown", [(404, "Playlist not found"), (403, "Can't add to this playlist")])
def test_a_playlist_that_takes_no_songs(service, spotify, keyboard, status, shown):
    service.config.add_playlist_id = "p1"
    service.run(1)
    spotify.answers["POST /v1/playlists/p1/items"] = lambda _sent: error(status)
    service.press("playlist")
    service.run(1)
    assert keyboard.popups == [shown]


@pytest.mark.parametrize("mode, refused", [("shuffle", "Shuffle not allowed"), ("repeat", "Repeat not allowed")])
def test_shuffle_or_repeat_that_spotify_refuses(service, spotify, keyboard, mode, refused):
    """It said "Spotify error", as if something were broken."""
    service.config.multi_mode = mode
    service.run(1)
    answer = {"error": {"status": 403, "message": "Player command failed: Restriction violated", "reason": "UNKNOWN"}}
    spotify.answers[f"PUT /v1/me/player/{mode}"] = lambda _sent: (403, answer)
    service.press("multi")
    service.run(1)
    assert keyboard.popups == [refused]


@pytest.mark.parametrize("back, sent", [("here", True), ("tv", False), ("same tv", True)])
def test_a_knob_turn_kept_for_later_is_for_the_same_device(service, spotify, clock, here, back, sent):
    """It would have changed the volume of a TV that had just been switched on."""
    volume = "PUT /v1/me/player/volume"
    service.config.volume_mode = "spotify"
    if back == "same tv":
        elsewhere(spotify, TV)
    service.run(5)  # the window here shows music too: until then it asks again soon
    spotify.answers[volume] = lambda _sent: error(404, "NO_ACTIVE_DEVICE")
    turn(service, 80)
    service.run(1)
    assert service._volume_held == 80
    spotify.answers.clear()
    if back != "here":
        elsewhere(spotify, TV)
    service.run(8)
    assert (spotify.count(volume) == 2) is sent and service._volume_held is None
