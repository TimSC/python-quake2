"""gl1's lighting (Yamagi's gl1_light.c): the dynamic lights as glowing
blobs (gl1_flashblend) or in the lightmaps, the light on models, and
building a surface's lightmap from its light styles and dynamic lights.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
import math
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from q2data import bsp as q2bsp
from quake2.client.renderer import light
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl1 import buffer as gl1_buffer
from quake2.engine import printing, shared, vectors

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer

# each texel row's or column's distance in the surface, for the dynamic lights
TEXEL_STEPS = np.arange(34, dtype=np.float32) * 16


def _render_dlight(r: "Gl1Renderer", dlight: Any) -> None:
    """A dynamic light as a fan: bright at the centre, black at the edge."""
    buffer = r.buffer
    radius = dlight.intensity * 0.35
    buffer.set_indices(GL.GL_TRIANGLE_FAN, 18)
    centre = [dlight.origin[i] - r.view.forward[i] * radius for i in range(3)]
    buffer.add_vertex(*centre)
    buffer.add_color(*(int(dlight.color[i] * 51) for i in range(3)), 255)  # 255 * 0.2
    vright, vup = r.view.right, r.view.up
    for i in range(16, -1, -1):
        a = i / 16.0 * math.pi * 2
        buffer.add_vertex(*(dlight.origin[j] + vright[j] * math.cos(a) * radius
                            + vup[j] * math.sin(a) * radius for j in range(3)))
        buffer.add_color(0, 0, 0, 255)


def render_dlights(r: "Gl1Renderer") -> None:
    """gl1_flashblend: the dynamic lights drawn as blobs."""

    if not r.cvars.gl1_flashblend.value:
        return
    buffer = r.buffer
    buffer.update(gl1_buffer.BufferType.FLASH, 0, 0, 0, 1)
    r.dlight_frame_count = r.view.frame_count + 1  # the frame hasn't advanced yet
    GL.glDepthMask(GL.GL_FALSE)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glShadeModel(GL.GL_SMOOTH)
    GL.glEnable(GL.GL_BLEND)
    GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)
    refdef = r.view.refdef
    for dlight in light.dynamic_lights(refdef):
        _render_dlight(r, dlight)
    buffer.apply()
    GL.glColor4f(1, 1, 1, 1)
    GL.glDisable(GL.GL_BLEND)
    GL.glEnable(GL.GL_TEXTURE_2D)
    GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
    GL.glDepthMask(GL.GL_TRUE)


def mark_surface_lights(r: "Gl1Renderer", dlight: Any, bit: int, node: Any, frame: int) -> None:
    light.mark_surface_lights(r.view.world_model.surfaces, dlight, bit, node, frame,
                              reset_all=False)


def push_dlights(r: "Gl1Renderer") -> None:
    """Marks the surfaces each dynamic light reaches (not with flash blending)."""

    if r.cvars.gl1_flashblend.value:
        return
    r.dlight_frame_count = r.view.frame_count + 1  # the frame hasn't advanced yet
    refdef = r.view.refdef
    root = r.view.world_model.nodes[0]
    for i, dlight in enumerate(light.dynamic_lights(refdef)):
        files_surf.mark_lights(dlight, 1 << i, root, r.dlight_frame_count,
                               functools.partial(mark_surface_lights, r))


def light_point(r: "Gl1Renderer", entity: Any, point: Any) -> np.ndarray:
    """The light on an entity at point (lighting.spot is where it was found)."""
    return r.lighting.light_point(r.view.world_model, entity, point, r.view.refdef,
                                  r.cvars.r_modulate.value)


def _add_dynamic_lights(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """Adds the dynamic lights the surface was marked with to blocklights.
    For each texel, as the C's loops: td = abs((int)(local[1] - t * 16)),
    sd likewise (Q_ftol) for s, dist = the larger plus half the smaller, and
    (frad - dist) * colour where dist < the light's reach on the plane."""
    width = (surface.extents[0] >> 4) + 1
    height = (surface.extents[1] >> 4) + 1
    texinfo, plane = surface.texinfo, surface.plane
    impact = np.zeros(3, dtype=np.float32)
    refdef = r.view.refdef
    for number, dlight in enumerate(light.dynamic_lights(refdef)):
        if not surface.dlight_bits & (1 << number):
            continue
        dist = vectors.dot_product(dlight.origin, plane.normal) - plane.dist
        radius = dlight.intensity - abs(dist)  # the highest intensity on the plane
        if radius < ref_shared.DLIGHT_CUTOFF:
            continue
        reach = radius - ref_shared.DLIGHT_CUTOFF
        for i in range(3):
            impact[i] = dlight.origin[i] - plane.normal[i] * dist
        local_s = (vectors.dot_product(impact, texinfo.vecs[0]) + texinfo.vecs[0][3]
                   - surface.texture_mins[0])
        local_t = (vectors.dot_product(impact, texinfo.vecs[1]) + texinfo.vecs[1][3]
                   - surface.texture_mins[1])
        td = np.abs((np.float32(local_t) - TEXEL_STEPS[:height]).astype(np.int32))[:, None]
        sd = np.abs((np.float32(local_s) - TEXEL_STEPS[:width]).astype(np.int32))
        texel_dist = np.where(sd > td, sd + (td >> 1), td + (sd >> 1))
        add = np.float32(radius) - texel_dist
        add[texel_dist >= reach] = 0
        block = r.blocklights[:height * width * 3].reshape((height, width, 3))
        block += add[:, :, None] * np.asarray(dlight.color, dtype=np.float32)


def set_cache_state(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """Remembers the light styles' levels the surface's lightmap was built with."""
    styles = r.view.refdef.lightstyles
    for i, style in enumerate(surface.styles[:q2bsp.MAX_LIGHTMAPS]):
        if style == 255:
            break
        surface.cached_light[i] = styles[style].white


def build_lightmap(r: "Gl1Renderer", surface: ref_shared.Surface, dest: Any, stride: int) -> None:
    """The surface's lightmap into dest (rows stride bytes apart): its light
    styles scaled and summed, plus the dynamic lights, as RGBA bytes."""
    if surface.texinfo.flags & (shared.SURF_SKY | shared.SURF_TRANS33 | shared.SURF_TRANS66
                                | shared.SURF_WARP):
        printing.error(shared.ERR_DROP, "R_BuildLightMap called for non-lit surface")
    width = (surface.extents[0] >> 4) + 1
    height = (surface.extents[1] >> 4) + 1
    size = width * height
    if size > (r.blocklights.size * 4) >> 4:  # the C's sizeof(s_blocklights) >> 4
        printing.error(shared.ERR_DROP, "R_BuildLightMap: Bad s_blocklights size")

    block = r.blocklights[:size * 3].reshape((size, 3))
    if surface.samples is None:
        block[:] = 255  # full light without light data
    else:
        styles = []  # up to the first unused (255)
        for style in surface.styles[:q2bsp.MAX_LIGHTMAPS]:
            if style == 255:
                break
            styles.append(style)
        light_styles = r.view.refdef.lightstyles
        modulate = r.cvars.r_modulate.value
        if len(styles) != 1:
            block[:] = 0
        for i, style in enumerate(styles):
            scale = [modulate * light_styles[style].rgb[j] for j in range(3)]
            texels = np.frombuffer(surface.samples, dtype=np.uint8, count=size * 3,
                                   offset=i * size * 3).reshape((size, 3))
            if scale[0] == 1.0 and scale[1] == 1.0 and scale[2] == 1.0:
                lit = texels
            else:
                lit = texels * np.array(scale, dtype=np.float32)
            if len(styles) == 1:
                block[:] = lit
            else:
                block += lit
        if surface.dlight_frame == r.view.frame_count:
            _add_dynamic_lights(r, surface)

    # as bytes: negative light is 0; a texel over 255 is scaled down to it
    # (alpha, the brightest of the three, is only for the mono lightmap)
    rgb = block.astype(np.int32)
    np.maximum(rgb, 0, out=rgb)
    brightest = rgb.max(axis=1)
    alpha = brightest
    over = brightest > 255
    if over.any():
        t = np.float32(255.0) / brightest[over].astype(np.float32)
        rgb[over] = (rgb[over].astype(np.float32) * t[:, None]).astype(np.int32)
        alpha = brightest.copy()
        alpha[over] = (brightest[over].astype(np.float32) * t).astype(np.int32)
    if r.state.minlight_set:
        rgb = np.frombuffer(r.minlight, dtype=np.uint8)[rgb]
    out = np.ndarray((height, width, 4), dtype=np.uint8, buffer=dest, strides=(stride, 4, 1))
    out[:, :, 0:3] = np.frombuffer(r.gamma_table, dtype=np.uint8)[rgb].reshape(
        (height, width, 3))
    out[:, :, 3] = alpha.reshape((height, width))
