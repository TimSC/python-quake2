"""gl3's world and brush models (Yamagi's gl3_surf.c): the vertex arrays,
walking the BSP tree for the visible surfaces, drawing them by texture with
their lightmaps (the light styles and dynamic lights in the shader), the
translucent surfaces last, and the triangles' outlines (gl_showtris).

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import ctypes
import functools
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client import scene
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl3 import entities, light, shaders, warp
from quake2.client.renderer.gl3 import model as gl3_model
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import vertices as model
from quake2.engine import shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

FLOAT_SIZE = 4
LINE_VERTEX_COUNT = 256 * 6
TRANSLUCENT = shared.SURF_TRANS33 | shared.SURF_TRANS66


def _offset(field: str) -> ctypes.c_void_p:
    # a c_void_p: PyOpenGL turns an int into a pointer to a temporary
    return ctypes.c_void_p(model.BRUSH_VERTEX.fields[field][1])


def _attribute(index: int, size: int, stride: int, offset: Any) -> None:
    GL.glEnableVertexAttribArray(index)
    GL.glVertexAttribPointer(index, size, GL.GL_FLOAT, GL.GL_FALSE, stride, offset)


def surf_init(r: "Gl3Renderer") -> None:
    """The vertex arrays: the world's (BRUSH_VERTEX), the models' (x, y, z,
    s, t, rgba) and the particles' (x, y, z, size, distance, rgba)."""
    state = r.state
    state.vao_3d = GL.glGenVertexArrays(1)
    state.bind_vao(state.vao_3d)
    state.vbo_3d = GL.glGenBuffers(1)
    state.bind_vbo(state.vbo_3d)
    stride = model.BRUSH_VERTEX.itemsize
    _attribute(local.Attribute.POSITION, 3, stride, ctypes.c_void_p(0))
    _attribute(local.Attribute.TEX_COORD, 2, stride, _offset("texCoord"))
    _attribute(local.Attribute.LIGHTMAP_COORD, 2, stride, _offset("lmTexCoord"))
    _attribute(local.Attribute.NORMAL, 3, stride, _offset("normal"))
    GL.glEnableVertexAttribArray(local.Attribute.LIGHT_FLAGS)
    GL.glVertexAttribIPointer(local.Attribute.LIGHT_FLAGS, 1, GL.GL_UNSIGNED_INT, stride,
                              _offset("lightFlags"))
    state.ebo_3d = GL.glGenBuffers(1)

    stride = 9 * FLOAT_SIZE
    state.vao_alias = GL.glGenVertexArrays(1)
    state.bind_vao(state.vao_alias)
    state.vbo_alias = GL.glGenBuffers(1)
    state.bind_vbo(state.vbo_alias)
    _attribute(local.Attribute.POSITION, 3, stride, ctypes.c_void_p(0))
    _attribute(local.Attribute.TEX_COORD, 2, stride, ctypes.c_void_p(3 * FLOAT_SIZE))
    _attribute(local.Attribute.COLOR, 4, stride, ctypes.c_void_p(5 * FLOAT_SIZE))
    state.ebo_alias = GL.glGenBuffers(1)

    state.vao_particle = GL.glGenVertexArrays(1)
    state.bind_vao(state.vao_particle)
    state.vbo_particle = GL.glGenBuffers(1)
    state.bind_vbo(state.vbo_particle)
    _attribute(local.Attribute.POSITION, 3, stride, ctypes.c_void_p(0))
    # the texture coordinates carry the point's size and distance
    _attribute(local.Attribute.TEX_COORD, 2, stride, ctypes.c_void_p(3 * FLOAT_SIZE))
    _attribute(local.Attribute.COLOR, 4, stride, ctypes.c_void_p(5 * FLOAT_SIZE))


def surf_shutdown(r: "Gl3Renderer") -> None:
    state = r.state
    GL.glDeleteBuffers(1, [state.ebo_3d])
    GL.glDeleteBuffers(1, [state.vbo_3d])
    GL.glDeleteVertexArrays(1, [state.vao_3d])
    state.ebo_3d = state.vbo_3d = state.vao_3d = 0
    GL.glDeleteBuffers(1, [state.ebo_alias])
    GL.glDeleteBuffers(1, [state.vbo_alias])
    GL.glDeleteVertexArrays(1, [state.vao_alias])
    state.ebo_alias = state.vbo_alias = state.vao_alias = 0


def _set_light_flags(surface: ref_shared.Surface, flags: int) -> None:
    """Which dynamic lights the shader lights the surface's vertices with."""
    poly = surface.polys[0]
    poly.vertices["lightFlags"][:poly.num_verts] = flags


def _dlight_flags(r: "Gl3Renderer", surface: ref_shared.Surface) -> int:
    if surface.dlight_frame == r.view.frame_count:
        return surface.dlight_bits & 0xFFFFFFFF
    return 0


def _draw_poly(r: "Gl3Renderer", surface: ref_shared.Surface, draw_cmd: Any) -> None:
    poly = surface.polys[0]
    r.batch.add(poly.vertices, poly.num_verts, GL.GL_TRIANGLE_FAN,
                draw_cmd)


def _draw_flowing_poly(r: "Gl3Renderer", surface: ref_shared.Surface, draw_cmd: Any) -> None:
    """A poly whose texture flows (the shader scrolls it)."""
    time = r.view.refdef.time
    scroll = -64.0 * ((time / 40.0) - int(time / 40.0))
    if scroll == 0.0:
        scroll = -64.0
    draw_cmd.scroll = scroll
    draw_cmd.flags |= local.DrawFlag.USE_SCROLL
    _draw_poly(r, surface, draw_cmd)


def _draw_triangle_outlines(r: "Gl3Renderer") -> None:
    """gl_showtris: the visible world's triangles, in white, through walls."""
    if not r.cvars.gl_showtris.value:
        return
    r.batch.draw()
    state = r.state
    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glUseProgram(state.shaders.color_only.program)
    state.uni_common[local.UNI_COMMON_COLOR:local.UNI_COMMON_COLOR + 4] = (1.0, 1.0, 1.0, 1.0)
    shaders.update_ubo_common(r)
    state.bind_vao(state.vao_3d)
    state.bind_vbo(state.vbo_3d)

    vertices = np.zeros(LINE_VERTEX_COUNT, dtype=model.BRUSH_VERTEX)
    count = 0

    def flush() -> None:
        GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices.view(np.uint8),
                        GL.GL_STREAM_DRAW)
        GL.glDrawArrays(GL.GL_LINES, 0, count)

    for surface in r.view.world_model.surfaces:
        if surface.vis_frame != r.view.frame_count:
            continue
        for poly in surface.polys:
            pos = poly.vertices["pos"]
            for j in range(2, poly.num_verts):
                if count > LINE_VERTEX_COUNT - 6:
                    flush()
                    count = 0
                    vertices[:] = 0
                # the triangle (0, j - 1, j) as three lines
                for k, corner in enumerate((0, j - 1, j - 1, j, j, 0)):
                    vertices["pos"][count + k] = pos[corner]
                count += 6
    if count:
        flush()
    GL.glEnable(GL.GL_DEPTH_TEST)


def _render_brush_poly(r: "Gl3Renderer", entity: Any, surface: ref_shared.Surface,
                       draw_cmd: Any) -> None:
    """A surface with its texture (its animation's frame for the entity) and
    lightmaps; a warped one through the turbulence shader."""
    r.view.brush_polys += 1
    image = files_surf.texture_animation(entity, surface.texinfo)
    draw_cmd.texnum = image.texnum
    if surface.flags & ref_shared.SURF_DRAWTURB:
        warp.emit_water_polys(r, surface, draw_cmd)
        return
    _render_lightmapped(r, surface, draw_cmd)


def _render_lightmapped(r: "Gl3Renderer", surface: ref_shared.Surface, draw_cmd: Any) -> None:
    """With its lightmaps, one a light style (the shader mixes them)."""
    draw_cmd.lightmap = surface.lightmap_texture
    draw_cmd.styles = list(surface.styles)
    draw_cmd.flags |= local.DrawFlag.USE_LIGHTMAP_STYLES
    state = r.state
    if surface.texinfo.flags & shared.SURF_FLOWING:
        draw_cmd.shader = state.shaders.lightmapped_flow
        _draw_flowing_poly(r, surface, draw_cmd)
    else:
        draw_cmd.shader = state.shaders.lightmapped
        _draw_poly(r, surface, draw_cmd)


def draw_alpha_surfaces(r: "Gl3Renderer") -> None:
    """The water and windows, back to front."""

    draw_cmd = local.DrawCommand()
    draw_cmd.flags |= local.DrawFlag.BLEND
    state = r.state
    for surface in reversed(r.alpha_surfaces):
        draw_cmd.texnum = surface.texinfo.image.texnum
        r.view.brush_polys += 1
        flags = surface.texinfo.flags
        draw_cmd.alpha = (0.333 if flags & shared.SURF_TRANS33
                          else 0.666 if flags & shared.SURF_TRANS66 else 1.0)
        if surface.flags & ref_shared.SURF_DRAWTURB:
            warp.emit_water_polys(r, surface, draw_cmd)
        elif flags & shared.SURF_FLOWING:
            draw_cmd.shader = state.shaders.translucent_flow
            _draw_flowing_poly(r, surface, draw_cmd)
        else:
            draw_cmd.shader = state.shaders.translucent
            _draw_poly(r, surface, draw_cmd)
    r.alpha_surfaces = []


def _draw_texture_chains(r: "Gl3Renderer", entity: Any) -> None:
    """The visible surfaces, texture by texture (in the order they were found)."""

    r.c_visible_textures = 0
    draw_cmd = local.DrawCommand()
    for image in r.images.loaded():
        if not image.registration_sequence or not image.texture_chain:
            continue
        r.c_visible_textures += 1
        for surface in reversed(image.texture_chain):
            _set_light_flags(surface, _dlight_flags(r, surface))
            _render_brush_poly(r, entity, surface, draw_cmd)
        image.texture_chain = None


def _draw_inline_model(r: "Gl3Renderer", entity: Any, brush: Any, draw_cmd: Any) -> None:
    refdef = r.view.refdef
    for k in range(refdef.num_dlights):
        files_surf.mark_lights(refdef.dlights[k], 1 << k, brush.nodes[brush.first_node],
                               r.dlight_frame_count, functools.partial(light.mark_surface_lights,
                                                                       r))
    if entity.flags & shared.RF_TRANSLUCENT:
        # (gl1 draws these at a quarter: here the surfaces' own alpha)
        draw_cmd.flags |= local.DrawFlag.BLEND
    first = brush.first_model_surface
    for surface in brush.surfaces[first:first + brush.num_model_surfaces]:
        if not files_surf.faces_view(surface, r.modelorg):
            continue
        if surface.texinfo.flags & TRANSLUCENT:
            r.alpha_surfaces.append(surface)
        elif not surface.flags & ref_shared.SURF_DRAWTURB:
            _set_light_flags(surface, 0xFFFFFFFF)  # all the lights: they weren't marked
            r.view.brush_polys += 1
            image = files_surf.texture_animation(entity, surface.texinfo)
            draw_cmd.texnum = image.texnum
            _render_lightmapped(r, surface, draw_cmd)
        else:
            _render_brush_poly(r, entity, surface, draw_cmd)


def draw_brush_model(r: "Gl3Renderer", entity: Any, brush: Any) -> None:
    if brush.num_model_surfaces == 0:
        return
    draw_cmd = local.DrawCommand()
    if entity.flags & shared.RF_TRANSLUCENT:
        draw_cmd.flags |= local.DrawFlag.DISABLE_DEPTH_MASK
    rotated, mins, maxs = files_surf.brush_model_bounds(entity, brush)
    if r.cvars.r_cull.value and files_surf.cull_box(mins, maxs, r.view.frustum):
        return
    if r.cvars.gl_zfix.value:
        draw_cmd.flags |= local.DrawFlag.POLYGON_OFFSET_FILL
    r.modelorg[:] = files_surf.view_in_model(r.view.refdef.vieworg, entity, rotated)
    entity.angles[0] = -entity.angles[0]
    entity.angles[2] = -entity.angles[2]
    entities.rotate_for_entity(r, entity, draw_cmd)
    entity.angles[0] = -entity.angles[0]
    entity.angles[2] = -entity.angles[2]
    _draw_inline_model(r, entity, brush, draw_cmd)


def _recursive_world_node(r: "Gl3Renderer", entity: Any, node: Any) -> None:
    """The visible surfaces of the node's side the view is on first, chained
    by texture; the sky widens the sky box, the translucent wait."""
    if node.contents == shared.CONTENTS_SOLID:
        return
    if node.vis_frame != r.view.vis_frame_count:
        return
    if r.cvars.r_cull.value and files_surf.cull_box(node.minmaxs[0:3], node.minmaxs[3:6],
                                                    r.view.frustum):
        return
    if node.contents != ref_shared.CONTENTS_NODE:
        # a leaf: its surfaces, if its area is connected (doors)
        if files_surf.area_visible(r.view.refdef.areabits, node):
            for mark in node.mark_surfaces[:node.num_mark_surfaces]:
                mark.vis_frame = r.view.frame_count
        return

    if files_surf.plane_side(r.modelorg, node.plane) >= 0:
        side, side_bit = 0, 0
    else:
        side, side_bit = 1, ref_shared.SURF_PLANEBACK
    _recursive_world_node(r, entity, node.children[side])

    surfaces = r.view.world_model.surfaces
    for surface in surfaces[node.first_surface:node.first_surface + node.num_surfaces]:
        if surface.vis_frame != r.view.frame_count:
            continue
        if surface.flags & ref_shared.SURF_PLANEBACK != side_bit:
            continue  # the other side
        flags = surface.texinfo.flags
        if flags & shared.SURF_SKY:
            warp.add_sky_surface(r, surface)
        elif flags & TRANSLUCENT:
            r.alpha_surfaces.append(surface)
            surface.texinfo.image = files_surf.texture_animation(entity, surface.texinfo)
        else:
            image = files_surf.texture_animation(entity, surface.texinfo)
            if image.texture_chain is None:
                image.texture_chain = []
            image.texture_chain.append(surface)

    _recursive_world_node(r, entity, node.children[1 - side])


def draw_world(r: "Gl3Renderer") -> None:
    refdef = r.view.refdef
    if not r.cvars.r_drawworld.value or refdef.rdflags & shared.RDF_NOWORLDMODEL:
        return
    r.modelorg[:] = refdef.vieworg[:3]
    world_entity = scene.Entity()
    world_entity.frame = int(refdef.time * 2)  # the world's textures animate on their own
    r.state.current_texture = -1
    warp.clear_sky_box(r)
    _recursive_world_node(r, world_entity, r.view.world_model.nodes[0])
    _draw_texture_chains(r, world_entity)
    warp.draw_sky_box(r)
    _draw_triangle_outlines(r)
    r.batch.draw()


def mark_leaves(r: "Gl3Renderer") -> None:
    """Marks the leaves and nodes in the view cluster's PVS, when it changed."""
    if (r.view.old_cluster == r.view.cluster
        and r.view.old_cluster2 == r.view.cluster2
        and not r.cvars.r_novis.value and r.view.cluster != -1):
        return
    if r.cvars.r_lockpvs.value:
        return  # to walk about and see where the PVS ends
    r.view.vis_frame_count += 1
    r.view.old_cluster = r.view.cluster
    r.view.old_cluster2 = r.view.cluster2
    files_surf.mark_leaves(r.view.world_model, r.view.vis_frame_count,
                           r.view.cluster, r.view.cluster2,
                           functools.partial(gl3_model.cluster_pvs, r),
                           bool(r.cvars.r_novis.value) or r.view.cluster == -1)
