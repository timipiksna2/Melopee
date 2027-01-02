"""Drawing without a window."""

from melopee import motion


def test_a_playlist_name_that_ends_in_half_an_emoji():
    """Some programs cut names in the middle of one. The whole list of playlists then didn't open any more."""
    pen = motion.TextPen("Segoe UI", 13, False)
    dc = motion.gdi32.CreateCompatibleDC(None)
    pen._choose(dc, "Bad \ud83d")
    motion.gdi32.DeleteDC(dc)
    pen.close()
