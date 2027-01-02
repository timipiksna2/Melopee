"""What becomes of a title before it goes to the keyboard."""
import pytest

from melopee.text import for_display


@pytest.mark.parametrize("title", ["Цой", "Їжак", "ёлка", "ガラス", "パ", "한국"])
def test_plain_letters_leave_other_scripts_alone(title):
    """They became other words: ガラス (glass) turned into カラス (crow)."""
    assert for_display(title, "plain", "keep") == title


@pytest.mark.parametrize("title, shown", [("Čašćenje Đ", "Cascenje D"), ("Beyoncé", "Beyonce"), ("e\u0301", "e"),
                                          ("ﬁre ½", "fire 1⁄2"), ("Straße", "Strasse"), ("Цой", "Coj")])
def test_plain_letters(title, shown):
    assert for_display(title, "plain", "latin") == shown


@pytest.mark.parametrize("rgb", [True, False])
def test_only_the_guide_for_green_lights_says_why_they_stay_on(rgb):
    """The others go dark with the PC."""
    gui = pytest.importorskip("melopee.gui", exc_type=ImportError)
    text = " ".join(t for _title, items in gui.guide_sections(rgb) for t in items)
    assert ("still on after the PC was shut down" in text) is not rgb
