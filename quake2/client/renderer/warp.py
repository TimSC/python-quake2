"""What gl1 and gl3 share of their warps and sky (Yamagi's gl1_warp.c and
gl3_warp.c): cutting warped surfaces into 64 unit pieces, and finding which
parts of the sky box the sky's surfaces show.

The arithmetic is the C's, in float32 (the vertices are), in its order.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from quake2.client.renderer import shared as ref_shared
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import vectors
from quake2.shared.limits import MAX_QPATH

SUBDIVIDE_SIZE = 64
MAX_SUBDIVIDE_VERTS = 60
ON_EPSILON = 0.1  # on a plane, within this
MAX_CLIP_VERTS = 64

SKY_SUFFIXES = ("rt", "bk", "lf", "ft", "up", "dn")  # 3D Studio's environment maps
SKY_TEXTURE_ORDER = (0, 2, 1, 3, 4, 5)
# the planes the sky polygons are clipped to, between the box's faces
SKY_CLIP = np.array([[1, 1, 0], [1, -1, 0], [0, -1, 1], [0, 1, 1], [1, 0, 1], [-1, 0, 1]],
                    dtype=np.float32)
# a face's s, t and distance as an axis of the view (1-based, negative: reversed)
ST_TO_VEC = ((3, -1, 2), (-3, 1, 2), (1, 3, 2), (-1, -3, 2),
             (-2, -1, 3),  # 0 degrees yaw, straight up
             (2, -1, -3))  # straight down
VEC_TO_ST = ((-2, 3, 1), (2, 3, -1), (1, 3, 2), (-1, 3, -2), (-2, -1, 3), (-2, 1, -3))

WarpPolygon = tuple[np.ndarray, np.ndarray]  # positions and texture st, (n + 2) rows each


def surface_polygon(brush: Any, surface: Any) -> np.ndarray:
    """The surface's corners from its edges, as rows of xyz."""
    corners = np.zeros((surface.num_edges, 3), dtype=np.float32)
    for i in range(surface.num_edges):
        edge_number = int(brush.surfedges[surface.first_edge + i])
        if edge_number > 0:
            corners[i] = brush.vertexes[brush.edges[edge_number].v[0]].position
        else:
            corners[i] = brush.vertexes[brush.edges[-edge_number].v[1]].position
    return corners


def subdivide_polygon(verts: np.ndarray, vecs: np.ndarray, caller: str) -> list[WarpPolygon]:
    """The polygon cut along the 64 unit grid until no piece crosses a line
    by more than 8 units, so that the warps look right: each piece as its
    positions and st, with its centre first and its first corner again last
    (a fan). In the order the C makes them (it puts each at the front of the
    surface's list)."""
    pieces: list[WarpPolygon] = []
    _subdivide(verts, vecs, caller, pieces)
    return pieces


def _subdivide(verts: np.ndarray, vecs: np.ndarray, caller: str,
               pieces: list[WarpPolygon]) -> None:
    count = len(verts)
    if count > MAX_SUBDIVIDE_VERTS:
        printing.error(ERR_DROP, f"{caller}numverts = {count}")
    mins = np.full(3, 9999, dtype=np.float32)
    maxs = np.full(3, -9999, dtype=np.float32)
    for vert in verts:
        for j in range(3):
            if vert[j] < mins[j]:
                mins[j] = vert[j]
            if vert[j] > maxs[j]:
                maxs[j] = vert[j]

    for axis in range(3):
        m = (mins[axis] + maxs[axis]) * 0.5
        m = SUBDIVIDE_SIZE * math.floor(m / SUBDIVIDE_SIZE + 0.5)
        if maxs[axis] - m < 8 or m - mins[axis] < 8:
            continue
        # cut it
        dist = [verts[j][axis] - m for j in range(count)]
        dist.append(dist[0])
        front = np.zeros((64, 3), dtype=np.float32)
        back = np.zeros((64, 3), dtype=np.float32)
        f = b = 0
        for j in range(count):
            v, after = verts[j], verts[(j + 1) % count]
            if dist[j] >= 0:
                front[f] = v
                f += 1
            if dist[j] <= 0:
                back[b] = v
                b += 1
            if dist[j] == 0 or dist[j + 1] == 0:
                continue
            if (dist[j] > 0) != (dist[j + 1] > 0):
                frac = dist[j] / (dist[j] - dist[j + 1])
                for k in range(3):
                    front[f][k] = back[b][k] = v[k] + frac * (after[k] - v[k])
                f += 1
                b += 1
        _subdivide(front[:f], vecs, caller, pieces)
        _subdivide(back[:b], vecs, caller, pieces)
        return

    # small enough: a point in the centre keeps the warp right
    positions = np.zeros((count + 2, 3), dtype=np.float32)
    st = np.zeros((count + 2, 2), dtype=np.float32)
    total = np.zeros(3, dtype=np.float32)
    total_s = total_t = 0
    for i in range(count):
        positions[i + 1] = verts[i]
        s = vectors.dot_product(verts[i], vecs[0])
        t = vectors.dot_product(verts[i], vecs[1])
        total_s += s
        total_t += t
        total += verts[i]
        st[i + 1] = (s, t)
    positions[0] = total * (1.0 / count)
    st[0] = (total_s / count, total_t / count)
    positions[count + 1] = positions[1]
    st[count + 1] = st[1]
    pieces.append((positions, st))


class SkyBox:
    """The sky: its six images and rotation, and in each frame how much of
    each face the visible sky surfaces cover (s and t from -1 to 1)."""

    def __init__(self) -> None:
        self.rotate = 0.0  # degrees a second
        self.axis = np.zeros(3, dtype=np.float32)
        self.images: list[Any] = [None] * 6
        self.mins = np.zeros((2, 6), dtype=np.float32)
        self.maxs = np.zeros((2, 6), dtype=np.float32)
        self.st_min = 0.0  # half a texel in from the edges: no seams
        self.st_max = 0.0

    def set(self, name: str, rotate: float, axis: Any, find_image: Callable[..., Any],
            paletted: Any, notexture: Any, caller: str) -> None:
        name = name[:MAX_QPATH - 1]
        self.rotate = rotate
        self.axis[:] = axis[:3]
        for i, suffix in enumerate(SKY_SUFFIXES):
            image = files_images().sky_image(name, suffix, paletted, find_image)
            if not image:
                printing.printf(f"{caller}: can't load {name}:{suffix} sky\n")
                image = notexture
            self.images[i] = image
        self.st_min = 1.0 / 512
        self.st_max = 511.0 / 512

    def clear(self) -> None:
        self.mins[:] = 9999
        self.maxs[:] = -9999

    def nothing_visible(self) -> bool:
        return not any(self.mins[0][i] < self.maxs[0][i] and self.mins[1][i] < self.maxs[1][i]
                       for i in range(6))

    def show_all(self) -> None:
        """A rotating sky draws every face whole."""
        self.mins[:] = -1
        self.maxs[:] = 1

    def face_visible(self, i: int) -> bool:
        return self.mins[0][i] < self.maxs[0][i] and self.mins[1][i] < self.maxs[1][i]

    def add_polygon(self, verts: np.ndarray) -> None:
        """A sky surface's polygon (relative to the view), clipped to the box's
        faces, widens their visible parts."""
        self._clip(verts, 0)

    def _clip(self, verts: np.ndarray, stage: int) -> None:
        count = len(verts)
        if count > MAX_CLIP_VERTS - 2:
            printing.error(ERR_DROP, "R_ClipSkyPolygon: MAX_CLIP_VERTS")
        if stage == 6:  # fully clipped
            self._extend(verts)
            return
        normal = SKY_CLIP[stage]
        dists = [vectors.dot_product(v, normal) for v in verts]
        sides = [ref_shared.SIDE_FRONT if d > ON_EPSILON
                 else ref_shared.SIDE_BACK if d < -ON_EPSILON else ref_shared.SIDE_ON
                 for d in dists]
        if ref_shared.SIDE_FRONT not in sides or ref_shared.SIDE_BACK not in sides:
            self._clip(verts, stage + 1)  # not clipped
            return

        sides.append(sides[0])
        dists.append(dists[0])
        new = np.zeros((2, MAX_CLIP_VERTS, 3), dtype=np.float32)
        counts = [0, 0]
        for i in range(count):
            v, after = verts[i], verts[(i + 1) % count]
            if sides[i] != ref_shared.SIDE_BACK:
                new[0][counts[0]] = v
                counts[0] += 1
            if sides[i] != ref_shared.SIDE_FRONT:
                new[1][counts[1]] = v
                counts[1] += 1
            if (ref_shared.SIDE_ON in (sides[i], sides[i + 1])
                    or sides[i + 1] == sides[i]):
                continue
            d = dists[i] / (dists[i] - dists[i + 1])
            for j in range(3):
                e = v[j] + d * (after[j] - v[j])
                new[0][counts[0]][j] = e
                new[1][counts[1]][j] = e
            counts[0] += 1
            counts[1] += 1
        self._clip(new[0][:counts[0]], stage + 1)
        self._clip(new[1][:counts[1]], stage + 1)

    def _extend(self, verts: np.ndarray) -> None:
        """Widens the visible part of the face the polygon faces most."""
        v = np.zeros(3, dtype=np.float32)
        for vert in verts:
            vectors.vector_add(vert, v, v)
        av = np.abs(v)
        if av[0] > av[1] and av[0] > av[2]:
            axis = 1 if v[0] < 0 else 0
        elif av[1] > av[2] and av[1] > av[0]:
            axis = 3 if v[1] < 0 else 2
        else:
            axis = 5 if v[2] < 0 else 4

        to_st = VEC_TO_ST[axis]
        mins, maxs = self.mins, self.maxs
        for vert in verts:
            j = to_st[2]
            dv = vert[j - 1] if j > 0 else -vert[-j - 1]
            if dv < 0.001:
                continue  # not to divide by zero
            j = to_st[0]
            s = -vert[-j - 1] / dv if j < 0 else vert[j - 1] / dv
            j = to_st[1]
            t = -vert[-j - 1] / dv if j < 0 else vert[j - 1] / dv
            if s < mins[0][axis]:
                mins[0][axis] = s
            if t < mins[1][axis]:
                mins[1][axis] = t
            if s > maxs[0][axis]:
                maxs[0][axis] = s
            if t > maxs[1][axis]:
                maxs[1][axis] = t


def files_images() -> Any:
    # imported when needed: the image loaders import the engine's file system
    from quake2.client.renderer.files import images
    return images
