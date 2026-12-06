"""gl1's odds and ends (Yamagi's gl1_misc.c): its own textures, the
screenshot, the GL strings and the GL state it starts each context with.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import gl_context, shared
from quake2.client.renderer.gl1 import qgl
from quake2.engine import printing

if TYPE_CHECKING:
    pass


# the particles' alpha (in quarters): round dots, or squares (gl1_particle_square)
_DOT = np.zeros((16, 16), dtype=np.uint8)
_DOT[1:9, 1:9] = [[0, 1, 2, 3, 3, 2, 1, 0],
                  [1, 3, 3, 3, 3, 3, 3, 1],
                  [2, 3, 3, 3, 3, 3, 3, 2],
                  [3, 3, 3, 3, 3, 3, 3, 3],
                  [3, 3, 3, 3, 3, 3, 3, 3],
                  [2, 3, 3, 3, 3, 3, 3, 2],
                  [1, 3, 3, 3, 3, 3, 3, 1],
                  [0, 1, 2, 3, 3, 2, 1, 0]]
_SQUARE = np.zeros((16, 16), dtype=np.uint8)
_SQUARE[1:9, 1:9] = 3


class Misc:
    """The renderer's methods: Screenshots, the default textures and the GL state's defaults."""

    def init_particle_texture(self) -> None:
        """The particles' texture and the one for missing textures."""
        table = _SQUARE if self.cvars.gl1_particle_square.value else _DOT
        self.particle_texture = self.load_pic(
            "***particle***", bytearray(shared.particle_pixels(table, 85)), 16, 0, 16, 0,
            16 * 16, shared.ImageType.SPRITE, 32)
        self.notexture = self.load_pic(
            "***r_notexture***", bytearray(shared.no_texture_pixels()), 8, 0, 8, 0, 8 * 8,
            shared.ImageType.WALL, 32)

    def screenshot(self) -> None:
        width, height = self.vid.width, self.vid.height
        self.ri.write_screenshot(width, height, 3,
                                 bytearray(gl_context.read_screenshot(width, height)))

    def print_strings(self, show_extensions: bool) -> None:
        """The GL strings (gl1_strings); the extensions only with show_extensions,
        else to the developer."""
        config = self.config
        print_extensions = printing.printf if show_extensions else printing.dprintf
        printing.printf(f"GL_VENDOR: {config.vendor_string}\n")
        printing.printf(f"GL_RENDERER: {config.renderer_string}\n")
        printing.printf(f"GL_VERSION: {config.version_string}\n")
        print_extensions(f"GL_EXTENSIONS: {config.extensions_string}")
        print_extensions("\n")
        printing.printf(f"GL_EXTENSIONS number: {config.num_extensions}\n")

    def set_default_state(self) -> None:
        GL.glDisable(qgl.GL_MULTISAMPLE)
        GL.glCullFace(GL.GL_FRONT)
        GL.glEnable(GL.GL_TEXTURE_2D)

        GL.glEnable(GL.GL_ALPHA_TEST)
        GL.glAlphaFunc(GL.GL_GREATER, 0.666)

        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)

        GL.glColor4f(1, 1, 1, 1)

        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
        GL.glShadeModel(GL.GL_FLAT)

        self.texture_mode(self.cvars.gl_texturemode.string)
        self.texture_alpha_mode(self.cvars.gl1_texturealphamode.string)
        self.texture_solid_mode(self.cvars.gl1_texturesolidmode.string)

        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, self.filter_min)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, self.filter_max)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)

        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        self.tex_env(GL.GL_REPLACE)

        if self.config.point_parameters:
            point = self.extensions
            point.point_parameterf(qgl.GL_POINT_SIZE_MIN, self.cvars.gl1_particle_min_size.value)
            point.point_parameterf(qgl.GL_POINT_SIZE_MAX, self.cvars.gl1_particle_max_size.value)
            point.point_parameterfv(qgl.GL_POINT_DISTANCE_ATTENUATION, [
                self.cvars.gl1_particle_att_a.value, self.cvars.gl1_particle_att_b.value,
                self.cvars.gl1_particle_att_c.value])
            # some drivers (Mesa's i915) have no GL_POINT_SMOOTH; square points
            # are fine for Quake II
            if self.cvars.gl1_particle_square.value:
                GL.glDisable(GL.GL_POINT_SMOOTH)
            else:
                GL.glEnable(GL.GL_POINT_SMOOTH)

        if self.config.paletted_texture:
            GL.glEnable(qgl.GL_SHARED_TEXTURE_PALETTE_EXT)
            # the palette as the C's packed unsigneds
            self.set_texture_palette([c[0] | (c[1] << 8) | (c[2] << 16) | (c[3] << 24)
                                      for c in self.palette])

        if self.cvars.r_msaa_samples.value:
            GL.glEnable(qgl.GL_MULTISAMPLE)
            GL.glHint(qgl.GL_MULTISAMPLE_FILTER_HINT_NV, GL.GL_NICEST)
