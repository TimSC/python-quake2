"""gl3's world and brush models (Yamagi's gl3_surf.c): the vertex arrays,
walking the BSP tree for the visible surfaces, drawing them by texture with
their lightmaps (the light styles and dynamic lights in the shader), the
translucent surfaces last, and the triangles' outlines (gl_showtris).

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import ctypes
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client import scene
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import vertices as model
from quake2.shared.contents import (
    CONTENTS_SOLID,
    SURF_FLOWING,
    SURF_SKY,
    SURF_TRANS33,
    SURF_TRANS66,
)
from quake2.shared.effects import RDF_NOWORLDMODEL, RF_TRANSLUCENT

if TYPE_CHECKING:
    pass

FLOAT_SIZE = 4
LINE_VERTEX_COUNT = 256 * 6
TRANSLUCENT = SURF_TRANS33 | SURF_TRANS66


def _offset(field: str) -> ctypes.c_void_p:
    # a c_void_p: PyOpenGL turns an int into a pointer to a temporary
    return ctypes.c_void_p(model.BRUSH_VERTEX.fields[field][1])


def _attribute(index: int, size: int, stride: int, offset: Any) -> None:
    GL.glEnableVertexAttribArray(index)
    GL.glVertexAttribPointer(index, size, GL.GL_FLOAT, GL.GL_FALSE, stride, offset)


def _set_light_flags(surface: ref_shared.Surface, flags: int) -> None:
    """Which dynamic lights the shader lights the surface's vertices with."""
    poly = surface.polys[0]
    poly.vertices["lightFlags"][:poly.num_verts] = flags


class Surfaces:
    """The renderer's methods: Drawing the world and the brush models' surfaces."""

    def surf_init(self) -> None:
        """The vertex arrays: the world's (BRUSH_VERTEX), the models' (x, y, z,
        s, t, rgba) and the particles' (x, y, z, size, distance, rgba)."""
        state = self.state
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

    def surf_shutdown(self) -> None:
        state = self.state
        GL.glDeleteBuffers(1, [state.ebo_3d])
        GL.glDeleteBuffers(1, [state.vbo_3d])
        GL.glDeleteVertexArrays(1, [state.vao_3d])
        state.ebo_3d = state.vbo_3d = state.vao_3d = 0
        GL.glDeleteBuffers(1, [state.ebo_alias])
        GL.glDeleteBuffers(1, [state.vbo_alias])
        GL.glDeleteVertexArrays(1, [state.vao_alias])
        state.ebo_alias = state.vbo_alias = state.vao_alias = 0

    def _dlight_flags(self, surface: ref_shared.Surface) -> int:
        if surface.dlight_frame == self.view.frame_count:
            return surface.dlight_bits & 0xFFFFFFFF
        return 0

    def _draw_poly(self, surface: ref_shared.Surface, draw_cmd: Any) -> None:
        poly = surface.polys[0]
        self.batch.add(poly.vertices, poly.num_verts, GL.GL_TRIANGLE_FAN,
                       draw_cmd)

    def _draw_flowing_poly(self, surface: ref_shared.Surface, draw_cmd: Any) -> None:
        """A poly whose texture flows (the shader scrolls it)."""
        time = self.view.refdef.time
        scroll = -64.0 * ((time / 40.0) - int(time / 40.0))
        if scroll == 0.0:
            scroll = -64.0
        draw_cmd.scroll = scroll
        draw_cmd.flags |= local.DrawFlag.USE_SCROLL
        self._draw_poly(surface, draw_cmd)

    def _draw_triangle_outlines(self) -> None:
        """gl_showtris: the visible world's triangles, in white, through walls."""
        if not self.cvars.gl_showtris.value:
            return
        self.batch.draw()
        state = self.state
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glUseProgram(state.shaders.color_only.program)
        state.uni_common[local.UNI_COMMON_COLOR:local.UNI_COMMON_COLOR + 4] = (1.0, 1.0, 1.0, 1.0)
        self.update_ubo_common()
        state.bind_vao(state.vao_3d)
        state.bind_vbo(state.vbo_3d)

        vertices = np.zeros(LINE_VERTEX_COUNT, dtype=model.BRUSH_VERTEX)
        count = 0

        def flush() -> None:
            GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices.view(np.uint8),
                            GL.GL_STREAM_DRAW)
            GL.glDrawArrays(GL.GL_LINES, 0, count)

        for surface in self.view.world_model.surfaces:
            if surface.vis_frame != self.view.frame_count:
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

    def _render_brush_poly(self, entity: Any, surface: ref_shared.Surface,
                           draw_cmd: Any) -> None:
        """A surface with its texture (its animation's frame for the entity) and
        lightmaps; a warped one through the turbulence shader."""
        self.view.brush_polys += 1
        image = files_surf.texture_animation(entity, surface.texinfo)
        draw_cmd.texnum = image.texnum
        if surface.flags & ref_shared.SURF_DRAWTURB:
            self.emit_water_polys(surface, draw_cmd)
            return
        self._render_lightmapped(surface, draw_cmd)

    def _render_lightmapped(self, surface: ref_shared.Surface, draw_cmd: Any) -> None:
        """With its lightmaps, one a light style (the shader mixes them)."""
        draw_cmd.lightmap = surface.lightmap_texture
        draw_cmd.styles = list(surface.styles)
        draw_cmd.flags |= local.DrawFlag.USE_LIGHTMAP_STYLES
        state = self.state
        if surface.texinfo.flags & SURF_FLOWING:
            draw_cmd.shader = state.shaders.lightmapped_flow
            self._draw_flowing_poly(surface, draw_cmd)
        else:
            draw_cmd.shader = state.shaders.lightmapped
            self._draw_poly(surface, draw_cmd)

    def draw_alpha_surfaces(self) -> None:
        """The water and windows, back to front."""

        draw_cmd = local.DrawCommand()
        draw_cmd.flags |= local.DrawFlag.BLEND
        state = self.state
        for surface in reversed(self.alpha_surfaces):
            draw_cmd.texnum = surface.texinfo.image.texnum
            self.view.brush_polys += 1
            flags = surface.texinfo.flags
            draw_cmd.alpha = (0.333 if flags & SURF_TRANS33
                              else 0.666 if flags & SURF_TRANS66 else 1.0)
            if surface.flags & ref_shared.SURF_DRAWTURB:
                self.emit_water_polys(surface, draw_cmd)
            elif flags & SURF_FLOWING:
                draw_cmd.shader = state.shaders.translucent_flow
                self._draw_flowing_poly(surface, draw_cmd)
            else:
                draw_cmd.shader = state.shaders.translucent
                self._draw_poly(surface, draw_cmd)
        self.alpha_surfaces = []

    def _draw_texture_chains(self, entity: Any) -> None:
        """The visible surfaces, texture by texture (in the order they were found)."""

        self.c_visible_textures = 0
        draw_cmd = local.DrawCommand()
        for image in self.images.loaded():
            if not image.registration_sequence or not image.texture_chain:
                continue
            self.c_visible_textures += 1
            for surface in reversed(image.texture_chain):
                _set_light_flags(surface, self._dlight_flags(surface))
                self._render_brush_poly(entity, surface, draw_cmd)
            image.texture_chain = None

    def _draw_inline_model(self, entity: Any, brush: Any, draw_cmd: Any) -> None:
        refdef = self.view.refdef
        for k in range(refdef.num_dlights):
            files_surf.mark_lights(refdef.dlights[k], 1 << k, brush.nodes[brush.first_node],
                                   self.dlight_frame_count, self.mark_surface_lights)
        if entity.flags & RF_TRANSLUCENT:
            # (gl1 draws these at a quarter: here the surfaces' own alpha)
            draw_cmd.flags |= local.DrawFlag.BLEND
        first = brush.first_model_surface
        for surface in brush.surfaces[first:first + brush.num_model_surfaces]:
            if not files_surf.faces_view(surface, self.modelorg):
                continue
            if surface.texinfo.flags & TRANSLUCENT:
                self.alpha_surfaces.append(surface)
            elif not surface.flags & ref_shared.SURF_DRAWTURB:
                _set_light_flags(surface, 0xFFFFFFFF)  # all the lights: they weren't marked
                self.view.brush_polys += 1
                image = files_surf.texture_animation(entity, surface.texinfo)
                draw_cmd.texnum = image.texnum
                self._render_lightmapped(surface, draw_cmd)
            else:
                self._render_brush_poly(entity, surface, draw_cmd)

    def draw_brush_model(self, entity: Any, brush: Any) -> None:
        if brush.num_model_surfaces == 0:
            return
        draw_cmd = local.DrawCommand()
        if entity.flags & RF_TRANSLUCENT:
            draw_cmd.flags |= local.DrawFlag.DISABLE_DEPTH_MASK
        rotated, mins, maxs = files_surf.brush_model_bounds(entity, brush)
        if self.cvars.r_cull.value and files_surf.cull_box(mins, maxs, self.view.frustum):
            return
        if self.cvars.gl_zfix.value:
            draw_cmd.flags |= local.DrawFlag.POLYGON_OFFSET_FILL
        self.modelorg[:] = files_surf.view_in_model(self.view.refdef.vieworg, entity, rotated)
        entity.angles[0] = -entity.angles[0]
        entity.angles[2] = -entity.angles[2]
        self.rotate_for_entity(entity, draw_cmd)
        entity.angles[0] = -entity.angles[0]
        entity.angles[2] = -entity.angles[2]
        self._draw_inline_model(entity, brush, draw_cmd)

    def _recursive_world_node(self, entity: Any, node: Any) -> None:
        """The visible surfaces of the node's side the view is on first, chained
        by texture; the sky widens the sky box, the translucent wait."""
        if node.contents == CONTENTS_SOLID:
            return
        if node.vis_frame != self.view.vis_frame_count:
            return
        if self.cvars.r_cull.value and files_surf.cull_box(node.minmaxs[0:3], node.minmaxs[3:6],
                                                           self.view.frustum):
            return
        if node.contents != ref_shared.CONTENTS_NODE:
            # a leaf: its surfaces, if its area is connected (doors)
            if files_surf.area_visible(self.view.refdef.areabits, node):
                for mark in node.mark_surfaces[:node.num_mark_surfaces]:
                    mark.vis_frame = self.view.frame_count
            return

        if files_surf.plane_side(self.modelorg, node.plane) >= 0:
            side, side_bit = 0, 0
        else:
            side, side_bit = 1, ref_shared.SURF_PLANEBACK
        self._recursive_world_node(entity, node.children[side])

        surfaces = self.view.world_model.surfaces
        for surface in surfaces[node.first_surface:node.first_surface + node.num_surfaces]:
            if surface.vis_frame != self.view.frame_count:
                continue
            if surface.flags & ref_shared.SURF_PLANEBACK != side_bit:
                continue  # the other side
            flags = surface.texinfo.flags
            if flags & SURF_SKY:
                self.add_sky_surface(surface)
            elif flags & TRANSLUCENT:
                self.alpha_surfaces.append(surface)
                surface.texinfo.image = files_surf.texture_animation(entity, surface.texinfo)
            else:
                image = files_surf.texture_animation(entity, surface.texinfo)
                if image.texture_chain is None:
                    image.texture_chain = []
                image.texture_chain.append(surface)

        self._recursive_world_node(entity, node.children[1 - side])

    def draw_world(self) -> None:
        refdef = self.view.refdef
        if not self.cvars.r_drawworld.value or refdef.rdflags & RDF_NOWORLDMODEL:
            return
        self.modelorg[:] = refdef.vieworg[:3]
        world_entity = scene.Entity()
        world_entity.frame = int(refdef.time * 2)  # the world's textures animate on their own
        self.state.current_texture = -1
        self.clear_sky_box()
        self._recursive_world_node(world_entity, self.view.world_model.nodes[0])
        self._draw_texture_chains(world_entity)
        self.draw_sky_box()
        self._draw_triangle_outlines()
        self.batch.draw()

    def mark_leaves(self) -> None:
        """Marks the leaves and nodes in the view cluster's PVS, when it changed."""
        if (self.view.old_cluster == self.view.cluster
            and self.view.old_cluster2 == self.view.cluster2
            and not self.cvars.r_novis.value and self.view.cluster != -1):
            return
        if self.cvars.r_lockpvs.value:
            return  # to walk about and see where the PVS ends
        self.view.vis_frame_count += 1
        self.view.old_cluster = self.view.cluster
        self.view.old_cluster2 = self.view.cluster2
        files_surf.mark_leaves(self.view.world_model, self.view.vis_frame_count,
                               self.view.cluster, self.view.cluster2,
                               self.cluster_pvs,
                               bool(self.cvars.r_novis.value) or self.view.cluster == -1)
