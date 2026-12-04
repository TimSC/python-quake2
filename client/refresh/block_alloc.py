"""Packing rectangles into a texture: the renderers' scraps (the small pics
in one texture) and their lightmaps.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""


class BlockAllocator:
    """Places blocks in a width x height texture, keeping the height used in
    each column (Quake II's AllocBlock: a block goes at the leftmost of the
    lowest places it fits)."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.allocated = [0] * width  # the height used in each column

    def clear(self) -> None:
        self.allocated = [0] * self.width

    def alloc(self, w: int, h: int) -> tuple[int, int] | None:
        """The top left of a free w x h block, now taken; None if it doesn't fit."""
        allocated = self.allocated
        best = self.height
        x = y = 0
        # as the C, the last column is never tried
        for i in range(self.width - w):
            top = max(allocated[i:i + w], default=0)
            if top < best or not w:  # an empty block fits anywhere
                x, y = i, top
                best = top
        if best + h > self.height:
            return None
        allocated[x:x + w] = [best + h] * w
        return x, y
