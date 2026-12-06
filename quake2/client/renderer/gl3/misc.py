"""gl3's odds and ends (Yamagi's gl3_misc.c): its own textures, the
screenshot and the GL state it starts each context with.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import gl_context, shared

if TYPE_CHECKING:
    pass

# the particles' alpha (0 or 1): a small round dot
_DOT = np.zeros((8, 8), dtype=np.uint8)
_DOT[1:5, 1:5] = [[0, 1, 1, 0],
                  [1, 1, 1, 1],
                  [1, 1, 1, 1],
                  [0, 1, 1, 0]]


class Misc:
    """The renderer's methods: Screenshots, the default textures and the GL state's defaults."""

    def set_default_state(self) -> None:
        # GLES has GL_MULTISAMPLE only with an extension, but it is on if the
        # context was made with it
        GL.glDisable(GL.GL_MULTISAMPLE)
        GL.glCullFace(GL.GL_FRONT)

        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)

        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)  # GLES's only mode

        self.texture_mode(self.cvars.gl_texturemode.string)

        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, self.filter_min)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, self.filter_max)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)

        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

        if self.cvars.r_msaa_samples.value:
            GL.glEnable(GL.GL_MULTISAMPLE)

    def init_particle_texture(self) -> None:
        """The particles' texture and the one for missing textures."""

        self.particle_texture = self.load_pic(
            "***particle***", shared.particle_pixels(_DOT, 255), 8, 0, 8, 0, 8 * 8,
            shared.ImageType.SPRITE, 32)
        self.notexture = self.load_pic(
            "***r_notexture***", shared.no_texture_pixels(), 8, 0, 8, 0, 8 * 8,
            shared.ImageType.WALL, 32)

    def screenshot(self) -> None:
        width, height = self.vid.width, self.vid.height
        self.ri.write_screenshot(width, height, 3, gl_context.read_screenshot(width, height))
