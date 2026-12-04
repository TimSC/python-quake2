"""gl3's warps and sky (Yamagi's gl3_warp.c): water and lava surfaces cut
into pieces (the shader warps them), and the sky box, drawn where the sky's
surfaces show it.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import Any

import numpy as np
import OpenGL.GL as GL

from client.refresh import ref_shared, warp
from client.refresh.gl3 import gl3_image, gl3_main, gl3_misc
from client.refresh.gl3.header import hmm, local, model
from common.header import shared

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
        time = gl3_main.r_newrefdef.time
        scroll = -64.0 * ((time * 0.5) - int(time * 0.5))
        if scroll == 0.0:  # as GL3_DrawGLFlowingPoly does
            scroll = -64.0
    # the shader reads the scroll, so it is set even when 0
    draw_cmd.scroll = scroll
    draw_cmd.flags |= local.DCFlag_UseScroll
    # these surfaces have no lightmap: water at full light looks wrong in the
    # dark, so it gets half (on top of the intensity); lava glows, at full
    draw_cmd.lightScaleForTurb = 1.0 if surface.texinfo.image.is_lava else 0.5
    draw_cmd.flags |= local.DCFlag_UseLightScaleForTurb
    local.GL3_SetDrawCmdShader(draw_cmd, gl3_main.gl3state.si3Dturb)
    for poly in surface.polys:
        gl3_main.GL3_Add3DdrawCmdToBatch(poly.vertices, poly.num_verts, GL.GL_TRIANGLE_FAN,
                                         draw_cmd)


def add_sky_surface(surface: ref_shared.Surface) -> None:
    for poly in surface.polys:
        sky.add_polygon((poly.vertices["pos"][:poly.num_verts]
                         - gl3_main.gl3_origin).astype(np.float32))


def clear_sky_box() -> None:
    sky.clear()


def _sky_vertex(s: Any, t: Any, axis: int, vert: Any) -> None:
    """A corner of a face at (s, t) from -1 to 1, in float32 as gl3's C (gl1's
    is in doubles)."""
    distance = 2300.0 if gl3_main.r_farsee.value == 0 else 4096.0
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
    draw_cmd = local.GL3_CreateDrawCmd()
    origin = gl3_main.gl3_origin
    matrix = hmm.translate(hmm.vec3(origin[0], origin[1], origin[2]))
    if sky.rotate != 0.0:
        axis = hmm.vec3(sky.axis[0], sky.axis[1], sky.axis[2])
        matrix = hmm.multiply(matrix, hmm.rotate(gl3_main.r_newrefdef.time * sky.rotate, axis))
        sky.show_all()
    gl3_main.GL3_SetDrawCmdTransMatrix(draw_cmd, matrix)
    local.GL3_SetDrawCmdShader(draw_cmd, gl3_main.gl3state.si3Dsky)
    # one draw a face (they have different textures)
    for i in range(6):
        if not sky.face_visible(i):
            continue
        vertices = np.zeros(4, dtype=model.BRUSH_VERTEX)
        draw_cmd.texnum = sky.images[warp.SKY_TEXTURE_ORDER[i]].texnum
        s0, t0, s1, t1 = sky.mins[0][i], sky.mins[1][i], sky.maxs[0][i], sky.maxs[1][i]
        for vert, (s, t) in zip(vertices, ((s0, t0), (s0, t1), (s1, t1), (s1, t0)), strict=True):
            _sky_vertex(s, t, i, vert)
        gl3_main.GL3_Add3DdrawCmdToBatch(vertices, 4, GL.GL_TRIANGLE_FAN, draw_cmd)


def set_sky(name: str, rotate: float, axis: Any) -> None:
    sky.set(name, rotate, axis, gl3_image.GL3_FindImage, gl3_main.r_palettedtexture.value,
            gl3_misc.notexture, "GL3_SetSky")
