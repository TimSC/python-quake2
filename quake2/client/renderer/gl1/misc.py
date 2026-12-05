"""gl1's odds and ends (Yamagi's gl1_misc.c): its own textures, the
screenshot, the GL strings and the GL state it starts each context with.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import gl_context, shared
from quake2.client.renderer.gl1 import image, qgl
from quake2.engine import printing

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer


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


def init_particle_texture(r: "Gl1Renderer") -> None:
    """The particles' texture and the one for missing textures."""
    table = _SQUARE if r.cvars.gl1_particle_square.value else _DOT
    r.particle_texture = image.load_pic(
        r, "***particle***", bytearray(shared.particle_pixels(table, 85)), 16, 0, 16, 0,
        16 * 16, shared.ImageType.SPRITE, 32)
    r.notexture = image.load_pic(
        r, "***r_notexture***", bytearray(shared.no_texture_pixels()), 8, 0, 8, 0, 8 * 8,
        shared.ImageType.WALL, 32)


def screenshot(r: "Gl1Renderer") -> None:
    width, height = r.vid.width, r.vid.height
    r.ri.write_screenshot(width, height, 3,
                          bytearray(gl_context.read_screenshot(width, height)))


def print_strings(r: "Gl1Renderer", show_extensions: bool) -> None:
    """The GL strings (gl1_strings); the extensions only with show_extensions,
    else to the developer."""
    config = r.config
    print_extensions = printing.printf if show_extensions else printing.dprintf
    printing.printf(f"GL_VENDOR: {config.vendor_string}\n")
    printing.printf(f"GL_RENDERER: {config.renderer_string}\n")
    printing.printf(f"GL_VERSION: {config.version_string}\n")
    print_extensions(f"GL_EXTENSIONS: {config.extensions_string}")
    print_extensions("\n")
    printing.printf(f"GL_EXTENSIONS number: {config.num_extensions}\n")


def set_default_state(r: "Gl1Renderer") -> None:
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

    image.texture_mode(r, r.cvars.gl_texturemode.string)
    image.texture_alpha_mode(r, r.cvars.gl1_texturealphamode.string)
    image.texture_solid_mode(r, r.cvars.gl1_texturesolidmode.string)

    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_min)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_REPEAT)

    GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
    image.tex_env(r, GL.GL_REPLACE)

    if r.config.point_parameters:
        point = r.extensions
        point.point_parameterf(qgl.GL_POINT_SIZE_MIN, r.cvars.gl1_particle_min_size.value)
        point.point_parameterf(qgl.GL_POINT_SIZE_MAX, r.cvars.gl1_particle_max_size.value)
        point.point_parameterfv(qgl.GL_POINT_DISTANCE_ATTENUATION, [
            r.cvars.gl1_particle_att_a.value, r.cvars.gl1_particle_att_b.value,
            r.cvars.gl1_particle_att_c.value])
        # some drivers (Mesa's i915) have no GL_POINT_SMOOTH; square points
        # are fine for Quake II
        if r.cvars.gl1_particle_square.value:
            GL.glDisable(GL.GL_POINT_SMOOTH)
        else:
            GL.glEnable(GL.GL_POINT_SMOOTH)

    if r.config.paletted_texture:
        GL.glEnable(qgl.GL_SHARED_TEXTURE_PALETTE_EXT)
        # the palette as the C's packed unsigneds
        image.set_texture_palette(r, [c[0] | (c[1] << 8) | (c[2] << 16) | (c[3] << 24)
                                      for c in r.palette])

    if r.cvars.r_msaa_samples.value:
        GL.glEnable(qgl.GL_MULTISAMPLE)
        GL.glHint(qgl.GL_MULTISAMPLE_FILTER_HINT_NV, GL.GL_NICEST)
