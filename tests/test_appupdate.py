"""Updating the app: only what an update made itself is ever deleted, and an interrupted one leaves a whole program."""

import os
import shutil
import stat
import sys
import threading
import time
import types
import zipfile

import pytest

import melopee.__main__ as start
from melopee import appupdate, brand, updater
from melopee.appupdate import EXE, NEW, OLD, READY, RUNS, Release, UpdateError


def program(folder, version: str):
    (folder / "_internal").mkdir(parents=True)
    (folder / EXE).write_text(version)
    (folder / "_internal" / "library").write_text(version)
    return folder


def version_in(folder) -> tuple[str, str]:
    return (folder / EXE).read_text(), (folder / "_internal" / "library").read_text()


@pytest.fixture(autouse=True)
def no_update_yet():
    appupdate._begun.clear()


@pytest.fixture
def app(tmp_path, monkeypatch):
    folder = program(tmp_path / "app", "old")
    monkeypatch.setattr(appupdate, "home", lambda: folder)
    monkeypatch.setattr(threading.Thread, "start", lambda thread: thread.run())  # tidy() works in the background
    return folder


def files_in(folder) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


@pytest.mark.parametrize("name", [NEW, OLD])
@pytest.mark.parametrize("files", [["notes.txt"], ["notes.txt", "ready"], [EXE, "notes.txt"], ["new.zip", "photo.jpg"]])
def test_folders_of_somebody_else_stay(app, name, files):
    (app / name).mkdir()
    for f in files:
        (app / name / f).write_text("mine")
    appupdate.tidy()
    assert files_in(app / name) == sorted(files)


def test_what_an_update_left_behind_goes(app):
    appupdate.swap(program(app / NEW / READY, "new"), app, patience=0)
    assert version_in(app) == ("new", "new") and version_in(app / OLD) == ("old", "old")
    appupdate.tidy()
    assert files_in(app) == sorted([EXE, "_internal"])


def test_what_version_0_31_left_behind_goes(app):
    """It didn't write down what it had made."""
    program(app / NEW / brand.SLUG, "new")
    (app / NEW / READY).mkdir()
    (app / NEW / RUNS).touch()
    (app / NEW / "new.zip").write_text("half")
    program(app / OLD, "older")
    appupdate.tidy()
    assert files_in(app) == sorted([EXE, "_internal"])


def test_a_file_put_into_our_folder_stays(app):
    appupdate.swap(program(app / NEW / READY, "new"), app, patience=0)
    (app / OLD / "notes.txt").write_text("mine")
    appupdate.tidy()
    assert files_in(app / OLD) == ["notes.txt"]


def test_the_list_can_not_name_anything_outside(app, tmp_path):
    (tmp_path / "precious.txt").write_text("mine")
    appupdate.swap(program(app / NEW / READY, "new"), app, patience=0)
    (app / OLD / appupdate.MADE).write_text(f"..\n../{EXE}\n../../precious.txt\n{tmp_path / 'precious.txt'}\n.\n\n")
    appupdate.tidy()
    assert version_in(app) == ("new", "new") and (tmp_path / "precious.txt").exists()


def test_a_foreign_folder_in_the_way_stops_the_change_before_it_starts(app):
    (app / OLD).mkdir()
    (app / OLD / "notes.txt").write_text("mine")
    with pytest.raises(OSError, match=OLD):
        appupdate.swap(program(app / NEW / READY, "new"), app, patience=0)
    assert version_in(app) == ("old", "old") and files_in(app / OLD) == ["notes.txt"]


@pytest.mark.parametrize("name", [NEW, OLD])
def test_a_foreign_folder_in_the_way_is_told_before_downloading(app, name, monkeypatch):
    (app / name).mkdir()
    (app / name / "notes.txt").write_text("mine")
    monkeypatch.setattr(appupdate, "download", lambda *a: pytest.fail("downloaded"))
    with pytest.raises(UpdateError, match=name):
        appupdate.prepare(Release("9.0", "", 1, "", ""), app)
    assert files_in(app / name) == ["notes.txt"]


@pytest.mark.parametrize("locked", [EXE, "_internal"])
def test_a_locked_file_puts_everything_back(app, monkeypatch, locked):
    source, rename = program(app / NEW / READY, "new"), os.rename

    def busy(a, b):
        if a == source / locked:
            raise PermissionError(13, "in use")
        rename(a, b)

    monkeypatch.setattr(os, "rename", busy)
    with pytest.raises(OSError):
        appupdate.swap(source, app, patience=0)
    assert version_in(app) == ("old", "old")


# ---- files that somebody else has open ----

@pytest.fixture
def clock(monkeypatch):
    """Time that passes only while the app waits. .looks notes at every wait which program is in the folder."""
    clock = types.SimpleNamespace(now=0.0, looks=[], app=None)

    def sleep(seconds: float) -> None:
        whole = [(clock.app / n).exists() for n in (EXE, "_internal")]
        clock.looks.append(version_in(clock.app) if all(whole) else None)
        clock.now += seconds

    monkeypatch.setattr(appupdate, "time", types.SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    return clock


def held(monkeypatch, clock, *files, till: float = float("inf")) -> None:
    rename = os.rename

    def busy(a, b):
        if a in files and clock.now < till:
            raise PermissionError(13, "in use")
        rename(a, b)

    monkeypatch.setattr(os, "rename", busy)


@pytest.mark.parametrize("which", ["ready _internal", "ready exe", "app _internal", "app exe"])
def test_there_is_a_program_all_the_time(app, clock, monkeypatch, which):
    """A virus scanner had one new file open, and for up to 20 s there was no Melopee.exe. Turning off the PC in that
    time left nothing that starts."""
    source = program(app / NEW / READY, "new")
    where, name = which.split()
    clock.app = app
    held(monkeypatch, clock, (source if where == "ready" else app) / (EXE if name == "exe" else name), till=5)
    appupdate.swap(source, app)
    assert version_in(app) == ("new", "new") and version_in(app / OLD) == ("old", "old")
    assert clock.looks and set(clock.looks) == {("old", "old")}


def test_a_file_that_stays_open(app, clock, monkeypatch):
    source = program(app / NEW / READY, "new")
    clock.app = app
    held(monkeypatch, clock, source / "_internal")
    with pytest.raises(OSError):
        appupdate.swap(source, app)
    assert 20 <= clock.now < 25
    assert version_in(app) == ("old", "old") and set(clock.looks) == {("old", "old")}
    assert version_in(source) == ("new", "new")


def test_a_file_that_can_not_go_back_at_first(app, clock, monkeypatch):
    """The new library is in use, and the old one too as soon as it has been moved."""
    source = program(app / NEW / READY, "new")
    clock.app = app
    held(monkeypatch, clock, source / "_internal", app / OLD / "_internal", till=30)
    try:
        appupdate.swap(source, app)
    except OSError:
        pass
    assert version_in(app) in (("old", "old"), ("new", "new"))


@pytest.mark.parametrize("name", [EXE, "LICENSE.txt"])
def test_read_only_files_go_too(app, monkeypatch, name):
    """The user had set the folder to read-only: what was left of the first update blocked every later one."""
    unlink = os.unlink

    def as_on_windows(path, *a, **kw):
        if not os.stat(path).st_mode & stat.S_IWRITE:
            raise PermissionError(13, "Access is denied")
        unlink(path, *a, **kw)

    monkeypatch.setattr(appupdate.shutil, "_use_fd_functions", False)  # Windows has none; with them 3.13 fails here
    monkeypatch.setattr(os, "unlink", as_on_windows)
    source = program(app / NEW / READY, "new")
    for folder in (app, source):
        (folder / "LICENSE.txt").write_text("MIT")
    os.chmod(app / name, stat.S_IREAD)
    appupdate.swap(source, app, patience=0)
    appupdate.tidy()
    assert files_in(app) == sorted([EXE, "_internal", "LICENSE.txt"])


def test_cleaning_up_leaves_a_new_update_alone(tmp_path, monkeypatch):
    """The leftovers were in use for a moment after the start. Who pressed Update then lost the new files again."""
    folder = program(tmp_path / "app", "old")
    monkeypatch.setattr(appupdate, "home", lambda: folder)
    appupdate.swap(program(folder / NEW / READY, "new"), folder, patience=0)
    clear, tries = appupdate._clear, []

    def busy(what):
        if threading.current_thread().name == "tidy":
            tries.append(what)
            if len(tries) < 3:
                raise PermissionError(13, "in use")
        clear(what)

    def download(_release, to, progress):
        time.sleep(0.8)  # meanwhile the clean-up tries again
        with zipfile.ZipFile(to, "w") as z:
            z.writestr(f"{brand.SLUG}/{EXE}", "newer")
            z.writestr(f"{brand.SLUG}/_internal/library", "newer")

    monkeypatch.setattr(appupdate, "_clear", busy)
    monkeypatch.setattr(appupdate, "download", download)
    appupdate.tidy()
    new = appupdate.prepare(Release("9.0.0", "", 1, "", ""), folder)
    for t in threading.enumerate():
        if t.name == "tidy":
            t.join(10)
    assert version_in(new.parent) == version_in(folder / NEW / READY) == ("newer", "newer")


# ---- is the .exe complete? ----

@pytest.fixture
def packed(tmp_path, monkeypatch):
    """The program's files as they are in the download, where --self-test looks at them."""
    package = tmp_path / "_internal" / "app"
    shutil.copytree(updater.ASSETS, package / "assets")
    for name in ("CHANGELOG.md", "ABOUT.md"):
        (package.parent / name).write_text("# Text")
    monkeypatch.setattr(updater, "ASSETS", package / "assets")
    monkeypatch.setattr(appupdate, "_window_works", lambda: None)
    monkeypatch.setattr(sys, "argv", ["app", "--self-test"])
    for name in ("pystray", "pystray._win32", "soundcard", "comtypes", "pycaw", "pycaw.pycaw"):  # they need Windows
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    (tmp_path / "here").mkdir()
    monkeypatch.chdir(tmp_path / "here")
    return package


def self_test() -> int:
    with pytest.raises(SystemExit) as end:
        start.main()
    return end.value.code


def test_a_whole_program_passes_its_test(packed):
    assert self_test() == 0 and not list(packed.parent.parent.glob("here/*"))


@pytest.mark.parametrize("missing", ["assets/logo.png", "assets/pepinot.uf2", "assets/fonts/Lexend-400.ttf", "../ABOUT.md"])
def test_a_missing_file_is_noticed_before_a_user_does(packed, missing):
    (packed / missing).unlink()
    assert self_test() == 1
    assert "Traceback" in (packed.parent.parent / "here" / "self-test.txt").read_text()


@pytest.mark.parametrize("missing", ["soundcard", "comtypes", "pycaw.pycaw", "hid", "psutil"])
def test_a_missing_library_is_noticed(packed, monkeypatch, missing):
    """Everything is installed on the PC where the .exe is made, so nobody would see it there."""
    monkeypatch.setitem(sys.modules, missing, None)
    assert self_test() == 1


def test_a_damaged_firmware_file_is_noticed(packed):
    firmware = packed / "assets" / "pepinot.uf2"
    firmware.write_bytes(firmware.read_bytes()[:-512])
    assert self_test() == 1
