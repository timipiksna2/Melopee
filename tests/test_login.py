"""Logging in and out of Spotify, and keeping the login alive while several threads use it."""

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests
from fakes import query
from spotipy.cache_handler import CacheFileHandler
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError

from melopee import config, spotify_client
from melopee.spotify_client import LoginStopped, SpotifyClient

TOKEN = "POST /api/token"


@pytest.fixture
def client(spotify):
    client = SpotifyClient("id", config.DEFAULT_REDIRECT_URI)
    spotify.scope = client.auth.scope
    return client


def log_in(client: SpotifyClient, spotify, expired: bool = False) -> dict:
    """As if the user had logged in earlier."""
    token = spotify.token() | {"scope": client.auth.scope, "expires_at": 0 if expired else int(time.time()) + 3600}
    client.auth.cache_handler.save_token_to_cache(token)
    return token


def on_disk() -> dict | None:
    return json.loads(config.TOKEN_CACHE.read_text("utf-8")) if config.TOKEN_CACHE.exists() else None


class Held:
    """An answer of Spotify's that is on its way until it is let go."""

    def __init__(self, spotify, call: str) -> None:
        self.asked, self.go = threading.Event(), threading.Event()
        self._spotify, self._call = spotify, call
        spotify.answers[call] = self._wait

    def _wait(self, sent: dict):
        self.asked.set()
        assert self.go.wait(5)
        del self._spotify.answers[self._call]
        return self._spotify._login(sent)


# ---- logging out ----

def test_logging_out_forgets_the_login(client, spotify):
    log_in(client, spotify)
    assert client.has_token()
    client.logout()
    assert on_disk() is None
    assert not client.has_token()


def test_a_late_answer_does_not_bring_the_login_back(client, spotify):
    log_in(client, spotify, expired=True)
    held = Held(spotify, TOKEN)
    with ThreadPoolExecutor(2) as pool:
        asking = pool.submit(client.has_token)
        assert held.asked.wait(3)
        before = time.monotonic()
        client.logout()
        took = time.monotonic() - before
        held.go.set()
        assert asking.result(3) is False
    assert on_disk() is None
    assert took < 0.5, "the window waits for this"


def test_a_late_answer_does_not_replace_the_next_login(client, spotify):
    """Logged out and in again, perhaps as somebody else, while the old login was still being renewed."""
    log_in(client, spotify, expired=True)
    held = Held(spotify, TOKEN)
    with ThreadPoolExecutor(2) as pool:
        asking = pool.submit(client.has_token)
        assert held.asked.wait(3)
        client.logout()
        spotify.user = "somebody else"
        after = SpotifyClient("id", config.DEFAULT_REDIRECT_URI)
        new = log_in(after, spotify)
        held.go.set()
        asking.result(3)
    assert on_disk()["access_token"] == new["access_token"]
    assert after.user_name() == "Somebody Else"


def test_nothing_is_asked_with_a_login_that_is_gone(client, spotify):
    log_in(client, spotify)
    client.logout()
    with pytest.raises(SpotifyOauthError):
        client.playback()
    assert spotify.calls == []


@pytest.mark.windows
@pytest.mark.parametrize("held_for", [0.2, 1.2])
def test_logging_out_while_another_program_reads_the_file(client, spotify, held_for):
    """Windows doesn't delete a file that somebody has open. A look at the login in just that moment found the file,
    and the account was back."""
    log_in(client, spotify)
    with open(config.TOKEN_CACHE, "rb") as other, ThreadPoolExecutor(2) as pool:
        leaving = pool.submit(client.logout)
        time.sleep(0.05)
        assert client.has_token() is False
        threading.Timer(held_for, other.close).start()
        leaving.result(5)
    assert client.closed
    assert SpotifyClient("id", config.DEFAULT_REDIRECT_URI).has_token() is False


def test_logging_out_twice_or_without_a_login_is_fine(client):
    client.logout()
    client.logout()
    assert not client.has_token()


# ---- keeping it ----

def test_the_token_is_renewed_when_it_expires(client, spotify):
    old = log_in(client, spotify, expired=True)
    assert client.has_token()
    assert client.playback().title == "Song"
    assert spotify.count(TOKEN) == 1
    assert on_disk()["refresh_token"] not in (None, old["refresh_token"])


def test_threads_that_need_it_at_the_same_time_renew_it_once(client, spotify):
    """The refresh token works once. The second thread used it again, and the login was gone."""
    log_in(client, spotify, expired=True)
    ready = threading.Barrier(6)

    def slowly(sent):
        time.sleep(0.05)
        return spotify._login(sent)

    spotify.answers[TOKEN] = slowly

    def use(k: int):
        ready.wait()
        return client.has_token() if k % 2 else client.playback().title

    with ThreadPoolExecutor(6) as pool:
        assert sorted(map(str, pool.map(use, range(6)))) == ["Song"] * 3 + ["True"] * 3
    assert spotify.count(TOKEN) == 1
    assert on_disk() is not None


def test_a_reply_without_a_new_refresh_token_keeps_the_old_one(client, spotify):
    old = log_in(client, spotify, expired=True)
    spotify.answers[TOKEN] = lambda sent: (200, {"access_token": "a", "expires_in": 3600, "scope": client.auth.scope})
    assert client.has_token()
    assert on_disk()["refresh_token"] == old["refresh_token"]


@pytest.mark.parametrize("error", ["invalid_grant", "invalid_client"])
def test_a_revoked_login_is_forgotten(client, spotify, error):
    log_in(client, spotify, expired=True)
    spotify.answers[TOKEN] = lambda sent: (400, {"error": error, "error_description": "no"})
    assert client.has_token() is False
    assert on_disk() is None
    assert client.expired, "the window tells this from never having logged in"


@pytest.mark.parametrize("trouble", [
    requests.ConnectTimeout(), requests.ReadTimeout(), requests.ConnectionError(), 500, 503,
    (429, {"error": "too many"}), (400, {"error": "temporarily_unavailable"})])
def test_trouble_on_the_way_is_not_a_logout(client, spotify, trouble):
    log_in(client, spotify, expired=True)
    spotify.answers[TOKEN] = lambda sent: trouble
    with pytest.raises(requests.RequestException):
        client.has_token()
    assert on_disk() is not None
    del spotify.answers[TOKEN]
    assert client.has_token() is True


@pytest.mark.parametrize("trouble", [503, (429, {"error": "too many"}), requests.ReadTimeout()])
def test_trouble_during_a_call_is_not_a_logout_either(client, spotify, trouble):
    """The token can run out between the look at it and the call."""
    log_in(client, spotify, expired=True)
    spotify.answers[TOKEN] = lambda sent: trouble
    with pytest.raises(requests.RequestException):
        client.playback()
    assert on_disk() is not None


def test_a_token_that_spotify_refuses_early_is_renewed(client, spotify):
    """The PC's clock was wrong when it was fetched, or the account's owner took the access back."""
    log_in(client, spotify)
    spotify.access_tokens.clear()
    assert client.playback().title == "Song"
    assert spotify.count(TOKEN) == 1


def test_a_lasting_refusal_does_not_renew_it_every_time(client, spotify):
    log_in(client, spotify)
    spotify.answers["GET /v1/me/player"] = lambda sent: (401, {"error": {"status": 401, "message": "no"}})
    for _ in range(5):
        with pytest.raises(SpotifyException):
            client.playback()
    assert spotify.count(TOKEN) == 1


def test_threads_with_a_refused_token_renew_it_once(client, spotify):
    log_in(client, spotify)
    spotify.access_tokens.clear()
    ready = threading.Barrier(4)

    def ask(_k):
        ready.wait()
        return client.playback().title

    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(ask, range(4))) == ["Song"] * 4
    assert spotify.count(TOKEN) == 1


def test_a_file_held_by_another_program_is_not_a_logout(client, spotify, monkeypatch):
    log_in(client, spotify)
    again = SpotifyClient("id", config.DEFAULT_REDIRECT_URI)
    real, tries = open, []

    def busy(path, *a, **kw):
        if str(path).endswith("token.json"):
            tries.append(path)
            if len(tries) < 3:
                raise PermissionError(13, "in use")
        return real(path, *a, **kw)

    monkeypatch.setattr("builtins.open", busy)
    monkeypatch.setattr("io.open", busy)
    monkeypatch.setattr("os.open", busy)
    assert again.has_token() is True


def test_the_login_goes_on_if_it_can_not_be_written(client, spotify, monkeypatch):
    """A full disk: it lasts until the app closes, instead of asking for a login right away."""
    log_in(client, spotify, expired=True)

    def full(*_a, **_kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(config.os, "replace", full)
    assert client.has_token() is True
    assert client.playback().title == "Song"
    assert spotify.count(TOKEN) == 1


def test_a_login_for_fewer_rights_is_not_enough(client, spotify):
    token = spotify.token() | {"scope": "user-library-read", "expires_at": int(time.time()) + 3600}
    client.auth.cache_handler.save_token_to_cache(token)
    assert client.has_token() is False


@pytest.mark.parametrize("content", ["", "{", "[]", "null", '"text"', '{"access_token": "a"}', '{"scope": 5}'])
def test_a_damaged_file_means_log_in_again(content, spotify):
    config.TOKEN_CACHE.write_text(content)
    assert SpotifyClient("id", config.DEFAULT_REDIRECT_URI).has_token() is False


def test_the_file_is_the_same_as_before(client, spotify):
    """Logins made by earlier versions stay valid, and theirs can read ours."""
    handler = CacheFileHandler(cache_path=str(config.TOKEN_CACHE))
    token = spotify.token() | {"scope": client.auth.scope, "expires_at": int(time.time()) + 3600}
    handler.save_token_to_cache(token)
    assert client.has_token()
    log_in(client, spotify)
    assert handler.get_cached_token() == on_disk()


# ---- logging in, with the browser's part played here ----

@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def browser(monkeypatch, port):
    """Set .visit to what the browser does with Spotify's address."""

    class Browser:
        opened: list[dict] = []

        def visit(self, asked: dict) -> None:
            self.get(f"/callback?code=c1&state={asked.get('state', '')}")

        def get(self, path: str) -> int:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                    return r.status
            except (urllib.error.URLError, OSError):
                return 0

    b = Browser()
    b.opened = []

    def open_(url: str, *_a) -> bool:
        b.opened.append(query(url))
        threading.Thread(target=b.visit, args=(b.opened[-1],), daemon=True).start()
        return True

    monkeypatch.setattr("webbrowser.open", open_)
    return b


@pytest.fixture
def new(spotify, port):
    client = SpotifyClient("id", f"http://127.0.0.1:{port}/callback")
    spotify.scope = client.auth.scope
    return client


def test_login(new, spotify, browser):
    assert new.login() == "Me"
    asked = browser.opened[0]
    assert asked["client_id"] == "id" and asked["code_challenge_method"] == "S256" and "client_secret" not in asked
    sent = spotify.bodies[0]
    assert sent["code"] == "c1" and len(sent["code_verifier"]) >= 43 and "client_secret" not in sent
    assert on_disk()["refresh_token"]
    assert new.has_token()


def test_the_page_icon_and_empty_connections_do_not_disturb(new, browser, port):
    def visit(asked):
        with socket.create_connection(("127.0.0.1", port)):  # opened in advance, never used
            browser.get("/favicon.ico")
            browser.get(f"/callback?code=c1&state={asked.get('state', '')}")

    browser.visit = visit
    assert new.login() == "Me"


def test_an_answer_that_nobody_asked_for_is_not_taken(new, browser, spotify):
    """Any web page can call this address while the login is open."""
    def visit(asked):
        browser.get("/callback?code=foreign&state=guess")
        browser.get("/callback?error=access_denied")
        browser.get(f"/callback?code=c1&state={asked['state']}")

    browser.visit = visit
    assert new.login() == "Me"
    assert [b.get("code") for b in spotify.bodies if "code" in b] == ["c1"]


def test_refused_in_the_browser(new, browser):
    browser.visit = lambda asked: browser.get(f"/callback?error=access_denied&state={asked['state']}")
    with pytest.raises(SpotifyOauthError, match="access_denied"):
        new.login()
    assert on_disk() is None


def test_cancelled(new, browser):
    stop = threading.Event()
    browser.visit = lambda asked: stop.set()
    with pytest.raises(LoginStopped):
        new.login(stop)
    assert on_disk() is None


def test_nobody_finishes_it(new, browser, monkeypatch):
    monkeypatch.setattr(spotify_client, "LOGIN_WAIT_S", 0.5)
    browser.visit = lambda asked: None
    with pytest.raises(LoginStopped):
        new.login()


def test_logged_out_while_the_browser_was_open(new, browser, spotify):
    def visit(asked):
        new.logout()
        browser.get(f"/callback?code=c1&state={asked['state']}")

    browser.visit = visit
    with pytest.raises(LoginStopped):
        new.login()
    assert on_disk() is None


def test_another_account_than_the_one_that_is_logged_in(new, browser, spotify):
    """The stored login works, but Spotify refuses the account: Connect has to lead to the browser, with the
    question which account it is, or there is no way out."""
    log_in(new, spotify)
    assert new.user_name() == "Me"
    spotify.user = "somebody else"
    assert new.login() == "Somebody Else"
    assert browser.opened[0]["show_dialog"] == "true"
    assert new.user_name() == "Somebody Else"


def test_a_first_login_does_not_ask_more_than_it_must(new, browser):
    new.login()
    assert "show_dialog" not in browser.opened[0]


def test_the_account_is_asked_for_after_logging_out(new, browser):
    """Spotify takes the browser's account without a word otherwise, so there was no way to another one."""
    new.login(ask_who=True)
    assert browser.opened[0]["show_dialog"] == "true"


def test_the_old_login_turns_out_to_be_revoked_meanwhile(new, browser, spotify):
    """The browser said that it worked, and the app that it wasn't finished."""
    log_in(new, spotify, expired=True)
    spotify.refresh_tokens.clear()

    def visit(asked):
        assert new.has_token() is False  # the other thread's look, while the browser is open
        browser.get(f"/callback?code=c1&state={asked['state']}")

    browser.visit = visit
    assert new.login() == "Me"
    assert new.has_token() and not new.expired


def test_the_old_login_being_renewed_meanwhile_does_not_replace_the_new_one(new, browser, spotify):
    log_in(new, spotify, expired=True)
    held = Held(spotify, TOKEN)
    with ThreadPoolExecutor(2) as pool:
        asking = pool.submit(new.has_token)
        assert held.asked.wait(3)
        spotify.answers.pop(TOKEN)
        real = spotify._login

        def answer(sent):
            if sent["grant_type"] == "authorization_code":
                spotify.user = "somebody else"
                result = real(sent)
                threading.Timer(0.2, held.go.set).start()
                return result
            return real(sent)

        spotify._login = answer
        held._call = "nothing"
        spotify.answers["nothing"] = None
        assert pool.submit(new.login).result(5) == "Somebody Else"
        asking.result(3)
    assert spotify.access_tokens[on_disk()["access_token"]] == "somebody else"


@pytest.mark.windows
@pytest.mark.parametrize("option", [None, "SO_REUSEADDR", "SO_EXCLUSIVEADDRUSE"])
def test_the_port_is_taken(new, port, browser, option):
    """8888 is also what Jupyter uses. Windows can let both have it, and the answer goes to either."""
    with socket.socket() as other:
        if option:
            other.setsockopt(socket.SOL_SOCKET, getattr(socket, option), 1)
        other.bind(("127.0.0.1", port))
        other.listen()
        with pytest.raises(OSError, match=str(port)):
            new.login()
    assert browser.opened == []


@pytest.mark.windows
def test_a_program_that_listens_to_everybody_is_not_in_the_way(new, port, browser):
    """Such as Docker, or a web server for trying things out: this PC's own address goes first."""
    with socket.socket() as other:
        other.bind(("0.0.0.0", port))
        other.listen()
        assert new.login() == "Me"


def test_logging_in_again_and_again(new, browser):
    """The port is free again right after each one."""
    for _ in range(4):
        assert new.login() == "Me"
