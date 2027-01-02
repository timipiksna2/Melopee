"""The sound that the bars and the music lights follow, and Windows' volume."""

import sys
import threading
import time
import types
from unittest.mock import MagicMock

import numpy as np
import pytest

from melopee import volume as volume_module
from melopee.spectrum import RATE, Spectrum
from melopee.volume import SystemVolume


class Device:
    def __init__(self, id_: str, name: str) -> None:
        self.id, self.name = id_, name


class FakeSoundcard(types.ModuleType):
    """The soundcard package: two monitors of the same make, and a headset."""

    def __init__(self) -> None:
        super().__init__("soundcard")
        self.devices = [Device("monitor 1", "Monitor"), Device("monitor 2", "Monitor"), Device("headset", "Headset")]
        self.default = self.devices[0]
        self.opened: list[str] = []
        self.plays = lambda n: np.zeros((n, 2), dtype=np.float32)

    def default_speaker(self) -> Device:
        return self.default

    def get_microphone(self, id, include_loopback=False):  # noqa: A002  that is its name there
        assert include_loopback
        device = {d.id: d for d in self.devices}.get(id) or {d.name: d for d in self.devices}[id]
        self.opened.append(device.id)
        return types.SimpleNamespace(recorder=lambda **_kw: self)

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        pass

    def record(self, numframes=None):
        return self.plays(800)


@pytest.fixture
def soundcard(monkeypatch) -> FakeSoundcard:
    fake = FakeSoundcard()
    monkeypatch.setitem(sys.modules, "soundcard", fake)
    return fake


@pytest.fixture
def spectrum(soundcard):
    s = Spectrum(32)
    yield s
    s.want("test", False)


def wait_for(what, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it doesn't happen"
        time.sleep(0.01)


def test_the_sound_of_the_right_one_of_two_equal_monitors(spectrum, soundcard):
    """Devices were looked up by name: the bars listened to the other monitor, where nothing played."""
    spectrum.want("test", True)
    wait_for(lambda: soundcard.opened)
    assert soundcard.opened == ["monitor 1"]


def test_a_tone_shows(spectrum, soundcard):
    tone = np.sin(2 * np.pi * 1000 * np.arange(800) / RATE).astype(np.float32)
    soundcard.plays = lambda n: np.column_stack((tone, tone))
    spectrum.want("test", True)
    wait_for(lambda: max(spectrum.get()) > 0.9)
    loudest = spectrum.get().index(max(spectrum.get()))
    assert loudest == pytest.approx(32 * np.log(1000 / 60) / np.log(12000 / 60), abs=1.5)


def test_a_driver_that_sends_rubbish(spectrum, soundcard):
    """One sample that is no number, and the bars stood still until the next start: every level is made from the one
    before."""
    rubbish = np.full((800, 2), np.nan, dtype=np.float32)
    rubbish[::2] = np.inf
    soundcard.plays = lambda n: rubbish
    spectrum.want("test", True)
    wait_for(lambda: soundcard.opened)
    time.sleep(0.1)
    assert np.isfinite(spectrum.get()).all()
    tone = np.sin(2 * np.pi * 1000 * np.arange(800) / RATE).astype(np.float32)
    soundcard.plays = lambda n: np.column_stack((tone, tone))
    wait_for(lambda: max(spectrum.get()) > 0.9)


def test_one_listener_however_many_want_it(monkeypatch):
    """The window and the keyboard's lights asked in the same moment, and two of them ran until the end."""
    for _ in range(50):
        running, over = [], threading.Event()
        monkeypatch.setattr(Spectrum, "_loop", lambda self: (running.append(1), over.wait(10)))
        s, together = Spectrum(), threading.Barrier(2)

        def want(user: str) -> None:
            together.wait()
            s.want(user, True)

        threads = [threading.Thread(target=want, args=(user,)) for user in ("window", "lights")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        over.set()
        assert len(running) <= 1


def test_it_listens_as_long_as_somebody_wants_it(monkeypatch):
    monkeypatch.setattr(Spectrum, "_loop", lambda self: None)
    s = Spectrum()
    s.want("window", True)
    s.want("lights", True)
    s.want("window", False)
    assert s._run.is_set()
    s.want("lights", False)
    assert not s._run.is_set()


# ---- Windows' volume ----

class Endpoint:
    level = 0.4

    def SetMasterVolumeLevelScalar(self, level: float, _context) -> None:
        self.level = level


def test_the_knob_after_plugging_in_headphones(monkeypatch):
    """For up to 10 s it still changed the speakers, unseen, and the headphones stayed as loud as they were."""
    monkeypatch.setitem(sys.modules, "comtypes", MagicMock())
    speakers, headphones, opened = Endpoint(), Endpoint(), []
    default = [speakers]
    monkeypatch.setattr(SystemVolume, "_open", staticmethod(lambda: opened.append(1) or default[0]))
    now = [100.0]
    monkeypatch.setattr(volume_module, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    v = SystemVolume()
    for percent in range(41, 61):  # one turn takes the device once
        v.set(percent)
        now[0] += 0.1
    assert speakers.level == 0.6 and len(opened) == 1
    default[0] = headphones
    now[0] += 1.5
    v.set(50)
    assert (speakers.level, headphones.level) == (0.6, 0.5)


def test_a_device_that_is_gone(monkeypatch):
    monkeypatch.setitem(sys.modules, "comtypes", MagicMock())
    gone, new = Endpoint(), Endpoint()
    gone.SetMasterVolumeLevelScalar = MagicMock(side_effect=OSError("device invalidated"))
    devices = [gone, new]
    monkeypatch.setattr(SystemVolume, "_open", staticmethod(lambda: devices.pop(0)))
    v = SystemVolume()
    with pytest.raises(OSError):
        v.set(50)
    v.set(51)
    assert new.level == 0.51
