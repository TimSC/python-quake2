"""gl3's lightmaps (Yamagi's gl3_lightmap.c): packing each surface's
lightmaps into blocks, uploading the blocks, and the brush polygons with
their texture and lightmap coordinates. All the lightmaps are made when the
level loads; the light styles and dynamic lights are applied in the shaders.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import Any

import numpy as np
import OpenGL.GL as GL

from client import ref
from client.refresh import ref_shared
from client.refresh.files import surf as files_surf
from client.refresh.gl3 import gl3_image, gl3_light, gl3_main, gl3_surf
from client.refresh.gl3.header import local, model
from common import clientserver
from common.header import shared

GL_LIGHTMAP_FORMAT = GL.GL_RGBA

# the light styles the lightmaps are built with: all at full light
_full_light_styles = [ref.LightStyle() for _ in range(shared.MAX_LIGHTSTYLES)]


def init_block() -> None:
    gl3_surf.gl3_lms.blocks.clear()


def upload_block() -> None:
    """Uploads the current block's lightmaps (one a light style, each in its
    own texture unit) and moves to the next block."""
    lms = gl3_surf.gl3_lms
    gl3_image.bind_lightmap(lms.current_lightmap_texture)
    for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
        gl3_main.state.select_tmu(GL.GL_TEXTURE1 + i)  # GL_TEXTURE2 is GL_TEXTURE1 + 1, ...
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL_LIGHTMAP_FORMAT, local.BLOCK_WIDTH,
                        local.BLOCK_HEIGHT, 0, GL_LIGHTMAP_FORMAT, GL.GL_UNSIGNED_BYTE,
                        lms.lightmap_buffers[i])
    lms.current_lightmap_texture += 1
    if lms.current_lightmap_texture == local.MAX_LIGHTMAPS:
        clientserver.error(shared.ERR_DROP, "LM_UploadBlock() - MAX_LIGHTMAPS exceeded\n")


def build_polygon_from_surface(brush: Any, surface: ref_shared.Surface) -> None:
    """The surface's polygon, with the texture's and the lightmap's
    coordinates and the normal (turned to the front) for the shaders."""
    num_verts = surface.num_edges
    poly = model.Poly(num_verts)
    poly.flags = surface.flags
    surface.polys.insert(0, poly)

    normal = np.array(surface.plane.normal, dtype=np.float32)
    if surface.flags & ref_shared.SURF_PLANEBACK:
        normal = -normal

    corners = files_surf.polygon_vertices(brush, surface, local.BLOCK_WIDTH, local.BLOCK_HEIGHT)
    for vert, (position, s, t, lightmap_s, lightmap_t) in zip(poly.vertices, corners, strict=True):
        vert["pos"] = position
        vert["texCoord"] = (s, t)
        vert["lmTexCoord"] = (lightmap_s, lightmap_t)
        vert["normal"] = normal
        vert["lightFlags"] = 0


def create_surface_lightmap(surface: ref_shared.Surface) -> None:
    """Places the surface's lightmap in a block (the next if this one is full)
    and builds it there."""
    if surface.flags & (ref_shared.SURF_DRAWSKY | ref_shared.SURF_DRAWTURB):
        return
    width = (surface.extents[0] >> 4) + 1
    height = (surface.extents[1] >> 4) + 1
    blocks = gl3_surf.gl3_lms.blocks
    place = blocks.alloc(width, height)
    if place is None:
        upload_block()
        init_block()
        place = blocks.alloc(width, height)
        if place is None:
            clientserver.error(shared.ERR_FATAL,
                               f"Consecutive calls to LM_AllocBlock({width},{height}) failed\n")
    surface.light_s, surface.light_t = place
    surface.lightmap_texture = gl3_surf.gl3_lms.current_lightmap_texture
    gl3_light.build_lightmap(
        surface, (surface.light_t * local.BLOCK_WIDTH + surface.light_s) * local.LIGHTMAP_BYTES,
        local.BLOCK_WIDTH * local.LIGHTMAP_BYTES)


def begin_building_lightmaps(brush: Any) -> None:
    gl3_surf.gl3_lms.blocks.clear()
    gl3_main.view.frame_count = 1  # no dlight cache
    # the base light styles, so the lightmaps aren't built again when first seen
    for style in _full_light_styles:
        style.rgb[:] = 1
        style.white = 3
    gl3_main.view.refdef.lightstyles = _full_light_styles
    gl3_surf.gl3_lms.current_lightmap_texture = 0


def end_building_lightmaps() -> None:
    upload_block()
