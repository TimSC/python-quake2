"""A message buffer (Yamagi's sizebuf_t and its SZ_* functions): the bytes of a
message being written or read, with its size limit.

``data`` holds exactly ``cursize`` bytes: what goes out with a packet is
the whole of it.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from common.header import shared


class SizeBuffer:
    def __init__(self) -> None:
        self.allowoverflow = False  # else an overflow is fatal
        self.overflowed = False  # the size limit was hit
        self.data: bytearray | None = None
        self.maxsize = 0
        self.cursize = 0
        self.readcount = 0

    def init(self, maxsize: int) -> None:
        """Empty, and maxsize bytes at most (the C's SZ_Init)."""
        self.data = bytearray()
        self.maxsize = maxsize

    def clear(self) -> None:
        self.cursize = 0
        self.overflowed = False
        self.data = bytearray()

    def get_space(self, length: int) -> int:
        """length bytes more, zeros: their offset. An overflow empties the
        buffer and marks it, where that's allowed."""
        from common import clientserver  # here: clientserver imports this module's users

        assert self.maxsize > 0
        if self.cursize + length > self.maxsize:
            if not self.allowoverflow:
                clientserver.Com_Error(shared.ERR_FATAL,
                                       "SZ_GetSpace: overflow without allowoverflow set")
            if length > self.maxsize:
                clientserver.Com_Error(shared.ERR_FATAL,
                                       f"SZ_GetSpace: {length} is > full buffer size")
            self.clear()
            self.overflowed = True
            clientserver.Com_DPrintf("SZ_GetSpace: overflow\n")
        offset = self.cursize
        self.data += bytearray(length)
        self.cursize += length
        return offset

    def write(self, data: bytes | bytearray) -> None:
        if data:
            offset = self.get_space(len(data))
            self.data[offset:offset + len(data)] = data

    def append_text(self, text: str) -> None:
        """A 0-terminated string, written over the terminator of one just
        before (the C's SZ_Print)."""
        raw = text.encode("latin-1", "replace") + b"\0"
        if self.cursize > 0 and self.data[self.cursize - 1] == 0:
            offset = self.get_space(len(raw) - 1) - 1
        else:
            offset = self.get_space(len(raw))
        self.data[offset:offset + len(raw)] = raw
