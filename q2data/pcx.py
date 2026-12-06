"""PCX pictures, as Quake II reads them (8-bit with a 256-colour palette, and
the less common variants other engines write), and the palette at the end of
a PCX file such as ``pics/colormap.pcx``."""

import io
import struct
from dataclasses import dataclass

import numpy as np
from PIL import Image as PILImage

from q2data.errors import FormatError
from q2data.image import Image

__all__ = [
    "PALETTE_SIZE",
    "PCX_MANUFACTURER",
    "PCX_VERSION",
    "PcxHeader",
    "is_pcx",
    "load_palette",
    "load_pcx",
    "read_pcx_header",
    "write_pcx",
]

PALETTE_SIZE = 768
PCX_MANUFACTURER = 0x0A  # ZSoft
PCX_VERSION = 5  # 3.0, with a 256-colour palette


def is_pcx(data: bytes) -> bool:
    """Whether data starts as Quake II's PCX files do: the manufacturer, then
    version 5 (the cinematics' still pictures are told apart this way)."""
    return len(data) >= 2 and data[0] == PCX_MANUFACTURER and data[1] == PCX_VERSION


PCX_HEADER = struct.Struct("<4B6H48s2B2H58s")


@dataclass(slots=True, frozen=True)
class PcxHeader:
    manufacturer: int
    version: int
    encoding: int
    bits_per_pixel: int
    xmin: int
    ymin: int
    xmax: int
    ymax: int
    hres: int
    vres: int
    header_palette: bytes
    reserved: int
    color_planes: int
    bytes_per_line: int
    palette_type: int

    @property
    def width(self) -> int:
        return self.xmax - self.xmin + 1

    @property
    def height(self) -> int:
        return self.ymax - self.ymin + 1


def read_pcx_header(data: bytes) -> PcxHeader:
    if len(data) < PCX_HEADER.size:
        raise FormatError("too short to be a PCX file")
    values = PCX_HEADER.unpack_from(data)
    header = PcxHeader(*values[:15])  # the last value is the filler
    if (
        header.manufacturer != PCX_MANUFACTURER
        or header.version != PCX_VERSION
        or header.encoding != 1
        or header.width - 1 <= 0
        or header.height - 1 <= 0
        or header.bytes_per_line <= 0
        or header.color_planes <= 0
        or header.bits_per_pixel <= 0
    ):
        raise FormatError(
            f"bad PCX file: version: {header.manufacturer}:{header.version}, "
            f"encoding: {header.encoding}"
        )
    return header


def _rle_lines(
    data: bytes, start: int, rows: int, line_bytes: int, buffer_size: int
) -> tuple[np.ndarray, bool]:
    """Decode ``rows`` run-length coded lines of ``line_bytes`` bytes each.

    As Quake II does: a run may spill past ``line_bytes`` into the line buffer
    (``buffer_size`` bytes) but never into the next line, and running out of
    data or buffer is reported as an issue rather than an error.
    """
    out = np.zeros((rows, buffer_size), dtype=np.uint8)
    issues = False
    pos, end = start, len(data)
    for y in range(rows):
        line = out[y]
        x = 0
        while x < line_bytes:
            if pos >= end:
                issues = True
                break
            value = data[pos]
            pos += 1
            if value & 0xC0 == 0xC0:
                run = value & 0x3F
                if pos >= end:
                    issues = True
                    break
                value = data[pos]
                pos += 1
            else:
                run = 1
            if x + run > buffer_size:
                line[x:] = value
                x = buffer_size
                issues = True
                break
            line[x : x + run] = value
            x += run
    return out, issues


def load_pcx(data: bytes) -> Image:
    """Decode a PCX file as Yamagi Quake II does (8-bit paletted being the
    usual case; 24/32-bit and 1/2/4-bit files are read too)."""
    header = read_pcx_header(data)
    width, height = header.width, header.height
    planes, bits, bpl = header.color_planes, header.bits_per_pixel, header.bytes_per_line
    warnings: list[str] = []

    if planes == 1 and bits == 8:
        palette = None
        if len(data) > PALETTE_SIZE:
            palette = load_palette(data)
            if data[len(data) - PALETTE_SIZE - 1] != 0x0C:
                warnings.append("has no palette marker")
        else:
            warnings.append("possible size issues")
        pixels = _pillow_pcx(data, header)
        if pixels is None:
            if bpl <= width - 1:
                warnings.append("possible size issues")
            lines, issues = _rle_lines(data, PCX_HEADER.size, height, bpl, max(bpl, width))
            pixels = np.ascontiguousarray(lines[:, :width])
            if issues and "possible size issues" not in warnings:
                warnings.append("possible size issues")
        return Image(width, height, pixels, palette, warnings)

    if planes in (3, 4) and bits == 8:
        if bpl <= width - 1:
            warnings.append("possible size issues")
        lines, issues = _rle_lines(
            data, PCX_HEADER.size, height, bpl * planes, max(bpl, width) * planes
        )
        rgba = np.full((height, width, 4), 255, dtype=np.uint8)
        for plane in range(planes):
            rgba[:, :, plane] = lines[:, plane * bpl : plane * bpl + width]
        if issues:
            warnings.append("possible size issues")
        return Image(width, height, rgba, None, _uncommon(warnings))

    header_palette = np.zeros((256, 3), dtype=np.uint8)
    header_palette.reshape(-1)[:48] = np.frombuffer(header.header_palette, np.uint8)

    if bits == 1:
        lines, issues = _rle_lines(data, PCX_HEADER.size, height, bpl * planes, bpl * planes)
        x = np.arange(width)
        pixels = np.zeros((height, width), dtype=np.uint8)
        for plane in range(planes - 1, -1, -1):
            plane_bits = (lines[:, plane * bpl + (x >> 3)] >> (7 - (x & 7))) & 1
            pixels = (pixels << 1) | plane_bits.astype(np.uint8)
        if issues:
            warnings.append("possible size issues")
        return Image(width, height, pixels, header_palette, _uncommon(warnings))

    if planes == 1 and bits in (2, 4):
        lines, issues = _rle_lines(data, PCX_HEADER.size, height, bpl, bpl)
        per_byte = 8 // bits
        x = np.arange(width)
        shift = bits * ((per_byte - 1) - x % per_byte)
        pixels = ((lines[:, x // per_byte] >> shift) & ((1 << bits) - 1)).astype(np.uint8)
        if issues:
            warnings.append("possible size issues")
        return Image(width, height, pixels, header_palette, _uncommon(warnings))

    raise FormatError(f"bad PCX file: planes: {planes}, bits: {bits}")


def _uncommon(warnings: list[str]) -> list[str]:
    return [*warnings, "has uncommon flags, could be unsupported by other engines"]


def _pillow_pcx(data: bytes, header: PcxHeader) -> np.ndarray | None:
    """Pillow's (fast, C) decoder, used only where it matches Quake II's."""
    if header.xmin or header.ymin or header.bytes_per_line != header.width:
        return None
    try:
        with PILImage.open(io.BytesIO(data)) as im:
            im.load()
            if im.mode != "P" or im.size != (header.width, header.height):
                return None
            return np.asarray(im, dtype=np.uint8).copy()
    except (OSError, ValueError, SyntaxError):
        return None


def write_pcx(pixels: np.ndarray, palette: np.ndarray) -> bytes:
    """Encode an 8-bit paletted PCX (run-length coded, 256-colour palette)."""
    pixels = np.asarray(pixels, np.uint8)
    height, width = pixels.shape
    bpl = width + (width & 1)
    header = PCX_HEADER.pack(
        PCX_MANUFACTURER,
        PCX_VERSION,
        1,  # run-length coded
        8,  # bits per pixel
        0,
        0,
        width - 1,
        height - 1,
        72,  # dots per inch
        72,
        b"\0" * 48,  # the 16-colour palette, unused
        0,
        1,  # one plane
        bpl,
        1,  # a colour palette
        b"\0" * 58,
    )
    body = bytearray()
    for row in pixels:
        line = bytes(row) + b"\0" * (bpl - width)
        i = 0
        while i < len(line):
            value = line[i]
            run = 1
            while i + run < len(line) and line[i + run] == value and run < 63:
                run += 1
            if run > 1 or value & 0xC0 == 0xC0:
                body += bytes((0xC0 | run, value))
            else:
                body.append(value)
            i += run
    return header + bytes(body) + b"\x0c" + np.asarray(palette, np.uint8).tobytes()


def load_palette(data: bytes) -> np.ndarray:
    """The 256-colour palette at the end of a PCX file (e.g. ``colormap.pcx``)."""
    if len(data) < PALETTE_SIZE:
        raise FormatError("too short to hold a palette")
    return (
        np.frombuffer(data, np.uint8, PALETTE_SIZE, len(data) - PALETTE_SIZE)
        .reshape(256, 3)
        .copy()
    )
