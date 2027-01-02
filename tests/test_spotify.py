"""What the app asks Spotify to do: the right requests, once each, and the right conclusions from the answers."""

import socket
import time

import pytest
import requests
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError

from melopee import config
from melopee import spotify_window
from melopee.spotify_client import NoDevice, SpotifyClient, Unsure, in_words

NEXT, PLAY, PAUSE = "POST /v1/me/player/next", "PUT /v1/me/player/play", "PUT /v1/me/player/pause"
PREVIOUS, PLAYER = "POST /v1/me/player/previous", "GET /v1/me/player"


@pytest.fixture
def client(spotify):
    client = SpotifyClient("id", config.DEFAULT_REDIRECT_URI)
    spotify.scope = client.auth.scope
    client.auth.cache_handler.save_token_to_cache(
        spotify.token() | {"scope": spotify.scope, "expires_at": int(time.time()) + 3600})
    return client


def error(status: int, reason: str = "", message: str = "no"):
    return status, {"error": {"status": status, "message": message, "reason": reason}}


# ---- Liked Songs and playlists ----

def test_like_and_unlike(client, spotify):
    assert client.like("s1") is True and spotify.liked == {"spotify:track:s1"}
    assert client.like("s1") is False
    client.unlike("s1")
    assert spotify.liked == set() and client.is_liked("s1") is False


def test_adding_to_a_playlist(client, spotify):
    client.add_to_playlist("mine", "spotify:track:s1")
    assert spotify.calls == ["POST /v1/playlists/mine/items"] and spotify.bodies == [{"uris": ["spotify:track:s1"]}]


@pytest.mark.parametrize("status", [400, 403, 404, 405, 410, 429, 500])
@pytest.mark.parametrize("call, what", [
    ("GET /v1/me/library/contains", lambda c: c.is_liked("s1")),
    ("DELETE /v1/me/library", lambda c: c.unlike("s1")),
    ("PUT /v1/me/library", lambda c: c.like("s1")),
    ("POST /v1/playlists/mine/items", lambda c: c.add_to_playlist("mine", "spotify:track:s1")),
])
def test_a_refused_request_is_not_sent_again(client, spotify, call, what, status):
    """It was sent a second time as "the old way", which is the same request in today's spotipy."""
    spotify.answers[call] = lambda sent: error(status)
    with pytest.raises(SpotifyException) as e:
        what(client)
    assert e.value.http_status == status and spotify.count(call) == 1


def test_all_pages_of_the_playlists(client, spotify):
    lists = client.playlists()
    assert len(lists) == 70
    assert [p["id"] for p in lists if p["editable"]] == [f"p{k}" for k in range(1, 70, 2)]  # only one's own


# ---- which device ----

PC = {"id": "pc", "name": socket.gethostname().upper(), "type": "Computer"}
OTHER_PC = {"id": "laptop", "name": "Laptop", "type": "computer"}  # Spotify's documents write it like this
PHONE = {"id": "phone", "name": "Phone", "type": "Smartphone"}
SPEAKER = {"id": "speaker", "name": "Speaker", "type": "Speaker", "is_restricted": True}  # takes no commands
UNNAMED = {"id": None, "name": "TV", "type": "TV"}
TV = {"id": "tv", "name": "Living room", "type": "TV"}
OTHERS = [{"id": kind, "name": kind, "type": kind} for kind in (
    "Speaker", "AVR", "STB", "AudioDongle", "GameConsole", "CastVideo", "CastAudio", "Automobile", "Unknown", None)]


@pytest.mark.parametrize("devices, chosen", [
    ([PHONE, OTHER_PC, PC], "pc"), ([PHONE, OTHER_PC], "laptop"), ([PHONE], "phone"),
    ([SPEAKER, PHONE], "phone"), ([UNNAMED, PHONE], "phone"),
    ([TV, PHONE], "phone"), ([TV, PC], "pc"), ([TV, *OTHERS, PHONE, OTHER_PC], "laptop"),
])
def test_music_starts_on(client, spotify, devices, chosen):
    spotify.player, spotify.devices = None, devices
    client.play_context("spotify:playlist:p1")
    assert spotify.bodies[-1] == {"context_uri": "spotify:playlist:p1", "device_id": chosen}


@pytest.mark.parametrize("devices", [[], [SPEAKER], [UNNAMED], [TV], OTHERS])
def test_no_device_that_could_play(client, spotify, devices):
    """A TV began to play because of a key pressed here."""
    spotify.player, spotify.devices = None, devices
    with pytest.raises(NoDevice):
        client.next()


@pytest.mark.parametrize("devices, chosen", [([TV, PHONE, OTHER_PC], None), ([TV, PHONE, PC], "pc")])
def test_spotify_is_open_on_this_pc(client, spotify, monkeypatch, devices, chosen):
    """After a network loss it is missing from the list for minutes: music must not start elsewhere then."""
    monkeypatch.setattr(spotify_window, "is_open", lambda: True)
    spotify.player, spotify.devices = None, devices
    if chosen:
        client.next()
        assert spotify.bodies[-1] == {"device_id": chosen}
    else:
        with pytest.raises(NoDevice):
            client.next()


# ---- was it done or not? ----

COMMANDS = [(NEXT, "next"), (PREVIOUS, "previous"), (PLAY, "play"), (PAUSE, "pause")]


@pytest.mark.parametrize("call, name", COMMANDS)
@pytest.mark.parametrize("answer", [
    requests.ReadTimeout(), requests.ConnectionError("Connection aborted.", ConnectionResetError(10054, "reset")),
    requests.exceptions.ChunkedEncodingError(), 500, 502, 503, 504])
def test_a_command_that_may_have_been_carried_out(client, spotify, call, name, answer):
    """Doing it a second time, some other way, could skip two songs."""
    spotify.answers[call] = lambda sent: answer
    with pytest.raises(Unsure):
        getattr(client, name)()
    assert spotify.count(call) == 1


@pytest.mark.parametrize("call, name", COMMANDS)
@pytest.mark.parametrize("answer, raises", [
    (requests.ConnectTimeout(), requests.ConnectTimeout),
    (requests.exceptions.SSLError(), requests.exceptions.SSLError),
    (requests.exceptions.ProxyError(), requests.exceptions.ProxyError),
    (error(403, "PREMIUM_REQUIRED"), SpotifyException), (error(429), SpotifyException),
])
def test_a_command_that_was_certainly_not_carried_out(client, spotify, call, name, answer, raises):
    spotify.answers[call] = lambda sent: answer
    with pytest.raises(raises) as e:
        getattr(client, name)()
    assert not isinstance(e.value, Unsure)


def test_no_network_is_certain_too(client, monkeypatch):
    """A real connection to a port where nobody listens, as offline."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client.sp.prefix = f"http://127.0.0.1:{port}/"
    monkeypatch.setattr(requests.Session, "get_adapter", lambda self, url: requests.adapters.HTTPAdapter())
    with pytest.raises(requests.ConnectionError) as e:
        client.next()
    assert not isinstance(e.value, Unsure)


def test_only_looking_is_never_unsure(client, spotify):
    spotify.answers[PLAYER] = lambda sent: requests.ReadTimeout()
    with pytest.raises(requests.ReadTimeout):
        client.playback()


# ---- what is playing ----

def test_a_song(client):
    pb = client.playback()
    assert (pb.title, pb.artist, pb.track_id, pb.is_playing, pb.duration_ms) == ("Song", "Band", "s1", True, 200_000)


@pytest.mark.parametrize("player, title, artist", [
    ({"currently_playing_type": "ad", "item": None}, "Advertisement", "Spotify"),
    ({"currently_playing_type": "episode", "item": {"type": "episode", "name": "One", "show": {"name": "Talk"},
                                                    "duration_ms": 1, "uri": "spotify:episode:1"}}, "One", "Talk"),
    ({"item": {"type": "track", "name": "Mine", "artists": [{"name": "Me"}], "uri": "spotify:local:x", "id": None,
               "album": {"images": []}}}, "Mine", "Me"),
    ({"item": None}, "", ""), ({}, "", ""),
])
def test_other_things_that_play(client, spotify, player, title, artist):
    spotify.player = {"is_playing": True} | player
    pb = client.playback()
    assert (pb.title, pb.artist, pb.track_id) == (title, artist, None)


def test_nothing_is_playing(client, spotify):
    spotify.player = None
    assert client.playback() is None


@pytest.mark.parametrize("name, here", [(socket.gethostname(), True), ("Phone", False), (None, False)])
def test_whether_it_plays_on_this_pc(client, spotify, name, here):
    spotify.player = spotify.player | {"device": {"name": name}}
    assert client.playback().here is here


@pytest.mark.parametrize("error, words", [
    (SpotifyException(403, -1, "https://api.spotify.com/v1/me:\n the user may not be registered"), "refuses this account"),
    (SpotifyException(502, -1, "Bad gateway"), "trouble"),
    (SpotifyException(429, -1, "too many requests"), "busy"),
    (requests.ConnectionError("HTTPSConnectionPool(host='accounts.spotify.com', port=443): Max retries"), "internet"),
    (requests.ReadTimeout("read timed out"), "internet"),
    (SpotifyOauthError("Received error from OAuth server: access_denied"), "cancelled"),
    (SpotifyOauthError("error: invalid_client, error_description: Invalid client", error="invalid_client"), "Client ID"),
    (OSError("Port 8888 is in use by another program"), "Port 8888 is in use by another program"),
])
def test_errors_are_told_in_words(error, words):
    """"Login failed: http status: 403, code: -1 - https://api.spotify.com/v1/me:…" told nobody what to do."""
    said = in_words(error)
    assert words in said and "http" not in said.lower() and len(said) <= 85
