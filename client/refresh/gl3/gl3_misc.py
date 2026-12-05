"""gl3's odds and ends (Yamagi's gl3_misc.c): its own textures, the
screenshot and the GL state it starts each context with.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np
import OpenGL.GL as GL

from client.refresh import gl_context, ref_shared
from client.refresh.gl3 import gl3_image, gl3_main

# the particles' alpha (0 or 1): a small round dot
_DOT = np.zeros((8, 8), dtype=np.uint8)
_DOT[1:5, 1:5] = [[0, 1, 1, 0],
                  [1, 1, 1, 1],
                  [1, 1, 1, 1],
                  [0, 1, 1, 0]]

notexture: Any = None  # drawn for missing textures
particle_texture: Any = None


def set_default_state() -> None:
    # GLES has GL_MULTISAMPLE only with an extension, but it is on if the
    # context was made with it
    GL.glDisable(GL.GL_MULTISAMPLE)
    GL.glCullFace(GL.GL_FRONT)

    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glDisable(GL.GL_CULL_FACE)
    GL.glDisable(GL.GL_BLEND)

    GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)  # GLES's only mode

    gl3_image.texture_mode(gl3_main.cvars.gl_texturemode.string)

    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, gl3_image.gl_filter_min)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, gl3_image.gl_filter_max)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)

    GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

    if gl3_main.cvars.r_msaa_samples.value:
        GL.glEnable(GL.GL_MULTISAMPLE)


def init_particle_texture() -> None:
    """The particles' texture and the one for missing textures."""
    global notexture, particle_texture

    particle_texture = gl3_image.load_pic(
        "***particle***", ref_shared.particle_pixels(_DOT, 255), 8, 0, 8, 0, 8 * 8,
        ref_shared.ImageType.SPRITE, 32)
    notexture = gl3_image.load_pic(
        "***r_notexture***", ref_shared.no_texture_pixels(), 8, 0, 8, 0, 8 * 8,
        ref_shared.ImageType.WALL, 32)


def screenshot() -> None:
    width, height = gl3_main.vid.width, gl3_main.vid.height
    gl3_main.ri.Vid_WriteScreenshot(width, height, 3, gl_context.read_screenshot(width, height))
