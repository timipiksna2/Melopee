"""Putting firmware on the keyboard: only on the keyboard, only a whole file, and never without a backup first."""

import hashlib
import random
import struct
from types import SimpleNamespace

import hid
import pytest
import requests
from fakes import FakeBoard

from melopee import updater
from melopee.updater import (
    FAMILY, FLASH_START, Firmware, Job, UpdateError, for_flash, ram_only, serial_port, to_uf2,
)  # serial_port: the real one, conftest.py replaces it in the module


class Registry:
    """winreg, as far as the search for the serial port needs it."""

    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, present, units: dict[str, str]) -> None:
        root = r"SYSTEM\CurrentControlSet\Enum\USB\VID_239A&PID_CAFE&MI_00"
        self.keys = {r"HARDWARE\DEVICEMAP\SERIALCOMM": ([], [(f"\\Device\\{p}", p, 1) for p in present]),
                     root: (list(units), [])}
        for unit, port in units.items():
            self.keys[rf"{root}\{unit}\Device Parameters"] = ([], [("PortName", port, 1)])

    class Key:
        def __init__(self, subkeys, values) -> None:
            self.subkeys, self.values = subkeys, values

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            pass

    def OpenKey(self, _root, path):
        if path not in self.keys:
            raise FileNotFoundError(path)
        return self.Key(*self.keys[path])

    def QueryInfoKey(self, key):
        return len(key.subkeys), len(key.values), 0

    def EnumKey(self, key, i):
        return key.subkeys[i]

    def EnumValue(self, key, i):
        return key.values[i]

    def QueryValueEx(self, key, name):
        return next((v, t) for n, v, t in key.values if n == name)


@pytest.fixture
def ports(monkeypatch):
    def put(present, units):
        monkeypatch.setattr(updater, "winreg", Registry(present, units))
    return put


# ---- the serial port: opening it at 1200 baud restarts the board behind it ----

def test_the_port_of_the_keyboard(ports):
    ports(["COM1", "COM4"], {"6&1": "COM4"})
    assert serial_port() == "COM4"


def test_ports_of_keyboards_that_are_not_plugged_in_do_not_count(ports):
    """Windows remembers one for every USB socket the keyboard has been in."""
    ports(["COM7"], {"6&1": "COM4", "6&2": "COM7", "6&3": "COM5"})
    assert serial_port() == "COM7"
    ports(["COM1"], {"6&1": "COM4"})
    assert serial_port() is None


def test_two_boards_with_the_same_ids(ports):
    """Any board made with the same tools has the keyboard's IDs. The first one was taken: a stranger's board could
    be restarted, and then get the keyboard's firmware."""
    ports(["COM4", "COM7"], {"6&1": "COM7", "6&2": "COM4"})
    with pytest.raises(UpdateError, match="Unplug"):
        serial_port()


def test_the_same_port_listed_twice(ports):
    ports(["COM4"], {"6&1": "COM4", "6&2": "COM4"})
    assert serial_port() == "COM4"


# ---- boot mode ----

@pytest.fixture
def no_touch(monkeypatch):
    def touch(port):
        raise AssertionError(f"restarted the board on {port}")
    monkeypatch.setattr(updater, "_touch", touch)


@pytest.mark.parametrize("port, keyboard", [("COM4", b"k"), ("COM4", None), (None, b"k")])
def test_a_board_in_boot_mode_while_the_keyboard_is_running_is_another_one(monkeypatch, no_touch, tmp_path, port, keyboard):
    monkeypatch.setattr(updater, "boot_drives", lambda: [tmp_path])
    monkeypatch.setattr(updater, "serial_port", lambda: port)
    monkeypatch.setattr(updater, "find_keyboard_path", lambda: keyboard)
    with pytest.raises(UpdateError, match="Another board"):
        updater.enter_boot_mode()


def test_a_keyboard_that_is_in_boot_mode_already(monkeypatch, no_touch, tmp_path):
    monkeypatch.setattr(updater, "boot_drives", lambda: [tmp_path])
    monkeypatch.setattr(updater, "serial_port", lambda: None)
    assert updater.enter_boot_mode() == tmp_path


def test_two_boards_in_boot_mode(monkeypatch, no_touch, tmp_path):
    monkeypatch.setattr(updater, "boot_drives", lambda: [tmp_path, tmp_path])
    monkeypatch.setattr(updater, "serial_port", lambda: None)
    with pytest.raises(UpdateError, match="More than one"):
        updater.enter_boot_mode()


# ---- firmware files ----

def blocks(uf2: bytes, **changes) -> bytes:
    """The .uf2 with fields of its fourth block changed."""
    fields = ("magic", "magic2", "flags", "address", "size", "number", "count", "family")
    at = 3 * 512
    values = dict(zip(fields, struct.unpack_from("<8I", uf2, at))) | changes
    return uf2[:at] + struct.pack("<8I", *values.values()) + uf2[at + 32:]


GOOD = to_uf2(bytes(range(256)) * 16)


def test_the_files_that_come_with_the_app():
    pepinot, helper = ((updater.ASSETS / name).read_bytes() for name in ("pepinot.uf2", "backup_helper.uf2"))
    assert for_flash(pepinot) and not ram_only(pepinot)
    assert ram_only(helper) and not for_flash(helper)  # the helper must not be able to touch what is on the keyboard


@pytest.mark.parametrize("damaged", [
    b"", b"x", GOOD[:-1], GOOD[:-512], GOOD[512:], GOOD + bytes(512), b"<html>" * 1000,
    blocks(GOOD, magic=0), blocks(GOOD, magic2=0), blocks(GOOD, flags=0), blocks(GOOD, number=9), blocks(GOOD, count=5),
    blocks(GOOD, family=0xE48BFF59),                 # for the RP2350
    blocks(GOOD, size=476), blocks(GOOD, address=0x20000000), blocks(GOOD, address=FLASH_START + (2 << 20)),
    GOOD[:3 * 512 + 508] + bytes(4) + GOOD[4 * 512:],  # the last mark of a block
])
def test_a_file_that_is_not_a_whole_firmware(damaged):
    assert for_flash(GOOD)
    assert not for_flash(damaged)


def test_a_backup_holds_exactly_what_was_in_the_flash():
    flash = random.Random(1).randbytes(8192)
    uf2 = to_uf2(flash)
    assert b"".join(uf2[i + 32:i + 288] for i in range(0, len(uf2), 512)) == flash
    assert struct.unpack_from("<I", uf2, 28)[0] == FAMILY


# ---- the whole way: backup, install, and what can go wrong ----

OLD = random.Random(2).randbytes(24 * 2048) + b"\xff" * (8 * 2048)
NEW = to_uf2(random.Random(3).randbytes(10 * 2048))


@pytest.fixture
def job(monkeypatch):
    """Runs an update on a made-up keyboard."""
    def run(fails: str = "", uf2: bytes | None = NEW, flash: bytes = OLD, expect: int | None = 8):
        board = FakeBoard(flash, 7, fails)
        board.copy_error = UpdateError
        monkeypatch.setattr(updater, "time", board)
        monkeypatch.setattr(updater, "serial_port", board.port)
        monkeypatch.setattr(updater, "_touch", board.touch)
        monkeypatch.setattr(updater, "boot_drives", board.drives)
        monkeypatch.setattr(updater, "copy_uf2", board.copy)
        monkeypatch.setattr(updater, "find_keyboard_path", lambda: b"k" if board.state == "running" else None)
        monkeypatch.setattr(updater, "k32", SimpleNamespace(SetThreadExecutionState=lambda flags: 1))
        monkeypatch.setattr(hid, "enumerate", lambda *ids: [{"path": b"h"}] if ids and board.state == "helper" else [])
        monkeypatch.setattr(hid, "device", lambda: board)

        class Service:
            lent = False

            def lend_keyboard(self) -> bool:
                self.lent = fails != "isn't let go"
                return self.lent

            def take_keyboard_back(self) -> None:
                self.lent = False

            @property
            def kb(self):
                there = board.state == "running" and not self.lent
                return SimpleNamespace(connected=there, fw_version=board.version if there else 0)

        service = Service()
        job = Job(service, "Pepinot v0.7.0-alpha", uf2, expect)
        board.before_writing = lambda: board.history.append(f"{len(saved())} saved")
        job.run()
        assert job.done and not service.lent
        return job, board

    return run


def saved() -> list[bytes]:
    return [p.read_bytes() for p in updater.backups()]


def test_an_update_saves_everything_first(job):
    done, board = job()
    assert not done.error and board.version == 8
    assert board.history == ["boot", "helper", "boot", "1 saved", "running"]
    assert saved() == [to_uf2(OLD)] and done.saved == updater.backups()[0]
    assert board.flash.startswith(b"".join(NEW[i + 32:i + 288] for i in range(0, len(NEW), 512)))


def test_a_backup_brings_back_exactly_what_was_there(job):
    _, updated = job()
    back, board = job(uf2=saved()[0], flash=updated.flash, expect=None)
    assert not back.error and board.flash == OLD


def test_only_a_backup(job):
    done, board = job(uf2=None, expect=None)
    assert not done.error and saved() == [to_uf2(OLD)]
    assert not board.written and board.flash == OLD


def test_the_same_software_is_saved_once(job):
    job(uf2=None, expect=None)
    first = updater.backups()
    done, _ = job(uf2=None, expect=None)
    assert updater.backups() == first and done.saved == first[0]


@pytest.mark.parametrize("fails", ["reports get lost", "bits flip"])
def test_a_bad_cable_is_noticed(job, fails):
    """Every block has a checksum, made by the keyboard."""
    done, board = job(fails)
    assert not done.error and saved() == [to_uf2(OLD)]
    assert max(board.asked_for.values()) == 2


@pytest.mark.parametrize("fails", ["isn't let go", "no boot mode", "helper doesn't start", "a block can't be read",
                                   "unplugged while reading", "no second boot mode"])
def test_nothing_is_written_when_the_backup_fails(job, fails):
    done, board = job(fails)
    assert done.error and not board.written and board.flash == OLD
    assert not list(updater.BACKUPS.glob("*.part"))


@pytest.mark.parametrize("fails", ["no boot mode", "helper doesn't start", "a block can't be read",
                                   "unplugged while reading", "no second boot mode"])
def test_it_says_that_the_keyboard_is_as_it_was_and_what_to_do(job, fails):
    """'Reading the keyboard failed at block 5.' was all there was, with the keyboard dark."""
    done, _ = job(fails)
    assert "try again" in done.error and "Something went wrong" not in done.error
    assert fails == "no boot mode" or "Nothing on it has changed" in done.error


def test_an_old_backup_that_can_not_be_read_is_no_reason_to_stop(job, monkeypatch):
    """Another program has it open, or it is only in the cloud."""
    job(uf2=None, expect=None)
    whole = updater.Path.read_bytes

    def read(path):
        if path == old:
            raise PermissionError(13, "Permission denied")
        return whole(path)

    old = updater.backups()[0].rename(updater.BACKUPS / "2025-12-31 Pepinot v0.7.0-alpha.uf2")
    monkeypatch.setattr(updater.Path, "read_bytes", read)
    done, _ = job(uf2=None, expect=None)
    assert not done.error and done.saved != old


def test_nothing_is_written_when_the_disk_is_full(job, monkeypatch):
    def full(_fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(updater.os, "fsync", full)
    done, board = job()
    assert "No space" in done.error and "Nothing on the keyboard has changed" in done.error and not board.written and not list(updater.BACKUPS.iterdir())


def test_a_virus_scanner_that_holds_the_new_backup(job, monkeypatch):
    """The answer was "Something went wrong", without a word about the keyboard."""
    def in_use(self, *_a, **_kw):
        raise PermissionError(13, "The file is in use")
    monkeypatch.setattr(updater.Path, "replace", in_use)
    monkeypatch.setattr(updater.Path, "unlink", in_use)
    done, board = job()
    assert "in use" in done.error and "Nothing on the keyboard has changed" in done.error and not board.written


@pytest.mark.parametrize("fails", ["no second boot mode", "stops in the middle", "doesn't come back"])
def test_a_backup_that_was_made_is_mentioned_after_a_failure(job, fails):
    """It is what people need most then."""
    done, _ = job(fails)
    assert done.error and done.saved and done.saved.read_bytes() == to_uf2(OLD)


def test_the_new_version_must_be_the_one_that_answers(job):
    done, _ = job("still the old version")
    assert "doesn't report the new version" in done.error and done.saved


@pytest.mark.parametrize("uf2", [GOOD[512:], b"", b"<html>"])
def test_a_damaged_file_never_gets_near_the_keyboard(job, uf2):
    done, board = job(uf2=uf2)
    assert done.error and board.history == [] and not saved()


# ---- downloads ----

class Download:
    """requests.get() for one file."""

    def __init__(self, data: bytes, error: Exception | None = None) -> None:
        self.data, self.error, self.sent = data, error, 0

    def __call__(self, url, timeout, **_kw):
        if isinstance(self.error, requests.ConnectionError):
            raise self.error
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    def raise_for_status(self) -> None:
        if self.error:
            raise self.error

    def iter_content(self, size: int):
        for i in range(0, len(self.data), 512):
            self.sent += 512
            yield self.data[i:i + 512]


def on_github(data: bytes, version: int = 9) -> Firmware:
    return Firmware(version, "https://github.com/x.uf2", len(data), hashlib.sha256(data).hexdigest())


def test_a_download_is_used_only_if_it_is_the_listed_file(monkeypatch):
    monkeypatch.setattr(requests, "get", Download(GOOD))
    assert on_github(GOOD).read() == GOOD
    other = GOOD[:40] + b"!" + GOOD[41:]
    for got in (other, GOOD[:-512], b""):
        monkeypatch.setattr(requests, "get", Download(got))
        with pytest.raises(UpdateError, match="damaged"):
            on_github(GOOD).read()


def test_the_listed_file_must_be_a_firmware(monkeypatch):
    monkeypatch.setattr(requests, "get", Download(b"x" * 5120))
    with pytest.raises(UpdateError, match="damaged"):
        on_github(b"x" * 5120).read()


def test_a_download_that_never_ends(monkeypatch):
    endless = Download(GOOD * 1000)
    monkeypatch.setattr(requests, "get", endless)
    with pytest.raises(UpdateError):
        on_github(GOOD).read()
    assert endless.sent <= len(GOOD) + 512


@pytest.mark.parametrize("error", [requests.ConnectionError("offline"), requests.HTTPError("404")])
def test_no_connection(monkeypatch, error):
    monkeypatch.setattr(requests, "get", Download(b"", error))
    with pytest.raises(UpdateError, match="internet"):
        on_github(GOOD).read()


def release(version: str, **changes) -> dict:
    name = f"Pepinot-v0.{version}.0-alpha.uf2"
    asset = {"name": name, "size": 1000, "digest": "sha256:" + "a" * 64,
             "browser_download_url": f"https://github.com/{updater.REPO}/releases/download/v1/{name}"}
    return {"draft": changes.pop("draft", False), "assets": [asset | changes]}


@pytest.mark.parametrize("releases, version", [
    ([], 9),
    ([release("10"), release("13"), release("11")], 13),
    ([release("8")], 9),
    ([release("10", draft=True)], 9),
    ([release("10", digest=None)], 9),
    ([release("10", digest="md5:" + "a" * 64)], 9),
    ([release("10", size=0)], 9),
    ([release("10", size=5 << 20)], 9),
    ([release("300")], 9),  # the keyboard reports its version in one byte
    ([release("10", browser_download_url="https://example.com/Pepinot-v0.10.0-alpha.uf2")], 9),
    ([release("10", name="Melopee-0.9.0-windows.zip")], 9),
])
def test_the_newest_firmware_on_github(monkeypatch, releases, version):
    answer = SimpleNamespace(raise_for_status=lambda: None, json=lambda: releases)
    monkeypatch.setattr(requests, "get", lambda *a, **k: answer)
    assert updater.newest().version == version


# ---- copying onto the drive ----

class Drive:
    """A file on the drive of the boot mode. The board restarts as soon as it has the last block."""

    def __init__(self, size: int, breaks_at: int | None = None) -> None:
        self.size, self.breaks_at, self.data = size, breaks_at, b""

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        if len(self.data) >= self.size:
            raise OSError(22, "Invalid argument")

    def fileno(self) -> int:
        return -1

    def write(self, part: bytes) -> int:
        if self.breaks_at is not None and len(self.data) >= self.breaks_at:
            raise OSError(5, "Input/output error")
        self.data += bytes(part)
        return len(part)


def copy(monkeypatch, tmp_path, breaks_at: int | None = None) -> tuple[Drive, list[float]]:
    uf2, shares = bytes(100_000), []
    drive = Drive(len(uf2), breaks_at)
    monkeypatch.setattr(updater, "open", lambda *a, **k: drive, raising=False)
    monkeypatch.setattr(updater.os, "fsync", lambda fd: None)
    try:
        updater.copy_uf2(uf2, tmp_path, shares.append)
    finally:
        assert shares == sorted(shares)
    return drive, shares


def test_the_drive_may_vanish_at_the_end(monkeypatch, tmp_path):
    drive, shares = copy(monkeypatch, tmp_path)
    assert len(drive.data) == drive.size and shares[-1] == 1.0


def test_the_drive_must_not_vanish_before(monkeypatch, tmp_path):
    with pytest.raises(UpdateError, match="Copying"):
        copy(monkeypatch, tmp_path, breaks_at=65536)
