"""Heretic II's mip textures: ``.m8`` (palette indices with their own
palette) and ``.m32`` (RGBA), which the retexturing packs use."""

import struct
from dataclasses import dataclass
from typing import Any

import numpy as np

from q2data._binary import check_body, decode_name, encode_name
from q2data.errors import FormatError

__all__ = [
    "MipTexture",
    "load_m8",
    "load_m32",
    "m8_size",
    "m32_size",
    "write_m8",
    "write_m32",
]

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


def _header(data: bytes, header: struct.Struct, version: int) -> tuple[Any, ...]:
    """The header's values, once its size and version are checked."""
    if len(data) < header.size:
        raise FormatError("small header")
    values = header.unpack_from(data)
    if values[0] != version:
        raise FormatError("wrong magic value")
    return values


def load_m8(data: bytes) -> MipTexture:
    values = _header(data, M8_HEADER, M8_VERSION)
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
    values = _header(data, M32_HEADER, M32_VERSION)
    name, anim_name = decode_name(values[1]), decode_name(values[3])
    width, height, offset = values[5], values[5 + M32_MIP_LEVELS], values[5 + 2 * M32_MIP_LEVELS]
    flags, contents, value = values[5 + 3 * M32_MIP_LEVELS : 8 + 3 * M32_MIP_LEVELS]
    check_body(len(data), offset, width, height, 4)
    rgba = np.frombuffer(data, np.uint8, width * height * 4, offset).reshape(height, width, 4)
    return MipTexture(name, width, height, anim_name, flags, contents, value, rgba.copy())


def m8_size(data: bytes) -> tuple[int, int]:
    """The width and height of an M8 texture without decoding it."""
    values = _header(data, M8_HEADER, M8_VERSION)
    return values[2], values[2 + M8_MIP_LEVELS]


def m32_size(data: bytes) -> tuple[int, int]:
    """The width and height of an M32 texture without decoding it."""
    values = _header(data, M32_HEADER, M32_VERSION)
    return values[5], values[5 + M32_MIP_LEVELS]


def write_m8(
    indices: np.ndarray,
    palette: np.ndarray,
    name: str = "",
    anim_name: str = "",
    flags: int = 0,
    contents: int = 0,
    value: int = 0,
) -> bytes:
    """An M8 texture with one mip level: ``indices`` (h, w) into ``palette``
    (256, 3); index 255 is transparent."""
    indices = np.asarray(indices, np.uint8)
    height, width = indices.shape
    rest = [0] * (M8_MIP_LEVELS - 1)
    header = M8_HEADER.pack(
        M8_VERSION,
        encode_name(name, 32),
        width,
        *rest,
        height,
        *rest,
        M8_HEADER.size,
        *rest,
        encode_name(anim_name, 32),
        np.asarray(palette, np.uint8).tobytes(),
        flags,
        contents,
        value,
    )
    return header + indices.tobytes()


def write_m32(texture: MipTexture) -> bytes:
    """An M32 texture with one mip level, its RGBA; the header's fields that
    Quake II doesn't read are zero (the scales one)."""
    rgba = np.ascontiguousarray(texture.rgba, np.uint8)
    rest = [0] * (M32_MIP_LEVELS - 1)
    header = M32_HEADER.pack(
        M32_VERSION,
        encode_name(texture.name, 128),
        b"",  # the alternative name
        encode_name(texture.anim_name, 128),
        b"",  # the damaged texture's name
        texture.width,
        *rest,
        texture.height,
        *rest,
        M32_HEADER.size,
        *rest,
        texture.flags,
        texture.contents,
        texture.value,
        1.0,  # the x and y scales
        1.0,
        0,  # the mip scale
        b"",  # the detail texture's name
        0.0,  # the light colour, the alpha and the others Heretic II uses
        0.0,
        0.0,
        0.0,
        0.0,
        0,
        0,
        b"",
    )
    return header + rgba.tobytes()
