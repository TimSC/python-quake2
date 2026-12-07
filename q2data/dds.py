"""DDS textures: the uncompressed formats Q2RTX's precomputed sky uses.

Q2RTX loads its sky and terrain textures from ``env/*.dds`` with its own
loader (``precomputed_sky.c: LoadImageFromDDS``), which understands only a
few formats: ``B8G8R8A8_UNORM``, ``R32_FLOAT`` and ``R32G32B32A32_FLOAT``
through the DX10 header, and an RGBA bit mask or a lone ``0xffffffff`` mask
(f32) in the legacy header. This module decodes those, plus the 2D/3D and
cubemap/array structure the loader reads from the ``depth``, ``miscFlag`` and
``caps2`` fields. Block-compressed (BC/DXT) formats are not part of the
reference and do not occur in the media pack, so they are rejected.

The ``depth`` field is not a mip level here: Q2RTX treats ``depth > 1`` as a
3D texture (``UploadImage`` picks ``VK_IMAGE_TYPE_3D``), which is what the
cloud and inscatter volumes use. Only the top mip level is decoded, matching
Q2RTX, which uploads with ``mipLevels = 1``.
"""

import struct
from dataclasses import dataclass

import numpy as np

from q2data.errors import FormatError

__all__ = ["DdsImage", "load_dds"]

_DDS_MAGIC = 0x20534444  # "DDS "
_HEADER_SIZE = 128
_DXT10_HEADER_SIZE = 20

# DDSD flags we read.
_DDSD_PITCH = 0x8
# DX10 / D3D11 misc and DDS caps2 bits.
_D3D11_MISC_TEXTURECUBE = 0x4
_DDS_CUBEMAP = 0x200
_DDS_CUBEMAP_ALLFACES = 0xFE00

# The DXGI formats the Q2RTX reference accepts.
_DXGI_R32G32B32A32_FLOAT = 2
_DXGI_R32_FLOAT = 41
_DXGI_B8G8R8A8_UNORM = 87

# The legacy bit-mask pixel formats, as (R, G, B, A) masks. ``swap`` says
# whether the bytes in the file are BGR(A) and need reversing to RGBA.
_MASK_BGR = (0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
_MASK_RGBA = (0x000000FF, 0x0000FF00, 0x00FF0000, 0xFF000000)
_MASK_R32 = (0xFFFFFFFF, 0, 0, 0)


@dataclass(slots=True)
class DdsImage:
    """A decoded DDS texture.

    ``pixels`` has dtype uint8 or float32 and ``channels`` components (1, 3
    or 4). The texture is a 3D volume when ``depth`` is greater than 1, and a
    cubemap or 2D array when ``layers`` is greater than 1. ``pixels`` has
    shape

    * ``(height, width, channels)``          — a single 2D texture;
    * ``(depth, height, width, channels)``  — a 3D texture;
    * ``(layers, height, width, channels)`` — a cubemap or 2D array.

    ``width``, ``height`` and ``channels`` describe one slice or face.
    """

    pixels: np.ndarray
    width: int
    height: int
    channels: int
    depth: int = 1
    layers: int = 1
    is_cube: bool = False


@dataclass(slots=True)
class _Format:
    """How to read one pixel: dtype, component count and byte order."""

    dtype: type[np.uint8] | type[np.float32]
    channels: int
    swap_bgr: bool  # file bytes are BGR(A); reverse to RGBA


def _parse_dx10(data: bytes) -> tuple[_Format, bool, int]:
    """The format, cube flag and layer count from a DX10 header at 128."""
    dxgi, _dim, misc, array_size, _misc2 = struct.unpack_from("<5I", data, 128)
    if dxgi == _DXGI_B8G8R8A8_UNORM:
        fmt = _Format(np.uint8, 4, True)
    elif dxgi == _DXGI_R32_FLOAT:
        fmt = _Format(np.float32, 1, False)
    elif dxgi == _DXGI_R32G32B32A32_FLOAT:
        fmt = _Format(np.float32, 4, False)
    else:
        raise FormatError(f"unsupported DDS pixel format (DXGI {dxgi})")
    is_cube = bool(misc & _D3D11_MISC_TEXTURECUBE)
    layers = array_size * (6 if is_cube else 1)
    return fmt, is_cube, layers


def _parse_legacy(data: bytes) -> tuple[_Format, bool, int]:
    """The format, cube flag and layer count from a legacy bit-mask header."""
    masks = struct.unpack_from("<4I", data, 92)
    caps2 = struct.unpack_from("<I", data, 112)[0]
    all_faces = (caps2 & _DDS_CUBEMAP_ALLFACES) == _DDS_CUBEMAP_ALLFACES
    is_cube = bool(caps2 & _DDS_CUBEMAP) and all_faces
    layers = 6 if is_cube else 1
    if masks == _MASK_BGR:
        return _Format(np.uint8, 4, True), is_cube, layers
    if masks == _MASK_RGBA:
        return _Format(np.uint8, 4, False), is_cube, layers
    if masks == _MASK_R32:
        return _Format(np.float32, 1, False), is_cube, layers
    raise FormatError(f"unsupported DDS pixel mask ({', '.join(hex(m) for m in masks)})")


def load_dds(data: bytes) -> DdsImage:
    """Decode a DDS file into a :class:`DdsImage`.

    Raises :class:`FormatError` for a bad header or a pixel format this
    decoder does not handle. Only the top mip level is decoded.
    """
    if len(data) < _HEADER_SIZE:
        raise FormatError("DDS file is too short for a header")
    magic, size, flags, height, width, pitch, depth, _mips = struct.unpack_from("<8I", data, 0)
    if magic != _DDS_MAGIC:
        raise FormatError("not a DDS file")
    if size != _HEADER_SIZE - 4:
        raise FormatError(f"unexpected DDS header size {size}")
    if height == 0 or width == 0:
        raise FormatError("DDS texture has no width or height")

    if data[84:88] == b"DX10":
        fmt, is_cube, layers = _parse_dx10(data)
        header_size = _HEADER_SIZE + _DXT10_HEADER_SIZE
    else:
        fmt, is_cube, layers = _parse_legacy(data)
        header_size = _HEADER_SIZE

    depth = max(depth, 1)
    itemsize = np.dtype(fmt.dtype).itemsize
    row_bytes = width * fmt.channels * itemsize
    # A pitched texture stores rows ``pitch`` bytes apart; the media pack's
    # are tightly packed, but honour the field when it is set.
    stride = pitch if (flags & _DDSD_PITCH and pitch > 0) else row_bytes
    if stride < row_bytes:
        raise FormatError("DDS pitch is smaller than one row of pixels")

    slices = layers * depth
    needed = header_size + slices * stride * height
    if len(data) < needed:
        raise FormatError("DDS file is truncated")

    pixels = _read_pixels(data, header_size, stride, row_bytes, fmt, slices, width, height)
    owned = False
    if fmt.swap_bgr:
        # The file stores BGR(A); swap the B and R channels (indices 0 and 2)
        # to get RGBA. Fancy indexing copies, so this array is owned.
        pixels = pixels[..., [2, 1, 0, 3]]
        owned = True

    # ``pixels`` is (layers * depth, height, width, channels), ordered
    # layer-major then depth. Reshape or squeeze it to the documented shape.
    if depth == 1 and layers == 1:
        body = pixels[0]  # (height, width, channels)
    elif layers > 1 and depth > 1:
        body = pixels.reshape(layers, depth, height, width, fmt.channels)
    else:
        # A 3D texture is already (depth, height, width, channels); a cubemap
        # or array is already (layers, height, width, channels).
        body = pixels

    if not owned:
        # Take ownership: the input bytes may be freed once this returns.
        body = body.copy()

    return DdsImage(
        pixels=body,
        width=width,
        height=height,
        channels=fmt.channels,
        depth=depth,
        layers=layers,
        is_cube=is_cube,
    )


def _read_pixels(
    data: bytes,
    header_size: int,
    stride: int,
    row_bytes: int,
    fmt: _Format,
    slices: int,
    width: int,
    height: int,
) -> np.ndarray:
    """The top mip level as ``(slices, height, width, channels)``."""
    if stride == row_bytes:
        count = slices * height * width * fmt.channels
        raw = np.frombuffer(data, dtype=fmt.dtype, count=count, offset=header_size)
        return raw.reshape(slices, height, width, fmt.channels)
    # Pitched: drop the padding at the end of each row.
    buf = np.frombuffer(data, dtype=np.uint8, count=slices * height * stride, offset=header_size)
    buf = buf.reshape(slices, height, stride)[:, :, :row_bytes]
    return np.ascontiguousarray(buf).view(fmt.dtype).reshape(slices, height, width, fmt.channels)
