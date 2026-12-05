"""The gl1 renderer's stereo modes (from Yamagi's gl1_main.c): the
anaglyph colours, the interleaving stencil and the split views.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer.gl1 import (
    entities,
    main,
)

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer


def split_stereo(r: "Gl1Renderer") -> tuple[bool, bool, bool]:
    """(drawing the left eye, split top and bottom, split left and right)."""
    separation = r.state.camera_separation
    return (separation < 0,
            bool(r.state.stereo_mode == main.StereoMode.SPLIT_VERTICAL and separation),
            bool(r.state.stereo_mode == main.StereoMode.SPLIT_HORIZONTAL and separation))


# the anaglyph colours' letters; a letter's colour (bits: red 4, green 2,
# blue 1) is its count from the end of the list (the C's switch falls
# through the cases below the one it enters)
_ANAGLYPH_LETTERS = "BGCRMY"


def _anaglyph_colors(names: str) -> list[int]:
    """The two eyes' colour bits, right eye first (render_view indexes them
    by whether it draws the left eye), with the bits neither has given to
    both."""
    colors = [0x4, 0x3]
    if len(names) == 2:
        for eye in range(2):
            letter = names[eye].upper()
            if letter in _ANAGLYPH_LETTERS:
                colors[eye] = 6 - _ANAGLYPH_LETTERS.index(letter)
        missing = ~(colors[0] | colors[1]) & 0x3
        colors = [color | missing for color in colors]
    return colors


def _interleave_stencil(r: "Gl1Renderer", left_eye: bool) -> None:
    """The stencil marks every other row, column or both, and the eye draws
    only where its parity is."""
    flip_eyes = True
    client_x = client_y = 0  # the window's client area's offset
    main.set_gl_2d(r)
    GL.glEnable(GL.GL_STENCIL_TEST)
    GL.glStencilMask(1)
    GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE)
    GL.glStencilOp(GL.GL_REPLACE, GL.GL_KEEP, GL.GL_KEEP)
    GL.glStencilFunc(GL.GL_NEVER, 0, 1)
    width, height = r.vid.width, r.vid.height
    screen = np.array([0, 0, width, 0, width, height, 0, height], dtype=np.int16)
    entities.draw_arrays(GL.GL_TRIANGLE_FAN, 4, screen, size=2, vertex_type=GL.GL_SHORT)
    GL.glStencilOp(GL.GL_INVERT, GL.GL_KEEP, GL.GL_KEEP)
    GL.glStencilFunc(GL.GL_NEVER, 1, 1)

    lines = r.buffer
    vertices = lines.vertices
    mode = r.state.stereo_mode
    if mode in (main.StereoMode.ROW_INTERLEAVED, main.StereoMode.PIXEL_INTERLEAVED):
        for y in range(0, height + 1, 2):
            end = lines.vertex_end
            vertices[end:end + 4] = (0, y - 0.5, width, y - 0.5)
            lines.vertex_end += 4
        flip_eyes ^= bool(client_y & 1)
    if mode in (main.StereoMode.COLUMN_INTERLEAVED, main.StereoMode.PIXEL_INTERLEAVED):
        for x in range(0, width + 1, 2):
            end = lines.vertex_end
            vertices[end:end + 4] = (x - 0.5, 0, x - 0.5, height)
            lines.vertex_end += 4
        flip_eyes ^= bool(client_x & 1)
    entities.draw_arrays(GL.GL_LINES, lines.vertex_end // 2, vertices, size=2)
    lines.vertex_end = 0

    GL.glStencilMask(0)
    GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
    GL.glStencilFunc(GL.GL_EQUAL, int(left_eye) ^ int(flip_eyes), 1)
    GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_KEEP)


def begin_stereo_eye(r: "Gl1Renderer") -> None:
    """The anaglyph eye's colours, or the interleaved eye's stencil."""
    if r.state.stereo_mode == main.StereoMode.NONE or not r.state.camera_separation:
        return
    left_eye = r.state.camera_separation < 0
    if r.state.stereo_mode == main.StereoMode.ANAGLYPH:
        color = _anaglyph_colors(r.cvars.gl1_stereo_anaglyph_colors.string)[left_eye]
        GL.glColorMask(bool(color & 0x4), bool(color & 0x2), bool(color & 0x1), GL.GL_TRUE)
    elif r.state.stereo_mode in main.INTERLEAVED:
        _interleave_stencil(r, left_eye)


def end_stereo_eye(r: "Gl1Renderer") -> None:
    if r.state.stereo_mode == main.StereoMode.ANAGLYPH:
        GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
    elif r.state.stereo_mode in main.INTERLEAVED:
        GL.glDisable(GL.GL_STENCIL_TEST)
