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


def test_alias_lighting_cluster_uses_a_corner_when_the_center_is_in_solid():
    bsp = box_room()
    transform = np.eye(4, dtype=np.float32)[:3]
    transform[0, 3] = ROOM_HALF + 1
    positions = np.array([[-2, -1, -1], [2, 1, 1]], dtype=np.float32)
    assert q2bsp.point_cluster(bsp, transform[:, 3]) == -1
    assert light_lists.model_light_cluster(bsp, positions, transform) == 0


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


def test_srgb_to_linear_uses_the_exact_curve():
    # The linear toe below 0.04045 and the 2.4 power above it: dark texels
    # come out brighter than a plain 2.2 gamma would make them.
    values = np.array([0.0, 0.04, 0.1, 0.5, 1.0])
    expected = [0.0, 0.04 / 12.92, 0.01002, 0.21404, 1.0]
    assert light_lists.srgb_to_linear(values) == pytest.approx(expected, abs=1e-5)
    assert light_lists.srgb_to_linear(np.array([0.1]))[0] > 0.1 ** 2.2


def test_world_light_is_clipped_to_the_glowing_region_in_each_repeat():
    pixels = np.zeros((2, 4, 3), dtype=np.uint8)
    pixels[:, 1, 0] = 255
    region = light_lists.emissive_region(pixels)
    assert region is not None
    assert region.color == pytest.approx([0.999, 0, 0])

    triangle = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0]], dtype=np.float32)
    uv_axes = np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype=np.float32)
    pieces = np.asarray(light_lists.clipped_light_triangles(triangle, uv_axes, region))
    assert np.all(np.isin(pieces[..., 0] % 1, [0.25, 0.5]))
    area = np.cross(pieces[:, 1] - pieces[:, 0], pieces[:, 2] - pieces[:, 0])[:, 2] / 2
    assert np.all(area >= 0)
    assert area.sum() == pytest.approx(0.5625)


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
        light_lists.pvs_matrix(bsp, 2), light_clusters, light_vertices, mins, maxs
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
        light_lists.pvs_matrix(bsp, 2), light_clusters, light_vertices, mins, maxs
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
    assert lists.polygons.shape == (0, light_lists.LIGHT_POLY_VEC4S, 4)
    assert lists.lights.shape == (0,)
    # One offset pair per cluster plus the empty level-wide run.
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
    # One light polygon, listed once per cluster it reaches plus the level-wide
    # run that repeats every light.
    assert lists.polygons.shape == (1, light_lists.LIGHT_POLY_VEC4S, 4)
    assert total >= 2
    # Every list entry indexes a light polygon.
    assert lists.lights.min() >= 0 and lists.lights.max() < len(lists.polygons)
    # The level-wide run holds every light, and the emitter's tail row carries
    # the surface index (triangle times the stride) and the radiance.
    start, end = int(lists.offsets[-2]), int(lists.offsets[-1])
    np.testing.assert_array_equal(lists.lights[start:end], [0])
    assert lists.polygons[0, 3, 0] == 0
    assert lists.polygons[0, 3, 1] == 2.0
    np.testing.assert_allclose(
        lists.polygons[0, :3, :3], mesh.positions[mesh.indices[0]]
    )


def test_build_light_lists_level_wide_run_holds_every_light():
    bsp = box_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), np.float32)
    radiance[0] = 2.0
    radiance[2] = 3.0
    lists = light_lists.build_light_lists(bsp, mesh.positions, mesh.indices, radiance, 6)
    cluster_end = int(lists.offsets[lists.num_clusters])
    start, end = int(lists.offsets[-2]), int(lists.offsets[-1])
    # box_room is one cluster that sees itself: the two lights are listed per
    # cluster and again in the level-wide run, by index.
    assert end - start == cluster_end == 2
    np.testing.assert_array_equal(lists.lights[start:end], [0, 1])


def test_build_light_lists_surface_clusters_match_the_leaf_walk():
    bsp = box_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), np.float32)
    lists = light_lists.build_light_lists(bsp, mesh.positions, mesh.indices, radiance, 6)
    near = light_lists.assign_clusters(
        bsp, light_lists.cluster_points(mesh.positions, mesh.indices, 0.01)
    )
    for i, cluster in enumerate(near):
        assert lists.surface_clusters[i] == cluster


def test_triangle_clusters_retries_a_whole_unit_when_the_first_point_is_in_no_cluster():
    bsp = box_room()
    # One split at x = 127.5, its positive side holding no cluster. Triangle 0
    # is the +x wall at x = 128 facing -x, so the point 0.01 along its normal is
    # in front of the split (no cluster) and the point a unit along it is beyond
    # it (cluster 0).
    bsp.planes = np.concatenate([bsp.planes, np.zeros(1, q2bsp.PLANE)])
    bsp.planes[-1] = ((1.0, 0.0, 0.0), 127.5, q2bsp.PlaneType.X)
    bsp.nodes = np.zeros(1, q2bsp.NODE)
    bsp.nodes[0] = (len(bsp.planes) - 1, (-2, -1), (-1, -1, -1), (1, 1, 1), 0, 1)
    bsp.leafs = np.zeros(2, q2bsp.LEAF)
    bsp.leafs[1] = (int(q2bsp.Contents.SOLID), -1, 0, (-1, -1, -1), (1, 1, 1), 0, 0, 0, 0)

    mesh = world_mesh(bsp)
    near = light_lists.assign_clusters(
        bsp, light_lists.cluster_points(mesh.positions, mesh.indices, 0.01)
    )
    far = light_lists.assign_clusters(
        bsp, light_lists.cluster_points(mesh.positions, mesh.indices, 1.0)
    )
    clusters = light_lists.triangle_clusters(bsp, mesh.positions, mesh.indices)

    assert near[0] == -1
    assert far[0] == 0
    assert clusters[0] == 0
    # A triangle the first point already places keeps that cluster.
    placed = near >= 0
    assert np.any(placed)
    np.testing.assert_array_equal(clusters[placed], near[placed])

# -- per-frame model-light injection ---------------------------------------


def _static_lists():
    """Two clusters, each seeing the other: L0 in cluster 0, L1 in cluster 1.

    The static list holds the per-cluster entries first ([L0, L1]) and then the
    level-wide run (every light once: [L0, L1]).
    """
    bsp = _two_cluster_bsp()
    static_offsets = np.array([0, 1, 2], np.int32)
    static_lights = np.array([0, 1, 0, 1], np.int32)
    return bsp, static_offsets, static_lights


def test_inject_model_lights_join_every_cluster_their_cluster_sees():
    bsp, static_offsets, static_lights = _static_lists()
    # One model light in cluster 0: both clusters see cluster 0's PVS.
    result = light_lists.inject_model_lights(
        light_lists.pvs_matrix(bsp, 2), 2, static_offsets, static_lights, np.array([0], np.int32), 2,
        warn=lambda msg: None,
    )
    assert result is not None
    offsets, lights = result
    np.testing.assert_array_equal(offsets, [0, 2, 4, 7])
    # Cluster 0 = [L0, M0], cluster 1 = [L1, M0]; level-wide = [L0, L1, M0].
    np.testing.assert_array_equal(lights, [0, 2, 1, 2, 0, 1, 2])


def test_inject_model_lights_respect_the_pvs():
    # Cluster 0 sees only itself: a model light in cluster 0 never reaches 1.
    bsp = q2bsp.Bsp(visibility=q2bsp.build_visibility([[0], [0, 1]]))
    static_offsets = np.array([0, 1, 2], np.int32)
    static_lights = np.array([0, 1, 0, 1], np.int32)
    result = light_lists.inject_model_lights(
        light_lists.pvs_matrix(bsp, 2), 2, static_offsets, static_lights, np.array([0], np.int32), 2,
        warn=lambda msg: None,
    )
    assert result is not None
    offsets, lights = result
    np.testing.assert_array_equal(offsets, [0, 2, 3, 6])
    # Cluster 0 = [L0, M0], cluster 1 = [L1]; level-wide = [L0, L1, M0].
    np.testing.assert_array_equal(lights, [0, 2, 1, 0, 1, 2])


def test_inject_model_lights_without_model_lights_keeps_the_static_lists():
    bsp, static_offsets, static_lights = _static_lists()
    result = light_lists.inject_model_lights(
        light_lists.pvs_matrix(bsp, 2), 2, static_offsets, static_lights, np.zeros(0, np.int32), 2,
        warn=lambda msg: None,
    )
    assert result is not None
    offsets, lights = result
    np.testing.assert_array_equal(offsets, [0, 1, 2, 4])
    np.testing.assert_array_equal(lights, [0, 1, 0, 1])


def test_inject_model_lights_warn_when_the_lists_would_not_fit():
    bsp, static_offsets, static_lights = _static_lists()
    warnings: list[str] = []
    monkeypatched = light_lists.MAX_LIGHT_LIST_NODES
    light_lists.MAX_LIGHT_LIST_NODES = 4  # force the overflow path
    try:
        result = light_lists.inject_model_lights(
            light_lists.pvs_matrix(bsp, 2), 2, static_offsets, static_lights, np.array([0], np.int32), 2,
            warn=warnings.append,
        )
    finally:
        light_lists.MAX_LIGHT_LIST_NODES = monkeypatched
    assert result is None
    assert any("Insufficient light interaction buffer size" in w for w in warnings)


def test_inject_model_lights_indices_continue_after_the_world_polygons():
    bsp, _, _ = _static_lists()
    static_offsets = np.array([0, 1, 2], np.int32)
    # The model light's polygon rows start at num_lights (the world polygons).
    static_lights = np.array([0, 1, 0, 1, 2, 3, 4], np.int32)
    result = light_lists.inject_model_lights(
        light_lists.pvs_matrix(bsp, 2), 2, static_offsets, static_lights, np.array([1], np.int32), 5,
        warn=lambda msg: None,
    )
    assert result is not None
    offsets, lights = result
    # Cluster 1's list holds L1 then the model light at index 5.
    start, end = int(offsets[1]), int(offsets[2])
    np.testing.assert_array_equal(lights[start:end], [1, 5])


# -- the PVS the lists follow -------------------------------------------------


def test_pvs_matrix_decompresses_each_clusters_row():
    bsp = q2bsp.Bsp(visibility=q2bsp.build_visibility([[0], [0, 1]]))
    np.testing.assert_array_equal(light_lists.pvs_matrix(bsp, 2), [[1, 0], [1, 1]])
    # a map without visibility sees everything
    assert light_lists.pvs_matrix(q2bsp.Bsp(), 3).all()


def test_the_patched_pvs_is_the_files_first_matrix():
    first = np.array([[1, 0, 1], [0, 1, 0], [1, 1, 1]], dtype=bool)
    second = np.ones((3, 3), dtype=bool)
    # one byte per row, bits low first, then the second-order matrix
    data = (np.packbits(first, axis=1, bitorder="little").tobytes()
            + np.packbits(second, axis=1, bitorder="little").tobytes())
    np.testing.assert_array_equal(light_lists.patched_pvs(data, 3), first)
    # Q2RTX ignores a file of the wrong size
    assert light_lists.patched_pvs(data[:-1], 3) is None
    assert light_lists.patched_pvs(data, 4) is None

    def read(name: str) -> bytes:
        if name != "maps/pvs/base1.bin":
            raise FileNotFoundError(name)
        return data

    np.testing.assert_array_equal(light_lists.load_patched_pvs(read, "base1", 3), first)
    assert light_lists.load_patched_pvs(read, "base2", 3) is None


def test_joining_the_pvs_across_a_see_through_surface():
    # Water lies between clusters 0 and 1. 0 sees 2 (2 doesn't see it back),
    # 1 and 3 see each other, and 4 sees 0.
    pvs = np.zeros((5, 5), dtype=bool)
    for cluster, seen in enumerate(([0, 2], [1, 3], [2], [1, 3], [0, 4])):
        pvs[cluster, seen] = True
    light_lists.join_pvs(pvs, np.array([[0, 1], [0, -1], [2, 2]]))
    # Q2RTX's connect_pvs: 2 (which 0 sees) takes in what 1 sees, 3 (which 1
    # sees) what 0 sees, then 0 and 1 each other's; make_pvs_symmetric then
    # marks every cluster that sees another as seen by it.
    np.testing.assert_array_equal(pvs, [[1, 1, 1, 1, 1],
                                        [1, 1, 1, 1, 0],
                                        [1, 1, 1, 1, 0],
                                        [1, 1, 1, 1, 0],
                                        [1, 0, 0, 0, 1]])
    # Clusters that already see each other, or a side outside the map, change
    # nothing.
    before = pvs.copy()
    light_lists.join_pvs(pvs, np.array([[0, 1], [3, -1]]))
    np.testing.assert_array_equal(pvs, before)


def test_a_walls_far_side_is_outside_the_map():
    bsp = box_room()
    mesh = world_mesh(bsp)
    pairs = light_lists.see_through_pairs(bsp, mesh.positions, mesh.indices)
    assert pairs.shape == (len(mesh.indices), 2)
    inside = light_lists.triangle_clusters(bsp, mesh.positions, mesh.indices)
    np.testing.assert_array_equal(pairs[:, 0], inside)
    assert (pairs[:, 0] >= 0).all() and (pairs[:, 1] == -1).all()
