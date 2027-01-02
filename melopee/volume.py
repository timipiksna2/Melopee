"""Windows master volume via pycaw (Core Audio)."""

from __future__ import annotations

import time


class PeakMeter:
    """Current output level of the default speakers (0..1), from Windows' own audio meter.
    Create and use from one thread."""

    REOPEN_S = 10.0

    def __init__(self) -> None:
        import comtypes

        comtypes.CoInitialize()
        self._meter = None
        self._opened = 0.0

    def get(self) -> float | None:
        try:
            if self._meter is None or time.monotonic() - self._opened > self.REOPEN_S:
                self._meter = self._open()
                self._opened = time.monotonic()
            return float(self._meter.GetPeakValue())
        except Exception:
            self._meter = None
            return None

    @staticmethod
    def _open():
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

        speakers = AudioUtilities.GetSpeakers()
        dev = getattr(speakers, "_dev", speakers)  # newer pycaw wraps the IMMDevice
        unknown = dev.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
        # QueryInterface takes its own COM reference. (ctypes.cast does not: once `unknown` was
        # garbage-collected the object could be freed while still in use -> native crash.)
        return unknown.QueryInterface(IAudioMeterInformation)


class SystemVolume:
    """Create and use from one thread (COM is initialised per thread)."""

    REOPEN_S = 1.0  # after a pause this long the knob looks for the default device again (headphones plugged in, ...)

    def __init__(self) -> None:
        import comtypes

        comtypes.CoInitialize()
        self._ep = None
        self._used = 0.0

    def set(self, percent: int) -> None:
        now = time.monotonic()
        if self._ep is None or now - self._used > self.REOPEN_S:
            self._ep = self._open()
        self._used = now
        try:
            self._ep.SetMasterVolumeLevelScalar(max(0, min(100, percent)) / 100.0, None)
        except Exception:
            self._ep = None
            raise

    @staticmethod
    def _open():
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        speakers = AudioUtilities.GetSpeakers()
        ep = getattr(speakers, "EndpointVolume", None)  # newer pycaw
        if ep is not None:
            return ep
        from comtypes import CLSCTX_ALL

        iface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return iface.QueryInterface(IAudioEndpointVolume)  # own reference, see PeakMeter._open
