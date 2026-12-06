"""gl1's stereo modes, anaglyph colours and GL version parsing (no GL)."""

import pytest

# imported the way the game imports them (see test_renderer)
import quake2.platform.system  # noqa: F401
from quake2.client.renderer.gl1 import startup, stereo
from quake2.client.renderer.gl1.state import SpecialBuffer, StereoMode, special_buffer


@pytest.mark.parametrize(("mode", "buffer"), [
    (StereoMode.NONE, SpecialBuffer.NONE),
    (StereoMode.OPENGL, SpecialBuffer.STEREO),
    (StereoMode.ANAGLYPH, SpecialBuffer.NONE),
    (StereoMode.ROW_INTERLEAVED, SpecialBuffer.STENCIL),
    (StereoMode.COLUMN_INTERLEAVED, SpecialBuffer.STENCIL),
    (StereoMode.PIXEL_INTERLEAVED, SpecialBuffer.STENCIL),
    (StereoMode.SPLIT_HORIZONTAL, SpecialBuffer.NONE),
    (StereoMode.SPLIT_VERTICAL, SpecialBuffer.NONE),
    (9.0, SpecialBuffer.NONE),  # gl1_stereo out of range
])
def test_special_buffers(mode: float, buffer: SpecialBuffer) -> None:
    assert special_buffer(mode) is buffer


# The C's switch falls through from the letter's case to the last, so a
# letter's bits are its count from the end of "BGCRMY", not what its comment
# says (blue 1, ... yellow 6): "r" gives green and blue, "c" red. The first
# letter is the right eye's (the C indexes by "drawing the left eye"), so
# "rc" still makes the left eye red. Kept, as it's what players see.
@pytest.mark.parametrize(("names", "colors"), [
    ("rc", [3, 4]),
    ("RC", [3, 4]),
    ("gm", [5, 2]),
    ("by", [6, 1]),
    ("r", [4, 3]),  # not two letters: the defaults
    ("xr", [4, 3]),  # an unknown letter keeps its eye's default
    ("yy", [1 | 2, 1 | 2]),  # the bits neither has go to both
])
def test_anaglyph_colors(names: str, colors: list[int]) -> None:
    assert stereo._anaglyph_colors(names) == colors


@pytest.mark.parametrize(("version", "parsed"), [
    ("4.6.0 NVIDIA 620.73.04", (4, 6)),
    ("1.3 Mesa", (1, 3)),
    ("OpenGL ES-CM 1.1", (0, 0)),
    ("", (0, 0)),
])
def test_version(version: str, parsed: tuple[int, int]) -> None:
    assert startup._version(version) == parsed
