"""Puts Pepinot on the keyboard, or a backup back, and always saves what was on it first. Needs no driver, and
as a rule no pressing of buttons on the board.

1. The keyboard is asked to restart in its boot mode (the usual sign: its serial port opened at 1200 baud).
2. In that mode it is a USB drive. A small helper program copied onto it runs from the chip's memory only
   (firmware/backup_helper), so the flash stays as it is.
3. The helper sends the whole flash over HID. Each block carries a checksum made by the keyboard.
4. Only when the backup is on disk goes the new firmware onto the drive of the boot mode, and the keyboard
   restarts with it. That mode is in the chip's ROM: if this is interrupted, it can simply be done again."""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import re
import string
import struct
import time
import threading
import winreg
import zlib
from ctypes import wintypes as wt
from pathlib import Path
from typing import Callable, NamedTuple

import hid
import requests

from .config import APP_DIR
from .device import find_keyboard_path

log = logging.getLogger(__name__)

ASSETS = Path(__file__).parent / "assets"
BACKUPS = APP_DIR / "backups"
FIRMWARE_VERSION = 9                 # of assets/pepinot.uf2, the number in its source
REPO = "timipiksna2/Melopee"         # its releases have the firmware as a file of its own, for older apps too
KEYBOARDS = ("VID_239A&PID_CAFE",)   # original firmware and Pepinot
HELPER = (0xCAFE, 0x4B42)
BLOCK, DATA = 2048, 60
PARTS = -(-BLOCK // DATA)
PAGE, FAMILY, FLASH_START = 256, 0xE48BFF56, 0x10000000

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
k32.EscapeCommFunction.argtypes = (wt.HANDLE, wt.DWORD)
k32.CloseHandle.argtypes = (wt.HANDLE,)


def version_name(n: int) -> str:
    """The keyboard reports one number; Pepinot is still an alpha, so 9 is v0.9.0-alpha."""
    return f"v0.{n}.0-alpha"


class UpdateError(Exception):
    """Says in plain words what went wrong."""

    saved: Path | None = None  # the backup, if there was one by then


AS_IT_WAS = "Nothing on it has changed. Unplug it, plug it in again and try again."
REPLUG = ("Unplug it and plug it in again. If it stays dark, hold B on the small board inside it, tap R, let go of B, "
          "and try again.")


# ---- where the firmware comes from ----

class Firmware(NamedTuple):
    version: int
    url: str = ""     # "": the one that comes with the app
    size: int = 0
    sha256: str = ""

    def read(self) -> bytes:
        """The .uf2 itself. A download must be exactly the file that GitHub lists."""
        if not self.url:
            try:
                return (ASSETS / "pepinot.uf2").read_bytes()
            except OSError:
                raise UpdateError("The app's firmware file is missing. Download the app again.") from None
        data = b""
        try:
            with requests.get(self.url, timeout=10, stream=True) as r:
                r.raise_for_status()
                for part in r.iter_content(1 << 16):
                    data += part
                    if len(data) > self.size:
                        break
        except requests.RequestException as e:
            log.warning("firmware download: %s", e)
            raise UpdateError("The download from GitHub failed. Nothing on the keyboard has changed. "
                              "Check your internet connection and try again.") from None
        if hashlib.sha256(data).hexdigest() != self.sha256 or not for_flash(data):
            raise UpdateError("The downloaded firmware is damaged, so it wasn't used. Nothing on the keyboard has "
                              "changed. Try again.")
        log.info("downloaded %s", self.url)
        return data


BUNDLED = Firmware(FIRMWARE_VERSION)


def newest() -> Firmware:
    """The newest firmware in the releases on GitHub, or the app's own if that is as new. Raises if there is
    no connection."""
    r = requests.get(f"https://api.github.com/repos/{REPO}/releases", params={"per_page": 30}, timeout=8)
    r.raise_for_status()
    best = BUNDLED
    for release in r.json():
        for a in release["assets"]:
            name = re.fullmatch(r"Pepinot-v0\.(\d{1,3})\.0-alpha\.uf2", a["name"])
            digest = re.fullmatch(r"sha256:([0-9a-f]{64})", a.get("digest") or "")
            url = a["browser_download_url"]
            if (name and digest and not release["draft"] and best.version < int(name[1]) <= 255
                    and 0 < a["size"] <= 4 << 20 and url.startswith(f"https://github.com/{REPO}/releases/download/")):
                best = Firmware(int(name[1]), url, a["size"], digest[1])
    return best


class _DCB(ctypes.Structure):
    _fields_ = [("DCBlength", wt.DWORD), ("BaudRate", wt.DWORD), ("flags", wt.DWORD), ("wReserved", wt.WORD),
                ("XonLim", wt.WORD), ("XoffLim", wt.WORD), ("ByteSize", ctypes.c_ubyte), ("Parity", ctypes.c_ubyte),
                ("StopBits", ctypes.c_ubyte), ("chars", ctypes.c_char * 5), ("wReserved1", wt.WORD)]


k32.GetCommState.argtypes = k32.SetCommState.argtypes = (wt.HANDLE, ctypes.POINTER(_DCB))


# ---- into boot mode ----

def serial_port() -> str | None:
    """The keyboard's serial port, such as COM4, if it is plugged in. Other boards can have the same USB IDs: with
    two of them there is no telling which one is the keyboard."""
    here = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                here.add(winreg.EnumValue(key, i)[1])
    except OSError:
        return None
    found = set()
    for name in KEYBOARDS:
        root = rf"SYSTEM\CurrentControlSet\Enum\USB\{name}&MI_00"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as key:
                units = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        except OSError:
            continue
        for unit in units:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{root}\{unit}\Device Parameters") as key:
                    port = winreg.QueryValueEx(key, "PortName")[0]
            except OSError:
                continue
            if port in here:
                found.add(port)
    if len(found) > 1:
        raise UpdateError("Two boards that could be the keyboard are plugged in. Unplug the other one and try again.")
    return found.pop() if found else None


def _touch(port: str) -> None:
    """Opens the port at 1200 baud and hangs up. The keyboard goes away meanwhile, so errors are normal."""
    h = k32.CreateFileW(rf"\\.\{port}", 0xC0000000, 0, None, 3, 0, None)
    if h == wt.HANDLE(-1).value:
        raise UpdateError(f"The keyboard's port {port} is in use by another program.")
    try:
        dcb = _DCB(DCBlength=ctypes.sizeof(_DCB))
        k32.GetCommState(h, ctypes.byref(dcb))
        dcb.BaudRate, dcb.ByteSize = 1200, 8
        dcb.flags = dcb.flags & ~0x30 | 0x10  # DTR on
        k32.SetCommState(h, ctypes.byref(dcb))
        k32.EscapeCommFunction(h, 5)  # DTR on ...
        time.sleep(0.05)
        k32.EscapeCommFunction(h, 6)  # ... and off
    finally:
        k32.CloseHandle(h)


def boot_drives() -> list[Path]:
    """The drives of boards in boot mode."""
    present, found = k32.GetLogicalDrives(), []
    for i, letter in enumerate(string.ascii_uppercase):
        root = f"{letter}:\\"
        if not present >> i & 1 or k32.GetDriveTypeW(root) != 2:  # removable
            continue
        try:
            if "Board-ID: RPI-RP2" in Path(root, "INFO_UF2.TXT").read_text("ascii", "replace"):
                found.append(Path(root))
        except OSError:
            continue
    return found


def boot_drive() -> Path | None:
    drives = boot_drives()
    if len(drives) > 1:
        raise UpdateError("More than one board is in update mode. Unplug the others and try again.")
    return drives[0] if drives else None


def _wait(what: Callable[[], object], seconds: float):
    end = time.monotonic() + seconds
    while True:
        got = what()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.1)


def enter_boot_mode() -> Path:
    drive = boot_drive()
    port = serial_port()
    if drive and (port or find_keyboard_path()):  # the keyboard is still running, so it could be anything
        raise UpdateError(f"Another board is in update mode (drive {drive.drive}). Unplug it and try again.")
    if drive:
        return drive
    if port:
        log.info("asking the keyboard on %s for boot mode", port)
        _touch(port)
        drive = _wait(boot_drive, 12)
    if not drive:
        raise UpdateError("The keyboard didn't go into update mode by itself. On the small board inside it, hold B, "
                          "tap R, let go of B, and try again.")
    return drive


def copy_uf2(uf2: bytes, drive: Path, progress: Callable[[float], None] = lambda share: None) -> None:
    """Copies a .uf2 onto the drive. The board restarts at the last block, so the end can report an error."""
    done = 0
    try:
        with open(drive / "NEW.UF2", "wb", buffering=0) as f:
            while done < len(uf2):
                done += f.write(uf2[done:done + 32768])
                if done < len(uf2):
                    os.fsync(f.fileno())  # so that the share done is true
                progress(done / len(uf2))
            os.fsync(f.fileno())
    except OSError as e:
        if done < len(uf2):
            raise UpdateError(f"Copying to the keyboard failed ({e.strerror or e}). {REPLUG}") from e
        log.info("the drive went away while closing the file: %s", e)


def _whole(uf2: bytes, low: int, high: int) -> bool:
    """True if this is a complete .uf2 for this chip, with nothing outside low..high."""
    n = len(uf2) // 512
    if not n or len(uf2) % 512:
        return False
    for i in range(n):
        a, b, flags, addr, size, number, count, family = struct.unpack_from("<8I", uf2, i * 512)
        if ((a, b, number, count) != (0x0A324655, 0x9E5D5157, i, n) or uf2[i * 512 + 508:(i + 1) * 512] != b"\x30\x6f\xb1\x0a"
                or not flags & 0x2000 or family != FAMILY or size != PAGE or not low <= addr <= high - size):
            return False
    return True


def ram_only(uf2: bytes) -> bool:
    return _whole(uf2, 0x20000000, 0x20040000)


def for_flash(uf2: bytes) -> bool:
    """True if it can start the keyboard: complete, all of it for flash, and from the very beginning of it."""
    return _whole(uf2, FLASH_START, FLASH_START + (2 << 20)) and struct.unpack_from("<I", uf2, 12)[0] == FLASH_START


# ---- the helper ----

class Helper:
    def __init__(self) -> None:
        def find():
            return next((d["path"] for d in hid.enumerate(*HELPER)), None)

        path = _wait(find, 15)
        if not path:
            raise UpdateError(f"The backup helper didn't start on the keyboard. {AS_IT_WAS}")
        self.dev = hid.device()
        try:
            self.dev.open_path(path)
        except OSError as e:
            raise UpdateError(f"The backup helper on the keyboard couldn't be reached ({e}). {AS_IT_WAS}") from e
        info = self._ask(b"I")
        self.size = struct.unpack_from("<I", info, 4)[0]
        if info[1] != 1 or self.size % BLOCK or not 0 < self.size <= 1 << 24:
            raise UpdateError(f"The backup helper gave an answer that makes no sense. {AS_IT_WAS}")

    def _send(self, data: bytes) -> None:
        if self.dev.write(b"\0" + data.ljust(64, b"\0")) < 0:
            raise UpdateError(f"The keyboard was unplugged. {AS_IT_WAS}")

    def _get(self, timeout_ms: int) -> bytes:
        try:
            return bytes(self.dev.read(64, timeout_ms))
        except OSError as e:
            raise UpdateError(f"The keyboard was unplugged. {AS_IT_WAS}") from e

    def _ask(self, data: bytes) -> bytes:
        for _ in range(5):
            self._drain()
            self._send(data)
            got = self._get(1000)
            if got[:1] == data[:1]:
                return got
        raise UpdateError(f"The backup helper doesn't answer. {AS_IT_WAS}")

    def _drain(self) -> None:
        while self._get(1):
            pass

    def _try_block(self, n: int) -> bytes | None:
        self._send(struct.pack("<cH", b"S", n))
        head = self._get(1000)
        if len(head) != 64 or head[0] != ord("H") or struct.unpack_from("<H", head, 2)[0] != n:
            return None
        crc = struct.unpack_from("<I", head, 8)[0]
        data = b"\xff" * BLOCK if head[4] else b""
        for i in range(0 if head[4] else PARTS):
            part = self._get(1000)
            if len(part) != 64 or part[:4] != struct.pack("<cBH", b"D", i, n):
                return None
            data += part[4:]
        data = data[:BLOCK]
        return data if zlib.crc32(data) == crc else None

    def read(self, progress: Callable[[float], None] = lambda share: None) -> bytes:
        out, again = [], 0
        for n in range(self.size // BLOCK):
            for _ in range(5):
                data = self._try_block(n)
                if data is not None:
                    break
                again += 1
                self._drain()
            else:
                raise UpdateError(f"Reading the keyboard failed at block {n}. {AS_IT_WAS}")
            out.append(data)
            progress((n + 1) * BLOCK / self.size)
        log.info("read %d bytes, %d blocks a second time", self.size, again)
        return b"".join(out)

    def leave(self, boot_mode: bool = False) -> None:
        try:
            self._send(b"B" if boot_mode else b"R")
            time.sleep(0.1)
        finally:
            self.dev.close()


# ---- the backup file ----

def to_uf2(flash: bytes) -> bytes:
    """A .uf2 of the whole chip: copied onto the drive in boot mode it brings everything back."""
    n = len(flash) // PAGE
    return b"".join(struct.pack("<8I", 0x0A324655, 0x9E5D5157, 0x2000, FLASH_START + i * PAGE, PAGE, i, n, FAMILY)
                    + flash[i * PAGE:(i + 1) * PAGE] + bytes(476 - PAGE) + struct.pack("<I", 0x0AB16F30)
                    for i in range(n))


def backups() -> list[Path]:
    """The saved firmwares, newest first."""
    try:
        return sorted(BACKUPS.glob("*.uf2"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def _save(flash: bytes, what: str) -> Path:
    uf2 = to_uf2(flash)
    for old in backups():
        try:
            same = old.stat().st_size == len(uf2) and old.read_bytes() == uf2
        except OSError:  # in use, or only in the cloud
            continue
        if same:
            log.info("already saved as %s", old.name)
            return old
    to = BACKUPS / f"{time.strftime('%Y-%m-%d %H.%M.%S')} {what}.uf2"
    part = to.with_suffix(".part")
    try:
        BACKUPS.mkdir(parents=True, exist_ok=True)
        with open(part, "wb") as f:
            f.write(uf2)
            f.flush()
            os.fsync(f.fileno())
        if part.read_bytes() != uf2:
            raise UpdateError("The backup couldn't be saved properly. Nothing on the keyboard has changed; try again.")
        part.replace(to)
    except OSError as e:
        raise UpdateError(f"The backup couldn't be saved ({e.strerror or e}). Nothing on the keyboard has changed.") from e
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass  # a virus scanner has it; that must not hide what went wrong
    log.info("saved %s", to.name)
    return to


Report = Callable[[str, float | None], None]  # what is happening, and how much of it is done (None = no telling)


def back_up(what: str, report: Report = lambda step, share: None, boot_mode_after: bool = False) -> Path | None:
    """Saves the keyboard's whole flash; None if it is empty. `what` goes into the file name."""
    helper_uf2 = (ASSETS / "backup_helper.uf2").read_bytes()
    if not ram_only(helper_uf2):
        raise UpdateError("The backup helper is damaged. Install the app again.")
    report("Starting the keyboard's update mode", None)
    copy_uf2(helper_uf2, enter_boot_mode())
    step = "Backing up what's on the keyboard"
    report(step, None)
    helper = Helper()
    ok = False
    try:
        flash = helper.read(lambda share: report(step, share))
        saved = None if flash.count(0xFF) == len(flash) else _save(flash, what)
        ok = True
        return saved
    finally:
        try:
            helper.leave(boot_mode_after and ok)
        except (UpdateError, OSError, ValueError):
            if ok:
                raise


def install(uf2: bytes, what: str, report: Report = lambda step, share: None) -> Path | None:
    """Saves what is on the keyboard, then puts uf2 on it. Returns the backup, once the keyboard is back."""
    if not for_flash(uf2):
        raise UpdateError("This file isn't a complete firmware for the keyboard.")
    saved = back_up(what, report, boot_mode_after=True)
    try:
        drive = _wait(boot_drive, 15)
        if not drive:
            raise UpdateError(f"The keyboard didn't go back into update mode. {AS_IT_WAS}")
        step = "Installing"
        log.info("installing %d KB", len(uf2) // 2048)
        report(step, 0.0)
        copy_uf2(uf2, drive, lambda share: report(step, share))
        report("Waiting for the keyboard", None)
        if not _wait(find_keyboard_path, 20):
            raise UpdateError(f"The keyboard didn't come back. {REPLUG}")
    except UpdateError as e:
        e.saved = saved
        raise
    return saved


class Job(threading.Thread):
    """back_up() or install() in the background. The window looks at step, share, done, error and saved."""

    def __init__(self, service, what: str, uf2: Firmware | bytes | None = None,
                 expect: int | None = None) -> None:
        super().__init__(name="updater", daemon=True)
        self.service, self.what, self.uf2, self.expect = service, what, uf2, expect
        self.step, self.share = "Starting", None
        self.done, self.error, self.saved = False, "", None

    def _report(self, step: str, share: float | None) -> None:
        self.step, self.share = step, share

    def run(self) -> None:
        k32.SetThreadExecutionState(0x80000001)  # the PC stays awake until this thread ends
        try:
            uf2 = self.uf2
            if isinstance(uf2, Firmware):  # before the keyboard is touched
                self._report("Downloading" if uf2.url else "Starting", None)
                uf2 = uf2.read()
            if not self.service.lend_keyboard():
                raise UpdateError("The app couldn't let go of the keyboard. Restart the app and try again.")
            try:
                if uf2 is None:
                    self.saved = back_up(self.what, self._report)
                    self._report("Waiting for the keyboard", None)
                    _wait(find_keyboard_path, 20)
                else:
                    self.saved = install(uf2, self.what, self._report)
            finally:
                self.service.take_keyboard_back()
            kb = self.service.kb
            if not _wait(lambda: kb.connected and (self.expect is None or kb.fw_version == self.expect), 15):
                raise UpdateError("The keyboard is back, but doesn't report the new version. Try again."
                                  if kb.connected else "The keyboard didn't come back. Unplug it and plug it in again.")
            log.info("done: %s", "backup" if self.uf2 is None else "installed")
        except UpdateError as e:
            log.warning("%s: %s", self.step, e)
            self.error, self.saved = str(e), self.saved or e.saved
        except Exception as e:  # noqa: BLE001
            log.exception("%s failed", self.step)
            self.error = f"Something went wrong: {e}"
        finally:
            self.done = True
