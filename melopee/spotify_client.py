"""Thin wrapper around spotipy. Uses PKCE, so only a Client ID is needed (no secret)."""

from __future__ import annotations

import json
import logging
import secrets
import socket
import socketserver
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import parse_qsl, urlsplit

import requests
import spotipy
from spotipy.cache_handler import CacheHandler, MemoryCacheHandler
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import RequestHandler, SpotifyOauthError, SpotifyPKCE
from urllib3.exceptions import MaxRetryError

from . import spotify_window
from .config import TOKEN_CACHE, patiently, write_file

log = logging.getLogger(__name__)

SCOPES = [
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-public",
    "playlist-modify-private",
    "user-read-currently-playing",
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-library-read",
    "user-library-modify",
]


LOGIN_WAIT_S = 300  # how long to wait for the login in the browser
AUTH_TIMEOUT_S = (5, 8)  # to connect, to answer; without it a request for a token could wait for ever
RENEW_AGAIN_S = 60  # a token that Spotify refuses is renewed at most this often
API_TIMEOUT_S = (4, 8)
ADD_AGAIN_S = 5.0  # the same song added to the same playlist again within this time is one press too many


class LoginStopped(Exception):
    """Cancelled in the app, or nobody finished it in the browser."""


class NoDevice(Exception):
    """No Spotify client is running anywhere."""


class Unsure(requests.RequestException):
    """Spotify may have carried out the command: its answer got lost, or came from a server on the way."""


def in_words(e: Exception) -> str:
    """What went wrong, for somebody who wants to do something about it."""
    if isinstance(e, requests.RequestException):
        return "Spotify can't be reached. Check the internet connection."
    if isinstance(e, SpotifyException):
        status = e.http_status or 0
        if status == 403:
            return "Spotify refuses this account. See Connect Spotify in the Guide."
        if status == 429:
            return "Spotify is busy. Try again in a few minutes."
        if status >= 500:
            return "Spotify has trouble at the moment. Try again later."
    if isinstance(e, SpotifyOauthError):
        if "access_denied" in str(e):
            return "The login was cancelled on Spotify's page. Press Connect to try again."
        if "invalid_client" in str(e):
            return "Spotify doesn't know this Client ID. Copy it again."
    return str(e)


def _never_sent(e: requests.RequestException) -> bool:
    """There was no connection to send it over."""
    return (isinstance(e, (requests.ConnectTimeout, requests.exceptions.SSLError, requests.exceptions.ProxyError))
            or bool(e.args) and isinstance(e.args[0], MaxRetryError))


class _TokenStore(CacheHandler):
    """token.json, for one login. Once closed (logged out) nothing brings that login back, also not an answer of
    Spotify's that was still on its way."""

    def __init__(self) -> None:
        self._path = TOKEN_CACHE
        self._lock = threading.Lock()
        self._token: dict | None = None
        self.closed = False

    def get_cached_token(self) -> dict | None:
        with self._lock:
            if self._token is None and not self.closed:
                try:
                    token = json.loads(patiently(self._path.read_text, encoding="utf-8"))
                    if all(isinstance(token[k], str) for k in ("access_token", "refresh_token", "scope")):
                        token["expires_at"] = int(token["expires_at"])
                        self._token = token
                except FileNotFoundError:
                    pass
                except (OSError, ValueError, TypeError, KeyError, OverflowError) as e:
                    log.warning("Could not read the stored login: %s", type(e).__name__)
            return self._token

    def save_token_to_cache(self, token_info: dict) -> None:
        with self._lock:
            if self.closed:
                return
            self._token = token_info
            try:
                write_file(self._path, json.dumps(token_info))
            except OSError as e:
                log.warning("The login could not be stored and lasts until the app closes: %s", e)

    def forget(self, token: dict | None) -> bool:
        """Spotify doesn't accept this login any more. False if another one has taken its place meanwhile."""
        with self._lock:
            if self._token is not token or self.closed:
                return False
            self._token = None
            try:
                patiently(self._path.unlink, missing_ok=True)
            except OSError as e:
                log.warning("Could not delete the old login: %s", e)
            return True

    def close(self) -> None:
        with self._lock:  # until the file is gone: whoever looks at the login meanwhile must not find it
            if self.closed:
                return
            self._token = None
            try:
                patiently(self._path.unlink, missing_ok=True)
            except PermissionError:  # another program keeps it open, but it can still be emptied
                self._path.write_text("", "utf-8")
            finally:
                self.closed = True


class _BackgroundPKCE(SpotifyPKCE):
    """Auth manager for background calls: never opens a browser and waits for a login
    (spotipy's default when the token is unusable), because that would block forever."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.renewing = threading.Lock()
        self._refused_at = float("-inf")

    def refresh_access_token(self, refresh_token):
        with self.renewing:  # a refresh token works once: two threads must not both use it
            token = self.cache_handler.get_cached_token()
            if token is None:
                raise SpotifyOauthError("Logged out", error="login_required")
            if not self.is_token_expired(token):
                return token
            try:
                return super().refresh_access_token(token["refresh_token"])
            except SpotifyOauthError as e:
                if e.error in ("invalid_grant", "invalid_client"):
                    raise
                raise requests.ConnectionError(f"Spotify's login server: {e}") from e  # its trouble, not the login's

    def refused(self, access_token: str) -> bool:
        """Spotify doesn't take it although its time isn't up: the PC's clock was wrong, or access was taken back.
        True if there is another one now, or can be."""
        with self.renewing:
            token = self.cache_handler.get_cached_token()
            if token is None:
                return False
            if token["access_token"] == access_token:
                if time.monotonic() - self._refused_at < RENEW_AGAIN_S:
                    return False
                self._refused_at = time.monotonic()
                token["expires_at"] = 0
            return True

    def get_authorization_code(self, response=None):
        if response:
            return super().get_authorization_code(response)
        raise SpotifyOauthError("Login required", error="login_required")


class _Session(requests.Session):
    """A plain session has no urllib3 retry adapter. spotipy's default one obeys Retry-After on 429 replies and can
    sleep for minutes, silently freezing everything."""

    def __init__(self, auth: _BackgroundPKCE) -> None:
        super().__init__()
        self._auth = auth

    def request(self, method, url, **kw):  # type: ignore[override]
        reply = super().request(method, url, **kw)
        sent = (kw.get("headers") or {}).get("Authorization", "").removeprefix("Bearer ")
        if reply.status_code == 401 and self._auth.refused(sent):  # nothing was done, so it can be asked again
            kw["headers"] = kw["headers"] | {"Authorization": f"Bearer {self._auth.get_access_token()}"}
            reply = super().request(method, url, **kw)
        return reply


class _RedirectServer(socketserver.TCPServer):
    """For the browser's answer. The port must be ours alone: Windows lets two programs share one if they ask for
    it, as spotipy's own server does, and then either of them gets the answer."""

    allow_reuse_address = sys.platform != "win32"  # elsewhere it only means: free again at once
    auth_code = error = None

    def __init__(self, port: int, state: str) -> None:
        self.expected = state
        super().__init__(("127.0.0.1", port), _RedirectHandler)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _RedirectHandler(RequestHandler):
    timeout = 3  # browsers open spare connections and send nothing over them

    def do_GET(self) -> None:
        """Any web page can call this address: only the answer to our own question counts."""
        if query_of(self.path).get("state") == self.server.expected:
            super().do_GET()
        else:
            self.send_error(404)


class _LoginPKCE(SpotifyPKCE):
    """Interactive login. spotipy waits for exactly one request, for ever: closing the browser tab left
    the Connect button dead until the next start, and a request for the page's icon broke the login."""

    stop = threading.Event()
    ask_who = False  # Spotify asks which account it is, instead of taking the browser's

    def get_authorize_url(self, state=None):
        return super().get_authorize_url(state) + ("&show_dialog=true" if self.ask_who else "")

    def _get_auth_response_local_server(self, redirect_port):
        try:
            server = _RedirectServer(redirect_port, self.state)
        except OSError as e:
            raise OSError(f"Port {redirect_port} is in use by another program") from e
        server.timeout = 0.3
        end = time.monotonic() + LOGIN_WAIT_S
        try:
            self._open_auth_url()
            while server.auth_code is None and server.error is None:
                if self.stop.is_set():
                    raise LoginStopped("cancelled")
                if time.monotonic() > end:
                    raise LoginStopped("no answer from the browser")
                server.handle_request()
        finally:
            server.server_close()
        if server.error is not None:
            raise SpotifyOauthError(f"Received error from OAuth server: {server.error}")
        return server.auth_code


def query_of(path: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(path).query))


@dataclass
class Playback:
    is_playing: bool
    title: str
    artist: str
    uri: str | None
    track_id: str | None  # only set for music tracks (not episodes/ads)
    shuffle: bool
    repeat: str  # off | context | track
    image_url: str | None = None
    progress_ms: int = 0
    duration_ms: int = 0
    url: str | None = None                       # open.spotify.com link of the song / episode
    artists: list = field(default_factory=list)  # [(name, spotify: uri, open.spotify.com url)]
    here: bool = False                           # on this PC
    device: str | None = None                    # Spotify's id of what it plays on
    device_name: str = ""
    volume_locked: bool = False                  # it takes no volume from elsewhere, like many phones


def _is_this_pc(device: dict) -> bool:
    return (device.get("name") or "").lower() == socket.gethostname().lower()


def _pick_image(images: list | None, min_px: int = 120) -> str | None:
    """Smallest cover that is at least min_px wide (Spotify lists them largest first)."""
    if not images:
        return None
    ok = [i for i in images if (i.get("width") or 0) >= min_px]
    return (ok[-1] if ok else images[0]).get("url")


class SpotifyClient:
    """One login. After logout() it stays logged out; the next login gets a new one."""

    def __init__(self, client_id: str, redirect_uri: str) -> None:
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        self._store = _TokenStore()
        self.auth = _BackgroundPKCE(**self._auth_args())
        self.expired = False  # there was a login, but Spotify has ended it
        self.sp = spotipy.Spotify(auth_manager=self.auth, requests_session=_Session(self.auth),
                                  requests_timeout=API_TIMEOUT_S)
        self._user_name: str | None = None
        self._user_id: str | None = None
        self.user_image: str | None = None
        self._told_id: str | None = None  # the song last written to the log
        self._added = ("", "", float("-inf"))  # to which playlist, which song, and when

    # ---- auth -------------------------------------------------------------

    def _auth_args(self) -> dict:
        return dict(
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            scope=" ".join(SCOPES),
            cache_handler=self._store,
            open_browser=True,
            requests_timeout=AUTH_TIMEOUT_S,
        )

    @property
    def closed(self) -> bool:
        return self._store.closed

    def has_token(self) -> bool:
        """True if a usable token is cached (refreshing it if needed).
        A revoked refresh token deletes the cache instead of crashing (the original app's bug).
        Network errors propagate so a flaky connection does not log you out."""
        token = self._store.get_cached_token()
        try:
            return self.auth.validate_token(token) is not None and not self.closed
        except SpotifyOauthError as e:
            if self._store.forget(token):
                log.warning("Stored login is no longer valid (%s); please log in again", e)
                self._user_name, self.expired = None, True
            return False

    def login(self, stop: threading.Event | None = None, ask_who: bool = False) -> str:
        """Opens the browser and waits for the redirect on 127.0.0.1. Blocks; run in a thread.
        Setting `stop` ends the wait (LoginStopped). ask_who: Spotify asks which account it is to be."""
        fresh = MemoryCacheHandler()
        auth = _LoginPKCE(**self._auth_args() | {"cache_handler": fresh, "state": secrets.token_urlsafe(16)})
        auth.stop = stop or threading.Event()
        auth.ask_who = ask_who or self._store.get_cached_token() is not None
        auth.get_access_token()  # interactive
        with self.auth.renewing:  # an answer for the login before this one must not replace it
            self._store.save_token_to_cache(fresh.get_cached_token())
        if self.closed:
            raise LoginStopped("logged out meanwhile")
        self._user_name, self.expired = None, False
        return self.user_name()

    def logout(self) -> None:
        """Doesn't wait for a request that is still under way: its answer counts for nothing any more."""
        self._store.close()
        self._user_name = self._user_id = None

    def user_name(self) -> str:
        if self._user_name is None:
            me = self.sp.current_user()
            self._user_id = me["id"]
            self._user_name = me.get("display_name") or me["id"]
            self.user_image = _pick_image(me.get("images"), 64)
        return self._user_name

    def user_id(self) -> str:
        self.user_name()
        return self._user_id  # type: ignore[return-value]

    # ---- reading ----------------------------------------------------------

    def playback(self) -> Playback | None:
        pb = self.sp.current_playback(additional_types="episode")
        if not pb:
            return None
        item = pb.get("item")
        title, artist, track_id, image = "", "", None, None
        links: list = []
        if item and item.get("type") == "track":
            title = item.get("name", "")
            artist = ", ".join(a["name"] for a in item.get("artists", []))
            links = [(a["name"], a.get("uri"), (a.get("external_urls") or {}).get("spotify"))
                     for a in item.get("artists", [])]
            # Another copy may play than the one chosen, where that isn't available: likes belong to the one chosen.
            own_id = item.get("id")
            track_id = (item.get("linked_from") or {}).get("id") or own_id
            if own_id != self._told_id:
                self._told_id = own_id
                log.info("song %s%s", own_id, f", linked from {track_id}" if track_id != own_id else "")
            image = _pick_image((item.get("album") or {}).get("images"))
        elif item and item.get("type") == "episode":
            title = item.get("name", "")
            show = item.get("show") or {}
            artist = show.get("name", "")
            links = [(artist, show.get("uri"), (show.get("external_urls") or {}).get("spotify"))]
            image = _pick_image(item.get("images") or show.get("images"))
        elif pb.get("currently_playing_type") == "ad":
            title, artist = "Advertisement", "Spotify"
        return Playback(
            is_playing=bool(pb.get("is_playing")),
            title=title,
            artist=artist,
            uri=f"spotify:track:{track_id}" if track_id else item.get("uri") if item else None,
            track_id=track_id,
            shuffle=bool(pb.get("shuffle_state")),
            repeat=pb.get("repeat_state") or "off",
            image_url=image,
            progress_ms=int(pb.get("progress_ms") or 0),
            duration_ms=int((item or {}).get("duration_ms") or 0),
            url=((item or {}).get("external_urls") or {}).get("spotify"),
            artists=links,
            here=_is_this_pc(pb.get("device") or {}),
            device=(pb.get("device") or {}).get("id"),
            device_name=(pb.get("device") or {}).get("name") or "",
            volume_locked=(pb.get("device") or {}).get("supports_volume") is False,
        )

    def playlists(self) -> list[dict]:
        me = self.user_id()
        out: list[dict] = []
        page = self.sp.current_user_playlists(limit=50)
        while page:
            for p in page.get("items") or []:
                if not p:
                    continue
                out.append({
                    "id": p["id"],
                    "name": p.get("name") or "(untitled)",
                    "editable": (p.get("owner") or {}).get("id") == me or bool(p.get("collaborative")),
                })
            page = self.sp.next(page) if page.get("next") else None
        return out

    # ---- actions ----------------------------------------------------------

    def _on_device(self, call: Callable[[str | None], object]):
        """Run a playback call; if Spotify says there is no active device (404),
        pick one (this PC first, matched by hostname like the original app) and retry.
        The active one, which the user has chosen in Spotify, can be anything."""
        try:
            return call(None)
        except SpotifyException as e:
            if e.http_status != 404:
                raise
        device = self._pick_device()
        if device is None:
            raise NoDevice()
        return call(device)

    def _pick_device(self) -> str | None:
        """This PC, or else another computer, or else a phone: nobody expects music from the TV because of a key here.
        None as well while Spotify is open on this PC but not in the list, as for minutes after a network loss: then
        a media key reaches it, and music elsewhere would only surprise."""
        devices = [d for d in (self.sp.devices() or {}).get("devices") or [] if d.get("id") and not d.get("is_restricted")]
        kinds = {kind: [d for d in devices if (d.get("type") or "").lower() == kind] for kind in ("computer", "smartphone")}
        here = [d for d in kinds["computer"] if _is_this_pc(d)]
        if not here and spotify_window.is_open():
            return None
        return next((d["id"] for d in here + kinds["computer"] + kinds["smartphone"]), None)

    def _command(self, call: Callable[..., object], **kw) -> None:
        """For what would be wrong to do twice. Raises Unsure if it may have been done already."""
        self.auth.get_access_token()  # trouble with the login comes up here, before anything is sent
        try:
            call(**kw)
        except SpotifyException as e:
            if (e.http_status or 0) < 500:
                raise
            raise Unsure(e) from e
        except requests.RequestException as e:
            if _never_sent(e):
                raise
            raise Unsure(e) from e

    def play(self) -> None:
        self._on_device(lambda d: self._command(self.sp.start_playback, device_id=d))

    def play_here(self) -> None:
        """Nothing is active: Spotify forgets a device that hasn't played for a while. It is in the list all the same."""
        device = self._pick_device()
        if device is None:
            raise NoDevice()
        self._command(self.sp.start_playback, device_id=device)

    def pause(self) -> None:
        self._command(self.sp.pause_playback)

    def next(self) -> None:
        self._on_device(lambda d: self._command(self.sp.next_track, device_id=d))

    def previous(self) -> None:
        self._on_device(lambda d: self._command(self.sp.previous_track, device_id=d))

    def play_context(self, uri: str) -> None:
        self._on_device(lambda d: self.sp.start_playback(device_id=d, context_uri=uri))

    def set_shuffle(self, state: bool) -> None:
        self.sp.shuffle(state)

    def set_repeat(self, state: str) -> None:
        self.sp.repeat(state)

    def set_volume(self, percent: int) -> None:
        self.sp.volume(percent)

    # Liked Songs and playlists: the paths since Spotify's API change of February 2026. spotipy's own methods for
    # them changed from one version to the next.

    def is_liked(self, track_id: str) -> bool:
        return bool(self.sp._get("me/library/contains", uris=f"spotify:track:{track_id}")[0])

    def like(self, track_id: str) -> bool:
        """Save to Liked Songs. Returns False if it was already there."""
        if self.is_liked(track_id):
            return False
        self.sp._put("me/library", uris=f"spotify:track:{track_id}")
        return True

    def unlike(self, track_id: str) -> None:
        self.sp._delete("me/library", uris=f"spotify:track:{track_id}")

    def add_to_playlist(self, playlist_id: str, uri: str) -> None:
        """Spotify itself adds a song as often as it is asked to."""
        if self._added[:2] == (playlist_id, uri) and time.monotonic() - self._added[2] < ADD_AGAIN_S:
            return
        self.sp._post(f"playlists/{playlist_id}/items", payload={"uris": [uri]})
        self._added = playlist_id, uri, time.monotonic()
