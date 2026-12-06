"""The gl3 renderer's entities (from Yamagi's gl3_main.c): the models'
matrices, sprites, the null model, beams and the particles.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.gl3 import batching, hmm
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3.state import DrawCommand, DrawFlag
from quake2.client.scene import Entity
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import vectors
from quake2.shared.effects import RF_BEAM, RF_FULLBRIGHT, RF_TRANSLUCENT

if TYPE_CHECKING:
    pass


def rotation_zyx(around_z: float, around_y: float, around_x: float) -> np.ndarray:
    """Yaw, pitch and roll: R_z * R_y * R_x, in degrees (the names as
    http://planning.cs.uiuc.edu/node102.html)."""
    alpha = hmm.to_radians(around_z)
    beta = hmm.to_radians(around_y)
    gamma = hmm.to_radians(around_x)
    sin_a, cos_a = math.sin(alpha), math.cos(alpha)
    sin_b, cos_b = math.sin(beta), math.cos(beta)
    sin_g, cos_g = math.sin(gamma), math.cos(gamma)
    return np.array([  # by columns
        [cos_a * cos_b, sin_a * cos_b, -sin_b, 0],
        [cos_a * sin_b * sin_g - sin_a * cos_g, sin_a * sin_b * sin_g + cos_a * cos_g,
         cos_b * sin_g, 0],
        [cos_a * sin_b * cos_g + sin_a * sin_g, sin_a * sin_b * cos_g - cos_a * sin_g,
         cos_b * cos_g, 0],
        [0, 0, 0, 1],
    ], dtype=np.float32)


def rotation_xyz(around_x: float, around_y: float, around_z: float) -> np.ndarray:
    """R_x * R_y * R_z, in degrees."""
    alpha = hmm.to_radians(around_x)
    beta = hmm.to_radians(around_y)
    gamma = hmm.to_radians(around_z)
    sin_a, cos_a = math.sin(alpha), math.cos(alpha)
    sin_b, cos_b = math.sin(beta), math.cos(beta)
    sin_g, cos_g = math.sin(gamma), math.cos(gamma)
    return np.array([  # by columns
        [cos_b * cos_g, sin_a * sin_b * cos_g + cos_a * sin_g,
         -cos_a * sin_b * cos_g + sin_a * sin_g, 0],
        [-cos_b * sin_g, -sin_a * sin_b * sin_g + cos_a * cos_g,
         cos_a * sin_b * sin_g + sin_a * cos_g, 0],
        [sin_b, -sin_a * cos_b, cos_a * cos_b, 0],
        [0, 0, 0, 1],
    ], dtype=np.float32)


def entity_matrix(entity: Any) -> np.ndarray:
    """The entity's model matrix: turned by its angles (pitch about y, yaw
    about z, roll about x), then moved to its origin."""
    matrix = rotation_zyx(entity.angles[1], -entity.angles[0], -entity.angles[2])
    for i in range(3):
        matrix[3][i] = entity.origin[i]
    return matrix


# the null model: a double pyramid, its fans' points
_NULL_RING = [(16 * math.cos(i * math.pi / 2), 16 * math.sin(i * math.pi / 2), 0)
              for i in range(5)]


# a particle's vertex: its position, size, distance from the view and colour
PARTICLE_VERTEX = np.dtype([("pos", "<f4", 3), ("size", "<f4"), ("dist", "<f4"),
                            ("color", "<f4", 4)])


assert PARTICLE_VERTEX.itemsize == 9 * 4  # gl3_surf.surf_init's attributes depend on it


class EntityDrawing:
    """The renderer's methods: Drawing the entities: beams, sprites, null models and the entity
    list."""

    def rotate_uni3d_for_entity(self, entity: Any) -> None:
        """uni3D's model matrix times the entity's."""
        model_slice = slice(local.UNI_3D_MODEL, local.UNI_3D_MODEL + 16)
        model_matrix = self.state.uni_3d[model_slice].reshape(4, 4)
        self.state.uni_3d[model_slice] = hmm.multiply(model_matrix,
                                                      entity_matrix(entity)).flatten()
        self.update_ubo_3d()

    def rotate_for_entity(self, entity: Any, command: DrawCommand) -> None:
        """The command's model matrix is the entity's."""
        self.batch.set_model_matrix(command, entity_matrix(entity))

    def draw_beam(self, entity: Any) -> None:
        """A beam: a tube from the entity's origin to its old origin, as wide
        as its frame, in its skin's palette colour."""
        command = DrawCommand()
        origin = np.array(entity.origin[:3], dtype=np.float32)
        direction = np.array(entity.oldorigin[:3], dtype=np.float32) - origin
        normalized = direction.copy()
        if vectors.vector_normalize(normalized) == 0:
            return
        perpendicular = local.vector()
        vectors.perpendicular_vector(perpendicular, normalized)
        vectors.vector_scale(perpendicular, entity.frame / 2, perpendicular)

        starts = np.zeros((local.BEAM_SEGMENTS, 3), dtype=np.float32)
        for i in range(local.BEAM_SEGMENTS):
            vectors.rotate_point_around_vector(starts[i], normalized, perpendicular,
                                               (360.0 / local.BEAM_SEGMENTS) * i)
            starts[i] += origin
        ends = starts + direction

        command.flags |= DrawFlag.BLEND | DrawFlag.DISABLE_DEPTH_MASK | DrawFlag.USE_COLOR
        command.shader = self.state.shaders.color_only
        color = self.palette[entity.skinnum & 0xFF]
        command.color = [color[0] & 0xFF, color[1] & 0xFF, color[2] & 0xFF]
        command.alpha = entity.alpha

        vertices = np.zeros(local.BEAM_SEGMENTS * 4, dtype=batching.BRUSH_VERTEX)
        following = (np.arange(local.BEAM_SEGMENTS) + 1) % local.BEAM_SEGMENTS
        positions = vertices["pos"]
        positions[0::4] = starts
        positions[1::4] = ends
        positions[2::4] = starts[following]
        positions[3::4] = ends[following]
        self.batch.add(vertices, local.BEAM_SEGMENTS * 4, GL.GL_TRIANGLE_STRIP, command)

    def draw_sprite_model(self, entity: Any, sprite_model: Any) -> None:
        """A sprite: its frame's quad, facing the view (never culled: it's one
        polygon without a surface cache)."""
        command = DrawCommand()
        sprite = sprite_model.extra_data
        entity.frame %= sprite.num_frames
        frame = sprite.frames[entity.frame]
        up, right = self.view.up, self.view.right

        alpha = 1.0
        if entity.flags & RF_TRANSLUCENT:
            command.flags |= DrawFlag.DISABLE_DEPTH_MASK
            alpha = entity.alpha
        command.alpha = alpha
        skin = sprite_model.skins[entity.frame] or self.notexture
        command.texnum = skin.texnum
        if alpha == 1.0:
            command.shader = self.state.shaders.sprite_alpha  # alpha-tested
        else:
            command.flags |= DrawFlag.BLEND
            command.shader = self.state.shaders.sprite

        vertices = np.zeros(4, dtype=batching.BRUSH_VERTEX)
        vertices["texCoord"] = ((0, 1), (0, 0), (1, 0), (1, 1))
        position = local.vector()
        corners = ((-frame.origin_y, -frame.origin_x),
                   (frame.height - frame.origin_y, -frame.origin_x),
                   (frame.height - frame.origin_y, frame.width - frame.origin_x),
                   (-frame.origin_y, frame.width - frame.origin_x))
        for i, (along_up, along_right) in enumerate(corners):
            vectors.vector_ma(entity.origin, along_up, up, position)
            vectors.vector_ma(position, along_right, right, position)
            vertices[i]["pos"] = position
        self.batch.add(vertices, 4, GL.GL_TRIANGLE_FAN, command)

    def draw_null_model(self, entity: Any) -> None:
        """An entity without a model: a small double pyramid in its light."""
        command = DrawCommand()
        if entity.flags & RF_TRANSLUCENT:
            command.flags |= DrawFlag.DISABLE_DEPTH_MASK
        light = local.vector()
        if entity.flags & RF_FULLBRIGHT:
            light[:] = 1.0
        else:
            light[:] = self.light_point(entity, entity.origin)
        self.rotate_for_entity(entity, command)
        command.alpha = 1.0
        command.color = [int(light[i] * 255.0) & 255 for i in range(3)]
        command.flags |= DrawFlag.USE_COLOR
        command.shader = self.state.shaders.color_only

        below = np.zeros(6, dtype=batching.BRUSH_VERTEX)
        below["pos"] = [(0, 0, -16), *_NULL_RING]
        self.batch.add(below, 6, GL.GL_TRIANGLE_FAN, command)
        above = np.zeros(6, dtype=batching.BRUSH_VERTEX)
        above[0]["pos"] = (0, 0, 16)
        above[1:] = below[5:0:-1]
        self.batch.add(above, 6, GL.GL_TRIANGLE_FAN, command)

    def draw_particles(self) -> None:
        """The refdef's particles, as points sized in the shader."""
        refdef = self.view.refdef
        count = refdef.num_particles
        # the size looks right 480 pixels high; scaled to the real height
        point_size = self.cvars.gl3_particle_size.value * float(refdef.height) / 480.0
        if count == 0:
            return
        vertices = np.zeros(count, dtype=PARTICLE_VERTEX)
        view_origin = np.array(refdef.vieworg, dtype=np.float32)

        GL.glDepthMask(GL.GL_FALSE)
        GL.glEnable(GL.GL_BLEND)
        # GLES hasn't this (it may be always on); the shader sets gl_PointSize
        GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
        self.state.use_program(self.state.shaders.particle.program)

        particles = refdef.particles[:count]
        origins = np.array([p.origin for p in particles], dtype=np.float32)
        colors = np.array([self.palette[p.color & 0xFF] for p in particles], dtype=np.float32)
        vertices["pos"] = origins
        vertices["size"] = point_size
        vertices["dist"] = np.linalg.norm(view_origin - origins, axis=1)
        vertices["color"][:, 0:3] = colors[:, 0:3] * (1.0 / 255.0)
        vertices["color"][:, 3] = [p.alpha for p in particles]

        self.state.bind_vao(self.state.vao_particle)
        self.state.bind_vbo(self.state.vbo_particle)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices.view(np.uint8),
                        GL.GL_STREAM_DRAW)
        GL.glDrawArrays(GL.GL_POINTS, 0, count)
        self.draw_stats.num_3d_draws += 1
        self.draw_stats.num_buffer_vertex_data += 1

        GL.glDisable(GL.GL_BLEND)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glDisable(GL.GL_PROGRAM_POINT_SIZE)

    def _draw_entity(self, entity: Any) -> None:
        if entity.flags & RF_BEAM:
            self.draw_beam(entity)
            return
        entity_model = entity.model
        if entity_model is None:
            self.draw_null_model(entity)
        elif entity_model.type == ref_shared.ModelType.ALIAS:
            self.draw_alias_model(entity)
        elif entity_model.type == ref_shared.ModelType.BRUSH:
            self.draw_brush_model(entity, entity_model)
        elif entity_model.type == ref_shared.ModelType.SPRITE:
            self.draw_sprite_model(entity, entity_model)
        else:
            printing.error(ERR_DROP, "Bad modeltype")

    def draw_opaque_entities(self, entities: Sequence[Entity]) -> None:
        for entity in entities:
            if not entity.flags & RF_TRANSLUCENT:
                self._draw_entity(entity)

    def draw_entities(self) -> None:
        """The solid entities, then the translucent ones (unsorted), then the
        models' shadows."""
        if not self.cvars.r_drawentities.value:
            return
        self.reset_shadow_alias_models()
        entities = self.view.refdef.entities[:self.view.refdef.num_entities]
        self.draw_opaque_entities(entities)
        self.batch.draw()  # the solid ones first

        GL.glDepthMask(GL.GL_FALSE)
        for entity in entities:
            if entity.flags & RF_TRANSLUCENT:
                self._draw_entity(entity)
        self.batch.draw()  # the entities before their shadows

        GL.glDepthMask(GL.GL_FALSE)
        self.draw_alias_shadows()
        GL.glDepthMask(GL.GL_TRUE)
