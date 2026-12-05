"""gl1's world and brush models (Yamagi's gl1_surf.c): walking the BSP tree
for the visible surfaces, drawing them by texture, lit with multitexturing
or by blending the lightmaps over them after (the classic path, which builds
the dynamic lightmap each frame), the translucent surfaces last, and the
dynamic lights' lightmap uploads.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from q2data import bsp as q2bsp
from quake2.client import scene
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.block_alloc import BlockAllocator
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl1 import buffer as gl1_buffer
from quake2.client.renderer.gl1 import entities, light, lightmap, model, warp
from quake2.client.renderer.gl1 import image as gl1_image
from quake2.engine import printing, shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer

BLOCK_WIDTH = 128
BLOCK_HEIGHT = 128
LIGHTMAP_BYTES = 4
MAX_LIGHTMAPS = 128
MAX_LIGHTMAP_COPIES = 3  # for tile (deferred) rendering platforms
GL_LIGHTMAP_FORMAT = GL.GL_RGBA

TRANSLUCENT = shared.SURF_TRANS33 | shared.SURF_TRANS66
UNLIT = shared.SURF_SKY | TRANSLUCENT | shared.SURF_WARP


class LightmapState:
    """The lightmap blocks: the one being filled, its buffers, and each
    block's surfaces in this frame (in the order found; block 0 is the
    dynamic one, without multitexturing)."""

    def __init__(self) -> None:
        self.current_lightmap_texture = 0
        self.lightmap_surfaces: list[list[ref_shared.Surface]] = [
            [] for _ in range(MAX_LIGHTMAPS)]
        self.blocks = BlockAllocator(BLOCK_WIDTH, BLOCK_HEIGHT)
        # kept in memory, so the dynamic lights' changes can be uploaded
        self.lightmap_buffer: list[bytearray | None] = [None] * MAX_LIGHTMAPS

    def clear_surfaces(self) -> None:
        self.lightmap_surfaces = [[] for _ in range(MAX_LIGHTMAPS)]


@dataclass(slots=True)
class _Rect:
    """A changed area of a lightmap block."""

    top: int = 0
    bottom: int = 0
    left: int = 0
    right: int = 0

    def join(self, other: "_Rect") -> None:
        """Grows this to take in other (the C's R_JoinAreas, other into this)."""
        if other.top < self.top:
            self.top = other.top
        if other.bottom > self.bottom:
            self.bottom = other.bottom
        if other.left < self.left:
            self.left = other.left
        if other.right > self.right:
            self.right = other.right


@dataclass(slots=True)
class TileChanges:
    """With tile rendering, each lightmap's changed areas in its copies."""

    rects: list[list[_Rect]] = field(default_factory=lambda: [
        [_Rect() for _ in range(MAX_LIGHTMAP_COPIES)] for _ in range(MAX_LIGHTMAPS)])
    altered: list[list[bool]] = field(default_factory=lambda: [
        [False] * MAX_LIGHTMAP_COPIES for _ in range(MAX_LIGHTMAPS)])


def _scroll(r: "Gl1Renderer", surface: ref_shared.Surface) -> float:
    """A flowing texture's offset now (0 for the others)."""
    if not surface.texinfo.flags & shared.SURF_FLOWING:
        return 0.0
    time = r.view.refdef.time
    scroll = -64 * ((time / 40.0) - int(time / 40.0))
    return -64.0 if scroll == 0.0 else scroll


def _draw_poly(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """The surface's polygon into the buffer, with its texture's coordinates."""
    poly = surface.polys[0]
    count = poly.num_verts
    scroll = _scroll(r, surface)
    buffer = r.buffer
    buffer.set_indices(GL.GL_TRIANGLE_FAN, count)
    add_vertex, add_tex_coord = buffer.add_vertex, buffer.add_tex_coord
    for v in poly.verts[:count].tolist():
        add_vertex(v[0], v[1], v[2])
        add_tex_coord(v[3] + scroll, v[4])


def _render_lightmapped_poly(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """The surface's polygon into the buffer, with its lightmap's coordinates too."""
    poly = surface.polys[0]
    count = poly.num_verts
    r.view.brush_polys += 1
    scroll = _scroll(r, surface)
    buffer = r.buffer
    buffer.set_indices(GL.GL_TRIANGLE_FAN, count)
    add_vertex, add_tex_coords = buffer.add_vertex, buffer.add_multi_tex_coord
    for v in poly.verts[:count].tolist():
        add_vertex(v[0], v[1], v[2])
        add_tex_coords(v[3] + scroll, v[4], v[5], v[6])


def _draw_triangle_outlines(r: "Gl1Renderer") -> None:
    """gl_showtris: the lit surfaces' triangles, in white, through walls."""
    if not r.cvars.gl_showtris.value:
        return
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glColor4f(1, 1, 1, 1)
    for chain in r.lightmaps.lightmap_surfaces:
        for surface in reversed(chain):
            for poly in surface.polys:
                for j in range(2, poly.num_verts):
                    outline = np.ascontiguousarray(
                        poly.verts[[0, j - 1, j, 0], 0:3], dtype=np.float32)
                    GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
                    GL.glVertexPointer(3, GL.GL_FLOAT, 0, outline)
                    GL.glDrawArrays(GL.GL_LINE_STRIP, 0, 4)
                    GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
    GL.glEnable(GL.GL_DEPTH_TEST)
    GL.glEnable(GL.GL_TEXTURE_2D)


def _draw_poly_chain(polys: list[Any], s_offset: float, t_offset: float) -> None:
    """The polygons with the bound lightmap, its coordinates moved by the
    offsets (the dynamic block's place). PyOpenGL would copy a strided view,
    so the positions and coordinates are passed as their own arrays."""
    for poly in polys:
        count = poly.num_verts
        positions = np.ascontiguousarray(poly.verts[:count, 0:3])
        if s_offset == 0 and t_offset == 0:
            tex = np.ascontiguousarray(poly.verts[:count, 5:7])
        else:
            tex = np.empty((count, 2), dtype=np.float32)
            tex[:, 0] = poly.verts[:count, 5] - s_offset
            tex[:, 1] = poly.verts[:count, 6] - t_offset
        GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
        GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glVertexPointer(3, GL.GL_FLOAT, 0, positions)
        GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, tex)
        GL.glDrawArrays(GL.GL_TRIANGLE_FAN, 0, count)
        GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
        GL.glDisableClientState(GL.GL_TEXTURE_COORD_ARRAY)


def _overbright(r: "Gl1Renderer") -> None:
    if r.cvars.gl1_overbrightbits.value:
        gl1_image.tex_env(r, GL.GL_COMBINE)
        overbright = int(r.cvars.gl1_overbrightbits.value)
        GL.glTexEnvi(GL.GL_TEXTURE_ENV, GL.GL_RGB_SCALE, overbright)


def _draw_dynamic_chain(r: "Gl1Renderer", surfaces: list[ref_shared.Surface]) -> None:
    for surface in surfaces:
        if surface.polys:
            _overbright(r)
            _draw_poly_chain(surface.polys,
                             (surface.light_s - surface.dlight_s) * (1.0 / BLOCK_WIDTH),
                             (surface.light_t - surface.dlight_t) * (1.0 / BLOCK_HEIGHT))


def _build_dynamic(r: "Gl1Renderer", surface: ref_shared.Surface, place: tuple[int, int]) -> None:
    surface.dlight_s, surface.dlight_t = place
    base = (surface.dlight_t * BLOCK_WIDTH + surface.dlight_s) * LIGHTMAP_BYTES
    light.build_lightmap(r, surface, memoryview(r.lightmaps.lightmap_buffer[0])[base:],
                         BLOCK_WIDTH * LIGHTMAP_BYTES)


def _blend_lightmaps(r: "Gl1Renderer", brush: Any) -> None:
    """Without multitexturing: the lightmaps multiplied over the drawn
    surfaces, the static blocks, then the dynamic one, built now (and drawn
    and started again whenever it fills)."""

    if r.config.multitexture or r.cvars.r_fullbright.value or \
            not r.view.world_model.light_data:
        return
    GL.glDepthMask(GL.GL_FALSE)
    if not r.cvars.r_lightmap.value:  # unless only the lightmaps are shown
        GL.glEnable(GL.GL_BLEND)
        if r.cvars.gl1_saturatelighting.value:
            GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)
        else:
            GL.glBlendFunc(GL.GL_ZERO, GL.GL_SRC_COLOR)
    world = brush is r.view.world_model
    if world:
        r.c_visible_lightmaps = 0

    for i in range(1, MAX_LIGHTMAPS):
        if not r.lightmaps.lightmap_surfaces[i]:
            continue
        if world:
            r.c_visible_lightmaps += 1
        gl1_image.bind(r, r.state.lightmap_textures + i)
        for surface in reversed(r.lightmaps.lightmap_surfaces[i]):
            if surface.polys:
                _overbright(r)
                _draw_poly_chain(surface.polys, 0, 0)

    if r.cvars.gl1_dynamic.value:
        lightmap.init_block(r)
        gl1_image.bind(r, r.state.lightmap_textures)
        if world:
            r.c_visible_lightmaps += 1
        chain = list(reversed(r.lightmaps.lightmap_surfaces[0]))  # in the C's order
        first_undrawn = 0
        for i, surface in enumerate(chain):
            width = (surface.extents[0] >> 4) + 1
            height = (surface.extents[1] >> 4) + 1
            place = lightmap.alloc_block(r, width, height)
            if place is None:
                # the block is full: draw what uses it, and start it again
                lightmap.upload_block(r, True)
                _draw_dynamic_chain(r, chain[first_undrawn:i])
                first_undrawn = i
                lightmap.init_block(r)
                place = lightmap.alloc_block(r, width, height)
                if place is None:
                    printing.error(
                        shared.ERR_FATAL, "R_BlendLightmaps: Consecutive calls to "
                        f"LM_AllocBlock({width},{height}) failed (dynamic)\n")
            _build_dynamic(r, surface, place)
        if chain[first_undrawn:]:
            lightmap.upload_block(r, True)
        _draw_dynamic_chain(r, chain[first_undrawn:])

    GL.glDisable(GL.GL_BLEND)
    GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
    GL.glDepthMask(GL.GL_TRUE)


def _first_changed_style(r: "Gl1Renderer", surface: ref_shared.Surface) -> tuple[int, bool]:
    """(index, changed): the first of the surface's styles whose level is not
    the one its lightmap was built with, else the number of styles."""
    styles = r.view.refdef.lightstyles
    i = 0
    while i < q2bsp.MAX_LIGHTMAPS and surface.styles[i] != 255:
        if styles[surface.styles[i]].white != surface.cached_light[i]:
            return i, True
        i += 1
    return i, False


def _render_brush_poly(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """A surface without multitexturing: its polygon, and its lightmap into
    a chain for the blending (rebuilt first if its light changed: in place
    for a changing style, else in the dynamic block)."""
    r.view.brush_polys += 1
    if surface.flags & ref_shared.SURF_DRAWTURB:
        warp.emit_water_polys(r, surface)
        return
    _draw_poly(r, surface)
    if r.config.multitexture:
        return  # lit already

    i, changed = _first_changed_style(r, surface)
    framecount = r.view.frame_count
    dynamic = ((changed or surface.dlight_frame == framecount) and r.cvars.gl1_dynamic.value
               and not surface.texinfo.flags & UNLIT)
    if not dynamic:
        r.lightmaps.lightmap_surfaces[surface.lightmap_texture].append(surface)
        return
    if (i < q2bsp.MAX_LIGHTMAPS and (surface.styles[i] >= 32 or surface.styles[i] == 0)
        and surface.dlight_frame != framecount):
        width = (surface.extents[0] >> 4) + 1
        height = (surface.extents[1] >> 4) + 1
        temp = bytearray(34 * 34 * 4)
        light.build_lightmap(r, surface, temp, width * 4)
        light.set_cache_state(r, surface)
        gl1_image.bind(r, r.state.lightmap_textures + surface.lightmap_texture)
        GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, surface.light_s, surface.light_t, width, height,
                           GL_LIGHTMAP_FORMAT, GL.GL_UNSIGNED_BYTE,
                           bytes(temp[:width * height * 4]))
        r.lightmaps.lightmap_surfaces[surface.lightmap_texture].append(surface)
    else:
        r.lightmaps.lightmap_surfaces[0].append(surface)


def draw_alpha_surfaces(r: "Gl1Renderer") -> None:
    """The water and windows, back to front, at their translucency."""
    GL.glLoadMatrixf(r.view.world_matrix)  # the world's matrix again
    GL.glEnable(GL.GL_BLEND)
    gl1_image.tex_env(r, GL.GL_MODULATE)
    buffer = r.buffer
    for surface in reversed(r.alpha_surfaces):
        r.view.brush_polys += 1
        flags = surface.texinfo.flags
        alpha = 0.33 if flags & shared.SURF_TRANS33 else 0.66 if flags & shared.SURF_TRANS66 \
            else 1.0
        buffer.update(gl1_buffer.BufferType.ALPHA, surface.texinfo.image.texnum, 0, 0, alpha)
        if surface.flags & ref_shared.SURF_DRAWTURB:
            warp.emit_water_polys(r, surface)
        else:
            _draw_poly(r, surface)
    buffer.apply()
    gl1_image.tex_env(r, GL.GL_REPLACE)
    GL.glColor4f(1, 1, 1, 1)
    GL.glDisable(GL.GL_BLEND)
    r.alpha_surfaces.clear()


def _regen_all_lightmaps(r: "Gl1Renderer") -> None:
    """With multitexturing: the lightmaps the dynamic lights (or changed
    styles) touch, rebuilt and their changed areas uploaded (with tile
    rendering, into this frame's copy, with the last frames' changes too)."""
    config = r.config
    cvars = r.cvars
    if not config.multitexture or cvars.r_fullbright.value or not cvars.gl1_dynamic.value:
        return
    buffer = r.buffer
    if config.tile_rendering:
        buffer.lightmap_copy = (buffer.lightmap_copy + 1) % MAX_LIGHTMAP_COPIES
        texture_offset = MAX_LIGHTMAPS * buffer.lightmap_copy
    else:
        texture_offset = 0
    framecount = r.view.frame_count
    pixelstore_set = False
    for i in range(1, MAX_LIGHTMAPS):
        if not r.lightmaps.lightmap_surfaces[i] or not r.lightmaps.lightmap_buffer[i]:
            continue
        affected = False
        best = _Rect(top=BLOCK_HEIGHT, left=BLOCK_WIDTH)
        for surface in reversed(r.lightmaps.lightmap_surfaces[i]):
            if surface.texinfo.flags & UNLIT:
                continue
            _, changed = _first_changed_style(r, surface)
            # lit last frame counts too: its light must go
            if not changed and surface.dlight_frame != framecount and not surface.dirty_lightmap:
                continue
            affected = True
            current = _Rect(top=surface.light_t,
                            bottom=surface.light_t + (surface.extents[1] >> 4) + 1,
                            left=surface.light_s,
                            right=surface.light_s + (surface.extents[0] >> 4) + 1)
            base = (current.top * BLOCK_WIDTH + current.left) * LIGHTMAP_BYTES
            light.build_lightmap(r, surface, memoryview(r.lightmaps.lightmap_buffer[i])[base:],
                                 BLOCK_WIDTH * LIGHTMAP_BYTES)
            surface.dirty_lightmap = surface.dlight_frame == framecount
            if not surface.dirty_lightmap or config.tile_rendering:
                for style in surface.styles[:q2bsp.MAX_LIGHTMAPS]:
                    if style == 255:
                        break
                    if style >= 32 or style == 0:
                        light.set_cache_state(r, surface)
                        break
            best.join(current)

        if not config.tile_rendering and not affected:
            continue
        if config.tile_rendering:
            # the last frames' changes too, so the copies agree
            apply_changes = affected
            saved = _Rect(best.top, best.bottom, best.left, best.right)
            for k in range(MAX_LIGHTMAP_COPIES):
                if r.tile_changes.altered[i][k]:
                    apply_changes = True
                    best.join(r.tile_changes.rects[i][k])
            r.tile_changes.altered[i][buffer.lightmap_copy] = affected
            if affected:
                r.tile_changes.rects[i][buffer.lightmap_copy] = saved
            if not apply_changes:
                continue

        if not pixelstore_set:
            GL.glPixelStorei(GL.GL_UNPACK_ROW_LENGTH, BLOCK_WIDTH)
            pixelstore_set = True
        base = (best.top * BLOCK_WIDTH + best.left) * LIGHTMAP_BYTES
        gl1_image.bind(r, r.state.lightmap_textures + i + texture_offset)
        GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, best.left, best.top, best.right - best.left,
                           best.bottom - best.top, GL_LIGHTMAP_FORMAT, GL.GL_UNSIGNED_BYTE,
                           bytes(r.lightmaps.lightmap_buffer[i][base:]))
    if pixelstore_set:
        GL.glPixelStorei(GL.GL_UNPACK_ROW_LENGTH, 0)


def _visible_textures(r: "Gl1Renderer") -> list[Any]:
    return [image for image in r.images.loaded()
            if image.registration_sequence and image.texturechain]


def _draw_texture_chains(r: "Gl1Renderer") -> None:
    """The visible surfaces, texture by texture (in the order found); with
    multitexturing the warped ones after the rest."""

    r.c_visible_textures = 0
    buffer = r.buffer
    single, multi = gl1_buffer.BufferType.SINGLE_TEX, gl1_buffer.BufferType.MULTI_TEX
    if not r.config.multitexture:
        for image in _visible_textures(r):
            r.c_visible_textures += 1
            for surface in reversed(image.texturechain):
                buffer.update(single, image.texnum, 0, surface.flags, 1)
                _render_brush_poly(r, surface)
            image.texturechain = []
        buffer.apply()
        return

    images = _visible_textures(r)
    for image in images:
        r.c_visible_textures += 1
        for surface in reversed(image.texturechain):
            if not surface.flags & ref_shared.SURF_DRAWTURB:
                buffer.update(multi, image.texnum, surface.lightmap_texture, 0, 1)
                _render_lightmapped_poly(r, surface)
    buffer.apply()
    gl1_image.enable_multitexture(r, False)  # there may be no warped surfaces
    for image in images:
        for surface in reversed(image.texturechain):
            if surface.flags & ref_shared.SURF_DRAWTURB:
                buffer.update(single, image.texnum, 0, surface.flags, 1)
                _render_brush_poly(r, surface)
        image.texturechain = []
    buffer.apply()


def _mark_brush_lights(r: "Gl1Renderer", brush: Any) -> None:
    refdef = r.view.refdef
    for k in range(refdef.num_dlights):
        files_surf.mark_lights(refdef.dlights[k], 1 << k, brush.nodes[brush.first_node],
                               r.dlight_frame_count, functools.partial(light.mark_surface_lights,
                                                                       r))


def _draw_inline_model(r: "Gl1Renderer", entity: Any, brush: Any) -> None:
    config = r.config
    if not config.multitexture and not r.cvars.gl1_flashblend.value:
        _mark_brush_lights(r, brush)  # with multitexturing, done for the regeneration
    translucent = entity.flags & shared.RF_TRANSLUCENT
    if translucent:
        GL.glEnable(GL.GL_BLEND)
        GL.glColor4f(1, 1, 1, 0.25)
        gl1_image.tex_env(r, GL.GL_MODULATE)
    buffer = r.buffer
    first = brush.first_model_surface
    for surface in brush.surfaces[first:first + brush.num_model_surfaces]:
        if not files_surf.faces_view(surface, r.modelorg):
            continue
        if surface.texinfo.flags & TRANSLUCENT:
            r.alpha_surfaces.append(surface)
            continue
        image = files_surf.texture_animation(entity, surface.texinfo)
        if config.multitexture and not surface.flags & ref_shared.SURF_DRAWTURB:
            buffer.update(gl1_buffer.BufferType.MULTI_TEX, image.texnum,
                          surface.lightmap_texture, 0, 1)
            _render_lightmapped_poly(r, surface)
        else:
            buffer.update(gl1_buffer.BufferType.SINGLE_TEX, image.texnum, 0, surface.flags, 1)
            _render_brush_poly(r, surface)
    buffer.apply()
    if not translucent:
        _blend_lightmaps(r, brush)
    else:
        GL.glDisable(GL.GL_BLEND)
        GL.glColor4f(1, 1, 1, 1)
        gl1_image.tex_env(r, GL.GL_REPLACE)


def draw_brush_model(r: "Gl1Renderer", entity: Any, brush: Any) -> None:
    if brush.num_model_surfaces == 0:
        return
    r.state.current_textures[0] = r.state.current_textures[1] = -1
    rotated, mins, maxs = files_surf.brush_model_bounds(entity, brush)
    if r.cvars.r_cull.value and files_surf.cull_box(mins, maxs, r.view.frustum):
        return
    if r.cvars.gl_zfix.value:
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
    GL.glColor4f(1, 1, 1, 1)
    r.lightmaps.clear_surfaces()
    r.modelorg[:] = files_surf.view_in_model(r.view.refdef.vieworg, entity, rotated)
    GL.glPushMatrix()
    entity.angles[0] = -entity.angles[0]
    entity.angles[2] = -entity.angles[2]
    entities.rotate_for_entity(entity)
    entity.angles[0] = -entity.angles[0]
    entity.angles[2] = -entity.angles[2]
    gl1_image.tex_env(r, GL.GL_REPLACE if r.cvars.r_lightmap.value else GL.GL_MODULATE)
    _draw_inline_model(r, entity, brush)
    GL.glPopMatrix()
    if r.cvars.gl_zfix.value:
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)


def _recursive_world_node(r: "Gl1Renderer", entity: Any, node: Any) -> None:
    """The visible surfaces of the node's side the view is on first, chained
    by texture (and lightmap); the sky widens the sky box, the translucent
    wait."""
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

    multitexture = r.config.multitexture
    framecount = r.view.frame_count
    surfaces = r.view.world_model.surfaces
    for surface in surfaces[node.first_surface:node.first_surface + node.num_surfaces]:
        if surface.vis_frame != framecount:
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
            image.texturechain.append(surface)
            if multitexture and not flags & shared.SURF_WARP:
                # for the regeneration of the lightmaps
                r.lightmaps.lightmap_surfaces[surface.lightmap_texture].append(surface)

    _recursive_world_node(r, entity, node.children[1 - side])


def _brush_lighting(r: "Gl1Renderer") -> None:
    """With multitexturing: the visible brush models' lit surfaces into the
    lightmap chains too, for their regeneration (R_GetBrushesLighting)."""
    if (not r.config.multitexture or not r.cvars.r_drawentities.value
        or r.cvars.gl1_flashblend.value):
        return
    refdef = r.view.refdef
    framecount = r.view.frame_count
    for entity in refdef.entities[:refdef.num_entities]:
        if entity.flags & shared.RF_BEAM:
            continue
        brush = entity.model
        if (not brush or brush.type != ref_shared.ModelType.BRUSH
            or brush.num_model_surfaces == 0):
            continue
        _, mins, maxs = files_surf.brush_model_bounds(entity, brush)
        if r.cvars.r_cull.value and files_surf.cull_box(mins, maxs, r.view.frustum):
            continue
        _mark_brush_lights(r, brush)
        first = brush.first_model_surface
        for surface in brush.surfaces[first:first + brush.num_model_surfaces]:
            if (surface.texinfo.flags & (TRANSLUCENT | shared.SURF_WARP)
                or surface.flags & ref_shared.SURF_DRAWTURB
                or surface.lightmap_chain_frame == framecount):
                continue  # not lit, or in the chain already
            # (the C tests against the last modelorg here, not this model's)
            if files_surf.faces_view(surface, r.modelorg):
                surface.lightmap_chain_frame = framecount
                r.lightmaps.lightmap_surfaces[surface.lightmap_texture].append(surface)


def draw_world(r: "Gl1Renderer") -> None:
    refdef = r.view.refdef
    if not r.cvars.r_drawworld.value or refdef.rdflags & shared.RDF_NOWORLDMODEL:
        return
    r.modelorg[:] = refdef.vieworg[:3]
    world_entity = scene.Entity()
    world_entity.frame = int(refdef.time * 2)  # the world's textures animate on their own
    r.state.current_textures[0] = r.state.current_textures[1] = -1
    GL.glColor4f(1, 1, 1, 1)
    r.lightmaps.clear_surfaces()
    warp.clear_sky_box(r)
    _recursive_world_node(r, world_entity, r.view.world_model.nodes[0])
    _brush_lighting(r)
    _regen_all_lightmaps(r)
    _draw_texture_chains(r)
    _blend_lightmaps(r, r.view.world_model)
    warp.draw_sky_box(r)
    _draw_triangle_outlines(r)


def mark_leaves(r: "Gl1Renderer") -> None:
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
                           functools.partial(model.cluster_pvs, r),
                           bool(r.cvars.r_novis.value) or r.view.cluster == -1)
