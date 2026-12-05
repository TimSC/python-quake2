"""Heretic II's mip textures: ``.m8`` (palette indices with their own
palette) and ``.m32`` (RGBA), which the retexturing packs use."""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from q2data._binary import check_body, decode_name
from q2data.errors import FormatError

__all__ = ["MipTexture", "load_m8", "load_m32", "m8_size", "m32_size"]

M8_VERSION = 2
M8_MIP_LEVELS = 16
M8_HEADER = struct.Struct("<I32s16I16I16I32s768s3i")

M32_VERSION = 4
M32_MIP_LEVELS = 16
M32_HEADER = struct.Struct("<i128s128s128s128s16I16I16I3i2fi128s5f2i80s")


@dataclass(slots=True)
class MipTexture:
    """An M8 or M32 texture: the full-size level as RGBA, and its header data."""

    name: str
    width: int
    height: int
    anim_name: str
    flags: int
    contents: int
    value: int
    rgba: np.ndarray  # (h, w, 4) uint8


def load_m8(data: bytes) -> MipTexture:
    if len(data) < M8_HEADER.size:
        raise FormatError("small header")
    values = M8_HEADER.unpack_from(data)
    if values[0] != M8_VERSION:
        raise FormatError("wrong magic value")
    name = decode_name(values[1])
    width, height, offset = values[2], values[2 + M8_MIP_LEVELS], values[2 + 2 * M8_MIP_LEVELS]
    anim_name = decode_name(values[2 + 3 * M8_MIP_LEVELS])
    palette = np.frombuffer(values[3 + 3 * M8_MIP_LEVELS], np.uint8).reshape(256, 3)
    flags, contents, value = values[4 + 3 * M8_MIP_LEVELS :]
    check_body(len(data), offset, width, height, 1)
    indices = np.frombuffer(data, np.uint8, width * height, offset).reshape(height, width)
    rgba = np.empty((height, width, 4), np.uint8)
    rgba[..., :3] = palette[indices]
    rgba[..., 3] = np.where(indices == 255, 0, 255)
    return MipTexture(name, width, height, anim_name, flags, contents, value, rgba)


def load_m32(data: bytes) -> MipTexture:
    if len(data) < M32_HEADER.size:
        raise FormatError("small header")
    values = M32_HEADER.unpack_from(data)
    if values[0] != M32_VERSION:
        raise FormatError("wrong magic value")
    name, anim_name = decode_name(values[1]), decode_name(values[3])
    width, height, offset = values[5], values[5 + M32_MIP_LEVELS], values[5 + 2 * M32_MIP_LEVELS]
    flags, contents, value = values[5 + 3 * M32_MIP_LEVELS : 8 + 3 * M32_MIP_LEVELS]
    check_body(len(data), offset, width, height, 4)
    rgba = np.frombuffer(data, np.uint8, width * height * 4, offset).reshape(height, width, 4)
    return MipTexture(name, width, height, anim_name, flags, contents, value, rgba.copy())


def m8_size(data: bytes) -> tuple[int, int]:
    """The width and height of an M8 texture without decoding it."""
    return _size(data, M8_HEADER, M8_VERSION, 2, M8_MIP_LEVELS)


def m32_size(data: bytes) -> tuple[int, int]:
    """The width and height of an M32 texture without decoding it."""
    return _size(data, M32_HEADER, M32_VERSION, 5, M32_MIP_LEVELS)


def _size(
    data: bytes, header: struct.Struct, version: int, first: int, levels: int
) -> tuple[int, int]:
    if len(data) < header.size:
        raise FormatError("small header")
    values = header.unpack_from(data)
    if values[0] != version:
        raise FormatError("wrong magic value")
    return values[first], values[first + levels]
