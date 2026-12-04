"""The visibility rows and model radii both renderers use (Yamagi's
files/pvs.c)."""

import math
from collections.abc import Sequence

import numpy as np

from q2data import bsp as q2bsp


def decompress_vis(data: bytes | memoryview | None, row: int) -> bytes:
    """A cluster's visibility row, `row` bytes, from its run-length data.

    Zeros come as a zero byte and a count. Without vis data everything is
    visible.
    """
    if not data:
        return b"\xff" * row
    out = bytearray(q2bsp.MAX_MAP_LEAFS // 8)  # as the C's static buffer
    view = memoryview(data)
    pos = out_pos = 0
    while out_pos < row:
        byte = view[pos]
        if byte:
            out[out_pos] = byte
            pos += 1
            out_pos += 1
            continue
        # a run of zeros: the buffer is already zero, as the C's after memset
        out_pos += view[pos + 1]
        pos += 2
    return bytes(out[:row])


def radius_from_bounds(mins: Sequence[float], maxs: Sequence[float]) -> float:
    """The radius of a sphere around the box, about the origin.

    In float32 as the C's: the squares and their sum, then sqrtf.
    """
    x, y, z = (np.float32(max(abs(low), abs(high))) for low, high in zip(mins, maxs, strict=True))
    return float(np.float32(math.sqrt(x * x + y * y + z * z)))
