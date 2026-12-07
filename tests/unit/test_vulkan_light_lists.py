"""Per-cluster light lists: the node-tree walk, the visibility test and the
packing, checked against the ``box_room`` fixture and synthetic geometry."""

from __future__ import annotations

import numpy as np
import pytest

from q2data import bsp as q2bsp
from quake2.client.renderer.vulkan import light_lists
from quake2.client.renderer.vulkan.mesh import world_mesh
from tests.q2data.builders import ROOM_HALF, WALL, box_room


# -- the node-tree walk ------------------------------------------------------


def test_point_leaf_interior_is_the_open_leaf():
    bsp = box_room()
    # The origin is inside the room: the open interior leaf, cluster 0.
    assert q2bsp.point_leaf(bsp, np.array([0.0, 0.0, 0.0])) == 6
    assert q2bsp.point_cluster(bsp, np.array([0.0, 0.0, 0.0])) == 0


def test_point_leaf_in_a_wall_is_that_wall_leaf():
    bsp = box_room()
    # A point just inside the +x wall belongs to that wall's solid leaf (cluster
    # -1), not the interior: the walk takes the wall child on the positive side.
    leaf = q2bsp.point_leaf(bsp, np.array([ROOM_HALF + WALL / 2, 0.0, 0.0]))
    assert 0 <= leaf < 6
    assert q2bsp.point_cluster(bsp, np.array([ROOM_HALF + WALL / 2, 0.0, 0.0])) == -1


# -- the offset lookup point ------------------------------------------------


def test_cluster_points_push_off_the_surface():
    # positions are vertices, indexed by indices (the world_mesh convention).
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    indices = np.array([[0, 1, 2]], np.uint32)
    # Normal is +z; the lookup point sits one unit above the centroid (z = 0).
    point = light_lists.cluster_points(positions, indices, offset=1.0)[0]
    assert point[2] == pytest.approx(1.0)
    assert point[0] == pytest.approx(1.0 / 3.0)
    assert point[1] == pytest.approx(1.0 / 3.0)


def test_cluster_points_degenerate_keeps_centroid():
    positions = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], np.float32)  # collinear
    indices = np.array([[0, 1, 2]], np.uint32)
    point = light_lists.cluster_points(positions, indices, offset=1.0)[0]
    assert np.allclose(point, [1.0, 0.0, 0.0])


# -- per-cluster bounds -----------------------------------------------------


def test_cluster_bounds_unite_their_triangles():
    positions = np.array(
        [[0, 0, 0], [1, 0, 0], [0, 1, 0], [5, 5, 5], [6, 5, 5], [5, 6, 5]], np.float32
    )
    indices = np.array([[0, 1, 2], [3, 4, 5]], np.uint32)  # triangle per cluster
    clusters = np.array([0, 1], np.int32)
    mins, maxs = light_lists.cluster_bounds(positions, indices, clusters, 2)
    assert np.allclose(mins[0], [0, 0, 0]) and np.allclose(maxs[0], [1, 1, 0])
    assert np.allclose(mins[1], [5, 5, 5]) and np.allclose(maxs[1], [6, 6, 5])


def test_cluster_bounds_empty_cluster_stays_empty():
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    indices = np.array([[0, 1, 2]], np.uint32)
    clusters = np.array([0], np.int32)
    mins, maxs = light_lists.cluster_bounds(positions, indices, clusters, 2)
    assert mins[1][0] > maxs[1][0]  # cluster 1 has no triangles: min > max


# -- the visibility test ----------------------------------------------------


def test_light_affects_cluster_in_front():
    # Light in the z=0 plane facing +z; a cluster wholly above it is affected.
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    assert light_lists.light_affects_cluster(vertices, [0, 0, 1], [1, 1, 2])


def test_light_culled_when_cluster_behind():
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    # Cluster wholly below the z=0 light plane: every corner is behind it.
    assert not light_lists.light_affects_cluster(vertices, [0, 0, -2], [1, 1, -1])


def test_light_not_culled_for_empty_cluster():
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    assert not light_lists.light_affects_cluster(vertices, [5, 5, 5], [4, 4, 4])


# -- collecting the per-cluster lists --------------------------------------


def _two_cluster_bsp():
    # Two clusters that each see the other.
    return q2bsp.Bsp(visibility=q2bsp.build_visibility([[0, 1], [0, 1]]))


def test_collect_cluster_lights_adds_each_light_to_seen_clusters():
    bsp = _two_cluster_bsp()
    # Both clusters' boxes sit above the z=0 light planes, so both are affected.
    mins = np.array([[0, 0, 1], [2, 0, 1]], np.float32)
    maxs = np.array([[1, 1, 2], [3, 1, 2]], np.float32)
    light_vertices = np.array(
        [[[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [1, 0, 0], [0, 1, 0]]], np.float32
    )
    light_clusters = np.array([0, 1], np.int32)
    offsets, indices = light_lists.collect_cluster_lights(
        bsp, light_clusters, light_vertices, mins, maxs
    )
    # Each light joins both clusters: cluster 0 = [L0, L1], cluster 1 = [L0, L1].
    assert list(offsets) == [0, 2, 4]
    assert list(indices) == [0, 1, 0, 1]


def test_collect_cluster_lights_respects_pvs():
    # Cluster 0 sees only itself, so L0 (in cluster 0) never reaches cluster 1.
    bsp = q2bsp.Bsp(visibility=q2bsp.build_visibility([[0], [0, 1]]))
    mins = np.array([[0, 0, 1], [2, 0, 1]], np.float32)
    maxs = np.array([[1, 1, 2], [3, 1, 2]], np.float32)
    light_vertices = np.array(
        [[[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [1, 0, 0], [0, 1, 0]]], np.float32
    )
    light_clusters = np.array([0, 1], np.int32)
    offsets, indices = light_lists.collect_cluster_lights(
        bsp, light_clusters, light_vertices, mins, maxs
    )
    # L0 reaches only cluster 0; L1 (cluster 1 sees both) reaches clusters 0, 1.
    # So cluster 0 = [L0, L1], cluster 1 = [L1].
    assert list(offsets) == [0, 2, 3]
    assert list(indices) == [0, 1, 1]


# -- the full build ---------------------------------------------------------


def test_build_light_lists_empty_when_nothing_emits():
    bsp = box_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), np.float32)
    lists = light_lists.build_light_lists(bsp, mesh.positions, mesh.indices, radiance, 6)
    assert lists.polygons.shape == (0, 3, 4)
    # One offset pair per cluster plus the empty level-wide fallback run.
    assert len(lists.offsets) == lists.num_clusters + 2
    assert not lists.offsets.any()
    assert len(lists.surface_clusters) == len(mesh.indices)


def test_build_light_lists_collects_emissive_triangles():
    bsp = box_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), np.float32)
    radiance[0] = 2.0  # one emissive triangle
    lists = light_lists.build_light_lists(bsp, mesh.positions, mesh.indices, radiance, 6)
    total = int(lists.offsets[-1])
    # The emissive triangle reaches at least one cluster's list, and the
    # level-wide fallback run repeats every light after it.
    assert total >= 2
    assert lists.polygons.shape == (total, 3, 4)
    # Each run's sampling distribution ends at cumulative probability 1.
    runs = [(int(lists.offsets[c]), int(lists.offsets[c + 1]))
            for c in range(lists.num_clusters + 1)]
    for start, end in runs:
        if end > start:
            assert lists.polygons[end - 1, 0, 3] == pytest.approx(1.0, abs=1e-3)
    # The fallback run holds every light, with the emitter's surface row.
    start, end = runs[-1]
    assert end - start == 1
    # The emitter row is the triangle index times the surface stride.
    assert lists.polygons[start, 2, 3] == 0
    np.testing.assert_allclose(
        lists.polygons[start, :3, :3], mesh.positions[mesh.indices[0]]
    )


def test_build_light_lists_fallback_run_duplicates_the_cluster_lights():
    bsp = box_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), np.float32)
    radiance[0] = 2.0
    radiance[2] = 3.0
    lists = light_lists.build_light_lists(bsp, mesh.positions, mesh.indices, radiance, 6)
    cluster_end = int(lists.offsets[lists.num_clusters])
    fallback_start, fallback_end = int(lists.offsets[-2]), int(lists.offsets[-1])
    # box_room is one cluster that sees itself: the fallback run is the same
    # two lights again, area-weighted over both.
    assert fallback_end - fallback_start == cluster_end == 2
    np.testing.assert_allclose(
        lists.polygons[fallback_start, 0, 3], [2.0 / 5.0], atol=1e-6
    )


def test_build_light_lists_surface_clusters_match_the_leaf_walk():
    bsp = box_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), np.float32)
    lists = light_lists.build_light_lists(bsp, mesh.positions, mesh.indices, radiance, 6)
    points = light_lists.cluster_points(mesh.positions, mesh.indices)
    for i, point in enumerate(points):
        assert lists.surface_clusters[i] == q2bsp.point_cluster(bsp, point)