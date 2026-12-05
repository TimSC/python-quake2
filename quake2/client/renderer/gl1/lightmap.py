"""gl1's lightmaps (Yamagi's gl1_lightmap.c): packing the surfaces'
lightmaps into blocks, their buffers and uploads, and the brush polygons
with their texture and lightmap coordinates. Without multitexturing, block 0
is the dynamic lightmap, rebuilt each frame for the dynamically lit surfaces.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client import scene
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl1 import image, light, polygons
from quake2.engine import printing, shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer

MAX_LIGHTMAP_COPIES = 3  # for tile (deferred) rendering platforms

BLOCK_WIDTH = 128
BLOCK_HEIGHT = 128
LIGHTMAP_BYTES = 4
MAX_LIGHTMAPS = 128

GL_LIGHTMAP_FORMAT = GL.GL_RGBA


def free_lightmap_buffers(r: "Gl1Renderer") -> None:
    r.lightmaps.lightmap_buffer[:] = [None] * MAX_LIGHTMAPS


def alloc_lightmap_buffer(r: "Gl1Renderer", buffer: int, clean: bool) -> None:
    """Makes the buffer if it isn't there; clean empties it."""
    buffers = r.lightmaps.lightmap_buffer
    size = BLOCK_WIDTH * BLOCK_HEIGHT * LIGHTMAP_BYTES
    if not buffers[buffer]:
        buffers[buffer] = bytearray(size)
    elif clean:
        buffers[buffer][:] = bytes(size)


def init_block(r: "Gl1Renderer") -> None:
    r.lightmaps.blocks.clear()
    if r.config.multitexture:
        alloc_lightmap_buffer(r, r.lightmaps.current_lightmap_texture, False)


def _upload(r: "Gl1Renderer", texture: int, data: bytes) -> None:
    image.bind(r, r.state.lightmap_textures + texture)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL_LIGHTMAP_FORMAT, BLOCK_WIDTH, BLOCK_HEIGHT, 0,
                    GL_LIGHTMAP_FORMAT, GL.GL_UNSIGNED_BYTE, data)


def upload_block(r: "Gl1Renderer", dynamic: bool) -> None:
    """Uploads the block: the dynamic one's used rows, or the current one
    (then the next block is current)."""
    lms = r.lightmaps
    buffer = lms.current_lightmap_texture if r.config.multitexture else 0
    data = bytes(lms.lightmap_buffer[buffer])
    if dynamic:
        image.bind(r, r.state.lightmap_textures)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, BLOCK_WIDTH, max(lms.blocks.allocated),
                           GL_LIGHTMAP_FORMAT, GL.GL_UNSIGNED_BYTE, data)
        return

    texture = lms.current_lightmap_texture
    _upload(r, texture, data)
    if r.config.tile_rendering and buffer != 0:
        for copy in range(1, MAX_LIGHTMAP_COPIES):
            _upload(r, MAX_LIGHTMAPS * copy + texture, data)
    lms.current_lightmap_texture += 1
    if lms.current_lightmap_texture == MAX_LIGHTMAPS:
        printing.error(shared.ERR_DROP, "LM_UploadBlock: MAX_LIGHTMAPS exceeded\n")


def alloc_block(r: "Gl1Renderer", width: int, height: int) -> tuple[int, int] | None:
    """A place in the current block, or None if it is full."""
    return r.lightmaps.blocks.alloc(width, height)


def build_polygon_from_surface(brush: Any, surface: ref_shared.Surface) -> None:
    """The surface's polygon: rows of xyz, the texture's st and the lightmap's st."""
    corners = files_surf.polygon_vertices(brush, surface, BLOCK_WIDTH, BLOCK_HEIGHT)
    poly = polygons.Poly()
    poly.verts = np.zeros((len(corners), polygons.VERTEX_SIZE), dtype=np.float32)
    poly.flags = surface.flags
    poly.num_verts = len(corners)
    surface.polys.insert(0, poly)
    for row, (position, s, t, lightmap_s, lightmap_t) in zip(poly.verts, corners, strict=True):
        row[:3] = position
        row[3:7] = (s, t, lightmap_s, lightmap_t)


def create_surface_lightmap(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """Places the surface's lightmap in a block (the next if this one is full)
    and builds it there."""
    if surface.flags & (ref_shared.SURF_DRAWSKY | ref_shared.SURF_DRAWTURB):
        return
    width = (surface.extents[0] >> 4) + 1
    height = (surface.extents[1] >> 4) + 1
    place = alloc_block(r, width, height)
    if place is None:
        upload_block(r, False)
        init_block(r)
        place = alloc_block(r, width, height)
        if place is None:
            printing.error(shared.ERR_FATAL, "LM_CreateSurfaceLightmap: Consecutive calls "
                           f"to LM_AllocBlock({width},{height}) failed\n")
    surface.light_s, surface.light_t = place
    surface.lightmap_texture = r.lightmaps.current_lightmap_texture
    buffer = surface.lightmap_texture if r.config.multitexture else 0
    base = (surface.light_t * BLOCK_WIDTH + surface.light_s) * LIGHTMAP_BYTES
    light.set_cache_state(r, surface)
    light.build_lightmap(r, surface, memoryview(r.lightmaps.lightmap_buffer[buffer])[base:],
                         BLOCK_WIDTH * LIGHTMAP_BYTES)


def begin_building_lightmaps(r: "Gl1Renderer", brush: Any) -> None:
    lms = r.lightmaps
    lms.blocks.clear()
    free_lightmap_buffers(r)
    r.view.frame_count = 1  # no dlight cache

    # the base light styles, so the lightmaps aren't built again when first seen
    styles = [scene.LightStyle() for _ in range(shared.MAX_LIGHTSTYLES)]
    for style in styles:
        style.rgb[:] = 1
        style.white = 3
    r.view.refdef.lightstyles = styles

    if not r.state.lightmap_textures:
        r.state.lightmap_textures = image.TEXNUM_LIGHTMAPS
    lms.current_lightmap_texture = 1
    if r.config.multitexture:
        alloc_lightmap_buffer(r, lms.current_lightmap_texture, False)
        return

    # the dynamic lightmap, for drawing without multitexturing
    alloc_lightmap_buffer(r, 0, True)
    _upload(r, 0, bytes(lms.lightmap_buffer[0]))


def end_building_lightmaps(r: "Gl1Renderer") -> None:
    upload_block(r, False)
