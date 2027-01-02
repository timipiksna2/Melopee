"""Starting the app: one copy at a time, and never nothing at all without a word."""

import ctypes
import logging
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

import melopee.__main__ as start
from melopee import autostart, launcher
from melopee.__main__ import SingleInstance


@pytest.fixture
def port(monkeypatch) -> int:
    """A port of its own: the real app may be running meanwhile."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        number = s.getsockname()[1]
    monkeypatch.setattr(start, "INSTANCE_PORT", number)
    monkeypatch.setattr(start, "ANSWER_S", 0.3)
    return number


def close(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)  # wakes up who waits for a connection
    except OSError:
        pass
    sock.close()


@pytest.fixture
def first(port):
    """The copy that runs already."""
    copy = SingleInstance()
    assert copy.primary
    copy.shown = threading.Event()
    copy.on_show = copy.shown.set
    yield copy
    close(copy._sock)


class Somebody:
    """Another program that has the port, or an old version of this one."""

    def __init__(self, port: int, answer) -> None:
        self.heard: list[bytes] = []
        self.sock = socket.create_server(("127.0.0.1", port))
        self.answer = answer
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                self.heard.append(conn.recv(16))
                self.answer(conn)


@pytest.fixture
def somebody(port):
    there = []

    def make(answer) -> Somebody:
        there.append(Somebody(port, answer))
        return there[-1]

    yield make
    for s in there:
        close(s.sock)


@pytest.fixture
def app(monkeypatch, app_dir):
    """main(), with nothing real behind it. .did tells what it got to, .told what the user was told."""
    app = types.SimpleNamespace(did=[], told=[], yes=False, run=None)

    class NoService:
        def __init__(self, cfg) -> None:
            self.config = cfg

        def start(self) -> None:
            app.did.append("service")

        def stop(self) -> None:
            app.did.append("stop")

    class User32:
        @staticmethod
        def MessageBoxW(_window, text, _title, flags) -> int:
            app.told.append(text)
            return 6 if flags & 0x4 and app.yes else 7 if flags & 0x4 else 1

    libraries = ctypes.WinDLL
    monkeypatch.setattr(ctypes, "WinDLL",
                        lambda name, *a, **kw: User32 if name == "user32" else libraries(name, *a, **kw))
    window = types.ModuleType("melopee.gui")
    window.run = lambda service, start_hidden, instance: app.did.append("window")
    monkeypatch.setitem(sys.modules, "melopee.gui", window)
    monkeypatch.setattr(start, "Service", NoService)
    monkeypatch.setattr(start, "setup_logging", lambda debug: app.did.append("log"))
    monkeypatch.setattr(launcher, "ensure", lambda: None)
    monkeypatch.setattr(autostart, "bring_over", lambda: None)
    monkeypatch.setattr(autostart, "refresh", lambda: None)

    def run(*args: str) -> None:
        monkeypatch.setattr(sys, "argv", ["melopee", *args])
        start.main()

    app.run = run
    return app


STARTED = ["log", "service", "window", "stop"]


def test_the_only_copy_starts(port, app):
    app.run()
    assert app.did == STARTED and app.told == []


def test_a_second_copy_brings_up_the_window_of_the_first(first, app):
    app.run()
    assert first.shown.wait(2) and first.asked
    assert app.did == [] and app.told == []


def test_the_window_of_an_old_version_comes_up_too(somebody, app):
    """Up to 0.31 it knows only the word "show", and doesn't answer."""
    old = somebody(lambda conn: None)
    app.run()
    assert old.heard[-1] == b"show" and app.did == [] and app.told == []


def test_an_old_version_still_brings_up_the_window(first, port):
    with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
        s.sendall(b"show")
    assert first.shown.wait(2)


def test_open_for_another_user_of_the_pc(first, app, monkeypatch):
    """Two people signed in on one PC. The double-click did nothing, and the window opened for the other one."""
    monkeypatch.setattr(start, "_session", lambda: b"1" if threading.current_thread().name == "instance" else b"2")
    app.run()
    assert not first.shown.wait(0.2) and not first.asked
    assert len(app.told) == 1 and "another user" in app.told[0]
    assert "window" not in app.did


@pytest.mark.parametrize("answer", [lambda conn: time.sleep(1), lambda conn: conn.sendall(b"HTTP/1.1 400 Bad")])
@pytest.mark.parametrize("yes", [False, True])
def test_a_copy_that_hangs_or_another_program_on_the_port(somebody, app, answer, yes):
    """It ended without a window, a message or a line in the log, however often it was started."""
    somebody(answer)
    app.yes = yes
    app.run()
    assert len(app.told) == 1 and "doesn't answer" in app.told[0]
    assert ("window" in app.did) is yes


@pytest.mark.parametrize("how", ["--minimized", "--headless"])
def test_no_question_at_sign_in(somebody, app, how, caplog):
    """Nobody has asked for the app then. The log tells."""
    somebody(lambda conn: time.sleep(1))
    with caplog.at_level(logging.WARNING):
        app.run(how)
    assert app.told == [] and app.did == ["log"] and "Not started" in caplog.text


def test_a_port_that_windows_keeps_for_itself(port, app, monkeypatch, caplog):
    def refuse(_sock, _address):
        raise PermissionError(10013, "An attempt was made to access a socket in a way forbidden by its permissions")

    monkeypatch.setattr(socket.socket, "bind", refuse)
    with caplog.at_level(logging.WARNING):
        app.run()
    assert app.did == STARTED and app.told == [] and str(port) in caplog.text


def test_the_first_copy_closes_just_then(port, app, monkeypatch):
    """The port is free again when the second one asks: then it is the first."""
    first = SingleInstance()

    def ask():
        close(first._sock)
        return None

    got = []
    monkeypatch.setattr(SingleInstance, "ask_primary_to_show", staticmethod(ask))
    monkeypatch.setattr(sys.modules["melopee.gui"], "run", lambda service, start_hidden, instance: got.append(instance))
    app.run()
    assert got[0].primary
    close(got[0]._sock)


def test_ctrl_c_ends_it_without_a_window(port, app):
    """Windows doesn't interrupt a wait that has no end."""
    waits = []
    wait = threading.Event.wait

    def watched(event, timeout=None):
        if threading.current_thread() is threading.main_thread():
            waits.append(timeout)
        return wait(event, 3 if timeout is None else timeout)

    threading.Timer(0.3, lambda: signal.raise_signal(signal.SIGINT)).start()
    threading.Event.wait = watched
    try:
        app.run("--headless")
    finally:
        threading.Event.wait = wait
    assert app.did == ["log", "service", "stop"]
    assert waits[-1] is not None


# ---- the log of crashes ----

@pytest.fixture
def logs(monkeypatch, app_dir):
    monkeypatch.setattr(start, "APP_DIR", app_dir)
    monkeypatch.setattr(start, "LOG_PATH", app_dir / "app.log")
    monkeypatch.setattr(start, "_crash_file", None)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(start.faulthandler, "enable", lambda *a, **kw: None)
    yield app_dir
    if start._crash_file:
        start._crash_file.close()


def test_the_crash_log_does_not_grow_without_end(logs):
    """Windows also reports errors there that somebody has dealt with, 24 kB each."""
    (logs / "crash.log").write_bytes(b"x" * 2_000_000)
    (logs / "crash.old.log").write_bytes(b"from before")
    start.setup_logging(False)
    assert (logs / "crash.log").stat().st_size == 0
    assert (logs / "crash.old.log").stat().st_size == 2_000_000


def test_a_small_crash_log_stays(logs):
    (logs / "crash.log").write_text("the last crash")
    start.setup_logging(False)
    assert (logs / "crash.log").read_text() == "the last crash"
    assert not (logs / "crash.old.log").exists()


# ---- Start with Windows ----

def words(command: str) -> list[str]:
    """As Windows takes a command apart: none of the words has a quotation mark in it."""
    return [quoted or plain for quoted, plain in re.findall(r'"([^"]*)"|(\S+)', command)]


@pytest.mark.parametrize("folder", ["Melopee", "O'Brien's things", "Kaikki & muut", "Müsli, 日本語", "it's r'quoted'"])
def test_start_with_windows_from_any_folder(tmp_path, monkeypatch, folder):
    """With an apostrophe in the path nothing started, and the switch in the settings still said that it was on."""
    package = tmp_path / folder / "melopee"
    package.mkdir(parents=True)
    shutil.copy2(Path(autostart.__file__).with_name("start.py"), package)
    (package / "__init__.py").touch()
    (package / "__main__.py").write_text("import sys\nfrom . import config\nprint(__name__, config.HERE, sys.argv[1:])")
    (package / "config.py").write_text("HERE = 'ours'")
    monkeypatch.setattr(autostart, "__file__", str(package / "autostart.py"))
    monkeypatch.setattr(launcher, "ensure", lambda: Path(sys.executable))
    done = subprocess.run(words(autostart.command()), capture_output=True, text=True, cwd=tmp_path, timeout=30)
    assert done.stdout.strip() == "__main__ ours ['--minimized']", done.stderr


def test_the_command_is_short_enough_for_windows(tmp_path, monkeypatch):
    """It takes at most 260 characters there. The folder is in it twice."""
    package = Path(autostart.__file__).parent
    monkeypatch.setattr(launcher, "ensure", lambda: package.parent / ".venv" / "Scripts" / "Melopee.exe")
    command, home = autostart.command(), str(package.parent)
    assert command.count(home) == 2
    assert len(command.replace(home, "C:\\" + "x" * 87)) <= 260
