"""The textures the renderers make themselves, filled as the C fills them."""

from client.refresh import ref_shared
from client.refresh.gl1 import gl1_misc
from client.refresh.gl3 import gl3_misc

NOTEX = [[0, 0, 0, 0], [0, 0, 1, 1], [0, 1, 1, 1], [0, 1, 1, 1]]


def c_fill(size, value):
    """data[y][x] from value(x, y), as RGBA bytes."""
    data = bytearray(size * size * 4)
    for x in range(size):
        for y in range(size):
            data[(y * size + x) * 4:(y * size + x + 1) * 4] = bytes(value(x, y))
    return bytes(data)


def test_no_texture():
    assert ref_shared.no_texture_pixels() == c_fill(
        8, lambda x, y: (NOTEX[x & 3][y & 3] * 255, 0, 0, 255))


def test_particles():
    for table, size, scale in ((gl1_misc._DOT, 16, 85), (gl1_misc._SQUARE, 16, 85),
                               (gl3_misc._DOT, 8, 255)):
        assert ref_shared.particle_pixels(table, scale) == c_fill(
            size, lambda x, y, table=table, scale=scale: (255, 255, 255, table[x][y] * scale))
    # gl1's dot is round: its corners fade
    assert gl1_misc._DOT[1][1] == 0 and gl1_misc._DOT[1][2] == 1 and gl1_misc._DOT[4][4] == 3
