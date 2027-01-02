"""Stand-ins for what the app talks to: Spotify's servers, the keyboard, and its chip during an update."""

from __future__ import annotations

import heapq
import io
import itertools
import json
import queue
import threading
import zlib
from typing import Callable
from urllib.parse import parse_qs, parse_qsl, urlsplit

import requests

SONG = {"type": "track", "id": "s1", "uri": "spotify:track:s1", "name": "Song", "duration_ms": 200_000,
        "artists": [{"name": "Band", "uri": "spotify:artist:b", "external_urls": {"spotify": "https://open.spotify.com/b"}}],
        "album": {"images": [{"url": "https://i.scdn.co/image/1", "width": 300}]},
        "external_urls": {"spotify": "https://open.spotify.com/track/s1"}}


class Clock:
    """Time that only passes when somebody waits. What is planned with at() happens on the way."""

    def __init__(self) -> None:
        self.now = 1000.0
        self._plans: list[tuple[float, int, Callable[[], object]]] = []
        self._order = itertools.count()

    def monotonic(self) -> float:
        return self.now

    def at(self, seconds: float, do: Callable[[], object]) -> None:
        heapq.heappush(self._plans, (self.now + seconds, next(self._order), do))

    def sleep(self, seconds: float, until: Callable[[], object] = lambda: False) -> None:
        end = self.now + seconds
        while not until() and self._plans and self._plans[0][0] <= end:
            when, _, do = heapq.heappop(self._plans)
            self.now = max(self.now, when)
            do()
        if not until():
            self.now = max(self.now, end)


class ClockEvent(threading.Event):
    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self._clock = clock

    def wait(self, timeout=None) -> bool:
        assert timeout is not None, "would wait for ever"
        self._clock.sleep(timeout, self.is_set)
        return self.is_set()


class ClockQueue(queue.Queue):
    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self._clock = clock

    def get(self, block=True, timeout=None):
        self._clock.sleep(timeout, lambda: not self.empty())
        return super().get(block=False)


class FakeSpotify(requests.adapters.BaseAdapter):
    """Spotify's servers as the app sees them. Refresh tokens work once, like the real ones for this kind of login."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []          # "PUT /v1/me/player/play", in the order they came
        self.bodies: list[dict] = []        # what was sent with each of them (form, JSON or query)
        self.answers: dict[str, Callable] = {}  # call -> function of the request: a status, (status, JSON) or an exception
        self.lost: dict[str, object] = {}   # call -> what comes instead of its answer, although it was carried out
        self.on_the_way: Callable[[str], object] = lambda call: None  # before each answer
        self.done: Callable[[str], object] = lambda what: None  # "play", "pause", "next", "previous" was carried out
        self.refresh_tokens: set[str] = set()
        self.access_tokens: dict[str, str] = {}  # -> whose
        self.user = "me"
        self.player: dict | None = {"is_playing": True, "item": SONG, "progress_ms": 1000, "shuffle_state": False,
                                    "repeat_state": "off", "currently_playing_type": "track",
                                    "device": {"name": "This-PC", "type": "Computer", "is_active": True}}
        self.devices: list[dict] = []
        self.liked: set[str] = set()
        self._count = 0
        self._lock = threading.Lock()

    def count(self, call: str) -> int:
        return self.calls.count(call)

    def token(self, expires_in: int = 3600) -> dict:
        """A login that works."""
        with self._lock:
            self._count += 1
            access, refresh = f"access{self._count}", f"refresh{self._count}"
            self.access_tokens[access] = self.user
            self.refresh_tokens.add(refresh)
        return {"access_token": access, "refresh_token": refresh, "expires_in": expires_in, "token_type": "Bearer"}

    def close(self) -> None:
        pass

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        assert timeout, f"{request.method} {request.url} would wait for ever"
        url = urlsplit(request.url)
        call = f"{request.method} {url.path.rstrip('/')}"
        body = request.body or ""
        body = body.decode() if isinstance(body, bytes) else body
        sent = dict(parse_qsl(url.query))
        if body:
            sent |= json.loads(body) if body.startswith("{") else dict(parse_qsl(body))
        with self._lock:
            self.calls.append(call)
            self.bodies.append(sent)
        self.on_the_way(call)
        answer = self.answers.get(call)
        result = answer(sent) if answer else self._answer(call, url, sent, request)
        result = self.lost.get(call, result)
        if isinstance(result, Exception):
            result.request = request  # type: ignore[attr-defined]
            raise result
        status, data = result if isinstance(result, tuple) else (result, None)
        r = requests.Response()
        r.status_code, r.url, r.request = status, request.url, request
        if isinstance(data, tuple):
            r.headers.update(data[1])
            data = data[0]
        r.raw = io.BytesIO(b"" if data is None else json.dumps(data).encode())
        return r

    # ---- what it answers unless told otherwise ----

    def _answer(self, call: str, url, sent: dict, request):
        if url.netloc == "accounts.spotify.com":
            return self._login(sent)
        if url.netloc != "api.spotify.com":
            return 404
        user = self.access_tokens.get(request.headers.get("Authorization", "").removeprefix("Bearer "))
        if user is None:
            return 401, {"error": {"status": 401, "message": "The access token expired"}}
        if call == "GET /v1/me":
            return 200, {"id": user, "display_name": user.title(), "images": []}
        if call == "GET /v1/me/player":
            return (200, self.player) if self.player else 204
        if call == "GET /v1/me/player/devices":
            return 200, {"devices": self.devices}
        if call in ("PUT /v1/me/player/play", "PUT /v1/me/player/pause", "POST /v1/me/player/next",
                    "POST /v1/me/player/previous"):
            if self.player is None and not sent.get("device_id"):
                return 404, {"error": {"status": 404, "message": "No active device found", "reason": "NO_ACTIVE_DEVICE"}}
            if self.player:
                self.player = self.player | {"is_playing": not call.endswith("pause")}
            self.done(call.rpartition("/")[2])
            return 204
        if call in ("PUT /v1/me/player/shuffle", "PUT /v1/me/player/repeat", "PUT /v1/me/player/volume"):
            return 204
        if call == "GET /v1/me/library/contains":
            return 200, [uri in self.liked for uri in sent["uris"].split(",")]
        if call in ("PUT /v1/me/library", "DELETE /v1/me/library"):
            uris = set(sent["uris"].split(","))
            self.liked = self.liked | uris if call.startswith("PUT") else self.liked - uris
            return 200
        if call == "GET /v1/me/playlists":
            offset = int(sent.get("offset", 0))
            lists = [{"id": f"p{k}", "name": f"List {k}", "owner": {"id": user if k % 2 else "other"}} for k in range(70)]
            more = f"https://api.spotify.com/v1/me/playlists?offset={offset + 50}&limit=50"
            return 200, {"items": lists[offset:offset + 50], "next": more if offset + 50 < len(lists) else None}
        if call.startswith("POST /v1/playlists/") and call.endswith("/items"):
            return 201, {"snapshot_id": "x"}
        return 404, {"error": {"status": 404, "message": "Service not found"}}

    def _login(self, sent: dict):
        if sent["grant_type"] == "authorization_code":
            return 200, self.token() | {"scope": self.scope}
        with self._lock:
            known = sent["refresh_token"] in self.refresh_tokens
            self.refresh_tokens.discard(sent["refresh_token"])
        if not known:
            return 400, {"error": "invalid_grant", "error_description": "Refresh token revoked"}
        return 200, self.token() | {"scope": self.scope}

    scope = ""  # what the app asked for


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


BUTTONS = ("like", "multi", "playlist", "previous", "pause", "next")


class FakeKeyboard:
    """The keyboard at the other end of the cable, as hidapi shows it. After each report it waits for a '7' before
    it sends the next one; a '1' asks for a report."""

    def __init__(self, version: int = 8, volume: int = 40) -> None:
        self.version, self.volume = version, volume
        self.plugged = True
        self.is_open = False
        self.refuses = False         # to be opened: another program has it
        self.got: list[bytes] = []   # what the app sent, without the padding
        self.clock: Clock | None = None  # instead of the real time
        self._keys = [0] * 6
        self._reports: list[bytes] = []
        self._waits = False          # for the '7'
        self._news = threading.Condition()

    def listed(self) -> dict:
        """Its entry in hid.enumerate()."""
        return {"vendor_id": 0x239A, "product_id": 0xCAFE, "usage_page": 0xFF00, "usage": 1, "interface_number": 2,
                "product_string": "Pepinot" if self.version >= 7 else "Melopee", "path": b"keyboard"}

    # ---- what is done to it ----

    def press(self, *names: str) -> None:
        for name in names:
            self._keys[BUTTONS.index(name)] = 1
        self._report()

    def release(self, *names: str) -> None:
        for name in names:
            self._keys[BUTTONS.index(name)] = 0
        self._report()

    def tap(self, name: str) -> None:
        self.press(name)
        self.release(name)

    def turn(self, volume: int) -> None:
        self.volume = volume
        self._report()

    def unplug(self) -> None:
        with self._news:
            self.plugged = False
            self._news.notify_all()

    def plug_in(self) -> None:
        self.plugged, self._keys, self._reports, self._waits = True, [0] * 6, [], False

    def _report(self) -> None:
        data = bytearray(64)
        data[0:6], data[6] = bytes(self._keys), self.volume
        if self.version:
            data[8] = self.version
            data[10:12] = (4095 - self.volume * 40).to_bytes(2, "little")
        with self._news:
            self._reports.append(bytes(data))
            self._news.notify_all()

    # ---- what the app sent ----

    def commands(self, letters: str) -> list[str]:
        """The texts that came with these commands, such as "23" for artist and title."""
        return [g[1:].decode("utf-8", "replace") for g in list(self.got) if chr(g[0]) in letters]

    @property
    def shows(self) -> tuple[str, str]:
        """(artist, title) on its screen."""
        return tuple((self.commands(c) or [""])[-1] for c in "23")  # type: ignore[return-value]

    @property
    def popups(self) -> list[str]:
        return self.commands("4")

    # ---- hid.device ----

    def open_path(self, path: bytes) -> None:
        if self.refuses or not self.plugged:
            raise OSError("open failed")
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def write(self, data: bytes) -> int:
        if not self.is_open:
            raise ValueError("not open")
        if not self.plugged:
            return -1
        assert len(data) == 65 and data[0] == 0
        self.got.append(bytes(data[1:]).rstrip(b"\0"))
        if data[1:2] == b"7":
            with self._news:
                self._waits = False
                self._news.notify_all()
        elif data[1:2] == b"1":
            self._report()
        return len(data)

    def read(self, size: int, timeout_ms: int = 0) -> list[int]:
        if not self.is_open:
            raise ValueError("not open")
        def news():
            return not self.plugged or self._reports and not self._waits

        if self.clock:
            self.clock.sleep(timeout_ms / 1000, news)
        with self._news:
            if not self.clock:
                self._news.wait_for(news, timeout_ms / 1000)
            if not self.plugged:
                raise OSError("read error")
            if not self._reports or self._waits:
                return []
            self._waits = True
            return list(self._reports.pop(0)[:size])


class FakeBoard:
    """The keyboard's chip as the updater sees it: running its own program, in its boot mode (a USB drive) or
    running the backup helper. It has a clock of its own, so that nothing really waits.

    `fails` says what goes wrong."""

    FLASH_START, BLOCK = 0x10000000, 2048

    def __init__(self, flash: bytes, version: int, fails: str = "") -> None:
        self.flash, self.version, self.fails = flash, version, fails
        self.state = "running"   # "boot", "helper", "gone"
        self.now = 0.0
        self.comes: tuple[float, str] | None = None  # a restart: when, and into which state
        self.history: list[str] = []
        self.asked_for: dict[int, int] = {}  # block -> how often it was read
        self.written = False
        self.before_writing = lambda: None
        self._sends: list[bytes] = []

    # ---- time ----

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.comes and self.now >= self.comes[0]:
            self.state, self.comes = self.comes[1], None
            self.history.append(self.state)

    def strftime(self, _format: str) -> str:
        return f"2026-01-01 00.00.{int(self.now) % 60:02}"

    def _restart(self, into: str) -> None:
        self.state, self.comes = "restarting", (self.now + 2, into)

    # ---- the serial port and the drive ----

    def port(self) -> str | None:
        return "COM4" if self.state == "running" else None

    def touch(self, _port: str) -> None:
        self._restart("gone" if self.fails == "no boot mode" else "boot")

    def drives(self) -> list[str]:
        self.sleep(0)
        return ["X:/"] if self.state == "boot" else []

    def copy(self, uf2: bytes, _drive, progress=lambda share: None) -> None:
        """updater.copy_uf2()"""
        assert self.state == "boot"
        start = int.from_bytes(uf2[12:16], "little")
        if start >= 0x20000000:  # runs from memory only
            self._restart("gone" if self.fails == "helper doesn't start" else "helper")
            return
        self.before_writing()
        self.written = True
        for i in range(0, len(uf2), 512):
            if self.fails == "stops in the middle" and i > len(uf2) // 2:
                self.state = "gone"
                raise self.copy_error("Copying to the keyboard failed: Input/output error")
            at = int.from_bytes(uf2[i + 12:i + 16], "little") - self.FLASH_START
            self.flash = self.flash[:at] + uf2[i + 32:i + 288] + self.flash[at + 256:]
            progress((i + 512) / len(uf2))
        self.version = self.version if self.fails == "still the old version" else 8
        self._restart("gone" if self.fails == "doesn't come back" else "running")

    copy_error: type[Exception] = OSError

    # ---- the helper's USB side (hid.device) ----

    def open_path(self, _path) -> None:
        pass

    def close(self) -> None:
        pass

    def write(self, data: bytes) -> int:
        assert len(data) == 65 and data[0] == 0
        if self.state != "helper":
            return -1
        command, n = data[1:2], int.from_bytes(data[2:4], "little")
        if command == b"I":
            self._sends = [b"I\x01\0\0" + len(self.flash).to_bytes(4, "little")]
        elif command == b"R":
            self._restart("running")
        elif command == b"B":
            self._restart("gone" if self.fails == "no second boot mode" else "boot")
        elif command == b"S":
            self.asked_for[n] = first = self.asked_for.get(n, 0) + 1
            if self.fails == "unplugged while reading" and n == 5:
                self.state = "gone"
                return len(data)
            block = self.flash[n * self.BLOCK:(n + 1) * self.BLOCK]
            blank = block.count(0xFF) == len(block)
            self._sends = [b"H\0" + n.to_bytes(2, "little") + bytes([blank, 0, 0, 0]) + zlib.crc32(block).to_bytes(4, "little")]
            if not blank:
                parts = [b"D" + bytes([i]) + n.to_bytes(2, "little") + block[i * 60:(i + 1) * 60] for i in range(35)]
                if self.fails == "reports get lost" and first == 1 and n % 3 == 0:
                    del parts[n % 35]
                if self.fails == "bits flip" and first == 1 and n % 3 == 0:
                    parts[7] = parts[7][:9] + bytes([parts[7][9] ^ 4]) + parts[7][10:]
                if self.fails == "a block can't be read" and n == 5:
                    del parts[3]
                self._sends += parts
        return len(data)

    def read(self, _size: int, timeout_ms: int = 0) -> list[int]:
        if self._sends and self.state == "helper":
            return list(self._sends.pop(0).ljust(64, b"\0"))
        if self.state != "helper":
            raise OSError("read error")
        self.sleep(timeout_ms / 1000)
        return []
