"""Quake II's ``.wal`` wall textures: palette indices in four mip levels, with
the surface's flags, contents and value."""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from q2data._binary import check_body, decode_name, encode_name
from q2data.errors import FormatError

__all__ = ["MIP_LEVELS", "WAL_HEADER", "Wal", "load_wal", "wal_size", "write_wal"]

MIP_LEVELS = 4
WAL_HEADER = struct.Struct("<32s2I4I32s3i")


@dataclass(slots=True)
class Wal:
    """A ``.wal`` texture: its header and the four mip levels."""

    name: str
    width: int
    height: int
    anim_name: str  # next frame in the animation chain
    flags: int
    contents: int
    value: int
    mips: list[np.ndarray]  # each (h, w) uint8 palette indices; mips[0] is full size

    @property
    def pixels(self) -> np.ndarray:
        return self.mips[0]


def load_wal(data: bytes) -> Wal:
    if len(data) < WAL_HEADER.size:
        raise FormatError("small header")
    name, width, height, *offsets_and_rest = WAL_HEADER.unpack_from(data)
    offsets = offsets_and_rest[:MIP_LEVELS]
    anim_name, flags, contents, value = offsets_and_rest[MIP_LEVELS:]
    check_body(len(data), offsets[0], width, height, 1)
    mips = []
    for level, offset in enumerate(offsets):
        w, h = max(width >> level, 1), max(height >> level, 1)
        if level and (offset <= 0 or offset + w * h > len(data)):
            break
        mips.append(np.frombuffer(data, np.uint8, w * h, offset).reshape(h, w).copy())
    return Wal(
        decode_name(name), width, height, decode_name(anim_name), flags, contents, value, mips
    )


def write_wal(wal: Wal) -> bytes:
    offsets = []
    body = b""
    position = WAL_HEADER.size
    for mip in wal.mips:
        offsets.append(position)
        raw = np.ascontiguousarray(mip, np.uint8).tobytes()
        body += raw
        position += len(raw)
    offsets += [0] * (MIP_LEVELS - len(offsets))
    header = WAL_HEADER.pack(
        encode_name(wal.name, 32),
        wal.width,
        wal.height,
        *offsets,
        encode_name(wal.anim_name, 32),
        wal.flags,
        wal.contents,
        wal.value,
    )
    return header + body


def wal_size(data: bytes) -> tuple[int, int]:
    """The width and height of a WAL texture without decoding it."""
    if len(data) < WAL_HEADER.size:
        raise FormatError("small header")
    _, width, height, *_ = WAL_HEADER.unpack_from(data)
    return width, height
