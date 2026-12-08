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
from collections.abc import Callable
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
class ClusterLightLists:
    """The per-cluster light lists, ready for the compute shader.

    ``polygons`` holds every light polygon as Q2RTX's ``light_poly_t`` rows:
    ``LIGHT_POLY_VEC4S`` ``vec4``s each — the triangle's three vertices and a
    tail row. For a world light the vertices' ``.w`` components are zero and the
    tail row carries the emitter's surface index and its emissive radiance; for
    an instanced model light the renderer appends the light's baked colour in
    the vertices' ``.w`` components (Q2RTX's ``copy_light``) and puts ``-1`` in
    the tail's emitter slot.

    ``offsets`` has ``num_clusters + 2`` entries: the first ``num_clusters + 1``
    say where each cluster's range begins and ends, and the last two bracket the
    level-wide run over every light. Instances (aliases, moving brushes) share
    their surface-block custom index and cannot look up a cluster, so they
    sample the level-wide run. ``lights`` is the concatenated index lists the
    ranges point into. ``surface_clusters`` is the cluster of every world
    triangle, and ``num_clusters`` how many clusters there are.
    """

    polygons: np.ndarray
    offsets: np.ndarray
    lights: np.ndarray
    surface_clusters: np.ndarray
    num_clusters: int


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
    return np.fromiter(
        (q2bsp.point_cluster(bsp, point) for point in points),
        dtype=np.int32,
        count=len(points),
    )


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
    """Whether a light polygon is visible to a cluster's bounding box.

    Mirrors Q2RTX: the light's plane comes from its triangle, and the light is
    culled only when all eight corners of the cluster's box lie behind it (on the
    side the triangle's normal points away from). An empty box is always culled.
    """
    if mins[0] > maxs[0]:  # empty cluster
        return False
    v0, v1, v2 = vertices
    normal = np.cross(v1 - v0, v2 - v0)
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        return True  # degenerate triangle: keep it rather than drop the light
    normal = normal / length
    offset = -float(np.dot(normal, v0))
    for corner in itertools.product(*zip(mins, maxs, strict=True)):
        if float(np.dot(normal, corner)) + offset > 0.0:
            return True
    return False


def collect_cluster_lights(
    bsp: Bsp,
    light_clusters: np.ndarray,
    light_vertices: np.ndarray,
    mins: np.ndarray,
    maxs: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Build each cluster's list of light-polygon indices (Q2RTX's structure).

    A light joins a cluster when the light's own cluster sees that cluster in the
    PVS and the light is not wholly behind the cluster's box. Returns
    ``(offsets, indices)``: ``offsets`` has ``num_clusters + 1`` entries and the
    lights of cluster *c* are ``indices[offsets[c]:offsets[c + 1]]``.
    """
    num_clusters = len(mins)
    per_cluster: list[list[int]] = [[] for _ in range(num_clusters)]
    visibility = bsp.visibility
    for light in range(len(light_clusters)):
        cluster = int(light_clusters[light])
        if cluster < 0 or cluster >= num_clusters:
            continue
        pvs = (
            visibility.cluster_vis(cluster, VisType.PVS, num_clusters)
            if visibility.num_clusters
            else np.ones(num_clusters, dtype=bool)
        )
        for other in np.flatnonzero(pvs):
            other = int(other)
            if light_affects_cluster(light_vertices[light], mins[other], maxs[other]):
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


def build_light_lists(bsp: Bsp, positions: np.ndarray, indices: np.ndarray,
                      radiance: np.ndarray, surface_stride: int,
                      *, portals: PortalLights | None = None) -> ClusterLightLists:
    """Collect the world's emissive triangles into per-cluster light lists.

    ``radiance`` is the per-triangle emissive power (zero for non-emissive
    triangles); an emissive triangle becomes one light polygon. Each world
    triangle is assigned the cluster of its centroid, which is also what the
    shader looks up for a surface it hits. ``surface_stride`` is the number of
    ``vec4`` rows a surface occupies, so an emitter can index the surface buffer
    the way the single-distribution path did.

    ``portals`` are the sky openings (``sky_lights.portal_lights``), appended
    after the surface lights and joined to the lists the same way. They have no
    emitter surface, so their rows carry ``-1`` there as the model lights do.
    """
    surface_clusters = triangle_clusters(bsp, positions, indices)
    num_clusters = max(
        bsp.visibility.num_clusters,
        int(surface_clusters.max(initial=-1)) + 1,
        1,
    )
    mins, maxs = cluster_bounds(positions, indices, surface_clusters, num_clusters)

    emissive = np.flatnonzero(radiance > 0)
    if not len(emissive) and (portals is None or not len(portals.vertices)):
        return ClusterLightLists(
            np.zeros((0, LIGHT_POLY_VEC4S, 4), dtype="<f4"),
            np.zeros(num_clusters + 2, dtype=np.int32),
            np.zeros(0, dtype=np.int32),
            surface_clusters,
            num_clusters,
        )

    vertices = positions[indices[emissive]]
    areas = 0.5 * np.linalg.norm(
        np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0]), axis=1
    )
    valid = areas > 0
    emissive, vertices, areas = emissive[valid], vertices[valid], areas[valid]
    light_radiance = radiance[emissive]
    # The emitter row indexes the surface buffer as triangle index times the
    # surface stride, the same convention the single distribution used.
    emitters = emissive * surface_stride
    light_clusters = surface_clusters[emissive]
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

    # A light polygon belongs to the cluster of the triangle it came from.
    offsets, light_indices = collect_cluster_lights(
        bsp, light_clusters, vertices, mins, maxs
    )

    # Q2RTX's light polygon rows: the triangle's three vertices, then the tail
    # row with the emitter's surface index and emissive radiance. The vertices'
    # .w components stay zero — a world light's colour comes from its surface's
    # emissive texture at shading time, the way the packed runs sampled it.
    polygons = np.zeros((len(areas), LIGHT_POLY_VEC4S, 4), dtype="<f4")
    polygons[:, :3, :3] = vertices
    polygons[:, 3, 0] = emitters
    polygons[:, 3, 1] = light_radiance
    # The per-cluster lists index into those rows, and the level-wide run that
    # instances sample repeats every light after them.
    lights = np.concatenate(
        (light_indices, np.arange(len(areas), dtype=np.int32))
    )
    extended = np.zeros(num_clusters + 2, dtype=np.int32)
    extended[: num_clusters + 1] = offsets
    extended[num_clusters + 1] = len(lights)
    return ClusterLightLists(polygons, extended, lights, surface_clusters, num_clusters)


def inject_model_lights(
    bsp: Bsp,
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
    light joins every cluster its own cluster sees in the PVS, by appending its
    polygon index into space reserved in that cluster's list. ``static_offsets``
    and ``static_lights`` are the map's lists (``num_clusters + 1`` offsets
    bracketing the per-cluster entries, which come first in ``static_lights``;
    the level-wide run that follows them holds every static light once),
    ``model_clusters`` the visibility cluster of each instanced model light (in
    the order the renderer appended their polygon rows, which start at
    ``num_lights``), and the result's offsets keep this port's extra pair
    bracketing the level-wide run instances sample.

    Returns ``(offsets, lights)``, or ``None`` when the lists would not fit —
    after warning with Q2RTX's message — and the caller keeps the static lists,
    as Q2RTX's ``copy_bsp_lights`` fallback does. Q2RTX's light-count history
    (which lets the shader keep sampling a stable list while counts change) is
    not ported yet.
    """
    clusters = np.asarray(model_clusters)
    valid = (clusters >= 0) & (clusters < num_clusters)
    visibility = bsp.visibility
    has_pvs = visibility.num_clusters > 0

    def pvs_of(cluster: int) -> np.ndarray:
        return (
            visibility.cluster_vis(cluster, VisType.PVS, num_clusters)
            if has_pvs
            else np.ones(num_clusters, dtype=bool)
        )

    # Count the model lights per cluster, then the model lights visible from
    # each cluster through the PVS.
    local_counts = np.bincount(clusters[valid], minlength=num_clusters)
    light_counts = np.zeros(num_clusters, dtype=np.int64)
    for cluster in np.flatnonzero(local_counts):
        light_counts[np.flatnonzero(pvs_of(int(cluster)))] += int(local_counts[cluster])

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
        for other in np.flatnonzero(pvs_of(cluster)):
            other = int(other)
            position = int(tails[other])
            tails[other] = position + 1
            lights[position] = num_lights + nlight
    return offsets, lights
