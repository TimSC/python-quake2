"""Per-cluster light lists, ported from Q2RTX's ``bsp_mesh.c`` and
``vertex_buffer.c``.

Q2RTX does not sample one level-wide distribution of emissive polygons. It
collects every emissive world polygon as a *light polygon*, gives each one the
visibility cluster that contains its centre, and then builds a list per cluster
of the lights that cluster can see: a light joins a cluster when the light's own
cluster can see that cluster (the PVS) and the light's plane does not lie wholly
behind the cluster's bounding box (``light_affects_cluster``). The shader samples
the list of the cluster the surface it hit belongs to.

The lists are Q2RTX's interaction-buffer layout (``shader/vertex_buffer.h``'s
``LightBuffer``): every light polygon is stored once as four ``vec4`` rows (the
triangle's three vertices and a tail row), and each cluster's list is a range of
indices into them (``light_list_offsets`` and ``light_list_lights``). Because
the lights are indexed rather than packed into the lists, the renderer can
merge this frame's instanced model lights into the lists every frame without
touching the geometry (``inject_model_lights``, ported below from
``vertex_buffer.c``).

This module holds the CPU side: the node-tree walk that places a point in a
cluster (``q2data.bsp.point_leaf``), the per-cluster bounding boxes, the
visibility test, the index lists, and the per-frame model-light injection.
"""

import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from q2data import bsp as q2bsp
from q2data.bsp import Bsp, VisType

# Q2RTX caps each cluster's static list at this many lights (MAX_LIGHTS_PER_CLUSTER).
MAX_LIGHTS_PER_CLUSTER = 1024

# Q2RTX's vertex_buffer.h: how many index entries the per-cluster lists may hold
# in total (MAX_LIGHT_LIST_NODES), and how many vec4 rows a light polygon takes
# (LIGHT_POLY_VEC4S: three vertices and the tail row).
MAX_LIGHT_LIST_NODES = 1 << 19
LIGHT_POLY_VEC4S = 4


@dataclass(slots=True)
class PortalLights:
    """Light polygons that are not surfaces: the map's sky openings.

    ``sky_lights`` collects them from a map's ``maps/sky/<map>.txt``. Their
    vertices are the sky surface's own triangles, ``clusters`` the visibility
    cluster of each, and ``radiance`` Q2RTX's negative marker for a light that
    emits the sky rather than a surface's emissive texture.
    """

    vertices: np.ndarray
    clusters: np.ndarray
    radiance: np.ndarray


@dataclass(slots=True)
class LavaLights:
    """Light polygons of a fixed colour that are no surface's own triangles:
    Q2RTX's lava light polygons (``collect_sky_and_lava_light_polys``), whole
    faces fanned and lit with their emissive map's average colour.

    ``vertices`` are ``(n, 3, 3)``, ``clusters`` each one's visibility cluster
    and ``colors`` its linear RGB, the emissive factor applied.
    """

    vertices: np.ndarray
    clusters: np.ndarray
    colors: np.ndarray


@dataclass(slots=True)
class EmissiveRegion:
    """The glowing rectangle in one repeat of an emissive texture."""

    minimum: np.ndarray
    maximum: np.ndarray
    color: np.ndarray


def srgb_to_linear(values: np.ndarray) -> np.ndarray:
    """sRGB values in [0, 1] as linear light, with the exact sRGB curve
    (color.h's decode_srgb), as Q2RTX's sRGB images decode."""
    return np.where(values < 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def emissive_region(pixels: np.ndarray) -> EmissiveRegion | None:
    """Extract Q2RTX's normalized UV bounds and mean linear light color."""
    rgb = pixels[..., :3]
    height, width = rgb.shape[:2]
    ys, xs = np.nonzero(np.any(rgb, axis=2))
    if not len(xs):
        return None
    minimum = np.array([xs.min(), ys.min()])
    maximum = np.array([xs.max() + 1, ys.max() + 1])
    bounds = rgb[minimum[1]:maximum[1], minimum[0]:maximum[0]].astype(np.float32) / 255
    color = np.maximum(srgb_to_linear(bounds) - 0.001, 0).mean(axis=(0, 1))
    size = np.array([width, height])
    return EmissiveRegion(minimum / size, maximum / size, color)


def union_region(regions: Sequence[EmissiveRegion | None]) -> EmissiveRegion | None:
    """The glowing region of an animated texture as Q2RTX's
    collect_frames_emissive_info finds it: the bounds of every frame's
    region, so one light polygon covers what any frame lights, in the first
    frame's colour (the animation recolours it). None when no frame glows."""
    glowing = [region for region in regions if region is not None]
    if not glowing:
        return None
    return EmissiveRegion(
        np.min([region.minimum for region in glowing], axis=0),
        np.max([region.maximum for region in glowing], axis=0),
        glowing[0].color,
    )


def _clip_light_edge(polygon: np.ndarray, axis: int, edge: float, side: int) -> np.ndarray:
    clipped = []
    for start, end in zip(np.roll(polygon, 1, axis=0), polygon, strict=True):
        a, b = side * (start[axis] - edge), side * (end[axis] - edge)
        if (a >= 0) != (b >= 0):
            clipped.append(start + (end - start) * (a / (a - b)))
        if b >= 0:
            clipped.append(end)
    return np.asarray(clipped)


def clipped_light_triangles(
    vertices: np.ndarray, uv_axes: np.ndarray, region: EmissiveRegion,
) -> list[np.ndarray]:
    """Clip a world triangle to the glowing region of each texture repeat."""
    if np.all(region.minimum == 0) and np.all(region.maximum == 1):
        return [vertices]
    uv = vertices @ uv_axes[:, :3].T + uv_axes[:, 3]
    polygon = np.column_stack((uv, vertices))
    first = np.floor(uv.min(axis=0)).astype(int)
    end = np.ceil(uv.max(axis=0)).astype(int)
    triangles = []
    for x, y in itertools.product(range(first[0], end[0]), range(first[1], end[1])):
        clipped = polygon
        for axis, tile in enumerate((x, y)):
            clipped = _clip_light_edge(clipped, axis, tile + region.minimum[axis], 1)
            clipped = _clip_light_edge(clipped, axis, tile + region.maximum[axis], -1)
            if len(clipped) < 3:
                break
        for i in range(1, len(clipped) - 1):
            triangles.append(clipped[[0, i, i + 1], 2:])
    return triangles


@dataclass(slots=True)
class ClusterLightLists:
    """The per-cluster light lists, ready for the compute shader.

    ``polygons`` holds every light polygon as Q2RTX's ``light_poly_t`` rows:
    ``LIGHT_POLY_VEC4S`` ``vec4``s each — the triangle's three vertices and a
    tail row. The vertices' ``.w`` components carry baked RGB for textured
    world lights and instanced model lights. World lights keep the emitter
    surface index for the light style. Model lights put ``-1`` in that slot.

    ``offsets`` has ``num_clusters + 2`` entries: the first ``num_clusters + 1``
    say where each cluster's range begins and ends, and the last two bracket the
    level-wide run over every light. ``lights`` is the concatenated index lists the
    ranges point into. ``surface_clusters`` is the cluster of every world
    triangle, ``num_clusters`` how many clusters there are, and ``pvs`` the
    visibility the lists follow, ``num_clusters`` square, for the model lights
    joined to them later.
    """

    polygons: np.ndarray
    offsets: np.ndarray
    lights: np.ndarray
    surface_clusters: np.ndarray
    num_clusters: int
    pvs: np.ndarray


def cluster_points(positions: np.ndarray, indices: np.ndarray, offset: float = 1.0) -> np.ndarray:
    """The point each triangle is looked up by, shape ``(n, 3)``.

    Q2RTX's ``get_triangle_off_center``: the triangle's centroid pushed ``offset``
    along its normal, so the point lands inside a BSP leaf rather than on a
    boundary plane where the node tree could not tell which side it is on. A
    degenerate triangle (zero normal) keeps its centroid.
    """
    vertices = positions[indices]
    v0, v1, v2 = vertices[:, 0], vertices[:, 1], vertices[:, 2]
    center = (v0 + v1 + v2) / 3.0
    normal = np.cross(v1 - v0, v2 - v0)
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    unit = normal / np.where(length > 0.0, length, 1.0)
    return center + unit * offset


def triangle_clusters(bsp: Bsp, positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """The visibility cluster each triangle belongs to.

    Q2RTX looks a triangle up by its centroid pushed 0.01 along its normal, and
    pushes a whole unit instead when that point is in no cluster (a triangle on
    a node plane, or in a leaf the compiler left unclustered).
    """
    clusters = assign_clusters(bsp, cluster_points(positions, indices, 0.01))
    missing = clusters < 0
    if np.any(missing):
        further = assign_clusters(bsp, cluster_points(positions, indices, 1.0))
        clusters[missing] = further[missing]
    return clusters


def assign_clusters(bsp: Bsp, points: np.ndarray) -> np.ndarray:
    """The visibility cluster containing each point."""
    return q2bsp.point_clusters(bsp, points)


# the eight corners of a box, as which of each axis's bounds they take
_BOX_CORNERS = np.array(list(itertools.product((False, True), repeat=3)))


def model_light_clusters(
    bsp: Bsp, placements: Sequence[tuple[np.ndarray, np.ndarray]],
) -> list[int]:
    """Each model's lighting cluster, from its bounds' centre or, if that is
    in none, a corner: the models' (positions (n, 3), transform (3, 4)).
    The centres are looked up together, as there are many each frame."""
    if not placements:
        return []
    bounds = np.array([(positions.min(axis=0), positions.max(axis=0))
                       for positions, _ in placements], dtype=np.float64)
    transforms = np.array([transform for _, transform in placements], dtype=np.float64)
    centres = (bounds[:, 0] + bounds[:, 1]) * 0.5
    points = (transforms[:, :, :3] @ centres[:, :, None])[:, :, 0] + transforms[:, :, 3]
    clusters = q2bsp.point_clusters(bsp, points)
    lost = np.flatnonzero(clusters < 0)
    if lost.size:
        # the corners of the boxes whose centre is in no cluster, in
        # itertools.product's order, all looked up at once: each takes its
        # first corner that is in one
        corners = np.where(_BOX_CORNERS, bounds[lost, None, 1], bounds[lost, None, 0])
        rotations, translations = transforms[lost, :, :3], transforms[lost, :, 3]
        placed = corners @ rotations.transpose(0, 2, 1) + translations[:, None, :]
        corner_clusters = q2bsp.point_clusters(bsp, placed.reshape(-1, 3)).reshape(-1, 8)
        found = corner_clusters >= 0
        first = np.argmax(found, axis=1)
        clusters[lost] = np.where(found.any(axis=1),
                                  corner_clusters[np.arange(lost.size), first], -1)
    return clusters.tolist()


def model_light_cluster(bsp: Bsp, positions: np.ndarray, transform: np.ndarray) -> int:
    """One model's lighting cluster (model_light_clusters)."""
    return model_light_clusters(bsp, [(positions, transform)])[0]


def cluster_bounds(
    positions: np.ndarray,
    indices: np.ndarray,
    clusters: np.ndarray,
    num_clusters: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Per-cluster bounding boxes: the union of each cluster's triangle corners.

    Q2RTX grows each cluster's box from the primitives whose centroid landed in
    it, so a triangle contributes its whole extent to the one cluster it was
    assigned to. Clusters no triangle belongs to keep the empty ``min > max``
    box that ``light_affects_cluster`` culls on.
    """
    mins = np.full((num_clusters, 3), np.inf, dtype=np.float32)
    maxs = np.full((num_clusters, 3), -np.inf, dtype=np.float32)
    owned = (clusters >= 0) & (clusters < num_clusters)
    if np.any(owned):
        vertices = positions[indices[owned]]
        owner = clusters[owned]
        for axis in range(3):
            # One bound per triangle on this axis, scattered into its cluster.
            coords = vertices[:, :, axis]
            np.minimum.at(mins[:, axis], owner, coords.min(axis=1))
            np.maximum.at(maxs[:, axis], owner, coords.max(axis=1))
    return mins, maxs


def light_affects_cluster(
    vertices: np.ndarray, mins: np.ndarray, maxs: np.ndarray
) -> bool:
    """Whether a light polygon is visible to a cluster's bounding box
    (light_affects_clusters, for one cluster)."""
    return bool(light_affects_clusters(np.asarray(vertices), np.asarray(mins)[None],
                                       np.asarray(maxs)[None])[0])


def light_affects_clusters(
    vertices: np.ndarray, mins: np.ndarray, maxs: np.ndarray
) -> np.ndarray:
    """Whether a light polygon is visible to each of the clusters' bounding
    boxes (mins and maxs (n, 3)).

    Mirrors Q2RTX: the light's plane comes from its triangle, and the light is
    culled only when all eight corners of the cluster's box lie behind it (on the
    side the triangle's normal points away from). An empty box is always culled.
    """
    filled = mins[:, 0] <= maxs[:, 0]
    v0, v1, v2 = vertices
    normal = np.cross(v1 - v0, v2 - v0)
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        return filled  # degenerate triangle: keep it rather than drop the light
    normal = normal / length
    offset = -float(np.dot(normal, v0))
    corners = np.where(_BOX_CORNERS, maxs[:, None, :], mins[:, None, :])
    # each corner's dot product in the vertices' precision, the offset then
    # added in double, as the one-corner sums were
    with np.errstate(invalid="ignore"):  # an empty box's infinite corners
        distances = (corners @ normal).astype(np.float64) + offset
    return filled & np.any(distances > 0.0, axis=1)


def pvs_matrix(bsp: Bsp, num_clusters: int) -> np.ndarray:
    """The BSP's PVS decompressed, one bool row per cluster (Q2RTX's
    BSP_BuildPvsMatrix): row c says which clusters c sees. A map without
    visibility sees everything."""
    visibility = bsp.visibility
    if not visibility.num_clusters:
        return np.ones((num_clusters, num_clusters), dtype=bool)
    pvs = np.zeros((num_clusters, num_clusters), dtype=bool)
    for cluster in range(visibility.num_clusters):
        pvs[cluster] = visibility.cluster_vis(cluster, VisType.PVS, num_clusters)
    return pvs


def visible_clusters(bsp: Bsp, num_clusters: int, pvs: np.ndarray | None) -> np.ndarray:
    """pvs padded to num_clusters square (the clusters past the BSP's see
    nothing and are seen by none), or the BSP's own PVS when it is None."""
    if pvs is None:
        return pvs_matrix(bsp, num_clusters)
    if len(pvs) >= num_clusters:
        return pvs
    padded = np.zeros((num_clusters, num_clusters), dtype=bool)
    padded[: len(pvs), : len(pvs)] = pvs
    return padded


def patched_pvs(data: bytes, num_clusters: int) -> np.ndarray | None:
    """The first-order matrix of Q2RTX's ``maps/pvs/<map>.bin``
    (BSP_LoadPatchedPVS): the PVS joined across water and glass, which the
    media pack ships for every map. The file holds that matrix and the
    second-order one, each a packed row of bits per cluster; Q2RTX ignores a
    file of any other size, and so does this (None)."""
    row_bytes = (num_clusters + 7) >> 3
    if not num_clusters or len(data) != 2 * row_bytes * num_clusters:
        return None
    rows = np.frombuffer(data, dtype=np.uint8, count=row_bytes * num_clusters)
    bits = np.unpackbits(rows.reshape(num_clusters, row_bytes), axis=1, bitorder="little")
    return bits[:, :num_clusters].astype(bool)


def load_patched_pvs(
    read: Callable[[str], bytes], map_name: str, num_clusters: int
) -> np.ndarray | None:
    """A map's patched PVS, or None when it has none (or one that doesn't
    fit its clusters)."""
    try:
        data = read(f"maps/pvs/{map_name}.bin")
    except FileNotFoundError:
        return None
    return patched_pvs(data, num_clusters)


def join_pvs(pvs: np.ndarray, pairs: np.ndarray) -> None:
    """Join, in place, the PVS of the clusters on either side of each see-through
    surface, as Q2RTX does for a map without a patched PVS (collect_surfaces'
    connect_pvs, then make_pvs_symmetric): where a and b don't see each
    other, every cluster a sees takes in what b sees, every cluster b sees
    what a sees, and then a and b each other's. pairs are (cluster, far-side
    cluster) rows, in the surfaces' order, since each join builds on the
    ones before it."""
    joined = False
    for a, b in pairs:
        a, b = int(a), int(b)
        if a < 0 or b < 0 or a == b or (pvs[a, b] and pvs[b, a]):
            continue
        row_a, row_b = pvs[a].copy(), pvs[b].copy()
        seen_by_a, seen_by_b = row_a.copy(), row_b.copy()
        seen_by_a[[a, b]] = seen_by_b[[a, b]] = False
        pvs[seen_by_a] |= row_b
        pvs[seen_by_b] |= row_a
        pvs[b] |= pvs[a]
        pvs[a] |= pvs[b]
        joined = True
    if joined:
        pvs |= pvs.T


def see_through_pairs(bsp: Bsp, positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """The cluster in front of each see-through triangle and the cluster
    behind it (Q2RTX's center and anti_center, 0.01 units off the triangle,
    or 1 unit where the near point falls outside every cluster)."""
    near = assign_clusters(bsp, cluster_points(positions, indices, 0.01))
    behind = assign_clusters(bsp, cluster_points(positions, indices, -0.01))
    outside = near < 0
    if np.any(outside):
        far_indices = indices[outside]
        near[outside] = assign_clusters(bsp, cluster_points(positions, far_indices, 1.0))
        behind[outside] = assign_clusters(bsp, cluster_points(positions, far_indices, -1.0))
    return np.column_stack((near, behind))


def collect_cluster_lights(
    pvs: np.ndarray,
    light_clusters: np.ndarray,
    light_vertices: np.ndarray,
    mins: np.ndarray,
    maxs: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Build each cluster's list of light-polygon indices (Q2RTX's structure).

    A light joins a cluster when the light's own cluster sees that cluster in the
    PVS (``pvs``, from ``pvs_matrix``) and the light is not wholly behind the
    cluster's box. Returns
    ``(offsets, indices)``: ``offsets`` has ``num_clusters + 1`` entries and the
    lights of cluster *c* are ``indices[offsets[c]:offsets[c + 1]]``.
    """
    num_clusters = len(mins)
    per_cluster: list[list[int]] = [[] for _ in range(num_clusters)]
    for light in range(len(light_clusters)):
        cluster = int(light_clusters[light])
        if cluster < 0 or cluster >= num_clusters:
            continue
        seen = np.flatnonzero(pvs[cluster])
        affected = light_affects_clusters(light_vertices[light], mins[seen], maxs[seen])
        for other in seen[affected].tolist():
            if len(per_cluster[other]) < MAX_LIGHTS_PER_CLUSTER:
                per_cluster[other].append(light)
    offsets = np.zeros(num_clusters + 1, dtype=np.int32)
    indices: list[int] = []
    for cluster in range(num_clusters):
        offsets[cluster] = len(indices)
        per = per_cluster[cluster]
        if len(per) > MAX_LIGHTS_PER_CLUSTER:
            per = per[:MAX_LIGHTS_PER_CLUSTER]
        indices.extend(per)
    offsets[num_clusters] = len(indices)
    return offsets, np.asarray(indices, dtype=np.int32)


def build_light_lists(
    bsp: Bsp,
    positions: np.ndarray,
    indices: np.ndarray,
    radiance: np.ndarray,
    surface_stride: int,
    *,
    portals: PortalLights | None = None,
    textured_lights: dict[int, tuple[np.ndarray, EmissiveRegion | None]] | None = None,
    pvs: np.ndarray | None = None,
    lava: LavaLights | None = None,
) -> ClusterLightLists:
    """Collect the world's emissive triangles into per-cluster light lists.

    ``radiance`` is the per-triangle emissive power (zero for non-emissive
    triangles). A textured light is clipped to the emissive region. Each world
    triangle is assigned the cluster of its centroid, which is also what the
    shader looks up for a surface it hits. ``surface_stride`` is the number of
    ``vec4`` rows a surface occupies, so an emitter can index the surface buffer
    the way the single-distribution path did.

    ``portals`` are the sky openings (``sky_lights.portal_lights``), appended
    after the surface lights and joined to the lists the same way. They have no
    emitter surface, so their rows carry ``-1`` there as the model lights do.
    ``lava`` (``sky_lights.lava_lights``) goes between the two, with its own
    colours and no emitter either: the sky polygons stay the table's tail.

    ``pvs`` is the visibility the lists follow (``pvs_matrix``,
    ``load_patched_pvs``), at least ``bsp.visibility.num_clusters`` square;
    by default the BSP's own.
    """
    surface_clusters = triangle_clusters(bsp, positions, indices)
    num_clusters = max(
        bsp.visibility.num_clusters,
        int(surface_clusters.max(initial=-1)) + 1,
        1,
    )
    mins, maxs = cluster_bounds(positions, indices, surface_clusters, num_clusters)
    pvs = visible_clusters(bsp, num_clusters, pvs)

    emissive = np.flatnonzero(radiance > 0)
    if (not len(emissive) and (portals is None or not len(portals.vertices))
            and (lava is None or not len(lava.vertices))):
        return ClusterLightLists(
            np.zeros((0, LIGHT_POLY_VEC4S, 4), dtype="<f4"),
            np.zeros(num_clusters + 2, dtype=np.int32),
            np.zeros(0, dtype=np.int32),
            surface_clusters,
            num_clusters,
            pvs,
        )

    vertices = positions[indices[emissive]]
    colors = np.zeros((len(vertices), 3), dtype="<f4")
    baked = np.zeros(len(vertices), dtype=bool)
    if textured_lights:
        pieces = []
        sources = []
        baked_colors = []
        baked_flags = []
        for index, triangle in zip(emissive, vertices, strict=True):
            has_texture = index in textured_lights
            if has_texture:
                axes, region = textured_lights[int(index)]
                if region is None or not np.any(region.color):
                    continue
                clipped = clipped_light_triangles(triangle, axes, region)
                color = region.color * radiance[index]
            else:
                clipped = [triangle]
                color = (0, 0, 0)
            pieces.extend(clipped)
            sources.extend([index] * len(clipped))
            baked_colors.extend([color] * len(clipped))
            baked_flags.extend([has_texture] * len(clipped))
        vertices = np.asarray(pieces, dtype="<f4").reshape(-1, 3, 3)
        emissive = np.asarray(sources, dtype=np.int32)
        colors = np.asarray(baked_colors, dtype="<f4").reshape(-1, 3)
        baked = np.asarray(baked_flags, dtype=bool)
    areas = 0.5 * np.linalg.norm(
        np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0]), axis=1
    )
    valid = areas > 0
    emissive, vertices, areas = emissive[valid], vertices[valid], areas[valid]
    baked, colors = baked[valid], colors[valid]
    light_radiance = radiance[emissive].copy()
    light_radiance[baked] = colors[baked] @ np.array([0.2126, 0.7152, 0.0722])
    # The emitter row indexes the surface buffer as triangle index times the
    # surface stride, the same convention the single distribution used.
    emitters = emissive * surface_stride
    light_clusters = surface_clusters[emissive].copy()
    if baked.any():
        corners = vertices[baked].reshape(-1, 3)
        triangles = np.arange(len(corners)).reshape(-1, 3)
        light_clusters[baked] = assign_clusters(bsp, cluster_points(corners, triangles))
    if lava is not None and len(lava.vertices):
        vertices = np.concatenate((vertices, lava.vertices))
        areas = np.concatenate((areas, 0.5 * np.linalg.norm(
            np.cross(lava.vertices[:, 1] - lava.vertices[:, 0],
                     lava.vertices[:, 2] - lava.vertices[:, 0]), axis=1)))
        light_radiance = np.concatenate(
            (light_radiance, lava.colors @ np.array([0.2126, 0.7152, 0.0722])))
        emitters = np.concatenate((emitters, np.full(len(lava.vertices), -1.0)))
        light_clusters = np.concatenate((light_clusters, lava.clusters))
        colors = np.concatenate((colors, lava.colors))
        # The flag stays clear: it says the emitter's light style applies,
        # and lava has no emitter (Q2RTX gives it style 0). Without one the
        # shader takes the vertices' colours, as for a model light.
        baked = np.concatenate((baked, np.zeros(len(lava.vertices), dtype=bool)))
    if portals is not None and len(portals.vertices):
        # The sky openings join the same buffer and the same lists; their mass
        # is their area, since a sky light's radiance is the environment.
        vertices = np.concatenate((vertices, portals.vertices))
        areas = np.concatenate(
            (areas, 0.5 * np.linalg.norm(
                np.cross(portals.vertices[:, 1] - portals.vertices[:, 0],
                         portals.vertices[:, 2] - portals.vertices[:, 0]), axis=1))
        )
        light_radiance = np.concatenate((light_radiance, portals.radiance))
        emitters = np.concatenate((emitters, np.full(len(portals.vertices), -1.0)))
        light_clusters = np.concatenate((light_clusters, portals.clusters))
        colors = np.concatenate((colors, np.zeros((len(portals.vertices), 3))))
        baked = np.concatenate((baked, np.zeros(len(portals.vertices), dtype=bool)))

    offsets, light_indices = collect_cluster_lights(
        pvs, light_clusters, vertices, mins, maxs
    )

    # The tail carries the emitter index, luminance and baked-color flag.
    polygons = np.zeros((len(areas), LIGHT_POLY_VEC4S, 4), dtype="<f4")
    polygons[:, :3, :3] = vertices
    polygons[:, :3, 3] = colors
    polygons[:, 3, 0] = emitters
    polygons[:, 3, 1] = light_radiance
    polygons[:, 3, 2] = baked
    # The level-wide run repeats every light after the per-cluster lists.
    lights = np.concatenate(
        (light_indices, np.arange(len(areas), dtype=np.int32))
    )
    extended = np.zeros(num_clusters + 2, dtype=np.int32)
    extended[: num_clusters + 1] = offsets
    extended[num_clusters + 1] = len(lights)
    return ClusterLightLists(polygons, extended, lights, surface_clusters, num_clusters, pvs)


def inject_model_lights(
    pvs: np.ndarray,
    num_clusters: int,
    static_offsets: np.ndarray,
    static_lights: np.ndarray,
    model_clusters: np.ndarray,
    num_lights: int,
    *,
    warn: Callable[[str], None],
) -> tuple[np.ndarray, np.ndarray] | None:
    """Merge instanced model lights into the per-cluster lists.

    A port of Q2RTX's ``inject_model_lights`` (``vertex_buffer.c``): each model
    light joins every cluster its own cluster sees in the PVS (``pvs``, as
    ``build_light_lists`` used), by appending its
    polygon index into space reserved in that cluster's list. ``static_offsets``
    and ``static_lights`` are the map's lists (``num_clusters + 1`` offsets
    bracketing the per-cluster entries, which come first in ``static_lights``;
    the level-wide run that follows them holds every static light once),
    ``model_clusters`` the visibility cluster of each instanced model light (in
    the order the renderer appended their polygon rows, which start at
    ``num_lights``), and the result's offsets keep this port's extra pair
    bracketing the level-wide run.

    Returns ``(offsets, lights)``, or ``None`` when the lists would not fit —
    after warning with Q2RTX's message — and the caller keeps the static lists,
    as Q2RTX's ``copy_bsp_lights`` fallback does. Q2RTX's light-count history
    is kept by the tracer (``WorldTracer.list_lengths``).
    """
    clusters = np.asarray(model_clusters)
    valid = (clusters >= 0) & (clusters < num_clusters)
    # Count the model lights per cluster, then the model lights visible from
    # each cluster through the PVS.
    local_counts = np.bincount(clusters[valid], minlength=num_clusters)
    light_counts = np.zeros(num_clusters, dtype=np.int64)
    for cluster in np.flatnonzero(local_counts):
        light_counts[pvs[cluster]] += int(local_counts[cluster])

    # The lists hold the static per-cluster entries, the model lights each
    # cluster can see, and the level-wide run (every static light once, then
    # every in-range model light, for instances).
    cluster_entries = int(static_offsets[num_clusters])
    required = (
        cluster_entries + int(light_counts.sum()) + num_lights + int(valid.sum())
    )
    if required > MAX_LIGHT_LIST_NODES:
        warn(
            f"Insufficient light interaction buffer size ({required} needed). "
            "Increase MAX_LIGHT_LIST_NODES.\n"
        )
        return None

    offsets = np.zeros(num_clusters + 2, dtype=np.int32)
    lights = np.zeros(required, dtype=np.int32)
    tails = np.zeros(num_clusters, dtype=np.int64)
    tail = 0
    for cluster in range(num_clusters):
        start, end = int(static_offsets[cluster]), int(static_offsets[cluster + 1])
        offsets[cluster] = tail
        lights[tail : tail + end - start] = static_lights[start:end]
        tail += end - start
        # Reserve the space the cluster's visible model lights will fill.
        tails[cluster] = tail
        tail += int(light_counts[cluster])
    offsets[num_clusters] = tail
    # The level-wide run: every static light once, then every model light whose
    # cluster is in range (an out-of-range light joins no list anywhere).
    lights[tail : tail + num_lights] = np.arange(num_lights, dtype=np.int32)
    tail += num_lights
    valid_indices = num_lights + np.flatnonzero(valid)
    lights[tail : tail + len(valid_indices)] = valid_indices
    tail += len(valid_indices)
    offsets[num_clusters + 1] = tail

    # Write each model light's index into the space its PVS reserved. Lights
    # whose cluster is out of range keep their polygon row but join no list.
    for nlight in range(len(clusters)):
        if not valid[nlight]:
            continue
        cluster = int(clusters[nlight])
        for other in np.flatnonzero(pvs[cluster]):
            other = int(other)
            position = int(tails[other])
            tails[other] = position + 1
            lights[position] = num_lights + nlight
    return offsets, lights
