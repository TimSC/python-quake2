"""A message buffer (Yamagi's sizebuf_t, its SZ_* functions and the MSG_*
reads and writes of common/movemsg.c): the bytes of a message being written or
read, with its size limit.

``data`` holds exactly ``cursize`` bytes: what goes out with a packet is
the whole of it.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

from common import mathlib
from common.header import shared
from common.header.common import NUMVERTEXNORMALS

_SHORT = struct.Struct("<H")
_SSHORT = struct.Struct("<h")
_LONG = struct.Struct("<L")
_SLONG = struct.Struct("<l")
_FLOAT = struct.Struct("<f")

# the 162 directions a byte stands for (the models' normals, the particles'
# and temporary entities' directions)
_NORMALS_FILE = Path(__file__).resolve().parents[1] / "client" / "anorms.json"
VERTEX_NORMALS = np.array(json.loads(_NORMALS_FILE.read_text()), dtype=np.float32)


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
                clientserver.error(shared.ERR_FATAL,
                                       "SZ_GetSpace: overflow without allowoverflow set")
            if length > self.maxsize:
                clientserver.error(shared.ERR_FATAL,
                                       f"SZ_GetSpace: {length} is > full buffer size")
            self.clear()
            self.overflowed = True
            clientserver.dprintf("SZ_GetSpace: overflow\n")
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

    # writing (little-endian, as the protocol)

    def write_char(self, c: int | bytes) -> None:
        value = c[0] if isinstance(c, (bytes, bytearray)) else int(c)
        offset = self.get_space(1)
        self.data[offset] = value & 0xFF

    write_byte = write_char  # the same byte: the C's casts differ only in range checks

    def write_short(self, c: int) -> None:
        offset = self.get_space(2)
        _SHORT.pack_into(self.data, offset, int(c) & 0xFFFF)  # the low 16 bits, as the C

    def write_long(self, c: int) -> None:
        offset = self.get_space(4)
        _LONG.pack_into(self.data, offset, int(c) & 0xFFFFFFFF)  # the low 32 bits

    def write_float(self, f: float) -> None:
        self.write(_FLOAT.pack(f))

    def write_string(self, s: str | bytes | None) -> None:
        if s is not None:
            self.write(s.encode("latin-1") if isinstance(s, str) else s)
        self.write(b"\0")

    def write_coord(self, f: float) -> None:
        self.write_short(int(f * 8))

    def write_pos(self, pos: Any) -> None:
        for i in range(3):
            self.write_short(int(pos[i] * 8))

    def write_angle(self, f: float) -> None:
        self.write_byte(int(f * 256 / 360) & 255)

    def write_angle16(self, f: float) -> None:
        self.write_short(mathlib.angle_to_short(f))

    def write_config_string(self, index: int, s: str) -> None:
        self.write_short(index)
        self.write_string(s)

    def write_dir(self, direction: Any) -> None:
        """The nearest of the 162 vertex normals, by its index (0 for None)."""
        if direction is None:
            self.write_byte(0)
            return
        bestd = 0
        best = 0
        for i in range(NUMVERTEXNORMALS):
            d = mathlib.dot_product(direction, VERTEX_NORMALS[i])
            if d > bestd:
                bestd = d
                best = i
        self.write_byte(best)

    # reading: past the end, -1 (and the read count goes on, as the C's)

    def begin_reading(self) -> None:
        self.readcount = 0

    def read_char(self) -> int:
        if self.readcount + 1 > self.cursize:
            c = -1
        else:
            c = self.data[self.readcount]
            if c > 127:
                c -= 256  # signed char
        self.readcount += 1
        return c

    def read_byte(self) -> int:
        c = -1 if self.readcount + 1 > self.cursize else self.data[self.readcount]
        self.readcount += 1
        return c

    def read_short(self) -> int:
        if self.readcount + 2 > self.cursize:
            c = -1
        else:
            c = _SSHORT.unpack_from(self.data, self.readcount)[0]
        self.readcount += 2
        return c

    def read_long(self) -> int:
        """Unsigned, as the port has always read it (read_slong is signed)."""
        if self.readcount + 4 > self.cursize:
            c = -1
        else:
            c = _LONG.unpack_from(self.data, self.readcount)[0]
        self.readcount += 4
        return c

    def read_slong(self) -> int:
        if self.readcount + 4 > self.cursize:
            c = -1
        else:
            c = _SLONG.unpack_from(self.data, self.readcount)[0]
        self.readcount += 4
        return c

    def read_float(self) -> float:
        if self.readcount + 4 > self.cursize:
            c = -1
        else:
            c = _FLOAT.unpack_from(self.data, self.readcount)[0]
        self.readcount += 4
        return c

    def _read_until(self, stops: tuple[int, ...]) -> str:
        # at most 2047 characters, as the C's static buffer
        chars = bytearray()
        while len(chars) < 2048 - 1:
            c = self.read_byte()
            if c in stops:
                break
            chars.append(c & 0xFF)
        return chars.decode("latin-1")

    def read_string(self) -> str:
        return self._read_until((-1, 0))

    def read_string_line(self) -> str:
        return self._read_until((-1, 0, 10))

    def read_coord(self) -> float:
        return self.read_short() * (1.0 / 8.0)

    def read_pos(self, pos: Any) -> None:
        for i in range(3):
            pos[i] = self.read_short() * (1.0 / 8.0)

    def read_angle(self) -> float:
        return self.read_char() * (360.0 / 256.0)

    def read_angle16(self) -> float:
        return mathlib.short_to_angle(self.read_short())

    def read_data(self, length: int) -> bytearray:
        data = bytearray(length)
        for i in range(length):
            data[i] = self.read_byte() & 0xFF
        return data

    def read_dir(self, out: Any) -> None:
        from common import clientserver  # here: clientserver imports this module's users

        b = self.read_byte()
        if b < 0:
            clientserver.error(shared.ERR_DROP, "%s: unexpected message end", "MSG_ReadDir")
        if b >= NUMVERTEXNORMALS:
            clientserver.error(shared.ERR_DROP, "%s: out of range", "MSG_ReadDir")
        out[:] = VERTEX_NORMALS[b]


def config_string_size(s: str) -> int:
    """A configstring's message size: the string, its 0, the type and the
    index."""
    return len(s) + 4
