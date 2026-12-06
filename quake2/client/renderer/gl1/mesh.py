"""gl1's alias models (Yamagi's gl1_mesh.c): the model between two frames,
lit per vertex, through the draw buffer, and its shadow.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from q2data import md2 as q2md2
from quake2.client.renderer import mesh
from quake2.client.renderer.gl1 import buffer as gl1_buffer
from quake2.client.renderer.gl1 import entities
from quake2.client.renderer.gl1.state import StereoMode
from quake2.shared import vectors
from quake2.shared.effects import RF_NOSHADOW, RF_TRANSLUCENT, RF_WEAPONMODEL
from quake2.shared.vectors import PITCH

if TYPE_CHECKING:
    pass

# the vertices between the frames (xyz and one more, the C's vec4_t)
# (scratch, shared by every model: one buffer, not one per model a frame)
_lerped = np.zeros((q2md2.MAX_VERTS, 4), dtype=np.float32)


def fan_strip_triangles(counts: list[int]) -> np.ndarray:
    """The triangles set_indices makes for each fan (count < 0) and strip
    (count > 0) of a model, numbered from its first vertex."""
    triangles = []
    first = 0
    for count in counts:
        if count < 0:
            count = -count
            for i in range(count - 2):
                triangles.extend((first, first + i + 1, first + i + 2))
        else:
            for i in range(count - 2):
                if i % 2 == 0:
                    triangles.extend((first + i, first + i + 1, first + i + 2))
                else:  # every other one backwards
                    triangles.extend((first + i + 2, first + i + 1, first + i))
        first += count
    return np.array(triangles, dtype=np.uint16)


def _draw_box(box: np.ndarray) -> None:
    """gl_showbbox: the culling box's outline."""
    GL.glDisable(GL.GL_CULL_FACE)
    GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
    GL.glVertexPointer(3, GL.GL_FLOAT, 0, np.ascontiguousarray(box, dtype=np.float32))
    GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 8)
    GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
    GL.glEnable(GL.GL_TEXTURE_2D)
    GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
    GL.glEnable(GL.GL_CULL_FACE)


class MeshDrawing:
    """The renderer's methods: Drawing the alias models and their shadows."""

    def _vertex_colors(self, rgb: np.ndarray) -> np.ndarray:
        """Light levels (0 to 255) through minlight, if set, and the gamma table."""
        if self.state.minlight_set:
            rgb = np.frombuffer(self.minlight, dtype=np.uint8)[rgb]
        return np.frombuffer(self.gamma_table, dtype=np.uint8)[rgb]

    def _buffer_model(self, entity: Any, header: Any, verts: np.ndarray, light: np.ndarray,
                      dots: np.ndarray, alpha: float) -> bool:
        """All the model's fans and strips into the draw buffer at once: the
        vertices, texture coordinates and colours the C's loop stores, in its
        order (the colours in float32, the C's float). False if the model doesn't
        fit the buffer (nothing is stored: the loop draws it)."""
        if header.glcmds_tris is None:
            header.glcmds_tris = fan_strip_triangles(header.glcmds_counts)
        xyz = header.glcmds_xyz  # each vertex's index_xyz
        count = len(xyz)
        buffer = self.buffer
        if not buffer.set_triangle_indices(header.glcmds_tris, count):
            return False

        end = buffer.vertex_end
        buffer.vertices[end:end + count * 3] = _lerped[xyz, :3].ravel()
        buffer.vertex_end = end + count * 3
        if entity.flags & mesh.COLOR_SHELLS:
            # one colour for every vertex
            rgb = np.array([vectors.clamp(int(light[i] * 255), 0, 255) for i in range(3)],
                           dtype=np.intp)
        else:
            end = buffer.tex_end
            buffer.tex_coords[0][end:end + count * 2] = header.glcmds_st.ravel()
            buffer.tex_end = end + count * 2
            level = dots[verts[xyz, 3]]  # the normals' light
            rgb = (level[:, None] * light * 255).astype(np.intp)
            np.clip(rgb, 0, 255, out=rgb)

        end = buffer.color_end
        colors = buffer.colors[end:end + count * 4].reshape((count, 4))
        colors[:, :3] = self._vertex_colors(rgb)
        colors[:, 3] = int(alpha * 255) & 0xFF
        buffer.color_end = end + count * 4
        return True

    def _buffer_fans(self, entity: Any, header: Any, verts: np.ndarray, light: np.ndarray,
                     dots: np.ndarray, alpha: float) -> None:
        """The model a fan or strip at a time, as the C (for a model too big for
        the buffer at once)."""
        buffer = self.buffer
        lerped = _lerped.tolist()  # Python floats: numpy scalars per vertex are slow
        normals = verts[:, 3].tolist()
        dots_list = dots.tolist()
        light_list = light.tolist()
        minlight = self.minlight if self.state.minlight_set else None
        color_only = entity.flags & mesh.COLOR_SHELLS
        order = header.glcmds
        o = 0
        while count := order[o]:
            o += 1
            if count < 0:
                count = -count
                buffer.set_indices(GL.GL_TRIANGLE_FAN, count)
            else:
                buffer.set_indices(GL.GL_TRIANGLE_STRIP, count)
            for _ in range(count):
                s, t, index_xyz = order[o], order[o + 1], order[o + 2]
                o += 3
                buffer.add_vertex(*lerped[index_xyz][:3])
                if color_only:
                    rgb = [vectors.clamp(int(light_list[i] * 255), 0, 255) for i in range(3)]
                else:
                    buffer.add_tex_coord(s, t)
                    level = dots_list[normals[index_xyz]]
                    rgb = [vectors.clamp(int(level * light_list[i] * 255), 0, 255)
                           for i in range(3)]
                if minlight is not None:
                    rgb = [minlight[c] for c in rgb]
                buffer.add_color(rgb[0], rgb[1], rgb[2], int(alpha * 255))

    def _draw_frame_lerp(self, entity: Any, header: Any, backlerp: float,
                         light: np.ndarray,
                         dots: np.ndarray) -> None:
        """The model between its old frame and its frame."""
        frame = header.frames[entity.frame]
        oldframe = header.frames[entity.oldframe]
        alpha = entity.alpha if entity.flags & RF_TRANSLUCENT else 1.0
        move, front, back = mesh.frame_lerp(entity, frame, oldframe, backlerp)
        mesh.lerp_vertices(bool(entity.flags & mesh.SHELLS), header.num_xyz, frame, oldframe,
                           _lerped, move, front, back)
        if not self._buffer_model(entity, header, frame.verts, light, dots, alpha):
            self._buffer_fans(entity, header, frame.verts, light, dots, alpha)

    def _draw_shadow(self, entity: Any, header: Any, vector: np.ndarray) -> None:
        """The model flattened onto the floor below it (where the light point
        found it), along vector."""
        # no stencil test in the interleaved stereo modes
        stencil = (self.state.stencil and self.cvars.gl1_stencilshadow.value
                   and (self.state.stereo_mode < StereoMode.ROW_INTERLEAVED
                        or self.state.stereo_mode > StereoMode.PIXEL_INTERLEAVED))
        lheight = entity.origin[2] - self.lighting.spot[2]
        height = -lheight + 0.1
        buffer = self.buffer
        buffer.update(gl1_buffer.BufferType.SHADOW, 0, 0, 0, 1)
        if stencil:
            GL.glEnable(GL.GL_STENCIL_TEST)
            GL.glStencilFunc(GL.GL_EQUAL, 1, 2)
            GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_INCR)

        lerped = _lerped.tolist()
        order = header.glcmds
        o = 0
        point = [0.0, 0.0, 0.0]
        while count := order[o]:
            o += 1
            if count < 0:
                count = -count
                buffer.set_indices(GL.GL_TRIANGLE_FAN, count)
            else:
                buffer.set_indices(GL.GL_TRIANGLE_STRIP, count)
            for _ in range(count):
                point[:] = lerped[order[o + 2]][:3]
                point[0] -= vector[0] * (point[2] + lheight)
                point[1] -= vector[1] * (point[2] + lheight)
                point[2] = height
                buffer.add_vertex(point[0], point[1], point[2])
                o += 3
        buffer.apply()
        if stencil:
            GL.glDisable(GL.GL_STENCIL_TEST)

    def draw_alias_model(self, entity: Any, model: Any) -> None:
        box = np.zeros((8, 3), dtype=np.float32)
        weapon = entity.flags & RF_WEAPONMODEL
        if not weapon:
            culled, box = mesh.cull_alias_model(model, entity, self.view.frustum)
            if culled:
                return
        elif self.cvars.hand.value == 2:
            return
        header = model.extra_data

        light = mesh.shade_light(entity, self.light_point, self.view.refdef,
                                 self.cvars.r_lightlevel, self.cvars.gl1_overbrightbits.value)
        dots = mesh.shade_dots(entity)
        vector = mesh.shade_vector(entity)
        self.view.alias_polys += header.num_tris

        GL.glPushMatrix()
        entity.angles[PITCH] = -entity.angles[PITCH]
        entities.rotate_for_entity(entity)
        entity.angles[PITCH] = -entity.angles[PITCH]

        skin = mesh.select_skin(entity, model, self.notexture)
        mesh.check_frames(entity, model)
        if not self.cvars.r_lerpmodels.value:
            entity.backlerp = 0
        buffer = self.buffer
        buffer.update(gl1_buffer.BufferType.ALIAS, skin.texnum, 0, entity.flags, 1)
        self._draw_frame_lerp(entity, header, entity.backlerp, light, dots)
        buffer.apply()
        self.tex_env(GL.GL_REPLACE)
        GL.glShadeModel(GL.GL_FLAT)
        GL.glPopMatrix()

        if self.cvars.gl_showbbox.value:
            _draw_box(box)

        if self.cvars.r_shadows.value and not entity.flags & (
                RF_TRANSLUCENT | RF_WEAPONMODEL | RF_NOSHADOW):
            GL.glPushMatrix()
            # not turned on the other axes
            GL.glTranslatef(entity.origin[0], entity.origin[1], entity.origin[2])
            GL.glRotatef(entity.angles[1], 0, 0, 1)
            GL.glDisable(GL.GL_TEXTURE_2D)
            GL.glEnable(GL.GL_BLEND)
            GL.glColor4f(0, 0, 0, 0.5)
            self._draw_shadow(entity, header, vector)
            GL.glEnable(GL.GL_TEXTURE_2D)
            GL.glDisable(GL.GL_BLEND)
            GL.glPopMatrix()
        GL.glColor4f(1, 1, 1, 1)
