"""gl1's scraps (Yamagi's gl1_scrap.c): the small pics (the status bar's
numbers and icons, ...) packed into a few textures, which slow drivers bind
faster than many small ones.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from quake2.client.renderer.block_alloc import BlockAllocator

MAX_SCRAPS_NOLERP = 2  # the first scraps, for pics drawn unfiltered
MAX_SCRAPS = 4

BLOCK_WIDTH = 128  # the largest pic put in a scrap
BLOCK_HEIGHT = 128
SCRAP_WIDTH = BLOCK_WIDTH * 2
SCRAP_HEIGHT = BLOCK_HEIGHT * 2


class Scraps:
    """The scrap textures' texels (RGBA), what is taken in them, and which
    changed since they were uploaded."""

    def __init__(self) -> None:
        self.blocks = [BlockAllocator(SCRAP_WIDTH, SCRAP_HEIGHT) for _ in range(MAX_SCRAPS)]
        self.texels = [bytearray(SCRAP_WIDTH * SCRAP_HEIGHT * 4) for _ in range(MAX_SCRAPS)]
        self.dirty = [False] * MAX_SCRAPS

    def clear(self) -> None:
        """All empty and transparent."""
        for i in range(MAX_SCRAPS):
            self.blocks[i].clear()
            self.texels[i][:] = bytes(len(self.texels[i]))
            self.dirty[i] = False

    def alloc(self, width: int, height: int, pic: bytes,
              first: int) -> tuple[int, int, int] | None:
        """Copies an RGBA pic into the first scrap from first with room:
        (the scrap, x, y), or None."""
        for texnum in range(first, MAX_SCRAPS):
            # an empty border on every side
            place = self.blocks[texnum].alloc(width + 2, height + 2)
            if place is None:
                continue
            x, y = place[0] + 1, place[1] + 1
            self.dirty[texnum] = True
            row = width * 4
            texels = self.texels[texnum]
            for i in range(height):
                start = ((y + i) * SCRAP_WIDTH + x) * 4
                texels[start:start + row] = pic[i * row:(i + 1) * row]
            return texnum, x, y
        return None

    def take_upload(self, texnum: int) -> bytearray | None:
        """A scrap's texels if they changed since the last upload."""
        if not 0 <= texnum < MAX_SCRAPS or not self.dirty[texnum]:
            return None
        self.dirty[texnum] = False
        return self.texels[texnum]


scraps = Scraps()
