"""The zone: the game's tagged allocations (Yamagi's common/zone.c). Python
owns the memory; the zone only keeps the C's bookkeeping, so that
``gi.free_tags`` frees a game's or a level's blocks and ``z_stats`` counts
them.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass

from common import clientserver
from common.header import shared

HEADER_SIZE = 8  # the C's zhead_t, counted in each block's size


@dataclass(slots=True, eq=False)
class Block:
    tag: int
    size: int  # with the header


class Zone:
    def __init__(self) -> None:
        self.blocks: dict[int, Block] = {}  # by id, in the order allocated

    def clear(self) -> None:
        self.blocks.clear()

    @property
    def count(self) -> int:
        return len(self.blocks)

    @property
    def bytes(self) -> int:
        return sum(block.size for block in self.blocks.values())

    def malloc(self, size: int, tag: int = 0) -> Block | None:
        if not size:
            clientserver.Com_Error(shared.ERR_FATAL, "%s: bad allocation size: %d",
                                   "Z_TagMalloc", size)
            return None
        block = Block(tag, size + HEADER_SIZE)
        self.blocks[id(block)] = block
        return block

    def free(self, block: Block) -> None:
        if self.blocks.pop(id(block), None) is None:
            clientserver.Com_Error(shared.ERR_FATAL, "%s: not a valid memory block: %s",
                                   "Z_Free", block)

    def free_tags(self, tag: int) -> None:
        for block in [b for b in self.blocks.values() if b.tag == tag]:
            self.free(block)

    def print_stats(self) -> None:
        """The z_stats command."""
        clientserver.Com_Printf("%d bytes in %d blocks\n", self.bytes, self.count)


# The process's zone, as the C's: the game's allocations, whichever server
# runs it.
memory = Zone()
