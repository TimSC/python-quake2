"""gl3's warps and sky (Yamagi's gl3_warp.c): water and lava surfaces cut
into pieces (the shader warps them), and the sky box, drawn where the sky's
surfaces show it.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer import warp
from quake2.client.renderer.gl3 import hmm, state
from quake2.client.renderer.gl3 import vertices as model
from quake2.shared.contents import SURF_FLOWING

if TYPE_CHECKING:
    pass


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


class Warps:
    """The renderer's methods: The sky, and the warped water surfaces."""

    def emit_water_polys(self, surface: ref_shared.Surface, draw_cmd: Any) -> None:
        """The surface's pieces, for the turbulence shader (which warps them)."""
        scroll = 0.0
        if surface.texinfo.flags & SURF_FLOWING:
            time = self.view.refdef.time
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
        draw_cmd.shader = self.state.shaders.turbulent
        for poly in surface.polys:
            self.batch.add(poly.vertices, poly.num_verts, GL.GL_TRIANGLE_FAN,
                           draw_cmd)

    def add_sky_surface(self, surface: ref_shared.Surface) -> None:
        for poly in surface.polys:
            self.sky.add_polygon((poly.vertices["pos"][:poly.num_verts]
                                  - self.view.origin).astype(np.float32))

    def clear_sky_box(self) -> None:
        self.sky.clear()

    def _sky_vertex(self, s: Any, t: Any, axis: int, vert: Any) -> None:
        """A corner of a face at (s, t) from -1 to 1, in float32 as gl3's C (gl1's
        is in doubles)."""
        distance = 2300.0 if self.cvars.r_farsee.value == 0 else 4096.0
        b = np.array([0, 0, distance], dtype=np.float32)
        b[0] = s * distance
        b[1] = t * distance
        v = np.zeros(3, dtype=np.float32)
        for j, k in enumerate(warp.ST_TO_VEC[axis]):
            v[j] = -b[-k - 1] if k < 0 else b[k - 1]
        # half a texel in, so the faces don't show seams
        s = (s + 1) * 0.5
        t = (t + 1) * 0.5
        if s < self.sky.st_min:
            s = self.sky.st_min
        elif s > self.sky.st_max:
            s = self.sky.st_max
        if t < self.sky.st_min:
            t = self.sky.st_min
        elif t > self.sky.st_max:
            t = self.sky.st_max
        vert["pos"] = v
        vert["texCoord"] = (s, 1.0 - t)
        vert["lmTexCoord"] = (0.0, 0.0)

    def draw_sky_box(self) -> None:
        if self.sky.rotate and self.sky.nothing_visible():
            return
        draw_cmd = state.DrawCommand()
        origin = self.view.origin
        matrix = hmm.translate(hmm.vec3(origin[0], origin[1], origin[2]))
        if self.sky.rotate != 0.0:
            axis = hmm.vec3(self.sky.axis[0], self.sky.axis[1], self.sky.axis[2])
            matrix = hmm.multiply(matrix, hmm.rotate(self.view.refdef.time * self.sky.rotate,
                                                     axis))
            self.sky.show_all()
        self.batch.set_model_matrix(draw_cmd, matrix)
        draw_cmd.shader = self.state.shaders.sky
        # one draw a face (they have different textures)
        for i in range(6):
            if not self.sky.face_visible(i):
                continue
            vertices = np.zeros(4, dtype=model.BRUSH_VERTEX)
            draw_cmd.texnum = self.sky.images[warp.SKY_TEXTURE_ORDER[i]].texnum
            mins, maxs = self.sky.mins, self.sky.maxs
            s0, t0, s1, t1 = mins[0][i], mins[1][i], maxs[0][i], maxs[1][i]
            for vert, (s, t) in zip(vertices, ((s0, t0), (s0, t1), (s1, t1), (s1, t0)),
                                    strict=True):
                self._sky_vertex(s, t, i, vert)
            self.batch.add(vertices, 4, GL.GL_TRIANGLE_FAN, draw_cmd)

    def set_sky(self, name: str, rotate: float, axis: Any) -> None:
        self.sky.set(name, rotate, axis, self.find_image,
                     self.cvars.r_palettedtexture.value,
                     self.notexture, "GL3_SetSky")
