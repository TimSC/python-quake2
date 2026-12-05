"""gl3's lightmaps (Yamagi's gl3_lightmap.c): packing each surface's
lightmaps into blocks, uploading the blocks, and the brush polygons with
their texture and lightmap coordinates. All the lightmaps are made when the
level loads; the light styles and dynamic lights are applied in the shaders.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client import scene
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl3 import image, light, state, vertices
from quake2.engine import printing, shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

GL_LIGHTMAP_FORMAT = GL.GL_RGBA

# the light styles the lightmaps are built with: all at full light
_full_light_styles = [scene.LightStyle() for _ in range(shared.MAX_LIGHTSTYLES)]


def init_block(r: "Gl3Renderer") -> None:
    r.lightmaps.blocks.clear()


def upload_block(r: "Gl3Renderer") -> None:
    """Uploads the current block's lightmaps (one a light style, each in its
    own texture unit) and moves to the next block."""
    lms = r.lightmaps
    image.bind_lightmap(r, lms.current_lightmap_texture)
    for i in range(state.MAX_LIGHTMAPS_PER_SURFACE):
        r.state.select_tmu(GL.GL_TEXTURE1 + i)  # GL_TEXTURE2 is GL_TEXTURE1 + 1, ...
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL_LIGHTMAP_FORMAT, state.BLOCK_WIDTH,
                        state.BLOCK_HEIGHT, 0, GL_LIGHTMAP_FORMAT, GL.GL_UNSIGNED_BYTE,
                        lms.lightmap_buffers[i])
    lms.current_lightmap_texture += 1
    if lms.current_lightmap_texture == state.MAX_LIGHTMAPS:
        printing.error(shared.ERR_DROP, "LM_UploadBlock() - MAX_LIGHTMAPS exceeded\n")


def build_polygon_from_surface(brush: Any, surface: ref_shared.Surface) -> None:
    """The surface's polygon, with the texture's and the lightmap's
    coordinates and the normal (turned to the front) for the shaders."""
    num_verts = surface.num_edges
    poly = vertices.Poly(num_verts)
    poly.flags = surface.flags
    surface.polys.insert(0, poly)

    normal = np.array(surface.plane.normal, dtype=np.float32)
    if surface.flags & ref_shared.SURF_PLANEBACK:
        normal = -normal

    corners = files_surf.polygon_vertices(brush, surface, state.BLOCK_WIDTH, state.BLOCK_HEIGHT)
    for vert, (position, s, t, lightmap_s, lightmap_t) in zip(poly.vertices, corners, strict=True):
        vert["pos"] = position
        vert["texCoord"] = (s, t)
        vert["lmTexCoord"] = (lightmap_s, lightmap_t)
        vert["normal"] = normal
        vert["lightFlags"] = 0


def create_surface_lightmap(r: "Gl3Renderer", surface: ref_shared.Surface) -> None:
    """Places the surface's lightmap in a block (the next if this one is full)
    and builds it there."""
    if surface.flags & (ref_shared.SURF_DRAWSKY | ref_shared.SURF_DRAWTURB):
        return
    width = (surface.extents[0] >> 4) + 1
    height = (surface.extents[1] >> 4) + 1
    blocks = r.lightmaps.blocks
    place = blocks.alloc(width, height)
    if place is None:
        upload_block(r)
        init_block(r)
        place = blocks.alloc(width, height)
        if place is None:
            printing.error(shared.ERR_FATAL,
                           f"Consecutive calls to LM_AllocBlock({width},{height}) failed\n")
    surface.light_s, surface.light_t = place
    surface.lightmap_texture = r.lightmaps.current_lightmap_texture
    light.build_lightmap(
        r, surface, (surface.light_t * state.BLOCK_WIDTH + surface.light_s) * state.LIGHTMAP_BYTES,
        state.BLOCK_WIDTH * state.LIGHTMAP_BYTES)


def begin_building_lightmaps(r: "Gl3Renderer", brush: Any) -> None:
    r.lightmaps.blocks.clear()
    r.view.frame_count = 1  # no dlight cache
    # the base light styles, so the lightmaps aren't built again when first seen
    for style in _full_light_styles:
        style.rgb[:] = 1
        style.white = 3
    r.view.refdef.lightstyles = _full_light_styles
    r.lightmaps.current_lightmap_texture = 0


def end_building_lightmaps(r: "Gl3Renderer") -> None:
    upload_block(r)
