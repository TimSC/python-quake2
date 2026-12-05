"""gl3's warps and sky (Yamagi's gl3_warp.c): water and lava surfaces cut
into pieces (the shader warps them), and the sky box, drawn where the sky's
surfaces show it.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer import warp
from quake2.client.renderer.gl3 import batching, hmm, image, main, misc, state
from quake2.client.renderer.gl3 import vertices as model
from quake2.engine import shared

sky = warp.SkyBox()


def subdivide_surface(brush: Any, surface: ref_shared.Surface) -> None:
    """Cuts a warped surface into its polygons."""
    corners = warp.surface_polygon(brush, surface)
    normal = surface.plane.normal
    for positions, st in warp.subdivide_polygon(corners, surface.texinfo.vecs, ""):
        poly = model.Poly(len(positions))
        poly.vertices["pos"] = positions
        poly.vertices["texCoord"] = st
        poly.vertices["normal"] = normal
        surface.polys.insert(0, poly)


def emit_water_polys(surface: ref_shared.Surface, draw_cmd: Any) -> None:
    """The surface's pieces, for the turbulence shader (which warps them)."""
    scroll = 0.0
    if surface.texinfo.flags & shared.SURF_FLOWING:
        time = main.view.refdef.time
        scroll = -64.0 * ((time * 0.5) - int(time * 0.5))
        if scroll == 0.0:  # as GL3_DrawGLFlowingPoly does
            scroll = -64.0
    # the shader reads the scroll, so it is set even when 0
    draw_cmd.scroll = scroll
    draw_cmd.flags |= state.DrawFlag.USE_SCROLL
    # these surfaces have no lightmap: water at full light looks wrong in the
    # dark, so it gets half (on top of the intensity); lava glows, at full
    draw_cmd.light_scale_for_turb = 1.0 if surface.texinfo.image.is_lava else 0.5
    draw_cmd.flags |= state.DrawFlag.USE_LIGHT_SCALE_FOR_TURB
    draw_cmd.shader = main.state.shaders.turbulent
    for poly in surface.polys:
        batching.batch.add(poly.vertices, poly.num_verts, GL.GL_TRIANGLE_FAN,
                                         draw_cmd)


def add_sky_surface(surface: ref_shared.Surface) -> None:
    for poly in surface.polys:
        sky.add_polygon((poly.vertices["pos"][:poly.num_verts]
                         - main.view.origin).astype(np.float32))


def clear_sky_box() -> None:
    sky.clear()


def _sky_vertex(s: Any, t: Any, axis: int, vert: Any) -> None:
    """A corner of a face at (s, t) from -1 to 1, in float32 as gl3's C (gl1's
    is in doubles)."""
    distance = 2300.0 if main.cvars.r_farsee.value == 0 else 4096.0
    b = np.array([0, 0, distance], dtype=np.float32)
    b[0] = s * distance
    b[1] = t * distance
    v = np.zeros(3, dtype=np.float32)
    for j, k in enumerate(warp.ST_TO_VEC[axis]):
        v[j] = -b[-k - 1] if k < 0 else b[k - 1]
    # half a texel in, so the faces don't show seams
    s = (s + 1) * 0.5
    t = (t + 1) * 0.5
    if s < sky.st_min:
        s = sky.st_min
    elif s > sky.st_max:
        s = sky.st_max
    if t < sky.st_min:
        t = sky.st_min
    elif t > sky.st_max:
        t = sky.st_max
    vert["pos"] = v
    vert["texCoord"] = (s, 1.0 - t)
    vert["lmTexCoord"] = (0.0, 0.0)


def draw_sky_box() -> None:
    if sky.rotate and sky.nothing_visible():
        return
    draw_cmd = state.DrawCommand()
    origin = main.view.origin
    matrix = hmm.translate(hmm.vec3(origin[0], origin[1], origin[2]))
    if sky.rotate != 0.0:
        axis = hmm.vec3(sky.axis[0], sky.axis[1], sky.axis[2])
        matrix = hmm.multiply(matrix, hmm.rotate(main.view.refdef.time * sky.rotate, axis))
        sky.show_all()
    batching.batch.set_model_matrix(draw_cmd, matrix)
    draw_cmd.shader = main.state.shaders.sky
    # one draw a face (they have different textures)
    for i in range(6):
        if not sky.face_visible(i):
            continue
        vertices = np.zeros(4, dtype=model.BRUSH_VERTEX)
        draw_cmd.texnum = sky.images[warp.SKY_TEXTURE_ORDER[i]].texnum
        s0, t0, s1, t1 = sky.mins[0][i], sky.mins[1][i], sky.maxs[0][i], sky.maxs[1][i]
        for vert, (s, t) in zip(vertices, ((s0, t0), (s0, t1), (s1, t1), (s1, t0)), strict=True):
            _sky_vertex(s, t, i, vert)
        batching.batch.add(vertices, 4, GL.GL_TRIANGLE_FAN, draw_cmd)


def set_sky(name: str, rotate: float, axis: Any) -> None:
    sky.set(name, rotate, axis, image.find_image, main.cvars.r_palettedtexture.value,
            misc.notexture, "GL3_SetSky")
