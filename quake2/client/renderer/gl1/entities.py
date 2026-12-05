"""The gl1 renderer's entities (from Yamagi's gl1_main.c): the models'
transforms, sprites, the null model, beams and the particles.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.gl1 import (
    image,
    main,
    mesh,
    stereo,
)
from quake2.client.renderer.gl1 import light as gl1_light
from quake2.client.renderer.gl1 import surf as gl1_surf
from quake2.engine import printing, shared, vectors

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer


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


def draw_sprite_model(r: "Gl1Renderer", entity: Any, sprite_model: Any) -> None:
    """A sprite: its frame's quad, facing the view (never culled: it's one
    polygon without a surface cache)."""
    image.enable_multitexture(r, False)
    sprite = sprite_model.extra_data
    entity.frame %= sprite.num_frames
    frame = sprite.frames[entity.frame]
    up, right = r.view.up, r.view.right

    alpha = entity.alpha if entity.flags & shared.RF_TRANSLUCENT else 1.0
    if alpha != 1.0:
        GL.glEnable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, alpha)
    skin = sprite_model.skins[entity.frame] or r.notexture
    image.bind(r, skin.texnum)
    image.tex_env(r, GL.GL_MODULATE)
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
    image.tex_env(r, GL.GL_REPLACE)
    if alpha != 1.0:
        GL.glDisable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, 1)


# the null model: a double pyramid, as two fans
_NULL_RING = [(16 * math.cos(i * math.pi / 2), 16 * math.sin(i * math.pi / 2), 0)
              for i in range(5)]
_NULL_BELOW = np.array([(0, 0, -16), *_NULL_RING], dtype=np.float32)
_NULL_ABOVE = np.array([(0, 0, 16), *reversed(_NULL_RING)], dtype=np.float32)


def draw_null_model(r: "Gl1Renderer", entity: Any) -> None:
    """An entity without a model: a small double pyramid in its light."""
    light = main.vector()
    if entity.flags & shared.RF_FULLBRIGHT:
        light[:] = 1.0
    else:
        light[:] = gl1_light.light_point(r, entity, entity.origin)
    image.enable_multitexture(r, False)
    GL.glPushMatrix()
    rotate_for_entity(entity)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glColor4f(light[0], light[1], light[2], 1)
    draw_arrays(GL.GL_TRIANGLE_FAN, 6, _NULL_BELOW)
    draw_arrays(GL.GL_TRIANGLE_FAN, 6, _NULL_ABOVE)
    GL.glColor4f(1, 1, 1, 1)
    GL.glPopMatrix()
    GL.glEnable(GL.GL_TEXTURE_2D)


def _draw_entity(r: "Gl1Renderer", entity: Any) -> None:
    if entity.flags & shared.RF_BEAM:
        draw_beam(r, entity)
        return
    entity_model = entity.model
    if entity_model is None:
        draw_null_model(r, entity)
    elif entity_model.type == ref_shared.ModelType.ALIAS:
        mesh.draw_alias_model(r, entity, entity_model)
    elif entity_model.type == ref_shared.ModelType.BRUSH:
        gl1_surf.draw_brush_model(r, entity, entity_model)
    elif entity_model.type == ref_shared.ModelType.SPRITE:
        draw_sprite_model(r, entity, entity_model)
    else:
        printing.error(shared.ERR_DROP, "Bad modeltype")


def draw_entities(r: "Gl1Renderer") -> None:
    """The solid entities, then the translucent ones (unsorted)."""
    if not r.cvars.r_drawentities.value:
        return
    entities = r.view.refdef.entities[:r.view.refdef.num_entities]
    for entity in entities:
        if not entity.flags & shared.RF_TRANSLUCENT:
            _draw_entity(r, entity)
    GL.glDepthMask(GL.GL_FALSE)
    for entity in entities:
        if entity.flags & shared.RF_TRANSLUCENT:
            _draw_entity(r, entity)
    GL.glDepthMask(GL.GL_TRUE)
    image.enable_multitexture(r, False)


def _particle_arrays(r: "Gl1Renderer", count: int, particles: Any,
                     color_table: Any) -> tuple[np.ndarray, np.ndarray]:
    """The particles' origins, and their colours (through the gamma table,
    with their alpha) as bytes."""
    origins = np.array([particles[i].origin for i in range(count)],
                       dtype=np.float32).reshape(count, 3)
    table = np.array(color_table, dtype=np.uint8)  # (r, g, b, a) each
    gamma = np.frombuffer(bytes(r.gamma_table), dtype=np.uint8)
    colors = np.empty((count, 4), dtype=np.uint8)
    indices = np.array([particles[i].color & 0xFF for i in range(count)], dtype=np.intp)
    colors[:, :3] = gamma[table[indices, :3]]
    colors[:, 3] = np.array([particles[i].alpha * 255 for i in range(count)],
                            dtype=np.float32).astype(np.uint8)
    return origins, colors


_PARTICLE_TEX_COORDS = np.array([0.0625, 0.0625, 1.0625, 0.0625, 0.0625, 1.0625],
                                dtype=np.float32)


def draw_particle_triangles(r: "Gl1Renderer", count: int, particles: Any,
                            color_table: Any) -> None:
    """The particles as small textured triangles facing the view (without
    point parameters, or in a split stereo mode)."""
    image.bind(r, r.particle_texture.texnum)
    GL.glDepthMask(GL.GL_FALSE)  # no z buffering
    GL.glEnable(GL.GL_BLEND)
    image.tex_env(r, GL.GL_MODULATE)

    up = main.vector()
    right = main.vector()
    vectors.vector_scale(r.view.up, 1.5, up)
    vectors.vector_scale(r.view.right, 1.5, right)
    origins, colors = _particle_arrays(r, count, particles, color_table)
    # scaled up with the distance, so they don't disappear
    scale = (origins - r.view.origin) @ r.view.forward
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
    image.tex_env(r, GL.GL_REPLACE)


def draw_particles(r: "Gl1Renderer") -> None:
    """The particles: as points, with point parameters (sized by the
    window's height against 480), else as triangles."""
    refdef = r.view.refdef
    count = refdef.num_particles
    if count <= 0:
        return
    _, split_tb, split_lr = stereo.split_stereo(r)
    if not r.config.point_parameters or split_tb or split_lr:
        draw_particle_triangles(r, count, refdef.particles, r.palette)
        return
    GL.glDepthMask(GL.GL_FALSE)
    GL.glEnable(GL.GL_BLEND)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glPointSize(r.cvars.gl1_particle_size.value * refdef.height / 480.0)
    origins, colors = _particle_arrays(r, count, refdef.particles, r.palette)
    draw_arrays(GL.GL_POINTS, count, origins, colors=colors)
    GL.glDisable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, 1)
    GL.glDepthMask(GL.GL_TRUE)
    GL.glEnable(GL.GL_TEXTURE_2D)


def draw_beam(r: "Gl1Renderer", entity: Any) -> None:
    """A beam: a tube from the entity's origin to its old origin, as wide
    as its frame, in its skin's palette colour."""
    origin = np.array(entity.origin[:3], dtype=np.float32)
    direction = np.array(entity.oldorigin[:3], dtype=np.float32) - origin
    normalized = direction.copy()
    if vectors.vector_normalize(normalized) == 0:
        return
    perpendicular = main.vector()
    vectors.perpendicular_vector(perpendicular, normalized)
    vectors.vector_scale(perpendicular, entity.frame / 2, perpendicular)
    starts = np.zeros((main.BEAM_SEGMENTS, 3), dtype=np.float32)
    for i in range(main.BEAM_SEGMENTS):
        vectors.rotate_point_around_vector(starts[i], normalized, perpendicular,
                                           (360.0 / main.BEAM_SEGMENTS) * i)
        starts[i] += origin
    ends = starts + direction

    image.enable_multitexture(r, False)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glEnable(GL.GL_BLEND)
    GL.glDepthMask(GL.GL_FALSE)
    color = r.palette[entity.skinnum & 0xFF]
    gamma = r.gamma_table
    GL.glColor4ub(gamma[color[0]], gamma[color[1]], gamma[color[2]], int(entity.alpha * 255))

    following = (np.arange(main.BEAM_SEGMENTS) + 1) % main.BEAM_SEGMENTS
    vertices = np.stack((starts, ends, starts[following], ends[following]), axis=1)
    draw_arrays(GL.GL_TRIANGLE_STRIP, main.BEAM_SEGMENTS * 4, vertices.ravel())

    GL.glEnable(GL.GL_TEXTURE_2D)
    GL.glDisable(GL.GL_BLEND)
    GL.glDepthMask(GL.GL_TRUE)
