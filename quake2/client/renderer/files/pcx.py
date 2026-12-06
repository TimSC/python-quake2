"""PCX pictures for the renderers (Yamagi's files/pcx.c): 8 bit palette
indices with their palette, read with q2data.images, and the palette from
pics/colormap.pcx."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from q2data import FormatError
from q2data import pcx as q2pcx
from quake2.engine import md4, printing
from quake2.engine.protocol import ERR_FATAL
from quake2.shared import text

# the file system's load_file (the renderers' ri.load_file): the length and the data
LoadFile = Callable[[str], tuple[int, Any]]

# Jennell Jaquays' name, fixed in the quit screen: 98x11 palette indices of
# baseq2's pics/quit.pcx, written at line 140, column 188 of its 320x240
QUIT_SCREEN_FIX = bytes([
    191, 191, 191, 47, 28, 39, 4, 4, 39, 1, 47, 28, 47, 28, 29, 1,
    28, 28, 47, 31, 31, 1, 29, 31, 1, 28, 47, 47, 47, 47, 29, 28,
    47, 31, 30, 28, 40, 40, 4, 28, 28, 40, 39, 40, 29, 102, 102, 245,
    28, 39, 4, 4, 39, 103, 40, 40, 1, 1, 102, 94, 47, 47, 1, 94,
    94, 94, 94, 47, 102, 245, 103, 103, 103, 47, 1, 102, 1, 102, 29, 29,
    29, 29, 47, 28, 245, 31, 31, 31, 47, 1, 28, 1, 28, 47, 1, 102,
    102, 102, 191, 191, 142, 47, 4, 8, 8, 8, 8, 4, 47, 28, 1, 28,
    29, 28, 29, 29, 31, 1, 47, 245, 47, 47, 28, 28, 31, 47, 28, 1,
    31, 1, 1, 245, 47, 39, 8, 8, 8, 40, 39, 8, 8, 8, 39, 1,
    1, 47, 4, 8, 8, 8, 8, 4, 47, 29, 28, 31, 28, 28, 29, 28,
    28, 28, 29, 28, 31, 28, 47, 29, 1, 28, 31, 47, 1, 28, 1, 1,
    29, 29, 29, 47, 28, 1, 28, 28, 245, 28, 28, 28, 28, 47, 29, 28,
    47, 102, 102, 103, 191, 191, 142, 31, 29, 36, 8, 8, 36, 31, 40, 39,
    40, 4, 1, 1, 39, 40, 39, 40, 40, 31, 28, 40, 40, 4, 39, 40,
    28, 47, 31, 40, 39, 40, 4, 1, 36, 8, 8, 4, 47, 36, 8, 8,
    39, 1, 1, 1, 29, 36, 8, 8, 36, 4, 4, 39, 40, 4, 47, 1,
    47, 40, 40, 39, 39, 40, 28, 40, 40, 47, 45, 39, 40, 28, 4, 39,
    40, 4, 39, 1, 28, 4, 40, 28, 28, 4, 39, 28, 47, 40, 40, 39,
    40, 39, 28, 28, 1, 103, 1, 142, 29, 142, 28, 39, 8, 8, 36, 36,
    8, 8, 8, 8, 36, 1, 8, 8, 8, 8, 8, 36, 39, 8, 8, 8,
    8, 8, 36, 40, 36, 8, 8, 8, 8, 36, 40, 8, 8, 40, 1, 4,
    8, 8, 40, 1, 1, 31, 28, 39, 8, 8, 36, 8, 8, 8, 8, 8,
    36, 31, 36, 8, 8, 8, 8, 8, 36, 8, 8, 4, 40, 8, 8, 36,
    8, 8, 8, 8, 8, 36, 40, 8, 8, 40, 39, 8, 8, 40, 36, 8,
    8, 8, 8, 8, 39, 29, 28, 29, 103, 191, 142, 47, 28, 40, 8, 8,
    40, 8, 8, 33, 33, 8, 8, 36, 8, 8, 36, 36, 8, 8, 36, 8,
    8, 36, 36, 8, 8, 36, 8, 8, 33, 33, 8, 8, 36, 8, 8, 4,
    47, 40, 8, 8, 39, 47, 28, 245, 28, 40, 8, 8, 40, 40, 36, 36,
    33, 8, 8, 36, 8, 8, 36, 36, 8, 8, 36, 8, 8, 40, 40, 8,
    8, 40, 4, 36, 36, 33, 8, 8, 36, 8, 8, 39, 39, 8, 8, 36,
    8, 8, 33, 36, 36, 39, 28, 1, 47, 28, 103, 246, 1, 47, 1, 39,
    8, 8, 40, 8, 8, 8, 8, 8, 8, 36, 8, 8, 4, 40, 8, 8,
    36, 8, 8, 40, 4, 8, 8, 36, 8, 8, 8, 8, 8, 8, 36, 8,
    8, 40, 29, 39, 8, 8, 39, 1, 1, 47, 1, 39, 8, 8, 40, 36,
    8, 8, 8, 8, 8, 36, 8, 8, 4, 40, 8, 8, 36, 8, 8, 40,
    39, 8, 8, 40, 36, 8, 8, 8, 8, 8, 36, 8, 8, 39, 40, 8,
    8, 40, 36, 8, 8, 8, 8, 36, 28, 1, 1, 29, 103, 47, 40, 40,
    4, 36, 8, 8, 36, 8, 8, 33, 36, 36, 36, 4, 8, 8, 39, 4,
    8, 8, 36, 8, 8, 4, 40, 8, 8, 36, 8, 8, 33, 36, 36, 36,
    36, 8, 8, 40, 31, 40, 8, 8, 40, 47, 40, 40, 4, 36, 8, 8,
    36, 8, 8, 33, 33, 8, 8, 36, 8, 8, 36, 36, 8, 8, 36, 8,
    8, 36, 36, 8, 8, 36, 8, 8, 33, 33, 8, 8, 36, 8, 8, 36,
    36, 8, 8, 4, 39, 36, 36, 33, 8, 8, 4, 40, 4, 31, 191, 40,
    8, 8, 8, 8, 8, 36, 29, 36, 8, 8, 8, 8, 8, 40, 8, 8,
    40, 4, 8, 8, 36, 8, 8, 40, 39, 8, 8, 39, 36, 8, 8, 8,
    8, 8, 39, 8, 8, 39, 45, 4, 8, 8, 40, 40, 8, 8, 8, 8,
    8, 36, 29, 36, 8, 8, 8, 8, 8, 40, 36, 8, 8, 8, 8, 8,
    40, 36, 8, 8, 8, 8, 8, 40, 36, 8, 8, 8, 8, 8, 40, 36,
    8, 8, 8, 8, 8, 36, 8, 8, 8, 8, 8, 36, 4, 8, 8, 4,
    47, 45, 40, 39, 40, 39, 39, 245, 246, 1, 40, 40, 40, 39, 4, 47,
    40, 4, 28, 29, 39, 40, 30, 39, 39, 1, 28, 40, 4, 28, 1, 40,
    40, 40, 39, 4, 29, 40, 39, 1, 1, 1, 4, 4, 47, 45, 40, 39,
    40, 39, 39, 245, 246, 29, 39, 40, 40, 40, 4, 47, 28, 39, 39, 36,
    8, 8, 4, 1, 39, 40, 4, 40, 40, 1, 29, 4, 39, 4, 40, 39,
    1, 39, 36, 36, 33, 8, 8, 4, 39, 4, 39, 4, 40, 47, 36, 8,
    8, 40, 1, 28, 47, 28, 28, 29, 1, 28, 47, 28, 31, 28, 28, 27,
    47, 28, 45, 246, 30, 28, 245, 29, 47, 47, 29, 30, 28, 47, 27, 1,
    246, 47, 47, 47, 1, 28, 47, 28, 47, 1, 47, 47, 1, 29, 29, 47,
    47, 28, 28, 29, 1, 47, 1, 47, 47, 28, 31, 47, 47, 31, 47, 47,
    47, 4, 8, 8, 39, 245, 1, 47, 28, 245, 28, 47, 31, 28, 47, 28,
    28, 28, 40, 8, 8, 8, 8, 8, 36, 47, 28, 1, 246, 47, 1, 40,
    8, 8, 36, 1, 47, 1, 102, 1, 102, 102, 47, 94, 94, 102, 47, 47,
    102, 102, 102, 102, 94, 1, 94, 47, 102, 1, 102, 47, 30, 30, 102, 27,
    47, 102, 94, 1, 102, 47, 1, 94, 102, 103, 1, 102, 103, 103, 47, 47,
    47, 29, 1, 29, 28, 28, 29, 28, 1, 47, 28, 31, 29, 1, 47, 29,
    28, 1, 1, 47, 4, 39, 1, 47, 47, 1, 28, 28, 28, 47, 1, 28,
    45, 28, 47, 47, 1, 40, 4, 4, 40, 4, 29, 28, 31, 45, 47, 28,
    47, 47, 4, 40, 28, 28,
])
QUIT_SCREEN_CHECKSUM = 3329419434  # baseq2's pics/quit.pcx, the one to fix


@dataclass(slots=True)
class PcxImage:
    pixels: bytearray  # palette indices; the renderers change them in place
    palette: bytes  # 256 RGB triples
    width: int
    height: int


def with_extension(name: str, ext: str) -> str:
    """The name with the extension added, unless it has it already."""
    return name if text.file_extension(name) == ext else f"{name}.{ext}"


def _fix_quit_screen(pixels: bytearray) -> None:
    for row in range(11):
        start = (140 + row) * 320 + 188
        pixels[start:start + 98] = QUIT_SCREEN_FIX[row * 98:(row + 1) * 98]


def load_pcx(load_file: LoadFile, name: str) -> PcxImage | None:
    """An 8 bit PCX picture; the name may lack its ".pcx". The renderers don't
    use true colour PCX files, so they are refused, as Yamagi's."""
    filename = with_extension(name, "pcx")
    _, raw = load_file(filename)
    if raw is None:
        printing.printf("Bad pcx file %s\n", filename)
        return None
    raw = bytes(raw)
    try:
        image = q2pcx.load_pcx(raw)
    except FormatError as err:
        printing.printf("%s: %s %s\n", "PCX_Decode", filename, str(err))
        return None
    for warning in image.warnings:
        if warning == "possible size issues":
            printing.printf("%s: %s file has %s.\n", "PCX_Decode", filename, warning)
        else:
            printing.dprintf("%s: %s %s\n", "PCX_Decode", filename, warning)
    if not image.indexed or image.palette is None:
        printing.printf("Bad pcx file %s\n", filename)
        return None
    pixels = bytearray(image.pixels.tobytes())
    if ((image.width, image.height) == (320, 240) and filename.lower() == "pics/quit.pcx"
            and md4.block_checksum(raw) == QUIT_SCREEN_CHECKSUM):
        _fix_quit_screen(pixels)
    return PcxImage(pixels, image.palette.tobytes(), image.width, image.height)


def pcx_size(load_file: LoadFile, name: str) -> tuple[int, int] | None:
    """A PCX file's width and height from its header, None if it can't be read."""
    _, raw = load_file(name)
    if raw is None:
        return None
    try:
        header = q2pcx.read_pcx_header(bytes(raw))
    except FormatError:
        return None
    return header.width, header.height


def load_palette(load_file: LoadFile) -> list[tuple[int, int, int, int]]:
    """The game's palette from pics/colormap.pcx, as (r, g, b, a): colour 255
    is transparent."""
    image = load_pcx(load_file, "pics/colormap.pcx")
    if image is None:
        printing.error(ERR_FATAL, "Couldn't load pics/colormap.pcx")
        raise AssertionError  # error doesn't return
    pal = image.palette
    return [(pal[i * 3], pal[i * 3 + 1], pal[i * 3 + 2], 0 if i == 255 else 255)
            for i in range(256)]
