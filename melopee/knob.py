"""Volume-knob calibration (used for keyboards on the original / v2 firmware; v3+ does it itself).

The potentiometer is an "audio taper" type, built as two straight sections: at half rotation
it reads only ~15 % of its range. Calibration records the reading at the bottom, the middle
and the top, and maps them to 0, 50 and 100 with two straight lines. A 1 % dead zone at each
end makes fully down / up always exactly 0 / 100 despite noise. Same maths as the firmware.
"""

from __future__ import annotations


# How far through its range the pot is at half rotation; so the middle can be suggested from the two ends.
TAPER = 0.147
REST = 0.5  # % on both sides of the middle that count as 50 (firmware v9+)
REST_V8 = 1.5


def suggest_middle(lo: float, hi: float) -> int:
    return round(lo + TAPER * (hi - lo))


def percent(raw: float, lo: int, mid: int, hi: int, rest: float = REST) -> int:
    """What a keyboard with our firmware makes of a reading, 0..100."""
    if not min(lo, hi) < mid < max(lo, hi):
        return 0
    dead = 0.01 * (hi - lo)
    lo, hi = lo + dead, hi - dead
    t = (raw - lo) / (mid - lo)
    pct = 50 * t if t <= 1 else 50 + 50 * (raw - mid) / (hi - mid)
    if abs(pct - 50) <= rest:
        return 50
    pct = pct * 50 / (50 - rest) if pct < 50 else 100 - (100 - pct) * 50 / (50 - rest)
    return round(min(100.0, max(0.0, pct)))


def calibrate(raw: int, lo: int = 0, mid: int = 50, hi: int = 100) -> int:
    if hi == lo or not (min(lo, hi) < mid < max(lo, hi)):
        return raw
    dead = 0.01 * (hi - lo)
    lo, hi = lo + dead, hi - dead
    t = (raw - lo) / (mid - lo)  # 0..1 on the first section; also works if the knob is reversed
    pct = 50 * t if t <= 1 else 50 + 50 * (raw - mid) / (hi - mid)
    return round(min(100.0, max(0.0, pct)))
