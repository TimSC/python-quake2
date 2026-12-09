"""DDS textures: uncompressed and block-compressed (BC1-BC5, BC7).

Q2RTX loads its sky and terrain textures from ``env/*.dds`` with its own
loader (``precomputed_sky.c: LoadImageFromDDS``): ``B8G8R8A8_UNORM``,
``R32_FLOAT`` and ``R32G32B32A32_FLOAT`` through the DX10 header, and an RGBA
bit mask or a lone ``0xffffffff`` mask (f32) in the legacy header. This module
reads those the same way, and the other common formats too:

* uncompressed formats, from the tables below: one line each, so a new one is
  easy to add;
* block-compressed formats (BC1/DXT1, BC2/DXT3, BC3/DXT5, BC4, BC5, BC7),
  decoded with Pillow's ``bcn`` decoder.

It reads the 2D/3D and cubemap/array structure from the ``depth``,
``miscFlag`` and ``caps2`` fields, as Q2RTX does. The ``depth`` field is not a
mip level: Q2RTX treats ``depth > 1`` as a 3D texture (``UploadImage`` picks
``VK_IMAGE_TYPE_3D``), which is what the cloud and inscatter volumes use. Only
the top mip level is decoded, as Q2RTX uploads with ``mipLevels = 1``; the mip
chain is skipped over to find each face of a cubemap or array.

:func:`write_dds` writes uncompressed textures, in the formats Q2RTX reads
where it reads that kind of pixel.
"""

import struct
from dataclasses import dataclass

import numpy as np
from PIL import Image

from q2data.errors import FormatError

__all__ = ["DdsImage", "load_dds", "write_dds"]

_DDS_MAGIC = 0x20534444  # "DDS "
_HEADER_SIZE = 128
_DXT10_HEADER_SIZE = 20

# DDSD flags.
_DDSD_CAPS = 0x1
_DDSD_HEIGHT = 0x2
_DDSD_WIDTH = 0x4
_DDSD_PITCH = 0x8
_DDSD_PIXELFORMAT = 0x1000
_DDSD_DEPTH = 0x800000
# DDS_PIXELFORMAT flags.
_DDPF_FOURCC = 0x4
# caps and caps2 bits.
_DDSCAPS_COMPLEX = 0x8
_DDSCAPS_TEXTURE = 0x1000
_DDS_CUBEMAP = 0x200
_DDS_CUBEMAP_ALLFACES = 0xFE00
_DDS_VOLUME = 0x200000
# DX10 header fields.
_D3D11_MISC_TEXTURECUBE = 0x4
_DIMENSION_2D = 3
_DIMENSION_3D = 4


@dataclass(frozen=True, slots=True)
class _Layout:
    """An uncompressed pixel format: how one pixel is stored in the file.

    ``stored`` components of ``dtype`` make up a pixel. ``order`` picks the
    stored components that give the decoded channels, in R, G, B, A order;
    ``None`` keeps them as stored. B8G8R8A8 is ``(2, 1, 0, 3)``, and
    B8G8R8X8, which drops its padding byte, is ``(2, 1, 0)``.
    """

    name: str
    dtype: str
    stored: int
    order: tuple[int, ...] | None = None

    @property
    def channels(self) -> int:
        return self.stored if self.order is None else len(self.order)

    @property
    def pixel_bytes(self) -> int:
        return self.stored * np.dtype(self.dtype).itemsize


@dataclass(frozen=True, slots=True)
class _Blocks:
    """A block-compressed format: 4x4 texels in ``block_bytes`` bytes,
    decoded by Pillow's ``bcn`` decoder number ``bcn`` to ``mode``."""

    name: str
    bcn: int
    block_bytes: int
    mode: str

    @property
    def channels(self) -> int:
        return len(self.mode)


_Format = _Layout | _Blocks

_BGRA = (2, 1, 0, 3)
_BGR = (2, 1, 0)

# DXGI formats, by their number in the DX10 header. To read another
# uncompressed format, add its line here (and, for a legacy file, to
# _LEGACY_MASKS or _LEGACY_FOURCC below).
_DXGI_FORMATS: dict[int, _Format] = {
    2: _Layout("R32G32B32A32_FLOAT", "<f4", 4),
    6: _Layout("R32G32B32_FLOAT", "<f4", 3),
    10: _Layout("R16G16B16A16_FLOAT", "<f2", 4),
    11: _Layout("R16G16B16A16_UNORM", "<u2", 4),
    16: _Layout("R32G32_FLOAT", "<f4", 2),
    28: _Layout("R8G8B8A8_UNORM", "u1", 4),
    29: _Layout("R8G8B8A8_UNORM_SRGB", "u1", 4),
    34: _Layout("R16G16_FLOAT", "<f2", 2),
    35: _Layout("R16G16_UNORM", "<u2", 2),
    41: _Layout("R32_FLOAT", "<f4", 1),
    49: _Layout("R8G8_UNORM", "u1", 2),
    54: _Layout("R16_FLOAT", "<f2", 1),
    56: _Layout("R16_UNORM", "<u2", 1),
    61: _Layout("R8_UNORM", "u1", 1),
    65: _Layout("A8_UNORM", "u1", 1),
    71: _Blocks("BC1_UNORM", 1, 8, "RGBA"),
    72: _Blocks("BC1_UNORM_SRGB", 1, 8, "RGBA"),
    74: _Blocks("BC2_UNORM", 2, 16, "RGBA"),
    75: _Blocks("BC2_UNORM_SRGB", 2, 16, "RGBA"),
    77: _Blocks("BC3_UNORM", 3, 16, "RGBA"),
    78: _Blocks("BC3_UNORM_SRGB", 3, 16, "RGBA"),
    80: _Blocks("BC4_UNORM", 4, 8, "L"),
    83: _Blocks("BC5_UNORM", 5, 16, "RGB"),
    87: _Layout("B8G8R8A8_UNORM", "u1", 4, _BGRA),
    88: _Layout("B8G8R8X8_UNORM", "u1", 4, _BGR),
    91: _Layout("B8G8R8A8_UNORM_SRGB", "u1", 4, _BGRA),
    93: _Layout("B8G8R8X8_UNORM_SRGB", "u1", 4, _BGR),
    98: _Blocks("BC7_UNORM", 7, 16, "RGBA"),
    99: _Blocks("BC7_UNORM_SRGB", 7, 16, "RGBA"),
}

# Legacy headers: bit masks, as (bit count, R, G, B, A masks).
_LEGACY_MASKS: dict[tuple[int, int, int, int, int], _Layout] = {
    (32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000): _Layout("B8G8R8A8", "u1", 4, _BGRA),
    (32, 0x000000FF, 0x0000FF00, 0x00FF0000, 0xFF000000): _Layout("R8G8B8A8", "u1", 4),
    (32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0): _Layout("B8G8R8X8", "u1", 4, _BGR),
    (32, 0x000000FF, 0x0000FF00, 0x00FF0000, 0): _Layout("R8G8B8X8", "u1", 4, (0, 1, 2)),
    (24, 0x00FF0000, 0x0000FF00, 0x000000FF, 0): _Layout("B8G8R8", "u1", 3, _BGR),
    (24, 0x000000FF, 0x0000FF00, 0x00FF0000, 0): _Layout("R8G8B8", "u1", 3),
    (16, 0x000000FF, 0, 0, 0x0000FF00): _Layout("L8A8", "u1", 2),
    (16, 0x0000FFFF, 0, 0, 0): _Layout("L16", "<u2", 1),
    (8, 0x000000FF, 0, 0, 0): _Layout("L8", "u1", 1),
    (8, 0, 0, 0, 0x000000FF): _Layout("A8", "u1", 1),
    # Q2RTX's loader takes a lone full mask as one 32-bit float.
    (32, 0xFFFFFFFF, 0, 0, 0): _Layout("R32_FLOAT", "<f4", 1),
}


def _fourcc(code: bytes) -> int:
    return int.from_bytes(code, "little")


# Legacy headers: FourCC codes, and the numbered D3DFMT codes some writers
# put in the FourCC field for float and 16-bit formats.
_LEGACY_FOURCC: dict[int, _Format] = {
    _fourcc(b"DXT1"): _Blocks("DXT1", 1, 8, "RGBA"),
    _fourcc(b"DXT2"): _Blocks("DXT2", 2, 16, "RGBA"),
    _fourcc(b"DXT3"): _Blocks("DXT3", 2, 16, "RGBA"),
    _fourcc(b"DXT4"): _Blocks("DXT4", 3, 16, "RGBA"),
    _fourcc(b"DXT5"): _Blocks("DXT5", 3, 16, "RGBA"),
    _fourcc(b"ATI1"): _Blocks("ATI1", 4, 8, "L"),
    _fourcc(b"BC4U"): _Blocks("BC4U", 4, 8, "L"),
    _fourcc(b"ATI2"): _Blocks("ATI2", 5, 16, "RGB"),
    _fourcc(b"BC5U"): _Blocks("BC5U", 5, 16, "RGB"),
    36: _Layout("A16B16G16R16", "<u2", 4),
    111: _Layout("R16F", "<f2", 1),
    112: _Layout("G16R16F", "<f2", 2),
    113: _Layout("A16B16G16R16F", "<f2", 4),
    114: _Layout("R32F", "<f4", 1),
    115: _Layout("G32R32F", "<f4", 2),
    116: _Layout("A32B32G32R32F", "<f4", 4),
}

# What write_dds stores each kind of pixel as: (dtype, channels) -> DXGI.
# 8-bit RGBA is B8G8R8A8 and the floats are R32 and R32G32B32A32, as in
# Q2RTX's media; 8-bit RGB is padded to B8G8R8X8.
_WRITE_DXGI: dict[tuple[str, int], int] = {
    ("u1", 1): 61,
    ("u1", 2): 49,
    ("u1", 3): 88,
    ("u1", 4): 87,
    ("<u2", 1): 56,
    ("<u2", 2): 35,
    ("<u2", 4): 11,
    ("<f2", 1): 54,
    ("<f2", 2): 34,
    ("<f2", 4): 10,
    ("<f4", 1): 41,
    ("<f4", 2): 16,
    ("<f4", 3): 6,
    ("<f4", 4): 2,
}


@dataclass(slots=True)
class DdsImage:
    """A decoded DDS texture.

    ``pixels`` has the file's component type (uint8, uint16, float16 or
    float32; block-compressed textures decode to uint8) and ``channels``
    components (1 to 4), in R, G, B, A order. The texture is a 3D volume when
    ``depth`` is greater than 1, and a cubemap or 2D array when ``layers`` is
    greater than 1. ``pixels`` has shape

    * ``(height, width, channels)``          — a single 2D texture;
    * ``(depth, height, width, channels)``  — a 3D texture;
    * ``(layers, height, width, channels)`` — a cubemap or 2D array.

    ``width``, ``height`` and ``channels`` describe one slice or face.
    ``format`` names the file's pixel format (``"B8G8R8A8_UNORM"``,
    ``"DXT5"``, ...), and ``mip_levels`` says how many levels the file holds;
    only the top one is decoded.
    """

    pixels: np.ndarray
    width: int
    height: int
    channels: int
    depth: int = 1
    layers: int = 1
    is_cube: bool = False
    format: str = ""
    mip_levels: int = 1


def _parse_dx10(data: bytes) -> tuple[_Format, bool, int]:
    """The format, cube flag and layer count from a DX10 header at 128."""
    if len(data) < _HEADER_SIZE + _DXT10_HEADER_SIZE:
        raise FormatError("DDS file is too short for its DX10 header")
    dxgi, _dim, misc, array_size, _misc2 = struct.unpack_from("<5I", data, _HEADER_SIZE)
    fmt = _DXGI_FORMATS.get(dxgi)
    if fmt is None:
        raise FormatError(f"unsupported DDS pixel format (DXGI {dxgi})")
    is_cube = bool(misc & _D3D11_MISC_TEXTURECUBE)
    layers = max(array_size, 1) * (6 if is_cube else 1)
    return fmt, is_cube, layers


def _parse_legacy(data: bytes) -> tuple[_Format, bool, int]:
    """The format, cube flag and layer count from a legacy header."""
    pf_flags, fourcc, bit_count, *masks = struct.unpack_from("<7I", data, 80)
    caps2 = struct.unpack_from("<I", data, 112)[0]
    all_faces = (caps2 & _DDS_CUBEMAP_ALLFACES) == _DDS_CUBEMAP_ALLFACES
    is_cube = bool(caps2 & _DDS_CUBEMAP) and all_faces
    layers = 6 if is_cube else 1
    if pf_flags & _DDPF_FOURCC:
        fmt = _LEGACY_FOURCC.get(fourcc)
        if fmt is None:
            name = fourcc.to_bytes(4, "little").decode("latin-1")
            raise FormatError(f"unsupported DDS pixel format (FourCC {name!r})")
        return fmt, is_cube, layers
    layout = _LEGACY_MASKS.get((bit_count, *masks))
    if layout is None:
        raise FormatError(f"unsupported DDS pixel mask ({', '.join(hex(m) for m in masks)})")
    return layout, is_cube, layers


def _level_bytes(fmt: _Format, width: int, height: int) -> int:
    """The size of one tightly packed 2D image."""
    if isinstance(fmt, _Blocks):
        return -(-width // 4) * -(-height // 4) * fmt.block_bytes
    return width * height * fmt.pixel_bytes


def _mip_bytes(fmt: _Format, width: int, height: int, depth: int, level: int) -> int:
    """The size of mip ``level`` of one face (or of a volume): its slices."""
    size = _level_bytes(fmt, max(width >> level, 1), max(height >> level, 1))
    return size * max(depth >> level, 1)


def _dxgi_number(name: str) -> int:
    """The DXGI number of an uncompressed format write_dds can store."""
    for number, fmt in _DXGI_FORMATS.items():
        if fmt.name == name:
            if isinstance(fmt, _Blocks):
                raise FormatError(f"cannot write {name}: block compression is not written")
            return number
    raise FormatError(f"unknown DDS format {name!r}")


def _dtype_key(dtype: np.dtype) -> str:
    """A pixel dtype as the tables spell it: ``"u1"``, ``"<u2"``, ``"<f4"``..."""
    if dtype.itemsize == 1:
        return f"{dtype.kind}1"
    return f"<{dtype.kind}{dtype.itemsize}"


def load_dds(data: bytes) -> DdsImage:
    """Decode a DDS file into a :class:`DdsImage`.

    Raises :class:`FormatError` for a bad header or a pixel format this
    decoder does not handle. Only the top mip level is decoded.
    """
    if len(data) < _HEADER_SIZE:
        raise FormatError("DDS file is too short for a header")
    magic, size, flags, height, width, pitch, depth, mips = struct.unpack_from("<8I", data, 0)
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
    # Like DirectXTex, trust a non-zero mip count whether or not its flag is
    # set; Q2RTX's media all say 1.
    levels = max(mips, 1)
    top_bytes = _level_bytes(fmt, width, height)
    stride = 0
    if isinstance(fmt, _Layout):
        # A pitched texture stores its top level's rows ``pitch`` bytes
        # apart; the media pack's are tightly packed, but honour the field
        # when it is set.
        row_bytes = width * fmt.pixel_bytes
        stride = pitch if (flags & _DDSD_PITCH and pitch > 0) else row_bytes
        if stride < row_bytes:
            raise FormatError("DDS pitch is smaller than one row of pixels")
        top_bytes = stride * height
    # Each face of a cubemap or array holds its whole mip chain; skip the
    # lower levels to reach the next face.
    face_bytes = depth * top_bytes + sum(
        _mip_bytes(fmt, width, height, depth, level) for level in range(1, levels)
    )
    needed = header_size + (layers - 1) * face_bytes + depth * top_bytes
    if len(data) < needed:
        raise FormatError("DDS file is truncated")

    slices = []
    for layer in range(layers):
        start = header_size + layer * face_bytes
        for z in range(depth):
            offset = start + z * top_bytes
            image = data[offset : offset + top_bytes]
            if isinstance(fmt, _Blocks):
                slices.append(_decode_blocks(image, fmt, width, height))
            else:
                slices.append(_read_layout(image, fmt, width, height, stride))
    pixels = np.stack(slices)

    # ``pixels`` is (layers * depth, height, width, channels), ordered
    # layer-major then depth. Reshape it to the documented shape.
    channels = fmt.channels
    if depth == 1 and layers == 1:
        body = pixels[0]
    elif layers > 1 and depth > 1:
        body = pixels.reshape(layers, depth, height, width, channels)
    else:
        body = pixels
    if not body.flags.owndata:
        body = body.copy()

    return DdsImage(
        pixels=body,
        width=width,
        height=height,
        channels=channels,
        depth=depth,
        layers=layers,
        is_cube=is_cube,
        format=fmt.name,
        mip_levels=levels,
    )


def _read_layout(image: bytes, fmt: _Layout, width: int, height: int, stride: int) -> np.ndarray:
    """One uncompressed 2D image as ``(height, width, channels)``."""
    rows = np.frombuffer(image, np.uint8).reshape(height, stride)[:, : width * fmt.pixel_bytes]
    pixels = np.ascontiguousarray(rows).view(fmt.dtype).reshape(height, width, fmt.stored)
    if fmt.order is not None:
        pixels = pixels[..., list(fmt.order)]
    return pixels.astype(pixels.dtype.newbyteorder("="), copy=False)


def _decode_blocks(image: bytes, fmt: _Blocks, width: int, height: int) -> np.ndarray:
    """One block-compressed 2D image as ``(height, width, channels)`` uint8.

    Pillow's decoder fills whole blocks and crops to the image's size.
    """
    try:
        decoded = Image.frombytes(fmt.mode, (width, height), image, "bcn", (fmt.bcn,))
    except (OSError, ValueError) as error:
        raise FormatError(f"bad {fmt.name} data: {error}") from error
    return np.asarray(decoded, np.uint8).reshape(height, width, fmt.channels)


def write_dds(image: DdsImage, format: str | None = None) -> bytes:
    """Write ``image`` as an uncompressed DDS with a DX10 header.

    ``format`` names the DXGI format to store, as :attr:`DdsImage.format`
    does (``"R8G8B8A8_UNORM"``, ``"B8G8R8A8_UNORM_SRGB"``, ...); the pixels
    must already have its component type and channel count. Without it the
    format follows the pixels: 8-bit RGBA is stored as B8G8R8A8 and float32 as
    R32 or R32G32B32A32, the formats Q2RTX's loader reads; other pixels get the
    matching DXGI format (8-bit RGB is padded to B8G8R8X8). One mip level is
    written. Raises :class:`FormatError` for a format it cannot write, pixels
    that do not fit it, or a shape that does not match the image's fields.
    """
    pixels = image.pixels
    dtype = _dtype_key(pixels.dtype)
    if format is None:
        dxgi = _WRITE_DXGI.get((dtype, image.channels))
        if dxgi is None:
            raise FormatError(
                f"no DDS format for {pixels.dtype} pixels with {image.channels} channels"
            )
    else:
        dxgi = _dxgi_number(format)
    layout = _DXGI_FORMATS[dxgi]
    assert isinstance(layout, _Layout)
    if (dtype, image.channels) != (layout.dtype, layout.channels):
        raise FormatError(
            f"{layout.name} needs {np.dtype(layout.dtype)} pixels with {layout.channels} "
            f"channels, not {pixels.dtype} with {image.channels}"
        )
    if image.is_cube and image.layers % 6:
        raise FormatError("a cubemap needs a multiple of six layers")
    if image.depth > 1 and image.layers > 1:
        shape: tuple[int, ...] = (image.layers, image.depth)
    elif image.depth > 1:
        shape = (image.depth,)
    elif image.layers > 1:
        shape = (image.layers,)
    else:
        shape = ()
    shape += (image.height, image.width, image.channels)
    if pixels.shape != shape:
        raise FormatError(f"pixels have shape {pixels.shape}, expected {shape}")

    stored = pixels.astype(layout.dtype)
    if layout.order is not None:
        # Fill the padding of an X format with opaque alpha, then place the
        # channels where the format stores them.
        fill = np.full(shape[:-1] + (layout.stored,), 255, layout.dtype)
        fill[..., list(layout.order)] = stored
        stored = fill

    flags = _DDSD_CAPS | _DDSD_HEIGHT | _DDSD_WIDTH | _DDSD_PIXELFORMAT | _DDSD_PITCH
    caps = _DDSCAPS_TEXTURE
    caps2 = 0
    if image.depth > 1:
        flags |= _DDSD_DEPTH
        caps |= _DDSCAPS_COMPLEX
        caps2 |= _DDS_VOLUME
    if image.is_cube:
        caps |= _DDSCAPS_COMPLEX
        caps2 |= _DDS_CUBEMAP | _DDS_CUBEMAP_ALLFACES
    header = bytearray(_HEADER_SIZE)
    struct.pack_into(
        "<8I",
        header,
        0,
        _DDS_MAGIC,
        _HEADER_SIZE - 4,
        flags,
        image.height,
        image.width,
        image.width * layout.pixel_bytes,
        image.depth,
        1,
    )
    struct.pack_into("<2I", header, 76, 32, _DDPF_FOURCC)
    header[84:88] = b"DX10"
    struct.pack_into("<2I", header, 108, caps, caps2)
    array_size = image.layers // 6 if image.is_cube else image.layers
    dx10 = struct.pack(
        "<5I",
        dxgi,
        _DIMENSION_3D if image.depth > 1 else _DIMENSION_2D,
        _D3D11_MISC_TEXTURECUBE if image.is_cube else 0,
        array_size,
        0,
    )
    return bytes(header) + dx10 + stored.tobytes()
