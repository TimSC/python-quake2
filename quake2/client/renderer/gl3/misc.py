"""gl3's odds and ends (Yamagi's gl3_misc.c): its own textures, the
screenshot and the GL state it starts each context with.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import gl_context, shared
from quake2.client.renderer.gl3 import image

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

# the particles' alpha (0 or 1): a small round dot
_DOT = np.zeros((8, 8), dtype=np.uint8)
_DOT[1:5, 1:5] = [[0, 1, 1, 0],
                  [1, 1, 1, 1],
                  [1, 1, 1, 1],
                  [0, 1, 1, 0]]


def set_default_state(r: "Gl3Renderer") -> None:
    # GLES has GL_MULTISAMPLE only with an extension, but it is on if the
    # context was made with it
    GL.glDisable(GL.GL_MULTISAMPLE)
    GL.glCullFace(GL.GL_FRONT)

    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glDisable(GL.GL_CULL_FACE)
    GL.glDisable(GL.GL_BLEND)

    GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)  # GLES's only mode

    image.texture_mode(r, r.cvars.gl_texturemode.string)

    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_min)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)

    GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

    if r.cvars.r_msaa_samples.value:
        GL.glEnable(GL.GL_MULTISAMPLE)


def init_particle_texture(r: "Gl3Renderer") -> None:
    """The particles' texture and the one for missing textures."""

    r.particle_texture = image.load_pic(
        r, "***particle***", shared.particle_pixels(_DOT, 255), 8, 0, 8, 0, 8 * 8,
        shared.ImageType.SPRITE, 32)
    r.notexture = image.load_pic(
        r, "***r_notexture***", shared.no_texture_pixels(), 8, 0, 8, 0, 8 * 8,
        shared.ImageType.WALL, 32)


def screenshot(r: "Gl3Renderer") -> None:
    width, height = r.vid.width, r.vid.height
    r.ri.write_screenshot(width, height, 3, gl_context.read_screenshot(width, height))
