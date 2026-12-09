"""Finding and loading the renderers' images (Yamagi's files/stb.c and
files/wal.c): pictures, skins, wall textures and skies in Quake II's and
Heretic II's formats, the retexturing packs' TGA, PNG and JPEG files, and the
pixel work both renderers share (8 bit to RGBA, the skins' flood fill, the
pixel-art scalers, smoothing and resizing).

The files are parsed by q2data.images. The renderer makes its own image of
the pixels: it passes its `LoadPic` (name, pixels, width, real width, height,
real height, size, type, bits per pixel), and a `FindImage` (name, type).
"""

from collections.abc import Callable, MutableSequence, Sequence
from typing import Any

import numpy as np
from PIL import Image

from q2data import FormatError, miptex, pictures, wal
from quake2.client.renderer.files import pcx
from quake2.client.renderer.files.pcx import LoadFile
from quake2.client.renderer.shared import ImageType
from quake2.engine import printing

LoadPic = Callable[..., Any]
FindImage = Callable[[str, ImageType], Any]
Palette = Sequence[tuple[int, int, int, int]]


def _read(load_file: LoadFile, name: str) -> bytes | None:
    _, data = load_file(name)
    return None if data is None else bytes(data)


# ----------------------------------------------------------- the formats


def _load_wal(load_file: LoadFile, name: str, image_type: ImageType,
              load_pic: LoadPic) -> Any:
    """An 8 bit .wal texture."""
    name = pcx.with_extension(name, "wal")
    data = _read(load_file, name)
    if data is None:
        return None
    try:
        texture = wal.load_wal(data)
    except FormatError as err:
        printing.printf("LoadWal: can't load %s, %s\n", name, str(err))
        return None
    pixels = bytearray(texture.pixels.tobytes())
    return load_pic(name, pixels, texture.width, 0, texture.height, 0, len(pixels), image_type, 8)


def _load_mip_texture(load_file: LoadFile, name: str, ext: str, image_type: ImageType,
                      load_pic: LoadPic) -> Any:
    """A Heretic II texture: .m8 (8 bit with its own palette) or .m32, as RGBA."""
    name = pcx.with_extension(name, ext)
    data = _read(load_file, name)
    if data is None:
        return None
    try:
        texture = miptex.load_m8(data) if ext == "m8" else miptex.load_m32(data)
    except FormatError as err:
        reason = str(err)
        if reason == "wrong magic value":
            reason += "."
        printing.printf("%s: can't load %s, %s\n", "LoadM8" if ext == "m8" else "LoadM32",
                            name, reason)
        return None
    pixels = bytearray(texture.rgba.tobytes())
    return load_pic(name, pixels, texture.width, 0, texture.height, 0,
                    texture.width * texture.height, image_type, 32)


def _texture_size(load_file: LoadFile, name: str, ext: str) -> tuple[int, int] | None:
    """The size of a .pcx, .wal, .m8 or .m32 file from its header."""
    if ext == "pcx":
        return pcx.pcx_size(load_file, name)
    if ext not in ("wal", "m8", "m32"):
        return None
    data = _read(load_file, pcx.with_extension(name, ext))
    if data is None:
        return None
    try:
        if ext == "wal":
            return wal.wal_size(data)
        return miptex.m8_size(data) if ext == "m8" else miptex.m32_size(data)
    except FormatError:
        return None


def load_rgba(load_file: LoadFile, name: str,
              ext: str) -> tuple[bytearray, int, int] | None:
    """A TGA, PNG or JPEG file as RGBA pixels, width and height (the C's
    LoadSTB); the name may lack its extension."""
    filename = pcx.with_extension(name, ext)
    raw = _read(load_file, filename)
    if raw is None:
        return None
    try:
        image = pictures.load_picture(raw)
    except FormatError as err:
        printing.printf("%s couldn't load data from %s: %s!\n", "LoadSTB", filename, str(err))
        return None
    printing.dprintf("%s() loaded: %s\n", "LoadSTB", filename)
    # mutable: the renderers change the pixels in place
    return bytearray(image.pixels.tobytes()), image.width, image.height


def _load_retexture(load_file: LoadFile, name: str, name_without_ext: str, ext: str,
                    image_type: ImageType, load_pic: LoadPic) -> Any:
    """A retexturing pack's TGA, PNG or JPEG in place of the original, if it is
    at least as big. It is drawn at the original's size."""
    real_width, real_height = _texture_size(load_file, name, ext) or (0, 0)
    for retexture_ext in ("tga", "png", "jpg"):
        loaded = load_rgba(load_file, name_without_ext, retexture_ext)
        if loaded:
            break
    else:
        return None
    pixels, width, height = loaded
    if width < real_width or height < real_height:
        return None
    if real_width == 0 or real_height == 0:
        real_width, real_height = width, height
    return load_pic(name, pixels, width, real_width, height, real_height, width * height,
                    image_type, 32)


def load_image(load_file: LoadFile, name: str, name_without_ext: str, ext: str,
               image_type: ImageType, retexturing: float, load_pic: LoadPic) -> Any:
    """An image from its file: with retexturing, a pack's true colour
    replacement first."""
    image = None
    if retexturing:
        image = _load_retexture(load_file, name, name_without_ext, ext, image_type, load_pic)
    if image is not None:
        return image
    if ext == "pcx":
        picture = pcx.load_pcx(load_file, name_without_ext)
        if picture is None:
            return None
        size = picture.width * picture.height
        return load_pic(name, picture.pixels, picture.width, picture.width, picture.height,
                        picture.height, size, image_type, 8)
    if ext == "wal":
        return _load_wal(load_file, name_without_ext, image_type, load_pic)
    if ext in ("m8", "m32"):
        return _load_mip_texture(load_file, name_without_ext, ext, image_type, load_pic)
    if ext in ("tga", "png", "jpg"):
        loaded = load_rgba(load_file, name_without_ext, ext)
        if loaded is None:
            return None
        pixels, width, height = loaded
        return load_pic(name, pixels, width, width, height, height, width * height,
                        image_type, 32)
    return None


# Q2RTX's order for a missing image's other formats (r_texture_formats "pjt").
OTHER_FORMATS = ("png", "jpg", "tga")


def load_image_any_format(load_file: LoadFile, name: str, name_without_ext: str, ext: str,
                          image_type: ImageType, retexturing: float,
                          load_pic: LoadPic) -> Any:
    """As load_image, but a missing file is looked for as a PNG, JPEG or TGA,
    retexturing or not, as Q2RTX's IMG_Find does (try_other_formats): its media
    pack's models name .pcx skins that it ships only as .tga. A file that is
    there but bad is not replaced. The image keeps the name it was asked by."""
    if _read(load_file, name) is None:
        for other in OTHER_FORMATS:
            if other == ext:
                continue
            loaded = load_rgba(load_file, name_without_ext, other)
            if loaded is not None:
                pixels, width, height = loaded
                return load_pic(name, pixels, width, width, height, height, width * height,
                                image_type, 32)
    return load_image(load_file, name, name_without_ext, ext, image_type, retexturing, load_pic)


# -------------------------------------------------- the names to look for


def _first_found(find_image: FindImage, names: Sequence[str], image_type: ImageType) -> Any:
    for name in names:
        image = find_image(name, image_type)
        if image is not None:
            return image
    return None


def sky_image(sky: str, side: str, paletted: float, find_image: FindImage) -> Any:
    """One side of a sky box: Quake II's PCX (when paletted textures are on)
    or TGA, else Heretic II's."""
    names = [f"env/{sky}{side}.pcx"] if paletted else []
    names += [f"env/{sky}{side}.tga", f"pics/Skies/{sky}{side}.m32",
              f"pics/Skies/{sky}{side}.m8"]
    return _first_found(find_image, names, ImageType.SKY)


def find_pic(name: str, find_image: FindImage) -> Any:
    """A 2D picture by its short name (pics/<name>.pcx, or Heretic II's), or by
    its path after a slash."""
    if name[0] in "/\\":
        return find_image(name[1:], ImageType.PIC)
    return _first_found(find_image, [f"pics/{name}.pcx", f"pics/misc/{name}.m32",
                                     f"pics/misc/{name}.m8"], ImageType.PIC)


def wall_texture(name: str, find_image: FindImage) -> Any:
    """A BSP surface's texture: .wal, or Heretic II's .m32 or .m8."""
    return _first_found(find_image, [f"textures/{name}.wal", f"textures/{name}.m32",
                                     f"textures/{name}.m8"], ImageType.WALL)


# --------------------------------------------------------------- pixels


def resize(pixels: bytes | bytearray, width: int, height: int, out: bytearray,
           out_width: int, out_height: int) -> bool:
    """RGBA pixels resized into `out`.

    Yamagi uses stb_image_resize, whose default is a cubic filter; Pillow's
    bicubic is the closest.
    """
    try:
        image = Image.frombytes("RGBA", (width, height), bytes(pixels[:width * height * 4]))
        image = image.resize((out_width, out_height), Image.Resampling.BICUBIC)
    except (ValueError, OSError):
        return False
    out[:out_width * out_height * 4] = image.tobytes()
    return True


COLOR_DISTANCE = 8  # looks good for smoothed textures with the whole width as the step


def smooth_color_image(pixels: bytearray, size: int, max_step: int) -> None:
    """Smooths runs of almost equal colours in RGBA pixels into gradients, in
    place (for scaled 8 bit textures). At most `max_step` pixels change."""
    pix = np.frombuffer(pixels, dtype=np.uint32, count=size)
    if max_step < 2:
        return
    end = size - max_step - 1  # one pixel back, as the next one is compared
    last_diff = 0
    last_color = int(pix[0])
    pos = 1
    while pos < end:
        if last_color != pix[pos]:
            step = pos - last_diff
            if step > 1:
                if step > max_step:
                    last_diff += step - max_step
                    step = max_step
                # how far the new colour runs, at most step
                same = 1
                while same <= step and pix[pos + same] == pix[pos]:
                    same += 1
                same -= 1
                if same < step:  # as many before as after
                    last_diff += step - same
                    step = same
                step += same
                pos += same
                _blend_run(pix, last_diff, step, last_color, int(pix[pos]))
            last_color = int(pix[pos])
            last_diff = pos
        pos += 1


def _blend_run(pix: np.ndarray, start: int, step: int, begin: int, end: int) -> None:
    """A gradient over `step` pixels from `begin` towards `end`, if the colours
    are close but not equal."""
    channels = [(begin >> shift) & 0xFF for shift in (0, 8, 16, 24)]
    deltas = [((end >> shift) & 0xFF) - channel for shift, channel
              in zip((0, 8, 16, 24), channels, strict=True)]
    if step <= 0 or any(abs(d) >= COLOR_DISTANCE for d in deltas):
        return
    if all(abs(d) <= 1 for d in deltas):
        return
    # 16.16 fixed point steps; the C's int division truncates
    steps = [int((d << 16) / step) for d in deltas]
    for k in range(step):
        color = 0
        for channel, (base, delta) in enumerate(zip(channels, steps, strict=True)):
            color |= ((base + ((delta * k) >> 16)) << (8 * channel)) & (0xFF << (8 * channel))
        pix[start + k] = color


def scale2x(src: Sequence[int], dst: MutableSequence[int], width: int, height: int) -> None:
    """8 bit pixels at twice the size with EPX/Scale2x (see Wikipedia's
    Pixel-art scaling algorithms): each pixel P becomes four, and a corner
    takes the neighbours' colour where two of them agree."""
    _scale_copy(src, dst, width, height, 2)
    last_x, last_y = width - 1, height - 1
    row = 2 * width
    for y in range(height):
        for x in range(width):
            p = src[width * y + x]
            a = src[width * (y - 1) + x] if y > 0 else p
            b = src[width * y + x + 1] if x < last_x else p
            c = src[width * y + x - 1] if x > 0 else p
            d = src[width * (y + 1) + x] if y < last_y else p
            top, bottom = row * 2 * y + 2 * x, row * (2 * y + 1) + 2 * x
            if c == a and c != d and a != b:
                dst[top] = a
            if a == b and a != c and b != d:
                dst[top + 1] = b
            if d == c and d != b and c != a:
                dst[bottom] = c
            if b == d and b != a and d != c:
                dst[bottom + 1] = d


def scale3x(src: Sequence[int], dst: MutableSequence[int], width: int, height: int) -> None:
    """8 bit pixels at three times the size with Scale3x (AdvMAME3x)."""
    _scale_copy(src, dst, width, height, 3)
    last_x, last_y = width - 1, height - 1
    row = 3 * width
    for y in range(height):
        for x in range(width):
            e = src[width * y + x]
            up, down = y > 0, y < last_y
            # Yamagi tests x, not x > 0, for B and H: the same, as x >= 0
            a = src[width * (y - 1) + x - 1] if up and x > 0 else e
            b = src[width * (y - 1) + x] if up and x else e
            c = src[width * (y - 1) + x + 1] if up and x < last_x else e
            d = src[width * y + x - 1] if x > 0 else e
            f = src[width * y + x + 1] if x < last_x else e
            g = src[width * (y + 1) + x - 1] if down and x > 0 else e
            h = src[width * (y + 1) + x] if down and x else e
            i = src[width * (y + 1) + x + 1] if down and x < last_x else e
            out = [row * (3 * y + k) + 3 * x for k in range(3)]
            db = d == b and d != h and b != f
            bf = b == f and b != d and f != h
            hd = h == d and h != f and d != b
            fh = f == h and f != b and h != d
            if db:
                dst[out[0]] = d
            if (db and e != c) or (bf and e != a):
                dst[out[0] + 1] = b
            if bf:
                dst[out[0] + 2] = f
            if (hd and e != a) or (db and e != g):
                dst[out[1]] = d
            if (bf and e != i) or (fh and e != c):
                dst[out[1] + 2] = f
            if hd:
                dst[out[2]] = d
            if (fh and e != g) or (hd and e != i):
                dst[out[2] + 1] = h
            if fh:
                dst[out[2] + 2] = f


def _scale_copy(src: Sequence[int], dst: MutableSequence[int], width: int, height: int,
                scale: int) -> None:
    """Each pixel repeated `scale` times across and down."""
    out_row = width * scale
    pos = 0
    for y in range(height):
        line = bytes(src[width * y:width * (y + 1)])
        stretched = bytes(pixel for pixel in line for _ in range(scale))
        for _ in range(scale):
            dst[pos:pos + out_row] = stretched
            pos += out_row


FLOOD_FILL_FIFO_SIZE = 0x1000  # a power of two
FLOOD_FILL_FIFO_MASK = FLOOD_FILL_FIFO_SIZE - 1


def flood_fill_skin(skin: bytearray, width: int, height: int, palette: Palette) -> None:
    """Fills a skin's background (the colour of its top left pixel) with the
    neighbouring colours, so mipmapping doesn't give haloes."""
    fill_color = skin[0]
    # Yamagi looks for opaque black as the little endian word 255 << 0, which
    # is red 255 with alpha 0: nothing in Quake II's palette, so it stays 0
    filled_color = next((i for i in range(256) if tuple(palette[i]) == (255, 0, 0, 0)), 0)
    # 255 is transparent, and marks the pixels done
    if fill_color in (filled_color, 255):
        return
    fifo = [(0, 0)] * FLOOD_FILL_FIFO_SIZE
    head, tail = 1, 0
    while tail != head:
        x, y = fifo[tail]
        tail = (tail + 1) & FLOOD_FILL_FIFO_MASK
        color = filled_color
        pos = x + width * y
        for inside, offset, dx, dy in ((x > 0, -1, -1, 0), (x < width - 1, 1, 1, 0),
                                       (y > 0, -width, 0, -1), (y < height - 1, width, 0, 1)):
            if not inside:
                continue
            neighbour = skin[pos + offset]
            if neighbour == fill_color:
                skin[pos + offset] = 255
                fifo[head] = (x + dx, y + dy)
                head = (head + 1) & FLOOD_FILL_FIFO_MASK
            elif neighbour != 255:
                color = neighbour
        skin[pos] = color


def palette_to_rgba(pixels: bytes | bytearray, width: int, height: int,
                    palette: Palette) -> bytearray | None:
    """8 bit pixels as RGBA. A transparent pixel takes the colour of a
    neighbour that isn't (up, down, left, then right), so there's no fringe
    where it's blended."""
    if height == 0:
        return None
    size = width * height
    table = np.array(palette, dtype=np.uint8)
    indices = np.frombuffer(bytes(pixels[:size]), dtype=np.uint8).astype(np.intp)
    rgba = table[indices]
    transparent = np.nonzero(indices == 255)[0]
    if len(transparent):
        i = transparent
        up = np.where(i > width, indices[np.maximum(i - width, 0)], 255)
        down = np.where(i < size - width, indices[np.minimum(i + width, size - 1)], 255)
        left = np.where(i > 0, indices[np.maximum(i - 1, 0)], 255)
        right = np.where(i < size - 1, indices[np.minimum(i + 1, size - 1)], 255)
        neighbour = np.where(up != 255, up, np.where(down != 255, down, np.where(
            left != 255, left, np.where(right != 255, right, 0))))
        rgba[i, 0:3] = table[neighbour, 0:3]
    return bytearray(rgba.tobytes())
