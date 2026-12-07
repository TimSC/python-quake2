"""Per-cluster light lists, ported from Q2RTX's ``bsp_mesh.c``.

Q2RTX does not sample one level-wide distribution of emissive polygons. It
collects every emissive world polygon as a *light polygon*, gives each one the
visibility cluster that contains its centre, and then builds a list per cluster
of the lights that cluster can see: a light joins a cluster when the light's own
cluster can see that cluster (the PVS) and the light's plane does not lie wholly
behind the cluster's bounding box (``light_affects_cluster``). The shader samples
the list of the cluster the surface it hit belongs to.

This module holds the CPU side of that: the node-tree walk that places a point in
a cluster (``q2data.bsp.point_leaf``), the per-cluster bounding boxes, the
visibility test, and the packing of each cluster's lights into the area-weighted
distribution the compute shader binary-searches.
"""

import itertools
from dataclasses import dataclass

import numpy as np

from q2data import bsp as q2bsp
from q2data.bsp import Bsp, VisType

# Q2RTX caps each cluster's list at this many lights (MAX_LIGHTS_PER_CLUSTER).
MAX_LIGHTS_PER_CLUSTER = 1024


@dataclass(slots=True)
class ClusterLightLists:
    """The per-cluster light lists, ready for the compute shader.

    ``polygons`` holds every cluster's lights back to back, three ``vec4`` rows
    per light (the two sampled vertices and the emitter row), each cluster's
    cumulative sampling distribution restarting at one, and then one level-wide
    run over every light. Instances (aliases, moving brushes) share their
    surface-block custom index and cannot look up a cluster, so they sample the
    level-wide run. ``offsets`` has ``num_clusters + 2`` entries: the first
    ``num_clusters + 1`` say where each cluster's run begins and ends, and the
    last two bracket the level-wide run. ``surface_clusters`` is the cluster of
    every world triangle, and ``num_clusters`` how many clusters there are.
    """

    polygons: np.ndarray
    offsets: np.ndarray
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


def _pack_distribution(
    vertices: np.ndarray, areas: np.ndarray, radiance: np.ndarray, emitters: np.ndarray
) -> np.ndarray:
    """Pack one cluster's lights into the ``(n, 3, 4)`` rows the shader searches.

    The layout the single-distribution path used to build: vertex *a* carries
    the cumulative sampling probability, vertex *b* the area-over-probability
    weight, and vertex *c* the emitter's surface index.
    """
    weights = areas.astype(np.float64) * radiance
    probabilities = weights / weights.sum()
    packed = np.zeros((len(areas), 3, 4), dtype="<f4")
    packed[:, :, :3] = vertices
    packed[:, 0, 3] = probabilities.cumsum()
    packed[-1, 0, 3] = 1.0
    packed[:, 1, 3] = areas / probabilities
    packed[:, 2, 3] = emitters
    return packed


def build_light_lists(bsp: Bsp, positions: np.ndarray, indices: np.ndarray,
                      radiance: np.ndarray, surface_stride: int) -> ClusterLightLists:
    """Collect the world's emissive triangles into per-cluster light lists.

    ``radiance`` is the per-triangle emissive power (zero for non-emissive
    triangles); an emissive triangle becomes one light polygon. Each world
    triangle is assigned the cluster of its centroid, which is also what the
    shader looks up for a surface it hits. ``surface_stride`` is the number of
    ``vec4`` rows a surface occupies, so an emitter can index the surface buffer
    the way the single-distribution path did.
    """
    surface_clusters = assign_clusters(bsp, cluster_points(positions, indices))
    num_clusters = max(
        bsp.visibility.num_clusters,
        int(surface_clusters.max(initial=-1)) + 1,
        1,
    )
    mins, maxs = cluster_bounds(positions, indices, surface_clusters, num_clusters)

    emissive = np.flatnonzero(radiance > 0)
    if not len(emissive):
        return ClusterLightLists(
            np.zeros((0, 3, 4), dtype="<f4"),
            np.zeros(num_clusters + 2, dtype=np.int32),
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

    # A light polygon belongs to the cluster of the triangle it came from.
    offsets, light_indices = collect_cluster_lights(
        bsp, surface_clusters[emissive], vertices, mins, maxs
    )

    packed_runs: list[np.ndarray] = []
    for cluster in range(num_clusters):
        start, end = int(offsets[cluster]), int(offsets[cluster + 1])
        if start == end:
            continue
        chosen = light_indices[start:end]
        packed_runs.append(
            _pack_distribution(
                vertices[chosen], areas[chosen], light_radiance[chosen], emitters[chosen]
            )
        )
    # The level-wide fallback run follows the per-cluster runs: instances cannot
    # look up a cluster, and Q2RTX lights them from their own model lights, which
    # this port does not have yet.
    packed_runs.append(_pack_distribution(vertices, areas, light_radiance, emitters))
    polygons = np.concatenate(packed_runs)
    # One extra pair of offsets brackets the level-wide run.
    extended = np.zeros(num_clusters + 2, dtype=np.int32)
    extended[: num_clusters + 1] = offsets
    extended[num_clusters + 1] = int(offsets[num_clusters]) + len(areas)
    return ClusterLightLists(polygons, extended, surface_clusters, num_clusters)
