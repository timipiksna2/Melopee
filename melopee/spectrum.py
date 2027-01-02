"""Real audio spectrum of what the PC is playing (WASAPI loopback of the default speakers).

A background thread analyses the last ~21 ms of the speaker output 60 times a second: an FFT,
folded into log-spaced bands (bass on the left, treble on the right), like a hardware equalizer.
Levels are smoothed (fast attack, slower fall) and auto-gained so quiet and loud songs both
fill the display. Runs only while someone is looking (window open or tray animating).
"""

from __future__ import annotations

import logging
import threading
import time
import warnings

log = logging.getLogger(__name__)

RATE = 48000
BLOCK = 1024
FRAME_S = 1 / 60  # one analysis per frame of the audio graph
F_MIN, F_MAX = 60.0, 12000.0


class Spectrum:
    def __init__(self, bands: int = 32) -> None:
        self.bands = bands
        self.levels = [0.0] * bands
        self.available = True  # False while loopback capture doesn't work
        self._possible = True  # False without the packages it needs
        self._lock = threading.Lock()
        self._asking = threading.Lock()
        self._thread: threading.Thread | None = None
        self._run = threading.Event()
        self._gain = 1e-3
        self._users: set[str] = set()

    def want(self, user: str, on: bool) -> None:
        """Shared by the window (visualizer) and the service (music lights): runs while anyone wants it."""
        with self._asking:  # they can both ask first in the same moment, but one thread listens for them
            if on:
                self._users.add(user)
            else:
                self._users.discard(user)
            if self._users:
                self.start()
            else:
                self.stop()

    # ---- control ------------------------------------------------------------

    def start(self) -> None:
        self._run.set()
        if not self._possible or (self._thread and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._loop, name="spectrum", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._run.clear()

    def get(self) -> list[float]:
        with self._lock:
            return list(self.levels)

    # ---- capture ------------------------------------------------------------

    def _loop(self) -> None:
        try:
            import numpy as np
            import soundcard as sc
        except Exception:
            log.warning("Spectrum: soundcard/numpy not available, using the level meter instead")
            self.available = self._possible = False
            return
        warnings.filterwarnings("ignore", module="soundcard")  # "data discontinuity" chatter

        window = np.hanning(BLOCK)
        freqs = np.fft.rfftfreq(BLOCK, 1 / RATE)
        edges = np.geomspace(F_MIN, F_MAX, self.bands + 1)
        tilt = np.geomspace(1.0, 10.0, self.bands)  # music has far less energy up high: a balanced look
        weights = np.zeros((self.bands, len(freqs)))  # band levels = weights @ magnitudes
        for i, (lo, hi) in enumerate(zip(edges[:-1], edges[1:])):
            hit = np.where((freqs >= lo) & (freqs < hi))[0]
            if not len(hit):  # narrower than one FFT bin: borrow the nearest one
                hit = np.array([int(np.argmin(np.abs(freqs - (lo + hi) / 2)))])
            weights[i, hit] = tilt[i] / len(hit)
        failures = 0

        while self._run.wait():
            try:
                speaker = sc.default_speaker()
                mic = sc.get_microphone(id=speaker.id, include_loopback=True)  # two can have the same name
                checked = heard = last = time.monotonic()
                with mic.recorder(samplerate=RATE, blocksize=BLOCK * 2) as rec:
                    waiting = getattr(rec, "_capture_available_frames", None)
                    buf = np.zeros(BLOCK, dtype=np.float32)
                    while self._run.is_set():
                        time.sleep(FRAME_S)  # sound collects meanwhile
                        now = time.monotonic()
                        if now - checked > 3:  # another default speaker (headphones plugged in, ...)?
                            checked = now
                            if sc.default_speaker().id != speaker.id:
                                break
                        # Take everything that is waiting and analyse only the newest BLOCK samples, so a
                        # backlog can never build up (that made the bars lag behind the music). Asking first
                        # matters: record() itself looks again every 0.75 ms until there is sound.
                        parts = [] if waiting and not waiting() else [rec.record(numframes=None)]
                        while waiting and waiting():
                            parts.append(rec.record(numframes=None))
                        if parts:
                            heard = now
                            mono = np.concatenate([p.mean(axis=1) if p.ndim > 1 else p for p in parts])[-BLOCK:]
                            mono = np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0)  # one would stay for ever
                            buf = np.concatenate((buf[len(mono):], mono))
                        elif now - heard > 0.06:  # nothing plays: Windows then sends no sound at all
                            buf[:] = 0
                        else:
                            continue
                        self._process(np, buf, window, weights, now - last)
                        last = now
                        failures, self.available = 0, True
            except Exception as e:  # device unplugged, exclusive mode, ...
                failures += 1
                log.debug("Spectrum capture error: %s", e)
                if failures == 5:
                    log.warning("Spectrum: loopback capture keeps failing (%s), using the level meter", e)
                    self.available = False
                time.sleep(1.0 if failures < 5 else 20.0)  # keeps trying: the device may come back

    def _process(self, np, data, window, weights, dt: float) -> None:
        raw = weights @ np.abs(np.fft.rfft(data * window))
        # auto gain: follow the loudest band, falling back slowly
        ticks = min(dt, 0.25) / 0.010  # the speeds below are per 10 ms
        self._gain = max(float(raw.max()), self._gain * 0.995 ** ticks, 1e-3)
        norm = np.clip(raw / self._gain, 1e-4, 1.0)
        level = np.clip(1 + np.log10(norm) / 2.6, 0, 1)  # ~52 dB range -> 0..1
        cur = np.asarray(self.levels)
        level = cur + (level - cur) * np.where(level > cur, 1 - 0.1 ** ticks, 1 - 0.8 ** ticks)
        with self._lock:
            self.levels = level.tolist()


def fold(levels: list[float], n: int) -> list[float]:
    """Reduce many bands to n (for the small tray icon)."""
    if not levels:
        return [0.0] * n
    out = []
    step = len(levels) / n
    for i in range(n):
        part = levels[int(i * step):max(int(i * step) + 1, int((i + 1) * step))]
        out.append(max(part))
    return out
