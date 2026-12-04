"""Packing blocks into textures: the lightmaps' and scraps' allocator, and
gl1's scraps."""

import random

from client.refresh.block_alloc import BlockAllocator
from client.refresh.gl1 import gl1_scrap


def reference_alloc(allocated, width, height, w, h):
    """Quake II's AllocBlock, as the C writes it."""
    best = height
    x = y = 0
    for i in range(width - w):
        best2 = 0
        for j in range(w):
            if allocated[i + j] >= best:
                break
            best2 = max(best2, allocated[i + j])
        else:
            x, y = i, best2
            best = best2
    if best + h > height:
        return None
    for i in range(w):
        allocated[x + i] = best + h
    return x, y


def test_blocks_fill_rows_from_the_top():
    blocks = BlockAllocator(8, 4)
    assert blocks.alloc(3, 2) == (0, 0)
    assert blocks.alloc(3, 2) == (3, 0)
    # no room for 3 more on the top row (the last column is never tried)
    assert blocks.alloc(3, 2) == (0, 2)
    assert blocks.alloc(4, 3) is None
    assert blocks.allocated == [4, 4, 4, 2, 2, 2, 0, 0]
    blocks.clear()
    assert blocks.alloc(7, 4) == (0, 0)


def test_as_the_c_does():
    rng = random.Random(1)
    for _ in range(500):
        width, height = rng.choice([16, 64, 128]), rng.choice([16, 64, 128])
        blocks, reference = BlockAllocator(width, height), [0] * width
        for _ in range(30):
            w, h = rng.randint(0, width // 4), rng.randint(0, height // 3)
            assert blocks.alloc(w, h) == reference_alloc(reference, width, height, w, h)
            assert blocks.allocated == reference


def test_scraps_copy_the_pic_inside_a_border():
    scraps = gl1_scrap.Scraps()
    pic = bytes(range(2 * 3 * 4))  # 2x3 RGBA
    assert scraps.alloc(2, 3, pic, gl1_scrap.MAX_SCRAPS_NOLERP) == (2, 1, 1)
    texels = scraps.take_upload(2)
    row = gl1_scrap.SCRAP_WIDTH * 4
    assert texels[row + 4:row + 12] == pic[:8]
    assert texels[3 * row + 4:3 * row + 12] == pic[16:24]
    assert scraps.take_upload(2) is None  # uploaded
    assert scraps.alloc(255, 8, bytes(255 * 8 * 4), 0) is None  # too wide with its border
    scraps.clear()
    assert scraps.blocks[2].allocated == [0] * gl1_scrap.SCRAP_WIDTH
