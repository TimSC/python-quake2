"""gl1's draw buffer (Yamagi's gl1_buffer.c): vertices with the same
state (the same texture, mostly) are gathered into arrays and drawn in one
call, when the state changes or the arrays are full.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2024-2025 Jaime Moreira;
GPL version 2 or later.
"""

from enum import IntEnum
from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.gl1 import image, main
from quake2.engine import printing, shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer

MAX_VERTICES = 16384
MAX_INDICES = MAX_VERTICES * 4
MAX_TEXTURE_UNITS = 2
MAX_LIGHTMAPS = 128

# the members as plain ints for the per-surface checks: looking an enum's
# member up on its class costs more than the comparison
_TWO_D, _SINGLE_TEX, _MULTI_TEX, _ALPHA, _ALIAS, _FLASH, _SHADOW = range(7)

SHELLS = (shared.RF_SHELL_RED | shared.RF_SHELL_GREEN | shared.RF_SHELL_BLUE
          | shared.RF_SHELL_DOUBLE | shared.RF_SHELL_HALF_DAM)


class BufferType(IntEnum):
    """What is buffered, which decides how it is drawn."""

    TWO_D = 0  # 2D: two coordinates a vertex
    SINGLE_TEX = 1
    MULTI_TEX = 2  # with a lightmap in the second texture unit
    ALPHA = 3  # translucent surfaces
    ALIAS = 4  # models, with colours
    FLASH = 5  # coloured, untextured
    SHADOW = 6


class DrawBuffer:
    """The arrays and the state they are drawn with. The ``*_end`` numbers
    are where the next value goes in each array."""

    def __init__(self, r: "Gl1Renderer") -> None:
        self.r = r  # the renderer it draws for
        self.type = BufferType.SINGLE_TEX
        self.vertices = np.zeros(MAX_VERTICES * 3, dtype=np.float32)
        self.tex_coords = [np.zeros(MAX_VERTICES * 2, dtype=np.float32)
                           for _ in range(MAX_TEXTURE_UNITS)]
        self.colors = np.zeros(MAX_VERTICES * 4, dtype=np.uint8)
        self.indices = np.zeros(MAX_INDICES, dtype=np.uint16)
        self.vertex_end = self.tex_end = self.color_end = 0
        self.vertex_count = 0  # the vertices stored
        self.index_count = 0
        self.textures = [0, 0]  # the colour texture and the lightmap
        self.flags = 0  # the entity's
        self.alpha = 0.0
        self.lightmap_copy = 0  # which copy of the lightmaps (tile rendering)

    def reset(self) -> None:
        self.vertex_count = self.index_count = 0
        self.vertex_end = self.tex_end = self.color_end = 0

    # (the values are written one by one: faster than numpy slices of tuples)

    def add_vertex(self, x: float, y: float, z: float) -> None:
        vertices, end = self.vertices, self.vertex_end
        vertices[end] = x
        vertices[end + 1] = y
        vertices[end + 2] = z
        self.vertex_end = end + 3

    def add_tex_coord(self, s: float, t: float) -> None:
        coords, end = self.tex_coords[0], self.tex_end
        coords[end] = s
        coords[end + 1] = t
        self.tex_end = end + 2

    def add_multi_tex_coord(self, s: float, t: float, lightmap_s: float,
                            lightmap_t: float) -> None:
        coords, lightmap, end = self.tex_coords[0], self.tex_coords[1], self.tex_end
        coords[end] = s
        coords[end + 1] = t
        lightmap[end] = lightmap_s
        lightmap[end + 1] = lightmap_t
        self.tex_end = end + 2

    def add_color(self, r: int, g: int, b: int, a: int) -> None:
        """Through the gamma table; the alpha's low byte, as the C's GLubyte
        (an ex_poly explosion past frame 16 has a negative alpha: -15 is 241)."""
        gamma, colors, end = self.r.gamma_table, self.colors, self.color_end
        colors[end] = gamma[r]
        colors[end + 1] = gamma[g]
        colors[end + 2] = gamma[b]
        colors[end + 3] = a & 0xFF
        self.color_end = end + 4

    def update(self, type_: BufferType, color_texture: int, lightmap_texture: int,
               flags: int, alpha: float) -> None:
        """The state for what comes next; a change draws what is buffered first."""
        if (self.type != type_ or self.textures[0] != color_texture
            or (type_ == _MULTI_TEX and self.r.config.multitexture
                    and self.textures[1] != lightmap_texture)
            or ((type_ == _SINGLE_TEX or type_ == _ALIAS) and self.flags != flags)
            or (type_ == _ALPHA and self.alpha != alpha)):
            self.apply()
            self.type = type_
            self.textures[0] = color_texture
            self.textures[1] = lightmap_texture
            self.flags = flags
            self.alpha = alpha

    def apply(self) -> None:
        """Draws what is buffered, and empties the buffer."""
        if self.vertex_count == 0 or self.index_count == 0:
            return

        vertex_size = 3
        texture = True
        multi_tex = alpha = color = alias = texenv_set = False
        kind = self.type
        if kind == _TWO_D:
            vertex_size = 2
        elif kind == _MULTI_TEX:
            multi_tex = True
        elif kind == _ALPHA:
            alpha = True
        elif kind == _ALIAS:
            alias = color = True
        elif kind == _FLASH:
            color = True
            texture = False
        elif kind == _SHADOW:
            texture = False

        image.enable_multitexture(self.r, multi_tex)
        flags = self.flags
        if alias:
            texture = self._begin_alias(flags) and texture

        inverse_intensity = self.r.state.inverse_intensity
        if alpha:
            # the textures are scaled up for a better lighting range: scale back
            GL.glColor4f(inverse_intensity, inverse_intensity, inverse_intensity, self.alpha)
        elif flags & ref_shared.SURF_DRAWTURB:
            texenv_set = True
            # Warping surfaces have no lightmap, so Quake II darkened them with
            # the inverse intensity. With overbright bits (gl1_overbrightbits)
            # that would break the global state: 0 keeps the old look, 1 has
            # no overbright on the scene but warps lit right, 2 and 4 have it
            # on the scene but not on warps (they'd oversaturate).
            if self.r.cvars.gl1_overbrightbits.value:
                image.tex_env(self.r, GL.GL_COMBINE)
                GL.glTexEnvi(GL.GL_TEXTURE_ENV, GL.GL_RGB_SCALE, 1)
            else:
                image.tex_env(self.r, GL.GL_MODULATE)
                GL.glColor4f(inverse_intensity, inverse_intensity, inverse_intensity, 1.0)

        GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
        GL.glVertexPointer(vertex_size, GL.GL_FLOAT, 0, self.vertices)
        if texture:
            if multi_tex:
                # unit 1: the lightmap
                lightmap = self.r.state.lightmap_textures + self.textures[1]
                if self.r.config.tile_rendering:
                    lightmap += MAX_LIGHTMAPS * self.lightmap_copy  # this frame's copy
                image.mbind(self.r, GL.GL_TEXTURE1, lightmap)
                if self.r.cvars.gl1_overbrightbits.value:
                    image.tex_env(self.r, GL.GL_COMBINE)
                    GL.glTexEnvi(GL.GL_TEXTURE_ENV, GL.GL_RGB_SCALE,
                                 int(self.r.cvars.gl1_overbrightbits.value))
                GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
                GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, self.tex_coords[1])
                # unit 0: the colour texture
                image.mbind(self.r, GL.GL_TEXTURE0, self.textures[0])
            else:
                image.bind(self.r, self.textures[0])
            GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
            GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, self.tex_coords[0])
        if color:
            GL.glEnableClientState(GL.GL_COLOR_ARRAY)
            GL.glColorPointer(4, GL.GL_UNSIGNED_BYTE, 0, self.colors)

        GL.glDrawElements(GL.GL_TRIANGLES, self.index_count, GL.GL_UNSIGNED_SHORT, self.indices)

        # and the state back as it was
        if color:
            GL.glDisableClientState(GL.GL_COLOR_ARRAY)
        if texture:
            GL.glDisableClientState(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
        if texenv_set:
            image.tex_env(self.r, GL.GL_REPLACE)
        if alias:
            self._end_alias(flags)
        self.reset()

    def _begin_alias(self, flags: int) -> bool:
        """The models' state; whether they are textured (shells aren't)."""
        if flags & shared.RF_DEPTHHACK:
            # the view's weapon in a shorter depth range, not to poke into walls
            near, far = self.r.view.depth_min, self.r.view.depth_max
            GL.glDepthRange(near, near + 0.3 * (far - near))
        if flags & shared.RF_WEAPONMODEL:
            GL.glMatrixMode(GL.GL_PROJECTION)
            GL.glPushMatrix()
            GL.glLoadIdentity()
            if self.r.cvars.hand.value == 1.0:
                GL.glScalef(-1, 1, 1)
            gun_fov = self.r.cvars.r_gunfov.value
            main.set_perspective(self.r, self.r.view.refdef.fov_y if gun_fov < 0 else gun_fov)
            GL.glMatrixMode(GL.GL_MODELVIEW)
            if self.r.cvars.hand.value == 1.0:
                GL.glCullFace(GL.GL_BACK)
        GL.glShadeModel(GL.GL_SMOOTH)
        image.tex_env(self.r, GL.GL_MODULATE)
        if flags & shared.RF_TRANSLUCENT:
            GL.glEnable(GL.GL_BLEND)
        if flags & SHELLS:
            GL.glDisable(GL.GL_TEXTURE_2D)
            return False
        return True

    def _end_alias(self, flags: int) -> None:
        if flags & SHELLS:
            GL.glEnable(GL.GL_TEXTURE_2D)
        if flags & shared.RF_TRANSLUCENT:
            GL.glDisable(GL.GL_BLEND)
        image.tex_env(self.r, GL.GL_REPLACE)
        GL.glShadeModel(GL.GL_FLAT)
        if flags & shared.RF_WEAPONMODEL:
            GL.glMatrixMode(GL.GL_PROJECTION)
            GL.glPopMatrix()
            GL.glMatrixMode(GL.GL_MODELVIEW)
            if self.r.cvars.hand.value == 1.0:
                GL.glCullFace(GL.GL_FRONT)
        if flags & shared.RF_DEPTHHACK:
            GL.glDepthRange(self.r.view.depth_min, self.r.view.depth_max)

    def add_2d_quad(self, left: float, top: float, right: float, bottom: float, tex_left: float,
                    tex_top: float, tex_right: float, tex_bottom: float) -> None:
        """A 2D rectangle, as two triangles of a fan."""
        if self.index_count > MAX_INDICES - 7 or self.vertex_count > MAX_VERTICES - 5:
            self.apply()
        first, at = self.vertex_count, self.index_count
        self.indices[at:at + 6] = (first, first + 1, first + 2, first, first + 2, first + 3)
        self.index_count = at + 6
        end = self.vertex_end
        # top left, top right, bottom right, bottom left
        self.vertices[end:end + 8] = (left, top, right, top, right, bottom, left, bottom)
        end = self.tex_end
        self.tex_coords[0][end:end + 8] = (tex_left, tex_top, tex_right, tex_top, tex_right,
                                           tex_bottom, tex_left, tex_bottom)
        self.vertex_count += 4
        self.vertex_end += 8
        self.tex_end += 8

    def set_indices(self, primitive: int, count: int) -> None:
        """The triangles of the next count vertices, a GL_TRIANGLE_FAN or
        GL_TRIANGLE_STRIP; the vertices must be added after."""
        if (self.vertex_count + count >= MAX_VERTICES
            or self.index_count + (count - 2) * 3 >= MAX_INDICES):
            self.apply()
        first, at, indices = self.vertex_count, self.index_count, self.indices
        if primitive == GL.GL_TRIANGLE_FAN:
            for i in range(count - 2):
                indices[at] = first
                indices[at + 1] = first + i + 1
                indices[at + 2] = first + i + 2
                at += 3
        elif primitive == GL.GL_TRIANGLE_STRIP:
            for i in range(count - 2):
                if i % 2 == 0:
                    indices[at] = first + i
                    indices[at + 1] = first + i + 1
                    indices[at + 2] = first + i + 2
                else:  # every other one backwards
                    indices[at] = first + i + 2
                    indices[at + 1] = first + i + 1
                    indices[at + 2] = first + i
                at += 3
        else:
            printing.dprintf(f"{__name__}: no such primitive {primitive}\n")
            return
        self.index_count = at
        self.vertex_count += count

    def set_triangle_indices(self, triangles: np.ndarray, count: int) -> bool:
        """set_indices for all of an alias model's fans and strips at once:
        triangles are their indices, numbered from the model's first vertex.
        The buffer is drawn first if the model doesn't fit (rather than between
        two fans, which gives the same pixels). False, storing nothing, if it
        wouldn't fit an empty buffer either; count vertices must be added after."""
        if (self.vertex_count + count >= MAX_VERTICES
            or self.index_count + len(triangles) >= MAX_INDICES):
            if count >= MAX_VERTICES or len(triangles) >= MAX_INDICES:
                return False
            self.apply()
        at = self.index_count
        self.indices[at:at + len(triangles)] = triangles + self.vertex_count
        self.index_count = at + len(triangles)
        self.vertex_count += count
        return True


