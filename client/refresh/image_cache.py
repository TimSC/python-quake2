"""What gl1 and gl3 do alike with their images (Yamagi's gl1_image.c and
gl3_image.c): the slots of loaded images, finding one by name (loading it
when it isn't there), freeing those a level doesn't use, whether a pic is
drawn unfiltered, and the crosshairs' colour.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import Any

import OpenGL.GL as GL

from client.refresh.ref_shared import ImageType
from common import clientserver
from common.header import shared
from common.shared import shared as shared_c

CROSSHAIRS = ("pics/ch1.pcx", "pics/ch2.pcx", "pics/ch3.pcx")

# gl_texturemode's names: (minification, magnification)
TEXTURE_MODES = {
    "GL_NEAREST": (GL.GL_NEAREST, GL.GL_NEAREST),
    "GL_LINEAR": (GL.GL_LINEAR, GL.GL_LINEAR),
    "GL_NEAREST_MIPMAP_NEAREST": (GL.GL_NEAREST_MIPMAP_NEAREST, GL.GL_NEAREST),
    "GL_LINEAR_MIPMAP_NEAREST": (GL.GL_LINEAR_MIPMAP_NEAREST, GL.GL_LINEAR),
    "GL_NEAREST_MIPMAP_LINEAR": (GL.GL_NEAREST_MIPMAP_LINEAR, GL.GL_NEAREST),
    "GL_LINEAR_MIPMAP_LINEAR": (GL.GL_LINEAR_MIPMAP_LINEAR, GL.GL_LINEAR),
}


def lookup_mode(table: dict[str, Any], name: str) -> Any:
    """A mode by its name, any case (None if there's none)."""
    return next((mode for key, mode in table.items() if key.lower() == name.lower()), None)

# imagelist's letter for each type
TYPE_LETTERS = {ImageType.SKIN: "M", ImageType.SPRITE: "S", ImageType.WALL: "W",
                ImageType.PIC: "P", ImageType.SKY: "Y"}


def unfiltered(name: str, kind: ImageType, unfiltered_2d: bool, lerp_list: str | None,
               nolerp_list: str | None) -> bool:
    """Whether the image is drawn without filtering: pics with r_2D_unfiltered
    (unless on r_lerp_list), else those on gl_nolerp_list."""
    if unfiltered_2d and kind == ImageType.PIC:
        return lerp_list is None or name not in lerp_list
    if nolerp_list is not None:
        return name in nolerp_list
    return False


def whiten_crosshair(name: str, pic: bytearray, width: int, height: int,
                     palette: Any) -> None:
    """The crosshairs (8 bits) in the palette's brightest colour, so that
    tinting them gives the right hue whatever colour their PCX has."""
    if name not in CROSSHAIRS:
        return
    best = 0
    best_lum = 0.0
    for i in range(255):
        r, g, b = palette[i][0], palette[i][1], palette[i][2]
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        if lum > best_lum:
            best_lum = lum
            best = i
    for i in range(width * height):
        if pic[i] != 255:
            pic[i] = best


def is_npot(v: int) -> bool:
    """Whether v isn't a power of two (as the C, only up to 1 << 15)."""
    v &= 0xFFFFFFFF
    for i in range(16):
        bit = 1 << i
        if v & bit:
            return v != bit
    return True


class ImageCache:
    """The images, in slots (the C's gltextures and numgltextures): a slot
    is free when its texture is 0 (or its registration sequence is 0)."""

    def __init__(self, new_image: Callable[[], Any], max_images: int) -> None:
        self.max_images = max_images
        self.images = [new_image() for _ in range(max_images)]
        self.count = 0  # the slots ever used
        self.max_used = 0  # the most a level used (imagelist)

    def loaded(self) -> list[Any]:
        return self.images[:self.count]

    def free_slot(self, full_message: str) -> tuple[int, Any]:
        """A free slot and its number (ERR_DROP when there's none)."""
        for i, image in enumerate(self.loaded()):
            if not image.texnum:
                return i, image
        if self.count == self.max_images:
            clientserver.error(shared.ERR_DROP, full_message)
        self.count += 1
        return self.count - 1, self.images[self.count - 1]

    def find(self, origin: str | None, kind: ImageType, sequence: int,
             load: Callable[[str, str, str], Any], validation: bool, caller: str) -> Any:
        """The image of a name (marked as used this level), loaded if it isn't;
        load(name, name without its extension, extension) loads it."""
        if not origin:
            return None
        name = origin[:255].replace("\\", "/")
        ext = shared_c.COM_FileExtension(name)
        if not ext:
            return None
        length = len(name) - len(ext) - 1
        if length < 1 or length > 255:
            clientserver.dprintf(f"{caller}: Bad filename {name}\n")
            return None
        for image in self.loaded():
            if name == image.name:
                image.registration_sequence = sequence
                return image
        image = load(name, name[:length], ext)
        if image is None and validation:
            clientserver.printf(f"{caller}: can't load {name}\n")
        return image

    def free_unused(self, sequence: int, keep: list[Any],
                    delete_texture: Callable[[Any], None]) -> None:
        """Frees what the level didn't register (but pics, and keep)."""
        for image in keep:
            image.registration_sequence = sequence
        for image in self.loaded():
            if image.registration_sequence in (sequence, 0) or image.type == ImageType.PIC:
                continue
            delete_texture(image)
            image.__init__()

    def has_free_space(self, sequence: int) -> bool:
        """Whether as many free slots remain as the level uses."""
        used = sum(1 for image in self.loaded()
                   if image.name and image.registration_sequence == sequence)
        self.max_used = max(self.max_used, used)
        return self.count + used < self.max_images

    def shutdown(self, delete_texture: Callable[[Any], None]) -> None:
        for image in self.loaded():
            if image.registration_sequence:
                delete_texture(image)
                image.__init__()
