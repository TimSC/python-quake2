"""gl3's alias models (Yamagi's gl3_mesh.c): each model between two frames
in one draw call (its fans and strips as triangles), and the shadows, drawn
after the world.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import ctypes
import functools
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from q2data import md2 as q2md2
from quake2.client.renderer import mesh
from quake2.client.renderer.gl3 import entities, hmm, image, main, shaders
from quake2.client.renderer.gl3 import light as gl3_light
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import vertices as model_h
from quake2.engine import shared, vectors

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

# the vertices between the frames (xyz and one more, the C's vec4_t)
# (scratch, shared by every model: one buffer, not one per model a frame)
_lerped = np.zeros((q2md2.MAX_VERTS, 4), dtype=np.float32)


@dataclass(slots=True)
class _Shadow:
    """A model whose shadow is drawn after the world."""

    entity: Any
    header: Any
    spot: np.ndarray  # where the light point met the floor
    vector: np.ndarray


def shutdown_meshes(r: "Gl3Renderer") -> None:
    r.shadows.clear()


def _fan_strip_indices(indices: list[int], is_fan: bool, count: int, first: int) -> None:
    """A fan's or strip's triangles, as gl3's C makes them (a strip two
    triangles at a time)."""
    if is_fan:
        for i in range(1, count - 1):
            indices.extend((first, first + i, first + i + 1))
        return
    i = 1
    while i < count - 2:
        indices.extend((first + i - 1, first + i, first + i + 1,
                        first + i, first + i + 2, first + i + 1))
        i += 2
    if i < count - 1:  # the one left
        indices.extend((first + i - 1, first + i, first + i + 1))


def fan_strip_triangles(counts: list[int]) -> np.ndarray:
    """The triangles of each fan (count < 0) and strip (count > 0) of a
    model, numbered from its first vertex (the same every frame)."""
    indices: list[int] = []
    first = 0
    for count in counts:
        _fan_strip_indices(indices, count < 0, abs(count), first)
        first += abs(count)
    return np.array(indices, dtype=np.uint16)


def _upload_and_draw(r: "Gl3Renderer", vertices: np.ndarray, indices: np.ndarray) -> None:
    state = r.state
    state.bind_vao(state.vao_alias)
    state.bind_vbo(state.vbo_alias)
    GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL.GL_STREAM_DRAW)
    state.bind_ebo(state.ebo_alias)
    GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL.GL_STREAM_DRAW)
    GL.glDrawElements(GL.GL_TRIANGLES, len(indices), GL.GL_UNSIGNED_SHORT, ctypes.c_void_p(0))
    r.draw_stats.num_3d_draws += 1
    r.draw_stats.num_buffer_vertex_data += 1


def _draw_frame_lerp(r: "Gl3Renderer", entity: Any, header: Any, light: np.ndarray) -> None:
    """The model between its old frame and its frame, in one draw: all its
    fans and strips as triangles (the vertices are the C's, in its order)."""
    color_only = bool(entity.flags & mesh.SHELLS)  # shells: untextured
    dots = mesh.shade_dots(entity)
    frame = header.frames[entity.frame]
    oldframe = header.frames[entity.oldframe]
    alpha = entity.alpha * 0.666 if entity.flags & shared.RF_TRANSLUCENT else 1.0
    state = r.state
    state.use_program(state.shaders.alias_color.program if color_only
                      else state.shaders.alias.program)
    if r.cvars.gl3_colorlight.value == 0.0:
        light[:] = 0.333333 * (light[0] + light[1] + light[2])

    move, front, back = mesh.frame_lerp(entity, frame, oldframe, entity.backlerp)
    mesh.lerp_vertices(color_only, header.num_xyz, frame, oldframe, _lerped, move, front, back)

    if header.glcmds_tris is None:
        header.glcmds_tris = fan_strip_triangles(header.glcmds_counts)
    xyz = header.glcmds_xyz  # each vertex's index_xyz
    vertices = np.zeros(len(xyz), dtype=model_h.ALIAS_VERTEX)
    vertices["pos"] = _lerped[xyz, 0:3]
    if color_only:
        vertices["color"][:, 0:3] = light
    else:
        vertices["texCoord"] = header.glcmds_st
        level = dots[frame.verts[xyz, 3]]  # the normals' light
        vertices["color"][:, 0:3] = level[:, None] * np.asarray(light, dtype=np.float32)
    vertices["color"][:, 3] = alpha
    _upload_and_draw(r, vertices.view(np.uint8), header.glcmds_tris)


def _draw_shadow(r: "Gl3Renderer", shadow: _Shadow) -> None:
    """The model flattened onto the floor below it, along its vector (the
    shells aren't pushed out: the shadow is the model's)."""
    entity, header = shadow.entity, shadow.header
    frame = header.frames[entity.frame]
    oldframe = header.frames[entity.oldframe]
    move, front, back = mesh.frame_lerp(entity, frame, oldframe, entity.backlerp)
    mesh.lerp_vertices(False, header.num_xyz, frame, oldframe, _lerped, move, front, back)

    lheight = entity.origin[2] - shadow.spot[2]
    height = -lheight + 0.1
    vector = shadow.vector
    color = (0, 0, 0, 0.3)  # gl1's is 0.5; 0.3 looks better in gl3
    pieces = []
    indices: list[int] = []
    first = 0
    order = header.glcmds
    o = 0
    point = np.zeros(3, dtype=np.float32)
    while count := order[o]:
        o += 1
        is_fan = count < 0
        count = abs(count)
        piece = np.zeros(count, dtype=model_h.ALIAS_VERTEX)
        for i in range(count):
            vectors.vector_copy(_lerped[order[o + 2]][0:3], point)
            point[0] -= vector[0] * (point[2] + lheight)
            point[1] -= vector[1] * (point[2] + lheight)
            point[2] = height
            piece[i]["pos"] = point
            piece[i]["color"] = color
            o += 3
        pieces.append(piece.view(np.uint8))  # as bytes: joining records is slow
        _fan_strip_indices(indices, is_fan, count, first)
        first += count
    _upload_and_draw(r, np.concatenate(pieces), np.array(indices, dtype=np.uint16))


def draw_alias_model(r: "Gl3Renderer", entity: Any) -> None:
    model = entity.model
    weapon = entity.flags & shared.RF_WEAPONMODEL
    if not weapon:
        if mesh.cull_alias_model(model, entity, r.view.frustum)[0]:
            return
    elif r.cvars.hand.value == 2:
        return
    header = model.extra_data

    # gl3 applies the overbright bits in its shader
    light = mesh.shade_light(entity, functools.partial(gl3_light.light_point, r), r.view.refdef,
                             r.cvars.r_lightlevel, 0)
    vector = mesh.shade_vector(entity)
    r.view.alias_polys += header.num_tris

    if entity.flags & shared.RF_DEPTHHACK:
        # the view's weapon in a shorter depth range, not to poke into walls
        near, far = r.view.depth_min, r.view.depth_max
        GL.glDepthRange(near, near + 0.3 * (far - near))

    uni3d = r.state.uni_3d
    projview = slice(local.UNI_3D_PROJECTION_VIEW, local.UNI_3D_PROJECTION_VIEW + 16)
    model_matrix = slice(local.UNI_3D_MODEL, local.UNI_3D_MODEL + 16)
    saved_projview = None
    if weapon:
        saved_projview = uni3d[projview].copy()
        # the weapon in its own field of view (r_gunfov), not distorted at wide views
        gun_fov = r.cvars.r_gunfov.value
        projection = main.perspective(r, r.view.refdef.fov_y if gun_fov < 0 else gun_fov)
        if r.cvars.hand.value == 1.0:
            # left-handed: the projection's x mirrored
            projection[0] = -projection[0]
            GL.glCullFace(GL.GL_BACK)
        uni3d[projview] = hmm.multiply(projection, r.state.view_matrix).flatten()

    saved_model = uni3d[model_matrix].copy()
    entity.angles[shared.PITCH] = -entity.angles[shared.PITCH]
    entities.rotate_uni3d_for_entity(r, entity)
    entity.angles[shared.PITCH] = -entity.angles[shared.PITCH]

    skin = mesh.select_skin(entity, model, r.notexture)
    image.bind(r, skin.texnum)
    if entity.flags & shared.RF_TRANSLUCENT:
        GL.glEnable(GL.GL_BLEND)
    mesh.check_frames(entity, model)
    _draw_frame_lerp(r, entity, header, light)

    if weapon:
        uni3d[projview] = saved_projview
        if r.cvars.hand.value == 1.0:
            GL.glCullFace(GL.GL_FRONT)
    uni3d[model_matrix] = saved_model
    shaders.update_ubo_3d(r)
    if entity.flags & shared.RF_TRANSLUCENT:
        GL.glDisable(GL.GL_BLEND)
    if entity.flags & shared.RF_DEPTHHACK:
        GL.glDepthRange(r.view.depth_min, r.view.depth_max)

    if (r.cvars.r_shadows.value and r.config.stencil and not entity.flags & (
            shared.RF_TRANSLUCENT | shared.RF_WEAPONMODEL | shared.RF_NOSHADOW)):
        r.shadows.append(_Shadow(entity, header, r.lighting.spot.copy(), vector))


def reset_shadow_alias_models(r: "Gl3Renderer") -> None:
    r.shadows.clear()


def draw_alias_shadows(r: "Gl3Renderer") -> None:
    """The frame's shadows, after the world, through the stencil."""
    if not r.shadows:
        return
    state = r.state
    uni3d = state.uni_3d
    model_matrix = slice(local.UNI_3D_MODEL, local.UNI_3D_MODEL + 16)
    saved = uni3d[model_matrix].reshape(4, 4).copy()
    GL.glEnable(GL.GL_BLEND)
    state.use_program(state.shaders.alias_color.program)
    if r.config.stencil:
        GL.glEnable(GL.GL_STENCIL_TEST)
        GL.glStencilFunc(GL.GL_EQUAL, 1, 2)
        GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_INCR)
    for shadow in r.shadows:
        entity = shadow.entity
        # turned on the yaw only, moved to the entity
        matrix = hmm.rotate(entity.angles[1], hmm.vec3(0, 0, 1))
        matrix[3][0:3] = entity.origin
        uni3d[model_matrix] = hmm.multiply(saved, matrix).flatten()
        shaders.update_ubo_3d(r)
        _draw_shadow(r, shadow)
    if r.config.stencil:
        GL.glDisable(GL.GL_STENCIL_TEST)
    GL.glDisable(GL.GL_BLEND)
    uni3d[model_matrix] = saved.flatten()
    shaders.update_ubo_3d(r)
