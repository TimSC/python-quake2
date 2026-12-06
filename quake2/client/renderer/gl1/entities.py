"""The gl1 renderer's entities (from Yamagi's gl1_main.c): the models'
transforms, sprites, the null model, beams and the particles.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.gl1 import state as gl1_state
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import vectors
from quake2.shared.effects import RF_BEAM, RF_FULLBRIGHT, RF_TRANSLUCENT

if TYPE_CHECKING:
    pass


def rotate_for_entity(entity: Any) -> None:
    """The modelview matrix moved to the entity and turned by its angles."""
    GL.glTranslatef(entity.origin[0], entity.origin[1], entity.origin[2])
    GL.glRotatef(entity.angles[1], 0, 0, 1)
    GL.glRotatef(-entity.angles[0], 0, 1, 0)
    GL.glRotatef(-entity.angles[2], 1, 0, 0)


def draw_arrays(mode: int, count: int, vertices: np.ndarray, size: int = 3,
                vertex_type: int = GL.GL_FLOAT, tex_coords: np.ndarray | None = None,
                colors: np.ndarray | None = None) -> None:
    """Draws from client-side arrays, enabled only for the draw."""
    arrays = [GL.GL_VERTEX_ARRAY]
    GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
    GL.glVertexPointer(size, vertex_type, 0, vertices)
    if tex_coords is not None:
        arrays.append(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, tex_coords)
    if colors is not None:
        arrays.append(GL.GL_COLOR_ARRAY)
        GL.glEnableClientState(GL.GL_COLOR_ARRAY)
        GL.glColorPointer(4, GL.GL_UNSIGNED_BYTE, 0, colors)
    GL.glDrawArrays(mode, 0, count)
    for array in arrays:
        GL.glDisableClientState(array)


_SPRITE_TEX_COORDS = np.array([0, 1, 0, 0, 1, 0, 1, 1], dtype=np.float32)


# the null model: a double pyramid, as two fans
_NULL_RING = [(16 * math.cos(i * math.pi / 2), 16 * math.sin(i * math.pi / 2), 0)
              for i in range(5)]
_NULL_BELOW = np.array([(0, 0, -16), *_NULL_RING], dtype=np.float32)
_NULL_ABOVE = np.array([(0, 0, 16), *reversed(_NULL_RING)], dtype=np.float32)


_PARTICLE_TEX_COORDS = np.array([0.0625, 0.0625, 1.0625, 0.0625, 0.0625, 1.0625],
                                dtype=np.float32)


class EntityDrawing:
    """The renderer's methods: Drawing the entities: beams, sprites, null models and the entity
    list."""

    def draw_sprite_model(self, entity: Any, sprite_model: Any) -> None:
        """A sprite: its frame's quad, facing the view (never culled: it's one
        polygon without a surface cache)."""
        self.enable_multitexture(False)
        sprite = sprite_model.extra_data
        entity.frame %= sprite.num_frames
        frame = sprite.frames[entity.frame]
        up, right = self.view.up, self.view.right

        alpha = entity.alpha if entity.flags & RF_TRANSLUCENT else 1.0
        if alpha != 1.0:
            GL.glEnable(GL.GL_BLEND)
        GL.glColor4f(1, 1, 1, alpha)
        skin = sprite_model.skins[entity.frame] or self.notexture
        self.bind(skin.texnum)
        self.tex_env(GL.GL_MODULATE)
        if alpha == 1.0:
            GL.glEnable(GL.GL_ALPHA_TEST)
        else:
            GL.glDisable(GL.GL_ALPHA_TEST)

        points = np.zeros((4, 3), dtype=np.float32)
        corners = ((-frame.origin_y, -frame.origin_x),
                   (frame.height - frame.origin_y, -frame.origin_x),
                   (frame.height - frame.origin_y, frame.width - frame.origin_x),
                   (-frame.origin_y, frame.width - frame.origin_x))
        for point, (along_up, along_right) in zip(points, corners, strict=True):
            vectors.vector_ma(entity.origin, along_up, up, point)
            vectors.vector_ma(point, along_right, right, point)
        draw_arrays(GL.GL_TRIANGLE_FAN, 4, points, tex_coords=_SPRITE_TEX_COORDS)

        GL.glDisable(GL.GL_ALPHA_TEST)
        self.tex_env(GL.GL_REPLACE)
        if alpha != 1.0:
            GL.glDisable(GL.GL_BLEND)
        GL.glColor4f(1, 1, 1, 1)

    def draw_null_model(self, entity: Any) -> None:
        """An entity without a model: a small double pyramid in its light."""
        light = gl1_state.vector()
        if entity.flags & RF_FULLBRIGHT:
            light[:] = 1.0
        else:
            light[:] = self.light_point(entity, entity.origin)
        self.enable_multitexture(False)
        GL.glPushMatrix()
        rotate_for_entity(entity)
        GL.glDisable(GL.GL_TEXTURE_2D)
        GL.glColor4f(light[0], light[1], light[2], 1)
        draw_arrays(GL.GL_TRIANGLE_FAN, 6, _NULL_BELOW)
        draw_arrays(GL.GL_TRIANGLE_FAN, 6, _NULL_ABOVE)
        GL.glColor4f(1, 1, 1, 1)
        GL.glPopMatrix()
        GL.glEnable(GL.GL_TEXTURE_2D)

    def _draw_entity(self, entity: Any) -> None:
        if entity.flags & RF_BEAM:
            self.draw_beam(entity)
            return
        entity_model = entity.model
        if entity_model is None:
            self.draw_null_model(entity)
        elif entity_model.type == ref_shared.ModelType.ALIAS:
            self.draw_alias_model(entity, entity_model)
        elif entity_model.type == ref_shared.ModelType.BRUSH:
            self.draw_brush_model(entity, entity_model)
        elif entity_model.type == ref_shared.ModelType.SPRITE:
            self.draw_sprite_model(entity, entity_model)
        else:
            printing.error(ERR_DROP, "Bad modeltype")

    def draw_entities(self) -> None:
        """The solid entities, then the translucent ones (unsorted)."""
        if not self.cvars.r_drawentities.value:
            return
        entities = self.view.refdef.entities[:self.view.refdef.num_entities]
        for entity in entities:
            if not entity.flags & RF_TRANSLUCENT:
                self._draw_entity(entity)
        GL.glDepthMask(GL.GL_FALSE)
        for entity in entities:
            if entity.flags & RF_TRANSLUCENT:
                self._draw_entity(entity)
        GL.glDepthMask(GL.GL_TRUE)
        self.enable_multitexture(False)

    def _particle_arrays(self, count: int, particles: Any,
                         color_table: Any) -> tuple[np.ndarray, np.ndarray]:
        """The particles' origins, and their colours (through the gamma table,
        with their alpha) as bytes."""
        origins = np.array([particles[i].origin for i in range(count)],
                           dtype=np.float32).reshape(count, 3)
        table = np.array(color_table, dtype=np.uint8)  # (r, g, b, a) each
        gamma = np.frombuffer(bytes(self.gamma_table), dtype=np.uint8)
        colors = np.empty((count, 4), dtype=np.uint8)
        indices = np.array([particles[i].color & 0xFF for i in range(count)], dtype=np.intp)
        colors[:, :3] = gamma[table[indices, :3]]
        colors[:, 3] = np.array([particles[i].alpha * 255 for i in range(count)],
                                dtype=np.float32).astype(np.uint8)
        return origins, colors

    def draw_particle_triangles(self, count: int, particles: Any,
                                color_table: Any) -> None:
        """The particles as small textured triangles facing the view (without
        point parameters, or in a split stereo mode)."""
        self.bind(self.particle_texture.texnum)
        GL.glDepthMask(GL.GL_FALSE)  # no z buffering
        GL.glEnable(GL.GL_BLEND)
        self.tex_env(GL.GL_MODULATE)

        up = gl1_state.vector()
        right = gl1_state.vector()
        vectors.vector_scale(self.view.up, 1.5, up)
        vectors.vector_scale(self.view.right, 1.5, right)
        origins, colors = self._particle_arrays(count, particles, color_table)
        # scaled up with the distance, so they don't disappear
        scale = (origins - self.view.origin) @ self.view.forward
        scale = np.where(scale < 20, 1.0, 1 + scale * 0.004).astype(np.float32)
        vertices = np.empty((count, 3, 3), dtype=np.float32)
        vertices[:, 0] = origins
        vertices[:, 1] = origins + up[np.newaxis, :] * scale[:, np.newaxis]
        vertices[:, 2] = origins + right[np.newaxis, :] * scale[:, np.newaxis]
        draw_arrays(GL.GL_TRIANGLES, count * 3, vertices,
                    tex_coords=np.tile(_PARTICLE_TEX_COORDS, count),
                    colors=np.repeat(colors, 3, axis=0))

        GL.glDisable(GL.GL_BLEND)
        GL.glColor4f(1, 1, 1, 1)
        GL.glDepthMask(GL.GL_TRUE)
        self.tex_env(GL.GL_REPLACE)

    def draw_particles(self) -> None:
        """The particles: as points, with point parameters (sized by the
        window's height against 480), else as triangles."""
        refdef = self.view.refdef
        count = refdef.num_particles
        if count <= 0:
            return
        _, split_tb, split_lr = self.split_stereo()
        if not self.config.point_parameters or split_tb or split_lr:
            self.draw_particle_triangles(count, refdef.particles, self.palette)
            return
        GL.glDepthMask(GL.GL_FALSE)
        GL.glEnable(GL.GL_BLEND)
        GL.glDisable(GL.GL_TEXTURE_2D)
        GL.glPointSize(self.cvars.gl1_particle_size.value * refdef.height / 480.0)
        origins, colors = self._particle_arrays(count, refdef.particles, self.palette)
        draw_arrays(GL.GL_POINTS, count, origins, colors=colors)
        GL.glDisable(GL.GL_BLEND)
        GL.glColor4f(1, 1, 1, 1)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glEnable(GL.GL_TEXTURE_2D)

    def draw_beam(self, entity: Any) -> None:
        """A beam: a tube from the entity's origin to its old origin, as wide
        as its frame, in its skin's palette colour."""
        origin = np.array(entity.origin[:3], dtype=np.float32)
        direction = np.array(entity.oldorigin[:3], dtype=np.float32) - origin
        normalized = direction.copy()
        if vectors.vector_normalize(normalized) == 0:
            return
        perpendicular = gl1_state.vector()
        vectors.perpendicular_vector(perpendicular, normalized)
        vectors.vector_scale(perpendicular, entity.frame / 2, perpendicular)
        starts = np.zeros((gl1_state.BEAM_SEGMENTS, 3), dtype=np.float32)
        for i in range(gl1_state.BEAM_SEGMENTS):
            vectors.rotate_point_around_vector(starts[i], normalized, perpendicular,
                                               (360.0 / gl1_state.BEAM_SEGMENTS) * i)
            starts[i] += origin
        ends = starts + direction

        self.enable_multitexture(False)
        GL.glDisable(GL.GL_TEXTURE_2D)
        GL.glEnable(GL.GL_BLEND)
        GL.glDepthMask(GL.GL_FALSE)
        color = self.palette[entity.skinnum & 0xFF]
        gamma = self.gamma_table
        GL.glColor4ub(gamma[color[0]], gamma[color[1]], gamma[color[2]], int(entity.alpha * 255))

        following = (np.arange(gl1_state.BEAM_SEGMENTS) + 1) % gl1_state.BEAM_SEGMENTS
        vertices = np.stack((starts, ends, starts[following], ends[following]), axis=1)
        draw_arrays(GL.GL_TRIANGLE_STRIP, gl1_state.BEAM_SEGMENTS * 4, vertices.ravel())

        GL.glEnable(GL.GL_TEXTURE_2D)
        GL.glDisable(GL.GL_BLEND)
        GL.glDepthMask(GL.GL_TRUE)
