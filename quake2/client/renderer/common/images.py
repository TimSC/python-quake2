"""What gl1's and gl3's images (gl1_image.c, gl3_image.c) have in common:
the texture filters (gl_texturemode, r_anisotropic), the skins, freeing the
images a level didn't register, and finding the pics.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_TEXTURE_MAX_ANISOTROPY_EXT

from quake2.client.renderer import image_cache
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images as files_images
from quake2.engine import printing
from quake2.shared import vectors


def unfiltered_texture() -> None:
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)


def delete_texture(image: Any) -> None:
    GL.glDeleteTextures(1, [image.texnum])


class Images:
    """The renderer's methods: The texture filters, and finding and freeing images."""

    # the end of texture_mode's message for an unknown filter (gl3's says where
    # it comes from)
    BAD_FILTER_SUFFIX = ""

    def _filtered_without_mipmaps(self) -> None:
        # gl_filter_min may be a mipmap filter; and no anisotropy without mipmaps
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, self.filter_max)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, self.filter_max)

    def _anisotropy(self) -> None:
        if self.config.anisotropic and self.cvars.r_anisotropic.value:
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL_TEXTURE_MAX_ANISOTROPY_EXT,
                               int(vectors.larger(self.cvars.r_anisotropic.value, 1.0)))

    def _before_texture_filters(self) -> None:
        """Before the loaded textures' filters are set (gl3 selects unit 0)."""

    def _after_texture_filters(self, unfiltered_2d: bool) -> None:
        """After the loaded textures' filters are set (gl1 sets its scraps')."""

    def texture_mode(self, name: str) -> None:
        """gl_texturemode: the filters, for every texture loaded too."""

        mode = image_cache.lookup_mode(image_cache.TEXTURE_MODES, name)
        if mode is None:
            printing.printf(f"bad filter name '{name}'{self.BAD_FILTER_SUFFIX}\n")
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
        self._before_texture_filters()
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
                unfiltered_texture()
            else:
                self._filtered_without_mipmaps()
        self._after_texture_filters(unfiltered_2d)

    def register_skin(self, name: str) -> Any:
        return self.find_image(name, ref_shared.ImageType.SKIN)

    def free_unused_images(self) -> None:
        """Frees what the level didn't register (not the pics, the missing
        texture or the particles')."""
        self.images.free_unused(self.models.registration_sequence,
                                [self.notexture, self.particle_texture], delete_texture)

    def image_has_free_space(self) -> bool:
        return self.images.has_free_space(self.models.registration_sequence)

    def shutdown_images(self) -> None:
        self.images.shutdown(delete_texture)

    def find_pic(self, name: str) -> Any:
        return files_images.find_pic(name, self.find_image)

    def pic_size(self, name: str) -> tuple[int, int]:
        """(-1, -1) if there's no such pic."""
        image = self.find_pic(name)
        return (-1, -1) if image is None else (image.width, image.height)
