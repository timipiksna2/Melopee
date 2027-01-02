"""Updates the app itself from its releases on GitHub. Only for the downloaded program (the .exe).

1. The release's .zip is downloaded next to the app and must be exactly the file that GitHub lists (SHA-256).
2. It is unpacked, twice: one copy is started with --finish-update, and the old app only closes once that one says
   that it runs on this PC, window and all.
3. Once the old app has closed, the new one moves the old files aside and the second copy in their place, and starts
   the app again. These are only renames, so there is hardly a moment without a working program. If something goes
   wrong, the old files go back and the old version starts.
4. The next start removes what is left over.

Only the program's own files are replaced; other files in the folder, and the settings, stay as they are."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from ctypes import wintypes as wt
from pathlib import Path
from typing import NamedTuple

import requests

from . import __version__, brand
from .config import APP_DIR
from .updater import REPO, UpdateError

log = logging.getLogger(__name__)

EXE = brand.SLUG + ".exe"
NEW, OLD = "update-new", "update-old"  # folders in the app's own folder, while it is being updated
READY, RUNS = "ready", "runs"          # in NEW: the copy that is put in place; the new program's sign that it runs
MADE = "made-by-update.txt"            # in both: what the update put there. Nothing else in them is ever deleted
START_S = 60                           # so long it may take to give it (a virus scanner reads it all first)
RESULT = APP_DIR / "update.json"       # what the new version has to say after its first start
_clearing = threading.Lock()           # only one at a time may remove what is in NEW and OLD
_begun = threading.Event()             # an update makes new files there: what tidy() is after goes with it
MAX_ZIP, MAX_FILES = 200 << 20, 700 << 20
ASK_EVERY_S = 24 * 3600


class Release(NamedTuple):
    version: str
    url: str
    size: int
    sha256: str
    page: str


def number(version: str) -> tuple:
    """For comparing: 0.31.0-alpha < 0.31.0-alpha.2 < 0.31.0 < 0.31.1-alpha. () if it isn't a version."""
    m = re.fullmatch(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})(?:-([a-z]+)\.?(\d{1,4})?)?", version)
    return (int(m[1]), int(m[2]), int(m[3]), m[4] is None, m[4] or "", int(m[5] or 0)) if m else ()


def newest() -> Release | None:
    """The newest release that is newer than this app. Raises if there is no connection."""
    r = requests.get(f"https://api.github.com/repos/{REPO}/releases", params={"per_page": 30}, timeout=8)
    r.raise_for_status()
    best, now = None, number(__version__)
    if not now:
        return None
    for release in r.json():
        for a in release["assets"]:
            name = re.fullmatch(rf"{brand.SLUG}-(.+)-windows\.zip", a["name"])
            digest = re.fullmatch(r"sha256:([0-9a-f]{64})", a.get("digest") or "")
            v = number(name[1]) if name else ()
            if (v and digest and not release["draft"] and v > (number(best.version) if best else now)
                    and 0 < a["size"] <= MAX_ZIP
                    and a["browser_download_url"].startswith(f"https://github.com/{REPO}/releases/download/")):
                page = release["html_url"]
                if not page.startswith(f"https://github.com/{REPO}/releases/"):
                    page = f"https://github.com/{REPO}/releases"
                best = Release(name[1], a["browser_download_url"], a["size"], digest[1], page)
    return best


def home() -> Path | None:
    """The folder of the program; None when the app runs from its source, or its .exe was renamed."""
    exe = Path(sys.executable).resolve()
    ours = getattr(sys, "frozen", False) and exe.name.lower() == EXE.lower() and (exe.parent / "_internal").is_dir()
    return exe.parent if ours else None


def _remove(path: Path) -> None:
    def writable(what, p, _e) -> None:  # Windows doesn't delete read-only files
        os.chmod(p, stat.S_IWRITE)
        what(p)

    if path.is_dir():
        shutil.rmtree(path, onexc=writable)
        return
    try:
        path.unlink(missing_ok=True)
    except PermissionError as e:
        writable(os.unlink, path, e)


def _made(folder: Path) -> list[str]:
    """What an update put into the folder. Somebody else's folder can have the same name."""
    there = {p.name for p in folder.iterdir()}
    if MADE in there:
        return [n for n in (folder / MADE).read_text("utf-8").splitlines() if n in there]
    if folder.name == NEW:  # versions up to 0.31 kept no list: only if nothing else is in there
        ours = there <= {"new.zip", brand.SLUG, READY, RUNS}
    else:  # the program before this one: every part of it has its successor in the app's folder
        ours = EXE in there and all((folder.parent / n).exists() for n in there)
    return sorted(there) if ours else []


def _clear(folder: Path) -> None:
    """Deletes what an update made, and the folder itself if that was all."""
    if folder.is_dir():
        for name in _made(folder):
            _remove(folder / name)
        (folder / MADE).unlink(missing_ok=True)  # last: after an interruption it's still known what is left
        if not any(folder.iterdir()):
            folder.rmdir()


def _claim(folder: Path, names) -> None:
    folder.mkdir()
    (folder / MADE).write_text("\n".join(names), "utf-8")


def _patiently(what, seconds: float = 20.0) -> None:
    """A virus scanner or an open Explorer window can hold a file for a moment."""
    end = time.monotonic() + seconds
    while True:
        try:
            what()
            return
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.3)


# ---- in the old app ----

def download(release: Release, to: Path, progress=lambda share: None) -> None:
    done, digest = 0, hashlib.sha256()
    try:
        with requests.get(release.url, timeout=15, stream=True) as r:
            r.raise_for_status()
            with open(to, "wb") as f:
                for part in r.iter_content(1 << 17):
                    done += len(part)
                    if done > release.size:
                        break
                    f.write(part)
                    digest.update(part)
                    progress(done / release.size)
    except requests.RequestException as e:
        log.warning("app download: %s", e)
        raise UpdateError("The download from GitHub failed. Check your internet connection and try again.") from None
    if done != release.size or digest.hexdigest() != release.sha256:
        raise UpdateError("The download is damaged, so it wasn't used. Try again.")


def unpack(archive: Path, to: Path) -> Path:
    """Returns the folder with the new program."""
    try:
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            if (sum(i.file_size for i in z.infolist()) > MAX_FILES or f"{brand.SLUG}/{EXE}" not in names
                    or any(not n.startswith(brand.SLUG + "/") or ".." in n.split("/") or ":" in n or "\\" in n
                           for n in names)):
                raise UpdateError("The download doesn't look like this app, so it wasn't used.")
            z.extractall(to)
    except zipfile.BadZipFile:
        raise UpdateError("The download is damaged, so it wasn't used. Try again.") from None
    return to / brand.SLUG


def prepare(release: Release, app: Path, report=lambda step, share: None) -> Path:
    """Everything up to the point where the app has to close. Returns the new program."""
    new = app / NEW
    with _clearing:
        _begun.set()
    try:
        for folder in (new, app / OLD):
            _patiently(lambda f=folder: _clear(f), 5)
            if folder.exists():
                raise UpdateError(f"There are other files in the folder {folder.name} next to {EXE}. Move them somewhere "
                                  "else and try again.")
        _claim(new, ("new.zip", brand.SLUG, READY, RUNS))
        if shutil.disk_usage(app).free < release.size * 8:
            raise UpdateError("There isn't enough free space on this drive.")
        report("Downloading", 0.0)
        download(release, new / "new.zip", lambda share: report("Downloading", share))
        report("Unpacking", None)
        exe = unpack(new / "new.zip", new) / EXE
        shutil.copytree(exe.parent, new / READY)
        try:
            (new / "new.zip").unlink()
        except OSError:
            pass  # goes with the folder, at the next start
        return exe
    except PermissionError as e:
        log.warning("update: %s", e)
        if getattr(e, "winerror", None) == 32:
            raise UpdateError("Another program is using the files of the update, maybe a virus scanner. Try again in a "
                              "minute.") from None
        raise UpdateError(f"{brand.NAME} may not write into its own folder. Move the folder somewhere else, such as "
                          "Documents, and try again.") from None
    except OSError as e:
        log.warning("update: %s", e)
        raise UpdateError(f"The new version couldn't be saved: {e.strerror or e}") from None


def _start(exe: Path, *args: str) -> subprocess.Popen:
    """As a program of its own, not as a part of this one."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    k32 = ctypes.WinDLL("kernel32")
    k32.SetDllDirectoryW(None)  # PyInstaller points it at _internal, and the new program would inherit that
    try:
        return subprocess.Popen([str(exe), *args], cwd=exe.parent.anchor, env=env, close_fds=True,
                                creationflags=0x00000008 | 0x00000200)  # detached, new process group
    finally:
        k32.SetDllDirectoryW(getattr(sys, "_MEIPASS", None))


def hand_over(exe: Path, app: Path) -> None:
    """Starts the new program, which waits until this one has closed. Returns once it runs."""
    sign = app / NEW / RUNS
    p = _start(exe, "--finish-update", str(os.getpid()), str(app))
    end = time.monotonic() + START_S
    while not sign.exists():
        if p.poll() is not None:
            raise UpdateError("The new version doesn't start on this PC.")
        if time.monotonic() > end:
            p.kill()
            raise UpdateError("The new version took too long to start.")
        time.sleep(0.1)


class Job(threading.Thread):
    """Everything that happens before the app closes, in the background. The window looks at step, share, done
    and error."""

    def __init__(self, release: Release, app: Path) -> None:
        super().__init__(name="app update", daemon=True)
        self.release, self.app = release, app
        self.step, self.share = "Downloading", None
        self.done, self.error = False, ""

    def _report(self, step: str, share: float | None) -> None:
        self.step, self.share = step, share

    def run(self) -> None:
        try:
            exe = prepare(self.release, self.app, self._report)
            self._report("Starting the new version", None)
            hand_over(exe, self.app)
            log.info("%s %s takes over", brand.NAME, self.release.version)
        except UpdateError as e:
            log.warning("update: %s", e)
            self.error = str(e)
        except OSError as e:
            log.warning("update: %s", e)
            self.error = f"Windows didn't let the new version start: {e.strerror or e}"
        except Exception as e:  # noqa: BLE001
            log.exception("update failed")
            self.error = f"Something went wrong: {e}"
        finally:
            self.done = True


# ---- in the new program ----

def _ended(pid: int, seconds: float) -> bool:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wt.HANDLE
    k32.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    k32.CloseHandle.argtypes = (wt.HANDLE,)
    h = k32.OpenProcess(0x00100000, False, pid)
    if not h:
        return True
    try:
        return k32.WaitForSingleObject(h, round(seconds * 1000)) == 0
    finally:
        k32.CloseHandle(h)


def swap(source: Path, app: Path, patience: float = 20.0) -> None:
    """Puts the program in source in the place of the one in app. After an error everything is as before, and also while
    it waits for a file that is in use: the PC may be turned off at any time."""
    old = app / OLD
    # the .exe goes first and comes last: it never stands next to an _internal that isn't its own
    names = sorted((p.name for p in source.iterdir()), key=lambda n: n != EXE)
    _patiently(lambda: _clear(old), patience)
    if old.exists():
        raise FileExistsError(errno.EEXIST, f"There are other files in the folder {OLD}")
    _claim(old, names)
    _patiently(lambda: _exchange(names, source, app, old, patience), patience)


def _exchange(names: list[str], source: Path, app: Path, old: Path, patience: float) -> None:
    """All of it or nothing. It can be called again after an error."""
    try:
        for name in names:
            if (app / name).exists() and not (old / name).exists():
                os.rename(app / name, old / name)
        for name in reversed(names):
            if (source / name).exists():
                os.rename(source / name, app / name)
    except OSError:
        back = [(app / n, source / n) for n in names if not (source / n).exists()]
        back += [(old / n, app / n) for n in reversed(names) if (old / n).exists()]
        for now, was in back:  # each by itself: one that fails doesn't keep the others from going back
            try:
                _patiently(lambda: os.rename(now, was), 3 * patience)  # without it there is no whole program
            except OSError as e:
                log.error("update: %s couldn't go back to %s: %s", now, was, e)
        raise


def _window_works() -> None:
    """Raises if something that the window needs is missing."""
    import tkinter

    from . import gui  # noqa: F401
    root = tkinter.Tk()
    root.withdraw()
    root.destroy()


def self_test() -> int:
    """--self-test: is everything in the .exe that the app needs? tools/build_exe.py and GitHub's build ask that, on a PC
    without Python. 0 is yes; else self-test.txt in the current folder says what is missing. Needs no keyboard and no
    network, and leaves the settings alone."""
    try:
        import comtypes  # noqa: F401
        import hid  # noqa: F401
        import numpy  # noqa: F401
        import psutil  # noqa: F401
        import pycaw.pycaw  # noqa: F401
        import pystray._win32  # noqa: F401
        import soundcard  # noqa: F401  it reads a file of its own when it is imported
        import spotipy  # noqa: F401

        from . import updater
        _window_works()
        for name in ("assets/logo.png", "assets/lockup.png", "assets/fonts/Lexend-400.ttf", "../CHANGELOG.md", "../ABOUT.md"):
            if not (updater.ASSETS.parent / name).stat().st_size:
                raise OSError(f"{name} is empty")
        if not updater.for_flash(updater.BUNDLED.read()) or not updater.ram_only(
                (updater.ASSETS / "backup_helper.uf2").read_bytes()):
            raise OSError("a firmware file is damaged")
    except Exception:  # noqa: BLE001
        Path("self-test.txt").write_text(traceback.format_exc(), "utf-8")
        return 1
    return 0


def _note(error: str) -> None:
    try:
        RESULT.write_text(json.dumps({"version": __version__, "error": error}), "utf-8")
    except OSError:
        log.warning("update: could not note the result")


def finish(pid: int, app: Path) -> None:
    """--finish-update: runs in the new program, out of the update folder in the app's folder."""
    source = Path(sys.executable).resolve().parent
    if source != app / NEW / brand.SLUG or not (app / EXE).exists() or not (app / "_internal").is_dir():
        log.error("update: %s doesn't belong to %s", source, app)
        return
    try:
        _window_works()
        (app / NEW / RUNS).touch()
    except Exception:  # noqa: BLE001
        log.exception("update: the new version doesn't work here")  # the old one goes on, and says so
        return
    if not _ended(pid, 60):
        log.error("update: the old version is still running, so nothing was changed")
        _note("The old version didn't close.")
        return
    error = ""
    try:
        swap(app / NEW / READY, app)
        log.info("updated to %s", __version__)
    except OSError as e:
        log.exception("update: the files couldn't be replaced")
        error = f"{e.strerror or e}"
    _note(error)
    try:
        _start(app / EXE)
    except OSError:
        log.exception("update: %s doesn't start", app / EXE)
        ctypes.WinDLL("user32").MessageBoxW(
            None, f"The update didn't work, and {brand.NAME} doesn't start any more.\n\nIts old files are in\n{app / OLD}\n\n"
            f"Move them back to\n{app}\nor download {brand.NAME} again. Your settings are kept.", brand.NAME, 0x10)


# ---- at the next start ----

def result() -> tuple[str, str] | None:
    """(version, error) right after an update, once."""
    try:
        d = json.loads(RESULT.read_text("utf-8"))
        RESULT.unlink()
        return str(d["version"]), str(d["error"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def tidy() -> None:
    """Removes what an update left behind, in the background: the program that did it is just closing."""
    app = home()
    left = [app / n for n in (NEW, OLD) if app and (app / n).is_dir()]

    def clear(folder: Path) -> None:
        with _clearing:
            if not _begun.is_set():
                _clear(folder)

    def run() -> None:
        for p in left:
            try:
                _patiently(lambda f=p: clear(f))
            except OSError as e:
                log.info("could not remove %s yet: %s", p, e)

    if left:
        threading.Thread(target=run, name="tidy", daemon=True).start()
