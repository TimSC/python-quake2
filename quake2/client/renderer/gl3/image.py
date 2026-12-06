"""gl3's images (Yamagi's gl3_image.c): the texture filters, binding,
uploading, loading pics (the small ones into the scrap), finding them by
name and freeing them.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_TEXTURE_MAX_ANISOTROPY_EXT

from quake2.client.renderer import image_cache
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images as files_images
from quake2.client.renderer.gl3 import state as local
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP, ERR_FATAL
from quake2.shared.limits import MAX_QPATH

if TYPE_CHECKING:
    pass

SCRAP_WIDTH = 1024
SCRAP_HEIGHT = 1024
MAX_SCRAP_PIC = 128  # the largest pic put in the scrap


def _unfiltered_texture() -> None:
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)


def _delete_texture(image: Any) -> None:
    GL.glDeleteTextures(1, [image.texnum])


class Images:
    """The renderer's methods: The textures: loading, uploading, filtering and the image list."""

    def scrap_init(self) -> None:
        self.scrap_blocks.clear()
        self.scrap_texels[:] = 0  # transparent
        self.scrap_texture = GL.glGenTextures(1)

    def _scrap_alloc(self, width: int, height: int, pic: Any) -> tuple[int, int] | None:
        """Copies an RGBA pic into the scrap, inside a one texel border: its place."""

        place = self.scrap_blocks.alloc(width + 2, height + 2)
        if place is None:
            return None
        x, y = place[0] + 1, place[1] + 1
        rows = np.frombuffer(bytes(pic[:width * height * 4]), dtype=np.uint8)
        self.scrap_texels[y:y + height, x * 4:(x + width) * 4] = rows.reshape(height, width * 4)
        self.scrap_dirty = True
        return x, y

    def _filtered_without_mipmaps(self) -> None:
        # gl_filter_min may be a mipmap filter; and no anisotropy without mipmaps
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, self.filter_max)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, self.filter_max)

    def _anisotropy(self) -> None:
        if self.config.anisotropic and self.cvars.r_anisotropic.value:
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL_TEXTURE_MAX_ANISOTROPY_EXT,
                               int(max(self.cvars.r_anisotropic.value, 1.0)))

    def texture_mode(self, name: str) -> None:
        """gl_texturemode: the filters, for every texture loaded too."""

        mode = image_cache.lookup_mode(image_cache.TEXTURE_MODES, name)
        if mode is None:
            printing.printf(f"bad filter name '{name}' (probably from gl_texturemode)\n")
            return
        self.filter_min, self.filter_max = mode
        # the anisotropy within what the driver has
        config = self.config
        if config.anisotropic:
            if self.cvars.r_anisotropic.value > config.max_anisotropy:
                self.ri.cvar_set_value("r_anisotropic", config.max_anisotropy)
        else:
            self.ri.cvar_set_value("r_anisotropic", 0.0)

        nolerp_list = self.cvars.r_nolerp_list.string
        lerp_list = self.cvars.r_lerp_list.string
        unfiltered_2d = self.cvars.r_2d_unfiltered.value != 0
        self.state.select_tmu(GL.GL_TEXTURE0)
        for image in self.images.loaded():
            nolerp = image_cache.unfiltered(image.name, image.type, unfiltered_2d, lerp_list,
                                            nolerp_list)
            if not self.bind(image.texnum):
                continue  # bound already: left as it is
            if image.type not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, self.filter_min)
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, self.filter_max)
                self._anisotropy()
            elif nolerp:
                _unfiltered_texture()
            else:
                self._filtered_without_mipmaps()

    def bind(self, texture: int) -> bool:
        """Binds the texture in unit 0; False if it was bound already."""
        if self.cvars.gl_nobind.value and self.draw_chars is not None:
            texture = self.draw_chars.texnum  # for timing without binds
        state = self.state
        if state.current_texture == texture:
            return False
        state.current_texture = texture
        state.select_tmu(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
        return True

    def bind_lightmap(self, number: int) -> None:
        """A lightmap block's textures (one a light style) in units 1 to 4."""
        if number < 0 or number >= local.MAX_LIGHTMAPS:
            printing.printf(f"WARNING: Invalid lightmapnum {number} used!\n")
            return
        state = self.state
        if state.current_lightmap == number:
            return
        state.current_lightmap = number
        for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
            state.select_tmu(GL.GL_TEXTURE1 + i)  # GL_TEXTURE2 is GL_TEXTURE1 + 1, ...
            GL.glBindTexture(GL.GL_TEXTURE_2D, state.lightmap_texture_ids[number][i])

    def upload_32(self, data: Any, width: int, height: int, mipmap: bool) -> bool:
        """RGBA texels into the bound texture; whether any is translucent."""
        count = width * height
        if isinstance(data, np.ndarray):
            pixels = data.reshape(-1)[:count * 4]
        else:
            pixels = np.frombuffer(data, dtype=np.uint8, count=count * 4)
        has_alpha = bool(np.any(pixels[3::4] != 255))
        texture_format = local.TEX_ALPHA_FORMAT if has_alpha else local.TEX_SOLID_FORMAT
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, texture_format, width, height, 0, GL.GL_RGBA,
                        GL.GL_UNSIGNED_BYTE, pixels)
        if mipmap:
            GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, self.filter_min)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, self.filter_max)
            self._anisotropy()
        else:
            self._filtered_without_mipmaps()
        return has_alpha

    def upload_8(self, data: Any, width: int, height: int, mipmap: bool) -> bool:
        """Palette indices, as RGBA; whether any is translucent."""
        rgba = files_images.palette_to_rgba(data, width, height, self.palette)
        if rgba is None:
            return False
        return self.upload_32(rgba, width, height, mipmap)

    def scrap_upload(self) -> None:
        """The scrap's texture, unfiltered with r_2D_unfiltered."""

        self.bind(self.scrap_texture)
        self.upload_32(self.scrap_texels, SCRAP_WIDTH, SCRAP_HEIGHT, False)
        if self.cvars.r_2d_unfiltered.value != 0:
            _unfiltered_texture()
        else:
            self._filtered_without_mipmaps()
        self.scrap_dirty = False

    def _load_into_scrap(self, image: Any, name: str, pic: Any, width: int, height: int,
                         bits: int) -> bool:
        """The pic into the scrap; False if there's no room."""
        if bits == 8:
            pic = files_images.palette_to_rgba(pic, width, height, self.palette)
            if pic is None:
                self.ri.error(ERR_FATAL,
                              f"Error: Couldn't convert texture '{name}' to 32bit?!\n")
        elif bits != 32:
            self.ri.error(ERR_FATAL, f"Error: texture '{name}' has {bits} bits "
                          "per pixel, only 8 and 32 supported!\n")
        place = self._scrap_alloc(width, height, pic)
        if place is None:
            return False
        x, y = place
        image.texnum = self.scrap_texture
        image.scrap = True
        image.has_alpha = True
        image.sl = float(x) / SCRAP_WIDTH
        image.sh = float(x + image.width) / SCRAP_WIDTH
        image.tl = float(y) / SCRAP_HEIGHT
        image.th = float(y + image.height) / SCRAP_HEIGHT
        return True

    def load_pic(self, name: str, pic: Any, width: int, real_width: int, height: int,
                 real_height: int,
                 data_size: int, kind: ref_shared.ImageType, bits: int) -> Any:
        """An image from 8 bit (palette) or 32 bit (RGBA) texels; real_width and
        real_height are the original's size, for a high resolution replacement."""
        unfiltered_2d = self.cvars.r_2d_unfiltered.value != 0.0
        nolerp_list = self.cvars.r_nolerp_list.string if self.cvars.r_nolerp_list is not None \
            else None
        nolerp = image_cache.unfiltered(name, kind, unfiltered_2d, self.cvars.r_lerp_list.string,
                                        nolerp_list)
        _, image = self.images.free_slot("MAX_GLTEXTURES")
        if len(name) >= MAX_QPATH:
            printing.error(ERR_DROP, f'GL3_LoadPic: "{name}" is too long')
            return None
        image.name = name
        image.registration_sequence = self.models.registration_sequence
        image.width = width
        image.height = height
        image.type = kind

        if bits == 8:
            pic = bytearray(pic[:width * height])  # changed in place below
            if kind == ref_shared.ImageType.SKIN:
                files_images.flood_fill_skin(pic, width, height, self.palette)
            image_cache.whiten_crosshair(name, pic, width, height, self.palette)

        # small pics in the scrap (when filtered as the scrap is)
        in_scrap = (nolerp == unfiltered_2d and kind == ref_shared.ImageType.PIC
                    and width <= MAX_SCRAP_PIC and height <= MAX_SCRAP_PIC
                    and self._load_into_scrap(image, name, pic, width, height, bits))
        if not in_scrap:
            image.is_lava = "lava" in name
            image.scrap = False
            image.texnum = GL.glGenTextures(1)
            self.state.select_tmu(GL.GL_TEXTURE0)
            self.bind(image.texnum)
            mipmap = kind not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY)
            if bits == 8 and self.cvars.r_scale8bittextures.value:
                # 8 bit images scaled up (three times for filtered ones at 720 lines)
                scale = 3 if not nolerp and self.vid.height >= 240 * 3 else 2
                scaled = bytearray(width * height * scale * scale)
                if scale == 3:
                    files_images.scale3x(pic, scaled, width, height)
                else:
                    files_images.scale2x(pic, scaled, width, height)
                image.has_alpha = self.upload_8(scaled, width * scale, height * scale, mipmap)
            elif bits == 8:
                image.has_alpha = self.upload_8(pic, width, height, mipmap)
            else:
                image.has_alpha = self.upload_32(pic, width, height, mipmap)
            image.sl, image.sh, image.tl, image.th = 0, 1, 0, 1
            if nolerp:
                _unfiltered_texture()

        if real_width and real_height:
            if real_width <= image.width and real_height <= image.height:
                image.width = real_width
                image.height = real_height
            else:
                printing.dprintf(
                    f"Warning, image '{name}' has hi-res replacement smaller than the original! "
                    f"({image.width} x {image.height}) < ({real_width} x {real_height})\n")
        return image

    def find_image(self, name: str | None, kind: ref_shared.ImageType) -> Any:
        """The image of a name, loaded if it isn't (None if it can't be)."""
        def load(full_name: str, base: str, ext: str) -> Any:
            return files_images.load_image(self.ri.load_file, full_name, base, ext, kind,
                                           self.cvars.r_retexturing.value, self.load_pic)

        return self.images.find(name, kind, self.models.registration_sequence, load,
                                bool(self.cvars.r_validation.value), "GL3_FindImage")

    def register_skin(self, name: str) -> Any:
        return self.find_image(name, ref_shared.ImageType.SKIN)

    def free_unused_images(self) -> None:
        """Frees what the level didn't register (not the pics, the missing
        texture or the particles')."""
        self.images.free_unused(self.models.registration_sequence,
                             [self.notexture, self.particle_texture], _delete_texture)

    def image_has_free_space(self) -> bool:
        return self.images.has_free_space(self.models.registration_sequence)

    def shutdown_images(self) -> None:
        self.images.shutdown(_delete_texture)
        GL.glDeleteTextures(1, [self.scrap_texture])

    def image_list_command(self) -> None:
        """imagelist: the loaded images (scrap, type, lava, size, alpha, power of two)."""
        sequence = self.models.registration_sequence
        printing.printf("------------------\n")
        texels = used = 0
        for image in self.images.loaded():
            if image.texnum == 0:
                continue
            in_use = ""
            if image.registration_sequence == sequence:
                in_use = "*"
                used += 1
            w, h = image.width, image.height
            npot = image_cache.is_npot(w) or image_cache.is_npot(h)
            texels += w * h
            kind = image_cache.TYPE_LETTERS.get(image.type, "?")
            scrap = "S" if image.scrap else " "
            lava = "L" if image.is_lava else " "
            texture_format = "RGBA" if image.has_alpha else "RGB "
            printing.printf(f"{scrap}{kind}{lava} {w:3} {h:3} {texture_format} "
                            f"{'NPOT' if npot else ' POT'}: {image.name} {in_use}\n")
        printing.printf(f"Total texel count (not counting mipmaps): {texels}\n")
        free = self.image_has_free_space()
        printing.printf(f"Used {used} of {self.images.max_used} images"
                        f"{', has free space' if free else ''}.\n")
