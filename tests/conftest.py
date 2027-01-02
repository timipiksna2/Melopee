"""Keeps the tests away from everything real: the settings and login of whoever runs them, the keyboard, Spotify,
the media keys, the volume and the registry. A test that would reach one of those fails instead."""

from __future__ import annotations

import ctypes
import os
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

WINDOWS = sys.platform == "win32"
WINDOW_TESTS = os.environ.get("MELOPEE_WINDOW_TESTS") == "1"

# Before anything of the app is imported: it looks up its folder once, at the import.
_elsewhere = tempfile.TemporaryDirectory(prefix="melopee-tests-", ignore_cleanup_errors=True)
os.environ["APPDATA"] = os.environ["LOCALAPPDATA"] = _elsewhere.name
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):  # as __main__ does
    os.environ.setdefault(_var, "1")

if not WINDOWS:  # nearly everything can be tested elsewhere too
    os.environ["HOME"] = _elsewhere.name  # customtkinter copies its fonts there
    sys.modules["winreg"] = MagicMock()
    ctypes.WinDLL = ctypes.windll = MagicMock()  # type: ignore[attr-defined,misc]
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE  # type: ignore[attr-defined]

import hid  # noqa: E402
import requests  # noqa: E402
from fakes import FakeKeyboard, FakeSpotify  # noqa: E402

from melopee import (  # noqa: E402
    appupdate,
    autostart,
    config,
    launcher,
    mediakeys,
    old_driver,
    spotify_client,
    spotify_window,
    updater,
    volume,
)

assert config.APP_DIR.is_relative_to(_elsewhere.name), "the tests must not see the real settings"


def pytest_collection_modifyitems(items) -> None:
    for item in items:
        if not WINDOWS and item.get_closest_marker("windows"):
            item.add_marker(pytest.mark.skip(reason="needs Windows"))
        if item.get_closest_marker("gui") and not WINDOW_TESTS:
            item.add_marker(pytest.mark.skip(reason="opens windows: only with MELOPEE_WINDOW_TESTS=1"))


def _forbidden(what: str):
    def fail(*args, **_kw):
        raise AssertionError(f"A test tried to {what}: {args!r}")

    return fail


@pytest.fixture(autouse=True)
def app_dir(tmp_path, monkeypatch) -> Path:
    """An empty settings folder of its own for every test, and nothing real within reach."""
    folder = tmp_path / "settings"
    folder.mkdir()
    for module, name, path in (
            (config, "APP_DIR", folder), (config, "CONFIG_PATH", folder / "config.json"),
            (config, "TOKEN_CACHE", folder / "token.json"), (config, "LOG_PATH", folder / "app.log"),
            (spotify_client, "TOKEN_CACHE", folder / "token.json"),
            (updater, "BACKUPS", folder / "backups"),
            (appupdate, "RESULT", folder / "update.json")):
        monkeypatch.setattr(module, name, path)

    monkeypatch.setattr(hid, "enumerate", lambda *_a, **_kw: [])
    monkeypatch.setattr(hid, "device", _forbidden("open a USB device"))
    monkeypatch.setattr(updater, "serial_port", lambda: None)
    monkeypatch.setattr(updater, "boot_drives", lambda: [])
    monkeypatch.setattr(updater, "_touch", _forbidden("restart a board"))
    monkeypatch.setattr(volume, "SystemVolume", _forbidden("change the volume"))
    monkeypatch.setattr(volume.PeakMeter, "__init__", lambda self: None)  # the window's second choice for its bars
    monkeypatch.setattr(volume.PeakMeter, "get", lambda self: 0.5)
    monkeypatch.setattr(spotify_window, "read_title", lambda: None)
    monkeypatch.setattr(spotify_window, "is_open", lambda: spotify_window.read_title() is not None)
    monkeypatch.setattr(old_driver, "running", lambda *_a: False)
    monkeypatch.setattr(autostart, "enable", _forbidden("start the app with Windows"))
    monkeypatch.setattr(autostart, "disable", _forbidden("change what starts with Windows"))
    monkeypatch.setattr(launcher, "ensure", _forbidden("make a launcher"))
    monkeypatch.setattr(appupdate, "_start", _forbidden("start a program"))
    monkeypatch.setattr("webbrowser.open", _forbidden("open the browser"))
    if WINDOWS:
        import winreg

        monkeypatch.setattr(os, "startfile", _forbidden("open a file"))
        for name in ("CreateKey", "CreateKeyEx", "SetValue", "SetValueEx", "DeleteValue", "DeleteKey", "DeleteKeyEx"):
            monkeypatch.setattr(winreg, name, _forbidden("write to the registry"))

    connect, look_up = socket.socket.connect, socket.getaddrinfo

    def only_here(sock, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"A test tried to reach the network: {address}")
        return connect(sock, address)

    def only_this_pc(host, *args, **kw):
        if host not in (None, "", "127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"A test tried to reach the network: {host}")
        return look_up(host, *args, **kw)

    monkeypatch.setattr(socket.socket, "connect", only_here)
    monkeypatch.setattr(socket, "getaddrinfo", only_this_pc)
    return folder


@pytest.fixture(autouse=True)
def media_keys(monkeypatch) -> list[str]:
    """The media keys that were pressed, instead of pressing them."""
    pressed: list[str] = []
    monkeypatch.setattr(mediakeys, "press", lambda action: pressed.append(action) or True)
    return pressed


@pytest.fixture
def spotify(monkeypatch) -> FakeSpotify:
    """Spotify's servers: every request the app makes with requests or spotipy ends up here."""
    fake = FakeSpotify()
    monkeypatch.setattr(requests.Session, "get_adapter", lambda self, url: fake)
    return fake


@pytest.fixture
def keyboard(monkeypatch) -> FakeKeyboard:
    """A keyboard that is plugged in."""
    fake = FakeKeyboard()

    def listed(vendor_id: int = 0, product_id: int = 0) -> list[dict]:
        d = fake.listed()
        fits = fake.plugged and vendor_id in (0, d["vendor_id"]) and product_id in (0, d["product_id"])
        return [d] if fits else []

    monkeypatch.setattr(hid, "enumerate", listed)
    monkeypatch.setattr(hid, "device", lambda: fake)
    return fake
