"""The knob's middle: easy to hit, but not a place to get stuck."""

import re
from pathlib import Path

import pytest

from melopee.knob import REST, REST_V8, percent

LO, MID, HI = 4077, 3480, 19  # a real keyboard's


def steps_at_50(rest: float) -> float:
    """How much of the knob's way reads as 50, in %; each half of the way is half of the turn."""
    count = [sum(percent(raw, LO, MID, HI, rest) == 50 for raw in half) for half in (range(MID, LO), range(HI, MID))]
    return 50 * count[0] / (LO - MID) + 50 * count[1] / (MID - HI)


def test_the_middle_is_small_since_v9():
    assert steps_at_50(REST_V8) == pytest.approx(4, abs=0.3)
    assert steps_at_50(REST) == pytest.approx(2, abs=0.3)  # one of them is the usual rounding


@pytest.mark.parametrize("rest", [REST, REST_V8])
def test_every_value_can_be_set(rest):
    assert {percent(raw, LO, MID, HI, rest) for raw in range(4096)} == set(range(101))
    assert percent(LO, LO, MID, HI, rest) == 0 and percent(MID, LO, MID, HI, rest) == 50


def test_the_same_as_in_the_firmware():
    sketch = next((p / "firmware" / "Pepinot" / "Pepinot.ino" for p in Path(__file__).parents
                   if (p / "firmware" / "Pepinot").is_dir()), None)
    if sketch is None:
        pytest.skip("without the firmware's source")
    assert float(re.search(r"const float rest = ([\d.]+)f", sketch.read_text("utf-8"))[1]) == REST
