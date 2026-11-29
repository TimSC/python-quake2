"""The collision model (Yamagi's common/collision.c): the map's brushes, its
BSP tree, areas and visibility, and the box traces through them.

``CollisionModel`` holds one map; ``world`` is the process's, which the server
and the client share, as the C's globals. The traces' arithmetic is the C's:
the client predicts with them and the server moves with them, so both must
agree; tests/harness/cmharness checks them against the C.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from common import clientserver, cvar, filesystem, md4
from common import crc as crc_mod
from common.header import shared
from common.shared import shared as shared_c
from q2data import FormatError
from q2data import binary as q2binary
from q2data import bsp as q2bsp

DIST_EPSILON = 0.03125  # 1/32 epsilon to keep floating point happy
MAX_TRACE_LEAFS = 1024


@dataclass(slots=True, eq=False)
class Node:
    plane: Any = None
    children: list[int] = field(default_factory=lambda: [0, 0])  # negative: leafs


@dataclass(slots=True, eq=False)
class BrushSide:
    plane: Any = None
    surface: Any = None  # mapsurface_t


@dataclass(slots=True, eq=False)
class Leaf:
    contents: Any = None
    cluster: Any = None
    area: Any = None
    firstleafbrush: int = 0
    numleafbrushes: int = 0


@dataclass(slots=True, eq=False)
class Brush:
    contents: Any = None
    numsides: Any = None
    firstbrushside: Any = None
    checkcount: Any = None  # against testing a brush twice in one trace


@dataclass(slots=True, eq=False)
class Area:
    numareaportals: Any = None
    firstareaportal: Any = None
    floodnum: Any = None  # two areas with the same floodnum are connected
    floodvalid: Any = None


@dataclass(slots=True, eq=False)
class AreaPortal:
    portalnum: int = 0
    otherarea: int = 0  # the area on its other side


def _copy_plane(dst: Any, src: Any) -> None:
    dst.normal[:] = src.normal
    dst.dist = src.dist
    dst.type = src.type
    dst.signbits = src.signbits
    dst.pad[0] = src.pad[0]
    dst.pad[1] = src.pad[1]


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


def _rotate(v: Any, forward: Any, right: Any, up: Any) -> None:
    # v into the frame of forward, right and up, in place
    temp = v.copy()
    v[0] = shared.DotProduct(temp, forward)
    v[1] = -shared.DotProduct(temp, right)
    v[2] = shared.DotProduct(temp, up)


class CollisionModel:
    """A map's collision data. The tables are the C's static arrays: they
    keep their size (and, past the counts, what an earlier map left) from
    map to map, and the box hull lives just past the map's own entries."""

    def __init__(self) -> None:
        self.checkcount = 0
        self.map_name: str | None = None
        self.numbrushsides: Any = None
        self.brushsides = [BrushSide() for _ in range(q2bsp.MAX_MAP_BRUSHSIDES)]
        self.numtexinfo: Any = None
        self.surfaces = [shared.mapsurface_t() for _ in range(q2bsp.MAX_MAP_TEXINFO)]
        self.numplanes: Any = None
        self.planes = [shared.cplane_t() for _ in range(q2bsp.MAX_MAP_PLANES + 6)]  # + box hull
        self.numnodes: Any = None
        self.nodes = [Node() for _ in range(q2bsp.MAX_MAP_NODES + 6)]  # + box hull
        self.numleafs = 1  # the leaf functions work without a map
        self.leafs = [Leaf() for _ in range(q2bsp.MAX_MAP_LEAFS)]
        self.emptyleaf: Any = None
        self.solidleaf: Any = None
        self.numleafbrushes: Any = None
        self.leafbrushes: list[Any] = [None] * q2bsp.MAX_MAP_LEAFBRUSHES
        self.numcmodels: Any = None
        self.cmodels = [shared.cmodel_t() for _ in range(q2bsp.MAX_MAP_MODELS)]
        self.numbrushes: Any = None
        self.brushes = [Brush() for _ in range(q2bsp.MAX_MAP_BRUSHES)]
        self.numvisibility: Any = None
        self.visibility: Any = None
        self.vis = q2bsp.Visibility.from_bytes(b"")
        self.numentitychars: Any = None
        self.entity_string = ""  # empty, as the C's zeroed array
        self.numareas = 1
        self.areas = [Area() for _ in range(q2bsp.MAX_MAP_AREAS)]
        self.numareaportals: Any = None
        self.areaportals = [AreaPortal() for _ in range(q2bsp.MAX_MAP_AREAPORTALS)]
        self.numclusters = 1
        self.nullsurface = shared.mapsurface_t()
        self.floodvalid = 0
        self.portalopen = [False] * q2bsp.MAX_MAP_AREAPORTALS
        self.noareas: Any = None  # the map_noareas cvar
        self.last_checksum: Any = None
        self.base: Any = None  # the map's file while it loads
        # the counts r_speeds-like output reports
        self.point_contents_count = 0
        self.trace_count = 0
        self.brush_trace_count = 0
        # the box hull
        self.box_planes: Any = None
        self.box_headnode: Any = None
        self.box_brush: Any = None
        self.box_leaf: Any = None
        # the trace being done
        self.trace_start = _vec3()
        self.trace_end = _vec3()
        self.trace_mins = _vec3()
        self.trace_maxs = _vec3()
        self.trace_extents = _vec3()
        self.trace = shared.trace_t()
        self.trace_contents = 0
        self.trace_ispoint = False
        # the leafs box_leafnums is collecting
        self._leaf_list: list[int] = []
        self._leaf_maxcount = 0
        self._leaf_mins: Any = None
        self._leaf_maxs: Any = None
        self._leaf_topnode = -1
        self.pvsrow = bytearray((q2bsp.MAX_MAP_LEAFS + 7) // 8)
        self.phsrow = bytearray((q2bsp.MAX_MAP_LEAFS + 7) // 8)

    # the areas

    def _flood_area(self, area: Area, floodnum: int) -> None:
        if area.floodvalid == self.floodvalid:
            if area.floodnum == floodnum:
                return
            clientserver.error(shared.ERR_DROP, "FloodArea_r: reflooded")
        area.floodnum = floodnum
        area.floodvalid = self.floodvalid
        first_portal = area.firstareaportal if area.firstareaportal is not None else 0
        num_portals = area.numareaportals if area.numareaportals is not None else 0
        for i in range(num_portals):
            portal = self.areaportals[first_portal + i]
            if self.portalopen[portal.portalnum]:
                self._flood_area(self.areas[portal.otherarea], floodnum)

    def flood_area_connections(self) -> None:
        self.floodvalid += 1
        floodnum = 0
        # area 0 is not used
        for i in range(1, self.numareas):
            area = self.areas[i]
            if area.floodvalid == self.floodvalid:
                continue  # already flooded into
            floodnum += 1
            self._flood_area(area, floodnum)

    def set_area_portal_state(self, portalnum: int, open_: bool) -> None:
        if portalnum > self.numareaportals:
            clientserver.error(shared.ERR_DROP, "areaportal > numareaportals")
        self.portalopen[portalnum] = bool(open_)
        self.flood_area_connections()

    def areas_connected(self, area1: int, area2: int) -> bool:
        if self.noareas is not None and self.noareas.value:
            return True
        if area1 > self.numareas or area2 > self.numareas:
            clientserver.error(shared.ERR_DROP, "area > numareas")
        return self.areas[area1].floodnum == self.areas[area2].floodnum

    def write_area_bits(self, buffer: Any, area: int) -> int:
        """The bits of the areas connected to area (all of them for area 0)
        into buffer: the bytes written."""
        bytes_count = (self.numareas + 7) >> 3
        if len(buffer) < bytes_count:
            raise ValueError("buffer too small")
        if self.noareas is not None and self.noareas.value:
            # for debugging, send everything
            for i in range(bytes_count):
                buffer[i] = 0xFF
        else:
            for i in range(bytes_count):
                buffer[i] = 0
            floodnum = self.areas[area].floodnum
            for i in range(self.numareas):
                if self.areas[i].floodnum == floodnum or not area:
                    buffer[i >> 3] |= 1 << (i & 7)
        return bytes_count

    def write_portal_state(self, f: Any) -> None:
        """The portals' states, for a save game."""
        if f is None:
            return
        f.write(bytes(1 if x else 0 for x in self.portalopen))

    def read_portal_state(self, f: Any) -> None:
        if f is None:
            return
        data = filesystem.FS_Read(len(self.portalopen), f)
        if len(data) != len(self.portalopen):
            clientserver.error(shared.ERR_DROP, "CM_ReadPortalState: short read")
        for i, value in enumerate(data):
            self.portalopen[i] = bool(value)
        self.flood_area_connections()

    def headnode_visible(self, nodenum: int, visbits: Any) -> bool:
        """Whether any leaf under the node is in a visible cluster."""
        if nodenum < 0:
            leafnum = -1 - nodenum
            if leafnum >= self.numleafs:
                return False
            cluster = self.leafs[leafnum].cluster
            if cluster == -1:
                return False
            return bool(visbits[cluster >> 3] & (1 << (cluster & 7)))
        node = self.nodes[nodenum]
        if self.headnode_visible(node.children[0], visbits):
            return True
        return self.headnode_visible(node.children[1], visbits)

    # the box hull

    def _init_box_hull(self) -> None:
        """The planes and nodes of a box, past the map's own, so that the
        six floats of a bounding box can be stored into them and traced."""
        numplanes, numnodes = self.numplanes, self.numnodes
        numbrushes, numbrushsides = self.numbrushes, self.numbrushsides
        numleafs, numleafbrushes = self.numleafs, self.numleafbrushes
        self.box_headnode = numnodes
        self.box_planes = self.planes[numplanes:]
        brush = self.box_brush = self.brushes[numbrushes]
        brush.numsides = 6
        brush.firstbrushside = numbrushsides
        brush.contents = shared.CONTENTS_MONSTER
        leaf = self.box_leaf = self.leafs[numleafs]
        leaf.contents = shared.CONTENTS_MONSTER
        leaf.firstleafbrush = numleafbrushes
        leaf.numleafbrushes = 1
        self.leafbrushes[numleafbrushes] = numbrushes

        for i in range(6):
            side = i & 1
            # brush sides
            s = self.brushsides[numbrushsides + i]
            s.plane = self.planes[numplanes + i * 2 + side]
            s.surface = self.nullsurface
            # nodes
            c = self.nodes[self.box_headnode + i]
            c.plane = self.planes[numplanes + i * 2]
            c.children[side] = -1 - self.emptyleaf
            if i != 5:
                c.children[side ^ 1] = self.box_headnode + i + 1
            else:
                c.children[side ^ 1] = -1 - numleafs
            # planes
            for k, sign in ((0, 1), (1, -1)):
                p = self.box_planes[i * 2 + k]
                p.type = (i >> 1) + 3 * k
                p.signbits = 0
                p.normal[:] = 0
                p.normal[i >> 1] = sign

    def headnode_for_box(self, mins: Any, maxs: Any) -> int:
        """A headnode for a box, to trace against entities that have no
        model of their own."""
        planes = self.box_planes
        for axis in range(3):
            planes[axis * 4].dist = maxs[axis]
            planes[axis * 4 + 1].dist = -maxs[axis]
            planes[axis * 4 + 2].dist = mins[axis]
            planes[axis * 4 + 3].dist = -mins[axis]
        return self.box_headnode

    # points and leafs

    def _point_leafnum(self, p: Any, num: Any) -> int:
        if num is None:
            return 0
        nodes = self.nodes
        while num >= 0:
            node = nodes[num]
            plane = node.plane
            if plane.type < 3:
                d = p[plane.type] - plane.dist
            else:
                d = shared.DotProduct(plane.normal, p) - plane.dist
            num = node.children[1] if d < 0 else node.children[0]
        self.point_contents_count += 1
        return -1 - num

    def point_leafnum(self, p: Any) -> int:
        if not self.numplanes:
            return 0  # sound may call this without a map loaded
        return self._point_leafnum(p, 0)

    def _box_leafnums(self, nodenum: int) -> None:
        nodes = self.nodes
        while True:
            if nodenum < 0:
                if len(self._leaf_list) >= self._leaf_maxcount:
                    return
                self._leaf_list.append(-1 - nodenum)
                return
            node = nodes[nodenum]
            s = shared_c.BoxOnPlaneSide(self._leaf_mins, self._leaf_maxs, node.plane)
            if s == 1:
                nodenum = node.children[0]
            elif s == 2:
                nodenum = node.children[1]
            else:
                # go down both
                if self._leaf_topnode == -1:
                    self._leaf_topnode = nodenum
                self._box_leafnums(node.children[0])
                nodenum = node.children[1]

    def box_leafnums(self, mins: Any, maxs: Any, max_count: int,
                     headnode: int | None = None) -> tuple[list[int], int]:
        """The leafs the box touches (max_count at most) under headnode (the
        world's), and the node where it first splits (-1 if never)."""
        self._leaf_list = []
        self._leaf_maxcount = max_count
        self._leaf_mins = mins
        self._leaf_maxs = maxs
        self._leaf_topnode = -1
        self._box_leafnums(self.cmodels[0].headnode if headnode is None else headnode)
        return self._leaf_list, self._leaf_topnode

    def point_contents(self, p: Any, headnode: int) -> int:
        if not self.numnodes:
            return 0  # map not loaded
        return self.leafs[self._point_leafnum(p, headnode)].contents

    def transformed_point_contents(self, p: Any, headnode: int, origin: Any, angles: Any) -> int:
        """The contents at p in a model moved to origin and turned to
        angles."""
        pt = _vec3()
        shared.VectorSubtract(p, origin, pt)
        if headnode != self.box_headnode and (angles[0] or angles[1] or angles[2]):
            forward, right, up = _vec3(), _vec3(), _vec3()
            shared_c.AngleVectors(angles, forward, right, up)
            _rotate(pt, forward, right, up)
        return self.leafs[self._point_leafnum(pt, headnode)].contents

    # the traces

    def _clip_box_to_brush(self, mins: Any, maxs: Any, p1: Any, p2: Any, trace: Any,
                           brush: Brush) -> None:
        if not brush.numsides:
            return
        self.brush_trace_count += 1
        enterfrac = -1.0
        leavefrac = 1.0
        clipplane = None
        getout = False
        startout = False
        leadside = None
        ispoint = self.trace_ispoint
        brushsides = self.brushsides
        # the dot products written out over the components, read once: the
        # same products and sums as DotProduct, without its calls
        min0, min1, min2 = mins[0], mins[1], mins[2]
        max0, max1, max2 = maxs[0], maxs[1], maxs[2]
        a0, a1, a2 = p1[0], p1[1], p1[2]
        b0, b1, b2 = p2[0], p2[1], p2[2]

        for i in range(brush.numsides):
            side = brushsides[brush.firstbrushside + i]
            plane = side.plane
            normal = plane.normal
            n0, n1, n2 = normal[0], normal[1], normal[2]
            if not ispoint:
                # general box case: push the plane out apropriately for
                # mins/maxs
                dist = plane.dist - ((max0 if n0 < 0 else min0) * n0
                                     + (max1 if n1 < 0 else min1) * n1
                                     + (max2 if n2 < 0 else min2) * n2)
            else:
                dist = plane.dist
            d1 = (a0 * n0 + a1 * n1 + a2 * n2) - dist
            d2 = (b0 * n0 + b1 * n1 + b2 * n2) - dist
            if d2 > 0:
                getout = True  # endpoint is not in solid
            if d1 > 0:
                startout = True
            # if completely in front of face, no intersection
            if d1 > 0 and d2 >= d1:
                return
            if d1 <= 0 and d2 <= 0:
                continue
            # crosses face
            if d1 > d2:
                # enter
                f = (d1 - DIST_EPSILON) / (d1 - d2)
                if f > enterfrac:
                    enterfrac = f
                    clipplane = plane
                    leadside = side
            else:
                # leave
                f = (d1 + DIST_EPSILON) / (d1 - d2)
                if f < leavefrac:
                    leavefrac = f

        if not startout:
            # original point was inside brush
            trace.startsolid = True
            if not getout:
                trace.allsolid = True
            return
        if enterfrac < leavefrac and enterfrac > -1 and enterfrac < trace.fraction:
            trace.fraction = 0.0 if enterfrac < 0 else enterfrac
            if clipplane is not None:
                _copy_plane(trace.plane, clipplane)
            if leadside and leadside.surface:
                trace.surface = leadside.surface.c
            trace.contents = brush.contents

    def _test_box_in_brush(self, mins: Any, maxs: Any, p1: Any, trace: Any,
                           brush: Brush) -> None:
        if not brush.numsides:
            return
        ofs = [0.0, 0.0, 0.0]
        for i in range(brush.numsides):
            plane = self.brushsides[brush.firstbrushside + i].plane
            # general box case: push the plane out apropriately for mins/maxs
            for j in range(3):
                ofs[j] = maxs[j] if plane.normal[j] < 0 else mins[j]
            dist = shared.DotProduct(ofs, plane.normal)
            dist = plane.dist - dist
            d1 = shared.DotProduct(p1, plane.normal) - dist
            # if completely in front of face, no intersection
            if d1 > 0:
                return
        # inside this brush
        trace.startsolid = True
        trace.allsolid = True
        trace.fraction = 0.0
        trace.contents = brush.contents

    def _leaf_brushes(self, leafnum: int):
        # the leaf's brushes this trace hasn't tested yet, of its contents
        leaf = self.leafs[leafnum]
        if not leaf.contents & self.trace_contents:
            return
        leafbrushes, brushes = self.leafbrushes, self.brushes
        checkcount, contents = self.checkcount, self.trace_contents
        for k in range(leaf.numleafbrushes):
            brush = brushes[leafbrushes[leaf.firstleafbrush + k]]
            if brush.checkcount == checkcount:
                continue  # already checked this brush in another leaf
            brush.checkcount = checkcount
            if not brush.contents & contents:
                continue
            yield brush

    def _trace_to_leaf(self, leafnum: int) -> None:
        trace = self.trace
        for brush in self._leaf_brushes(leafnum):
            self._clip_box_to_brush(self.trace_mins, self.trace_maxs, self.trace_start,
                                    self.trace_end, trace, brush)
            if trace.fraction == 0:
                return

    def _test_in_leaf(self, leafnum: int) -> None:
        trace = self.trace
        for brush in self._leaf_brushes(leafnum):
            self._test_box_in_brush(self.trace_mins, self.trace_maxs, self.trace_start, trace,
                                    brush)
            if trace.fraction == 0:
                return

    def _recursive_hull_check(self, num: Any, p1f: float, p2f: float, p1: Any, p2: Any) -> None:
        if self.trace.fraction <= p1f:
            return  # already hit something nearer
        if num is None:
            return
        # if < 0, we are in a leaf node
        if num < 0:
            self._trace_to_leaf(-1 - num)
            return

        # find the point distances to the separating plane and the offset for
        # the size of the box
        node = self.nodes[num]
        plane = node.plane
        extents = self.trace_extents
        if plane.type < 3:
            t1 = p1[plane.type] - plane.dist
            t2 = p2[plane.type] - plane.dist
            offset = extents[plane.type]
        else:
            t1 = shared.DotProduct(plane.normal, p1) - plane.dist
            t2 = shared.DotProduct(plane.normal, p2) - plane.dist
            if self.trace_ispoint:
                offset = 0.0
            else:
                offset = (abs(extents[0] * plane.normal[0]) + abs(extents[1] * plane.normal[1])
                          + abs(extents[2] * plane.normal[2]))

        # see which sides we need to consider
        if t1 >= offset and t2 >= offset:
            self._recursive_hull_check(node.children[0], p1f, p2f, p1, p2)
            return
        if t1 < -offset and t2 < -offset:
            self._recursive_hull_check(node.children[1], p1f, p2f, p1, p2)
            return

        # put the crosspoint DIST_EPSILON pixels on the near side
        if t1 < t2:
            idist = 1.0 / (t1 - t2)
            side = 1
            frac2 = (t1 + offset + DIST_EPSILON) * idist
            frac = (t1 - offset + DIST_EPSILON) * idist
        elif t1 > t2:
            idist = 1.0 / (t1 - t2)
            side = 0
            frac2 = (t1 - offset - DIST_EPSILON) * idist
            frac = (t1 + offset + DIST_EPSILON) * idist
        else:
            side = 0
            frac = 1.0
            frac2 = 0.0

        # move up to the node
        frac = max(0.0, min(1.0, frac))
        midf = p1f + (p2f - p1f) * frac
        mid = _vec3()
        for i in range(3):
            mid[i] = p1[i] + frac * (p2[i] - p1[i])
        self._recursive_hull_check(node.children[side], p1f, midf, p1, mid)

        # go past the node
        frac2 = max(0.0, min(1.0, frac2))
        midf = p1f + (p2f - p1f) * frac2
        for i in range(3):
            mid[i] = p1[i] + frac2 * (p2[i] - p1[i])
        self._recursive_hull_check(node.children[side ^ 1], midf, p2f, mid, p2)

    def box_trace(self, start: Any, end: Any, mins: Any, maxs: Any, headnode: int,
                  brushmask: int) -> Any:
        """A box from start to end, through the brushes of brushmask under
        headnode: a new trace_t, as the C returns it by value."""
        self.checkcount += 1  # for multi-check avoidance
        self.trace_count += 1  # for statistics, may be zeroed

        # fill in a default trace
        trace = self.trace
        trace.allsolid = False
        trace.startsolid = False
        trace.fraction = 1.0
        trace.contents = 0
        trace.surface = self.nullsurface.c
        plane = trace.plane
        plane.normal[:] = 0
        plane.dist = 0.0
        plane.type = 0
        plane.signbits = 0
        plane.pad[0] = 0
        plane.pad[1] = 0
        trace.endpos[:] = 0.0

        if not self.numnodes:
            return trace.copy()  # map not loaded

        self.trace_contents = brushmask
        self.trace_start[:] = start
        self.trace_end[:] = end
        self.trace_mins[:] = mins
        self.trace_maxs[:] = maxs

        # check for position test special case
        if start[0] == end[0] and start[1] == end[1] and start[2] == end[2]:
            c1 = _vec3()
            c2 = _vec3()
            shared.VectorAdd(start, mins, c1)
            shared.VectorAdd(start, maxs, c2)
            for i in range(3):
                c1[i] -= 1
                c2[i] += 1
            leafs, _ = self.box_leafnums(c1, c2, MAX_TRACE_LEAFS, headnode)
            for leaf in leafs:
                self._test_in_leaf(leaf)
                if trace.allsolid:
                    break
            trace.endpos[:] = start
            return trace.copy()

        # check for point special case
        if (mins[0] == 0 and mins[1] == 0 and mins[2] == 0
                and maxs[0] == 0 and maxs[1] == 0 and maxs[2] == 0):
            self.trace_ispoint = True
            self.trace_extents[:] = 0
        else:
            self.trace_ispoint = False
            for i in range(3):
                self.trace_extents[i] = -mins[i] if -mins[i] > maxs[i] else maxs[i]

        # general sweeping through world
        self._recursive_hull_check(headnode, 0.0, 1.0, start, end)

        if trace.fraction == 1.0:
            trace.endpos[:] = end
        else:
            for i in range(3):
                trace.endpos[i] = start[i] + trace.fraction * (end[i] - start[i])
        return trace.copy()

    def transformed_box_trace(self, start: Any, end: Any, mins: Any, maxs: Any, headnode: int,
                              brushmask: int, origin: Any, angles: Any) -> Any:
        """A box trace through a model moved to origin and turned to angles
        (rotating doors, trains)."""
        start_l = _vec3()
        end_l = _vec3()
        # subtract origin offset
        shared.VectorSubtract(start, origin, start_l)
        shared.VectorSubtract(end, origin, end_l)

        # rotate start and end into the models frame of reference
        rotated = headnode != self.box_headnode and (angles[0] or angles[1] or angles[2])
        forward, right, up = _vec3(), _vec3(), _vec3()
        if rotated:
            shared_c.AngleVectors(angles, forward, right, up)
            _rotate(start_l, forward, right, up)
            _rotate(end_l, forward, right, up)

        # sweep the box through the model
        trace = self.box_trace(start_l, end_l, mins, maxs, headnode, brushmask)

        if rotated and trace.fraction != 1.0:
            # turn the plane back
            neg_angles = _vec3()
            shared.VectorNegate(angles, neg_angles)
            shared_c.AngleVectors(neg_angles, forward, right, up)
            _rotate(trace.plane.normal, forward, right, up)

        for i in range(3):
            trace.endpos[i] = start[i] + trace.fraction * (end[i] - start[i])
        return trace

    # the map's loading

    def _lump_records(self, lump_info: Any, lump: Any) -> Any:
        try:
            return q2bsp.lump_records(self.base, lump_info, lump)
        except FormatError:
            clientserver.error(shared.ERR_DROP, "MOD_LoadBmodel: funny lump size")

    def _counted(self, lump_info: Any, lump: Any, maximum: int, none: str | None,
                 too_many: str) -> tuple[Any, int]:
        # a lump's records, checked against the C's limits
        records = self._lump_records(lump_info, lump)
        count = len(records)
        if none is not None and count < 1:
            clientserver.error(shared.ERR_DROP, none)
        if count > maximum:
            clientserver.error(shared.ERR_DROP, too_many)
        return records, count

    def _load_submodels(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.MODELS, q2bsp.MAX_MAP_MODELS,
                                       "Map with no models", "Map has too many models")
        self.numcmodels = count
        mins = records["mins"].tolist()
        maxs = records["maxs"].tolist()
        origins = records["origin"].tolist()
        headnodes = records["head_node"].tolist()
        for i in range(count):
            out = self.cmodels[i]
            for j in range(3):
                # spread the mins / maxs by a pixel
                out.mins[j] = mins[i][j] - 1.0
                out.maxs[j] = maxs[i][j] + 1.0
                out.origin[j] = origins[i][j]
            out.headnode = headnodes[i]

    def _load_surfaces(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.TEXINFO, q2bsp.MAX_MAP_TEXINFO,
                                       "Map with no surfaces", "Map has too many surfaces")
        self.numtexinfo = count
        names = q2binary.strings_field(records, "texture")
        flags = records["flags"].tolist()
        values = records["value"].tolist()
        for i in range(count):
            out = self.surfaces[i]
            out.c.name = names[i]
            out.rname = names[i]
            out.c.flags = flags[i]
            out.c.value = values[i]

    def _load_nodes(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.NODES, q2bsp.MAX_MAP_NODES,
                                       "Map has no nodes", "Map has too many nodes")
        self.numnodes = count
        planes = records["plane"].tolist()
        children = records["children"].tolist()
        for i in range(count):
            out = self.nodes[i]
            out.plane = self.planes[planes[i]]
            out.children[0] = children[i][0]
            out.children[1] = children[i][1]

    def _load_brushes(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.BRUSHES, q2bsp.MAX_MAP_BRUSHES,
                                       None, "Map has too many brushes")
        self.numbrushes = count
        for i, (first_side, num_sides, contents) in enumerate(records.tolist()):
            out = self.brushes[i]
            out.firstbrushside = first_side
            out.numsides = num_sides
            out.contents = contents

    def _load_leafs(self, lump_info: Any) -> None:
        # the C's check against MAX_MAP_PLANES (room for the box planes)
        records, count = self._counted(lump_info, q2bsp.Lump.LEAFS, q2bsp.MAX_MAP_PLANES,
                                       "Map with no leafs", "Map has too many planes")
        self.numleafs = count
        self.numclusters = 0
        contents = records["contents"].tolist()
        clusters = records["cluster"].tolist()
        areas = records["area"].tolist()
        firstleafbrushes = records["first_leaf_brush"].tolist()
        numleafbrushes = records["num_leaf_brushes"].tolist()
        for i in range(count):
            out = self.leafs[i]
            out.contents = contents[i]
            out.cluster = clusters[i]
            out.area = areas[i]
            out.firstleafbrush = firstleafbrushes[i]
            out.numleafbrushes = numleafbrushes[i]
            if out.cluster >= self.numclusters:
                self.numclusters = out.cluster + 1
        if self.leafs[0].contents != q2bsp.Contents.SOLID:
            clientserver.error(shared.ERR_DROP, "Map leaf 0 is not CONTENTS_SOLID")
        self.solidleaf = 0
        self.emptyleaf = -1
        for i in range(1, self.numleafs):
            if not self.leafs[i].contents:
                self.emptyleaf = i
                break
        if self.emptyleaf == -1:
            clientserver.error(shared.ERR_DROP, "Map does not have an empty leaf")

    def _load_planes(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.PLANES, q2bsp.MAX_MAP_PLANES,
                                       "Map with no planes", "Map has too many planes")
        self.numplanes = count
        for i, (normal, dist, type_) in enumerate(records.tolist()):
            out = self.planes[i]
            bits = 0
            for j in range(3):
                out.normal[j] = normal[j]
                if out.normal[j] < 0:
                    bits |= 1 << j
            out.dist = dist
            out.type = type_
            out.signbits = bits

    def _load_leaf_brushes(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.LEAF_BRUSHES,
                                       q2bsp.MAX_MAP_LEAFBRUSHES, "Map with no planes",
                                       "Map has too many leafbrushes")
        self.numleafbrushes = count
        self.leafbrushes[:count] = records.tolist()

    def _load_brush_sides(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.BRUSH_SIDES,
                                       q2bsp.MAX_MAP_BRUSHSIDES, None, "Map has too many planes")
        self.numbrushsides = count
        for i, (planenum, texinfo) in enumerate(records.tolist()):
            out = self.brushsides[i]
            out.plane = self.planes[planenum]
            if texinfo >= self.numtexinfo:
                clientserver.error(shared.ERR_DROP, "Bad brushside texinfo")
            out.surface = self.surfaces[texinfo]

    def _load_areas(self, lump_info: Any) -> None:
        records, count = self._counted(lump_info, q2bsp.Lump.AREAS, q2bsp.MAX_MAP_AREAS, None,
                                       "Map has too many areas")
        self.numareas = count
        for i, (numareaportals, firstareaportal) in enumerate(records.tolist()):
            out = self.areas[i]
            out.numareaportals = numareaportals
            out.firstareaportal = firstareaportal
            out.floodvalid = 0
            out.floodnum = 0

    def _load_area_portals(self, lump_info: Any) -> None:
        # the C checks the portals against MAX_MAP_AREAS
        records, count = self._counted(lump_info, q2bsp.Lump.AREA_PORTALS, q2bsp.MAX_MAP_AREAS,
                                       None, "Map has too many areas")
        self.numareaportals = count
        for i, (portalnum, otherarea) in enumerate(records.tolist()):
            out = self.areaportals[i]
            out.portalnum = portalnum
            out.otherarea = otherarea

    def _load_visibility(self, lump_info: Any) -> None:
        self.numvisibility = lump_info.length
        if lump_info.length > q2bsp.MAX_MAP_VISIBILITY:
            clientserver.error(shared.ERR_DROP, "Map has too large visibility lump")
        self.visibility = self.base[lump_info.offset:lump_info.offset + lump_info.length]
        self.vis = q2bsp.Visibility.from_bytes(bytes(self.visibility))

    def _load_entity_file(self, lump_info: Any, name: str) -> bool:
        """Yamagi's sv_entfile: the map's entities from maps/<name>@<crc>.ent
        (the entity lump's CRC) or maps/<name>.ent; True if one was used."""
        if len(name) < 4 or name[-4:] != ".bsp" or len(name) > shared.MAX_QPATH - 1:
            clientserver.printf("%s: unsupported map format '%s'\n", "CMod_LoadEntityString",
                                    name)
            return False
        crc = 0
        if lump_info.length > 0:
            crc = crc_mod.crc_block(
                self.base[lump_info.offset:lump_info.offset + lump_info.length - 1])
        stem = name[:-4]
        entname = f"{stem}@{crc:04x}.ent"[:256 - 2]
        length, data = filesystem.FS_LoadFile(entname)
        if data is None:
            clientserver.printf("No fixes found as '%s'\n", entname)
            entname = f"{stem}.ent"[:256 - 2]
            length, data = filesystem.FS_LoadFile(entname)
            if data is not None and length > 1:
                clientserver.printf("Have used '%s' file without content hash.\n", entname)
        if data is not None and 1 < length < q2bsp.MAX_MAP_ENTSTRING - 1:
            self.numentitychars = length
            self.entity_string = data.decode("latin-1")
            filesystem.FS_FreeFile(data)
            clientserver.printf(".ent file %s loaded.\n", entname)
            return True
        if length != -1:
            # if the .ent file is too small or large, don't load
            clientserver.printf("%s: .ent file %s too small.\n", "CMod_LoadEntityString",
                                    entname)
            filesystem.FS_FreeFile(data)
        return False

    def _load_entity_string(self, lump_info: Any, name: str) -> None:
        from server import context  # here: sv_entfile is the server's cvar

        cvars = context.server.cvars
        if cvars is not None and cvars.entfile.value and self._load_entity_file(lump_info, name):
            return
        self.numentitychars = lump_info.length
        if lump_info.length < 0:
            clientserver.error(shared.ERR_DROP, "%s: Map %s has too small entity lump",
                                   "CMod_LoadEntityString", name)
        if lump_info.length >= q2bsp.MAX_MAP_ENTSTRING:
            clientserver.error(shared.ERR_DROP, "%s: Map %s has too large entity lump",
                                   "CMod_LoadEntityString", name)
        self.entity_string = self.base[lump_info.offset:lump_info.offset
                                       + self.numentitychars].decode("latin-1")

    def _close_portals(self) -> None:
        for i in range(len(self.portalopen)):
            self.portalopen[i] = False
        self.flood_area_connections()

    def load_map(self, name: str | None, clientload: bool) -> tuple[Any, int]:
        """The map and its inline models: the world's model and the map's
        checksum. The client loading the map the server has loaded keeps
        it."""
        self.noareas = cvar.Cvar_Get("map_noareas", "0", 0)
        # the C's !Cvar_VariableValue ("flushmap"): kept unless flushmap is set
        if self.map_name == name and (clientload or not cvar.Cvar_VariableValue("flushmap")):
            if not clientload:
                self._close_portals()
            return self.cmodels[0], self.last_checksum  # still have the right version

        # free old stuff
        self.numplanes = 0
        self.numnodes = 0
        self.numleafs = 0
        self.numcmodels = 0
        self.numvisibility = 0
        self.numentitychars = 0
        # empty, not None: None made spawn_entities return early, which left
        # the level of the last game (a crash in a second new game)
        self.entity_string = ""
        self.map_name = None

        if not name:
            self.numleafs = 1
            self.numclusters = 1
            self.numareas = 1
            return self.cmodels[0], 0  # cinematic servers won't have anything at all

        # load the file
        length, data = filesystem.FS_LoadFile(name)
        if data is None:
            clientserver.error(shared.ERR_DROP, f"Couldn't load {name}")
        self.last_checksum = checksum = md4.block_checksum(data[:length])
        try:
            lumps = q2bsp.read_header(data)
        except FormatError as err:
            clientserver.error(shared.ERR_DROP, f"CMod_LoadBrushModel: {name} {err}")

        self.base = data
        lump = q2bsp.Lump
        self._load_surfaces(lumps[lump.TEXINFO])
        self._load_leafs(lumps[lump.LEAFS])
        self._load_leaf_brushes(lumps[lump.LEAF_BRUSHES])
        self._load_planes(lumps[lump.PLANES])
        self._load_brushes(lumps[lump.BRUSHES])
        self._load_brush_sides(lumps[lump.BRUSH_SIDES])
        self._load_submodels(lumps[lump.MODELS])
        self._load_nodes(lumps[lump.NODES])
        self._load_areas(lumps[lump.AREAS])
        self._load_area_portals(lumps[lump.AREA_PORTALS])
        self._load_visibility(lumps[lump.VISIBILITY])
        self._load_entity_string(lumps[lump.ENTITIES], name)
        self.base = None

        self._init_box_hull()
        self._close_portals()
        self.map_name = name
        return self.cmodels[0], checksum

    # the map's models, leafs and clusters

    def inline_model(self, name: str) -> Any:
        """The inline model *<number>."""
        if not name or not name.startswith("*"):
            clientserver.error(shared.ERR_DROP, "CM_InlineModel: bad name")
        try:
            num = int(name[1:])
        except (ValueError, TypeError):
            clientserver.error(shared.ERR_DROP, "CM_InlineModel: bad number")
        if num < 1 or num >= self.numcmodels:
            clientserver.error(shared.ERR_DROP, "CM_InlineModel: bad number")
        return self.cmodels[num]

    def _leaf(self, leafnum: int, caller: str) -> Leaf:
        if leafnum < 0 or leafnum >= self.numleafs:
            clientserver.error(shared.ERR_DROP, f"{caller}: bad number")
        return self.leafs[leafnum]

    def leaf_contents(self, leafnum: int) -> int:
        return self._leaf(leafnum, "CM_LeafContents").contents

    def leaf_cluster(self, leafnum: int) -> int:
        return self._leaf(leafnum, "CM_LeafCluster").cluster

    def leaf_area(self, leafnum: int) -> int:
        return self._leaf(leafnum, "CM_LeafArea").area

    def _decompress_vis(self, data: Any, out: bytearray) -> None:
        row = (self.numclusters + 7) >> 3
        if row <= 0:
            return
        if not data or not self.numvisibility:
            # no vis info, so make all visible
            for i in range(row):
                out[i] = 0xFF
            return
        in_index = 0
        out_index = 0
        data_len = len(data)
        while out_index < row and in_index < data_len:
            value = data[in_index]
            in_index += 1
            if value:
                out[out_index] = value
                out_index += 1
                continue
            if in_index >= data_len:
                break
            c = data[in_index]
            in_index += 1
            if out_index + c > row:
                c = row - out_index
                clientserver.dprintf("warning: Vis decompression overrun\n")
            while c and out_index < row:
                out[out_index] = 0
                out_index += 1
                c -= 1

    def _cluster_vis(self, cluster: int, row_buffer: bytearray, kind: Any) -> bytearray:
        row = (self.numclusters + 7) >> 3
        if row < 1:
            return row_buffer
        if cluster == -1:
            for i in range(row):
                row_buffer[i] = 0
            return row_buffer
        if self.vis is None or self.visibility is None:
            return row_buffer
        offset = int(self.vis.offsets[cluster, kind])
        self._decompress_vis(self.visibility[offset:], row_buffer)
        return row_buffer

    def cluster_pvs(self, cluster: int) -> bytearray:
        """The clusters visible from cluster (the same buffer each call)."""
        return self._cluster_vis(cluster, self.pvsrow, q2bsp.VisType.PVS)

    def cluster_phs(self, cluster: int) -> bytearray:
        """The clusters audible from cluster (the same buffer each call)."""
        return self._cluster_vis(cluster, self.phsrow, q2bsp.VisType.PHS)


# The process's collision model: the server's map, which a local client
# shares, as the C's globals.
world = CollisionModel()
