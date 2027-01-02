"""The USB side: which device is the keyboard, what its reports mean, and what is sent to it."""

import threading
import hid
import pytest
from fakes import FakeKeyboard

from melopee import device
from melopee.device import Disconnected, Keyboard, find_keyboard_path, fit_text


def listed(path: str, vendor=0x239A, product=0xCAFE, page=0xFF00, interface=2, name: str | None = "Pepinot") -> dict:
    return {"vendor_id": vendor, "product_id": product, "usage_page": page, "usage": 1, "interface_number": interface,
            "product_string": name, "path": path.encode()}


@pytest.fixture
def plugged_in(monkeypatch):
    """Call it with the devices that Windows lists. Returns what was asked for."""
    def plug(*devices: dict) -> list:
        asked = []

        def enumerate_(vendor_id: int = 0, product_id: int = 0) -> list[dict]:
            asked.append((vendor_id, product_id))
            return [d for d in devices if vendor_id in (0, d["vendor_id"]) and product_id in (0, d["product_id"])]

        monkeypatch.setattr(hid, "enumerate", enumerate_)
        return asked

    return plug


# ---- which one is it ----

@pytest.mark.parametrize("keyboard", [
    listed("k"),                                                      # Pepinot
    listed("k", name="Melopee"),                             # the original firmware, and ours up to v0.7
    listed("k", name=None), listed("k", name=""),                     # Windows couldn't tell the name
    listed("k", vendor=0x2E8A, product=0x000A, name="Melopee"),  # built with another version of the tools
])
def test_the_keyboard_is_found(plugged_in, keyboard):
    plugged_in(keyboard)
    assert find_keyboard_path() == b"k"


@pytest.mark.parametrize("other", [
    listed("x", vendor=0x2E8A, product=0x0003, page=1, name="Pico"),                       # a mouse made with a Pico
    listed("x", vendor=0x239A, product=0x80F4, page=0x0C, name="CircuitPython HID"),       # media keys of an Adafruit board
    listed("x", vendor=0x2E8A, product=0x000C, name="Debug Probe"),                        # a vendor page, not our name
    listed("x", vendor=0x046D, product=0xC52B, name="USB Receiver"),
    listed("x", page=1),
])
def test_other_devices_are_not_the_keyboard(plugged_in, other):
    """The interface number alone was enough before."""
    plugged_in(other)
    assert find_keyboard_path() is None


def test_the_one_with_the_name_comes_first(plugged_in):
    """Any board with the usual maker's software has the same IDs as the keyboard."""
    plugged_in(listed("x", name="TinyUSB HID Generic"), listed("k", name="Melopee"))
    assert find_keyboard_path() == b"k"


def test_only_the_two_makers_are_asked_for(plugged_in):
    """Listing everything takes about a tenth of a second, and it is done every two seconds while unplugged."""
    asked = plugged_in()
    find_keyboard_path()
    assert sorted(v for v, _ in asked) == [0x239A, 0x2E8A]


def test_the_next_one_is_tried_if_the_first_can_not_be_opened(plugged_in, monkeypatch):
    plugged_in(listed("busy"), listed("free"))
    fake = FakeKeyboard()
    opened = []

    def open_path(path):
        opened.append(path)
        if path == b"busy":
            raise OSError("open failed")
        fake.is_open = True

    fake.open_path = open_path
    monkeypatch.setattr(hid, "device", lambda: fake)
    assert Keyboard().open() is True
    assert opened == [b"busy", b"free"]


def test_one_that_can_not_be_opened_is_logged_once(plugged_in, monkeypatch, caplog):
    """It is tried every two seconds, for hours."""
    plugged_in(listed("busy"))
    fake = FakeKeyboard()
    fake.refuses = True
    monkeypatch.setattr(hid, "device", lambda: fake)
    kb = Keyboard()
    assert [kb.open() for _ in range(5)] == [False] * 5
    assert len([r for r in caplog.records if "could not open" in r.message]) == 1


# ---- its reports ----

def report(*pressed: str, volume=35, version=8, size=64) -> list[int]:
    data = [0] * 64
    for name in pressed:
        data[device.BUTTONS.index(name)] = 1
    data[6], data[8] = volume, version
    return data[:size]


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1000.0

        def __call__(self) -> float:
            return self.now

    clock = Clock()
    monkeypatch.setattr(device.time, "monotonic", clock)
    return clock


def test_the_first_volume_is_only_learned():
    """It would change the volume just because the keyboard was plugged in."""
    kb = Keyboard()
    assert kb._decode(report(volume=35)) == [] and kb.volume == 35
    assert kb._decode(report(volume=36)) == [("volume", 36)]


def test_a_held_key_counts_once(clock):
    kb = Keyboard()
    assert kb._decode(report("like")) == [("button", "like")]
    clock.now += 5
    assert kb._decode(report("like", volume=40)) == [("volume", 40)]


@pytest.mark.parametrize("version, apart, counts", [(0, 0.1, 1), (0, 0.2, 2), (8, 0.03, 1), (8, 0.05, 2)])
def test_bouncing_contacts_and_real_double_presses(clock, version, apart, counts):
    """The original firmware reports every bounce; ours has filtered them already."""
    kb = Keyboard()
    pressed = []
    for _ in range(2):
        pressed += kb._decode(report("like", version=version))
        kb._decode(report(version=version))
        clock.now += apart
    assert len(pressed) == counts


@pytest.mark.parametrize("held", [0.02, 0.3, 5])
def test_letting_go_of_a_key_bounces_too(clock, held):
    """Pause paused, and played on when the key was let go. Only with the original firmware."""
    kb = Keyboard()
    pressed = []
    for keys, seconds in ((["pause"], held), ([], 0.003), (["pause"], 0.003), ([], 0.3), (["pause"], 0.1)):
        pressed += kb._decode(report(*keys, version=0))
        clock.now += seconds
    assert pressed == [("button", "pause")] * 2


def test_two_keys_at_once():
    assert Keyboard()._decode(report("like", "next")) == [("button", "like"), ("button", "next")]


@pytest.mark.parametrize("data", [[0xFF] * 64, [0] * 7, [1, 2, 3, 4, 5, 6, 250], report(size=9), report(size=26)])
def test_odd_reports_do_no_harm(data):
    kb = Keyboard()
    kb._decode(data)
    assert 0 <= kb.volume <= 100


# ---- the cable ----

def test_every_report_is_acknowledged(keyboard):
    """The keyboard sends nothing more until it is."""
    kb = Keyboard()
    assert kb.open()
    kb.read_events(200)
    keyboard.tap("next")
    keyboard.tap("next")
    events = [e for _ in range(6) for e in kb.read_events(50)]
    assert events == [("button", "next")]  # the second one came at once: a bounce
    assert keyboard.commands("7").count("request finnished") >= 5


@pytest.mark.parametrize("call", [lambda kb: kb.read_events(1000), lambda kb: kb.set_track("a", "b"), lambda kb: kb.ack()])
def test_unplugging(keyboard, call):
    kb = Keyboard()
    kb.open()
    keyboard.unplug()
    with pytest.raises(Disconnected):
        call(kb)
    assert not kb.connected and not keyboard.is_open
    with pytest.raises(Disconnected):
        call(kb)


class Slow:
    """Reading waits for the next report and writing takes a moment, as with the real one; it notes the order."""

    def __init__(self) -> None:
        self.done: list[str] = []

    def read(self, _size: int, timeout_ms: int) -> list[int]:
        self.done.append("read")
        threading.Event().wait(timeout_ms / 1000)
        return []

    def write(self, data: bytes) -> int:
        self.done.append(chr(data[1]))
        threading.Event().wait(0.001)
        return len(data)


@pytest.fixture
def busy():
    """A keyboard that is being read all the time in one thread, as in the app."""
    kb, stop = Keyboard(), threading.Event()
    kb._dev = dev = Slow()

    def loop() -> None:
        while not stop.is_set():
            kb.read_events(10)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    yield kb, dev
    stop.set()
    t.join(5)


def test_a_song_goes_out_in_one_go(busy):
    """A title in Japanese goes out in 27 parts. Each one waited for the next reading of the keys: about a second
    until it showed, and the key presses of that second waited as well."""
    kb, dev = busy
    kb.set_picture(True, 768, 16, bytes(1536))
    kb.set_track("Artist", "Title")
    order = "".join(dev.done).replace("read", "-")
    assert "I" * 27 in order and "23" in order


def test_a_pop_up_waits_for_one_reading_at_most(busy):
    """Whoever reads again at once was usually quicker than whoever wanted to write."""
    kb, dev = busy
    for _ in range(20):
        before = len(dev.done)
        kb.notify("Liked")
        assert dev.done[before:].index("4") <= 2


def test_after_plugging_in_again_nothing_old_is_left(keyboard):
    kb = Keyboard()
    kb.open()
    kb.read_events(200)
    keyboard.press("like")
    kb.read_events(200)
    keyboard.unplug()
    with pytest.raises(Disconnected):
        kb.read_events(10)
    keyboard.plug_in()
    keyboard.volume = 90
    assert kb.open()
    assert kb.read_events(200) == [] and kb.volume == 90  # no jump of the volume, no key


# ---- text for its screen ----

@pytest.mark.parametrize("text", ["", "short", "x" * 63, "x" * 64, "x" * 500, "Č" * 50, "あ" * 24, "🎹" * 20,
                                  "e" + "\u0301" * 60, "a b " * 30])
def test_text_fits_and_is_never_cut_inside_a_letter(text):
    raw = fit_text(text)
    assert len(raw) <= 63
    shown = raw.decode("utf-8")
    assert shown == text or shown.endswith("...") and text.startswith(shown[:-3])


def test_long_titles_are_cut_like_the_original_app_did(keyboard):
    kb = Keyboard()
    kb.open()
    kb.set_track("a" * 100, "")
    assert keyboard.shows == ("a" * 43 + "...", " ")


def test_numbers_sent_are_in_range(keyboard):
    kb = Keyboard()
    kb.open()
    kb.set_brightness(300)
    kb.set_brightness(-5)
    kb.set_progress(-1, 10, True)
    kb.set_clock(86400 + 5, True)
    assert keyboard.commands("6") == ["100", "0"]
    assert keyboard.commands("P") == ["0,10,1"] and keyboard.commands("T") == ["5,1"]
