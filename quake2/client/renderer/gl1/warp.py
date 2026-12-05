"""gl1's warps and sky (Yamagi's gl1_warp.c): water and lava surfaces cut
into pieces and drawn with a sine warp, and the sky box, drawn where the
sky's surfaces show it.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
import math
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer import warp
from quake2.client.renderer.gl1 import image, polygons
from quake2.client.renderer.gl1.warp_sine import WARP_SINE
from quake2.engine import shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer

TURBSCALE = 256.0 / (2 * math.pi)


def load_turbsin() -> list[float]:
    """The warp's sine table, fresh (RI_Init may halve it)."""
    return list(WARP_SINE)


def subdivide_surface(brush: Any, surface: ref_shared.Surface) -> None:
    """Cuts a warped surface into its polygons."""
    corners = warp.surface_polygon(brush, surface)
    for positions, st in warp.subdivide_polygon(corners, surface.texinfo.vecs,
                                                "R_SubdividePolygon: "):
        poly = polygons.Poly()
        poly.verts = np.zeros((len(positions), polygons.VERTEX_SIZE), dtype=np.float32)
        poly.verts[:, 0:3] = positions
        poly.verts[:, 3:5] = st
        poly.num_verts = len(positions)
        surface.polys.insert(0, poly)


def emit_water_polys(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    """The surface's pieces, their texture warped with time (and flowing)."""
    time = r.view.refdef.time
    scroll = 0
    if surface.texinfo.flags & shared.SURF_FLOWING:
        scroll = -64 * ((time * 0.5) - int(time * 0.5))
    buffer = r.buffer
    for poly in surface.polys:
        count = poly.num_verts
        buffer.set_indices(GL.GL_TRIANGLE_FAN, count)
        for v in poly.verts[:count].tolist():
            os_, ot = v[3], v[4]
            s = os_ + r.turbsin[int((ot * 0.125 + time) * TURBSCALE) & 255] + scroll
            t = ot + r.turbsin[int((os_ * 0.125 + time) * TURBSCALE) & 255]
            buffer.add_vertex(v[0], v[1], v[2])
            buffer.add_tex_coord(s * (1.0 / 64), t * (1.0 / 64))


def add_sky_surface(r: "Gl1Renderer", surface: ref_shared.Surface) -> None:
    for poly in surface.polys:
        r.sky.add_polygon(poly.verts[:poly.num_verts, :3] - r.view.origin)


def clear_sky_box(r: "Gl1Renderer") -> None:
    r.sky.clear()


def _sky_vertex(r: "Gl1Renderer", s: float, t: float, axis: int) -> tuple[list[float], tuple[float,
                                                                                             float]]:
    """A corner of a face at (s, t) from -1 to 1, in doubles as gl1's C (gl3's
    is float32), and its texture coordinates."""
    distance = 2300 if r.cvars.r_farsee.value == 0 else 4096
    b = (s * distance, t * distance, distance)
    v = [-b[-k - 1] if k < 0 else b[k - 1] for k in warp.ST_TO_VEC[axis]]
    s = min(max((s + 1) * 0.5, r.sky.st_min), r.sky.st_max)
    t = min(max((t + 1) * 0.5, r.sky.st_min), r.sky.st_max)
    return v, (s, 1.0 - t)


def draw_sky_box(r: "Gl1Renderer") -> None:
    if r.sky.rotate and r.sky.nothing_visible():
        return
    GL.glPushMatrix()
    origin = r.view.origin
    GL.glTranslatef(origin[0], origin[1], origin[2])
    GL.glRotatef(r.view.refdef.time * r.sky.rotate, r.sky.axis[0], r.sky.axis[1], r.sky.axis[2])
    if r.sky.rotate:
        r.sky.show_all()
    for i in range(6):
        if not r.sky.face_visible(i):
            continue
        image.bind(r, r.sky.images[warp.SKY_TEXTURE_ORDER[i]].texnum)
        s0, t0 = float(r.sky.mins[0][i]), float(r.sky.mins[1][i])
        s1, t1 = float(r.sky.maxs[0][i]), float(r.sky.maxs[1][i])
        corners = [_sky_vertex(r, s, t, i) for s, t in ((s0, t0), (s0, t1), (s1, t1), (s1, t0))]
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


def set_sky(r: "Gl1Renderer", name: str, rotate: float, axis: Any) -> None:
    r.sky.set(name, rotate, axis, functools.partial(image.find_image, r),
              r.config.paletted_texture,
              r.notexture, "RI_SetSky")
