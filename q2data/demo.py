"""Quake II demos (``.dm2``): the server messages a client received, in order.

Each block is a little-endian int32 length followed by that many bytes of
server message; a length of -1 ends the demo. Reading follows Quake II: a
demo that stops short, or a negative length, ends it there, and only a block
longer than a message can be is an error.
"""

from __future__ import annotations

import io
import struct
from collections.abc import Callable
from typing import BinaryIO

from q2data.errors import FormatError

__all__ = [
    "END_OF_DEMO",
    "MAX_MESSAGE",
    "load_demo",
    "read_block",
    "write_block",
    "write_demo",
    "write_end",
]

END_OF_DEMO = -1
MAX_MESSAGE = 1400  # MAX_MSGLEN: the server refuses longer demo blocks
_LENGTH = struct.Struct("<i")


def read_block(read: Callable[[int], bytes]) -> bytes | None:
    """The next block, read with ``read(size)`` (a file's, or the engine's);
    None at the end of the demo."""
    raw = read(_LENGTH.size)
    if len(raw) != _LENGTH.size:
        return None
    (length,) = _LENGTH.unpack(raw)
    if length < 0:  # END_OF_DEMO, or nothing Quake II could read
        return None
    if length > MAX_MESSAGE:
        raise FormatError(f"demo message too long ({length} > {MAX_MESSAGE})")
    block = bytes(read(length))
    return block if len(block) == length else None


def load_demo(data: bytes) -> list[bytes]:
    """Every block of a demo in memory."""
    stream = io.BytesIO(data)
    blocks = []
    while (block := read_block(stream.read)) is not None:
        blocks.append(block)
    return blocks


def write_block(file: BinaryIO, block: bytes | bytearray | memoryview) -> None:
    file.write(_LENGTH.pack(len(block)))
    file.write(bytes(block))


def write_end(file: BinaryIO) -> None:
    file.write(_LENGTH.pack(END_OF_DEMO))


def write_demo(blocks: list[bytes]) -> bytes:
    stream = io.BytesIO()
    for block in blocks:
        write_block(stream, block)
    write_end(stream)
    return stream.getvalue()
