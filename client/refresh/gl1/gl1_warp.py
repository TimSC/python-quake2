"""gl1's warps and sky (Yamagi's gl1_warp.c): water and lava surfaces cut
into pieces and drawn with a sine warp, and the sky box, drawn where the
sky's surfaces show it.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
import os
import re
from typing import Any

import numpy as np
import OpenGL.GL as GL

from client.refresh import ref_shared, warp
from client.refresh.gl1 import gl1_buffer, gl1_image, gl1_main, gl1_misc
from client.refresh.gl1.header import model
from common.header import shared

TURBSCALE = 256.0 / (2 * math.pi)


def load_turbsin() -> list[float]:
    """The warp's sine table (warpsin.h, the C's r_turbsin)."""
    with open(os.path.join(os.path.dirname(__file__), "warpsin.h")) as f:
        text = f.read()
    text = text[text.index("*/") + 2:]  # after the licence
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?(?:e[+-]?\d+)?", text)]


turbsin = load_turbsin()  # halved by RI_Init with gl1's scaled turbulence
sky = warp.SkyBox()


def subdivide_surface(brush: Any, surface: ref_shared.Surface) -> None:
    """Cuts a warped surface into its polygons."""
    corners = warp.surface_polygon(brush, surface)
    for positions, st in warp.subdivide_polygon(corners, surface.texinfo.vecs,
                                                "R_SubdividePolygon: "):
        poly = model.Poly()
        poly.verts = np.zeros((len(positions), model.VERTEX_SIZE), dtype=np.float32)
        poly.verts[:, 0:3] = positions
        poly.verts[:, 3:5] = st
        poly.num_verts = len(positions)
        surface.polys.insert(0, poly)


def emit_water_polys(surface: ref_shared.Surface) -> None:
    """The surface's pieces, their texture warped with time (and flowing)."""
    time = gl1_main.view.refdef.time
    scroll = 0
    if surface.texinfo.flags & shared.SURF_FLOWING:
        scroll = -64 * ((time * 0.5) - int(time * 0.5))
    buffer = gl1_buffer.buffer
    for poly in surface.polys:
        count = poly.num_verts
        buffer.set_indices(GL.GL_TRIANGLE_FAN, count)
        for v in poly.verts[:count].tolist():
            os_, ot = v[3], v[4]
            s = os_ + turbsin[int((ot * 0.125 + time) * TURBSCALE) & 255] + scroll
            t = ot + turbsin[int((os_ * 0.125 + time) * TURBSCALE) & 255]
            buffer.add_vertex(v[0], v[1], v[2])
            buffer.add_tex_coord(s * (1.0 / 64), t * (1.0 / 64))


def add_sky_surface(surface: ref_shared.Surface) -> None:
    for poly in surface.polys:
        sky.add_polygon(poly.verts[:poly.num_verts, :3] - gl1_main.view.origin)


def clear_sky_box() -> None:
    sky.clear()


def _sky_vertex(s: float, t: float, axis: int) -> tuple[list[float], tuple[float, float]]:
    """A corner of a face at (s, t) from -1 to 1, in doubles as gl1's C (gl3's
    is float32), and its texture coordinates."""
    distance = 2300 if gl1_main.cvars.r_farsee.value == 0 else 4096
    b = (s * distance, t * distance, distance)
    v = [-b[-k - 1] if k < 0 else b[k - 1] for k in warp.ST_TO_VEC[axis]]
    s = min(max((s + 1) * 0.5, sky.st_min), sky.st_max)
    t = min(max((t + 1) * 0.5, sky.st_min), sky.st_max)
    return v, (s, 1.0 - t)


def draw_sky_box() -> None:
    if sky.rotate and sky.nothing_visible():
        return
    GL.glPushMatrix()
    origin = gl1_main.view.origin
    GL.glTranslatef(origin[0], origin[1], origin[2])
    GL.glRotatef(gl1_main.view.refdef.time * sky.rotate, sky.axis[0], sky.axis[1], sky.axis[2])
    if sky.rotate:
        sky.show_all()
    for i in range(6):
        if not sky.face_visible(i):
            continue
        gl1_image.bind(sky.images[warp.SKY_TEXTURE_ORDER[i]].texnum)
        s0, t0 = float(sky.mins[0][i]), float(sky.mins[1][i])
        s1, t1 = float(sky.maxs[0][i]), float(sky.maxs[1][i])
        corners = [_sky_vertex(s, t, i) for s, t in ((s0, t0), (s0, t1), (s1, t1), (s1, t0))]
        vertices = np.array([v for v, _ in corners], dtype=np.float32)
        tex = np.array([st for _, st in corners], dtype=np.float32)
        GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
        GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glVertexPointer(3, GL.GL_FLOAT, 0, vertices)
        GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, tex)
        GL.glDrawArrays(GL.GL_TRIANGLE_FAN, 0, 4)
        GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
        GL.glDisableClientState(GL.GL_TEXTURE_COORD_ARRAY)
    GL.glPopMatrix()


def set_sky(name: str, rotate: float, axis: Any) -> None:
    sky.set(name, rotate, axis, gl1_image.find_image, gl1_main.config.paletted_texture,
            gl1_misc.notexture, "RI_SetSky")
