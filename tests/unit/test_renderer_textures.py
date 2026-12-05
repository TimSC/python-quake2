"""The textures the renderers make themselves, filled as the C fills them."""

from types import SimpleNamespace

import numpy as np

from quake2.client.renderer import shared
from quake2.client.renderer.gl1 import draw, misc
from quake2.client.renderer.gl3 import misc as gl3_misc

NOTEX = [[0, 0, 0, 0], [0, 0, 1, 1], [0, 1, 1, 1], [0, 1, 1, 1]]


def c_fill(size, value):
    """data[y][x] from value(x, y), as RGBA bytes."""
    data = bytearray(size * size * 4)
    for x in range(size):
        for y in range(size):
            data[(y * size + x) * 4:(y * size + x + 1) * 4] = bytes(value(x, y))
    return bytes(data)


def test_no_texture():
    assert shared.no_texture_pixels() == c_fill(
        8, lambda x, y: (NOTEX[x & 3][y & 3] * 255, 0, 0, 255))


def test_particles():
    for table, size, scale in ((misc._DOT, 16, 85), (misc._SQUARE, 16, 85),
                               (gl3_misc._DOT, 8, 255)):
        assert shared.particle_pixels(table, scale) == c_fill(
            size, lambda x, y, table=table, scale=scale: (255, 255, 255, table[x][y] * scale))
    # gl1's dot is round: its corners fade
    assert misc._DOT[1][1] == 0 and misc._DOT[1][2] == 1 and misc._DOT[4][4] == 3


def test_char_tex_coords():
    chars = SimpleNamespace(sl=0.0, tl=0.0, sh=1.0, th=1.0)
    assert shared.char_tex_coords(chars, ord(" ")) is None
    assert shared.char_tex_coords(chars, ord(" ") | 128) is None
    assert shared.char_tex_coords(chars, 0x41) == (0.0625, 0.25, 0.125, 0.3125)
    assert shared.char_tex_coords(chars, 0x141) == (0.0625, 0.25, 0.125, 0.3125)  # 8 bits


def test_cinematic_squeezed_to_256():
    cols, rows = 320, 300
    indices = np.arange(cols * rows, dtype=np.uint32) % 251
    indices = indices.astype(np.uint8)
    palette = np.arange(256, dtype=np.uint32) + 1000
    hscale = rows / 256.0
    expected = np.zeros(256 * 256, dtype=np.uint32)
    for i in range(256):  # the C's loop
        row = int(i * hscale)
        if row > rows:
            break
        fracstep = cols * 0x10000 // 256
        frac = fracstep >> 1
        for j in range(256):
            expected[i * 256 + j] = palette[indices[cols * row + (frac >> 16)]]
            frac += fracstep
    out = draw._resample_256(indices, palette, cols, rows, hscale)
    assert (out.ravel() == expected).all()
