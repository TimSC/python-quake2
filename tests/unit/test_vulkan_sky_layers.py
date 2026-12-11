import struct

import numpy as np
import pytest

from q2data.errors import FormatError
from quake2.client.renderer.vulkan.atmosphere import PLANETS, Atmosphere
from quake2.client.renderer.vulkan.sky import cube_lookup
from quake2.client.renderer.vulkan.sky_layers import (
    TERRAIN_SIZE,
    CloudSettings,
    SkyLayers,
    _double,
    _halve,
    _repeat_trilinear,
    cloud_density,
    read_dds,
    reduce_terrain,
    terrain_heights,
    terrain_shadow,
)


def dx10_dds(pixels: np.ndarray, dxgi: int, *, cube: bool = False, depth: int = 0) -> bytes:
    header = bytearray(148)
    header[:4] = b"DDS "
    height, width = pixels.shape[-3:-1] if dxgi == 87 else pixels.shape[-2:]
    struct.pack_into("<7I", header, 4, 124, 0, height, width, 0, depth, 1)
    header[84:88] = b"DX10"
    struct.pack_into("<4I", header, 128, dxgi, 3, 4 if cube else 0, 1)
    return bytes(header) + pixels.tobytes()


def legacy_cube_dds(pixels: np.ndarray) -> bytes:
    header = bytearray(128)
    header[:4] = b"DDS "
    struct.pack_into("<7I", header, 4, 124, 0, pixels.shape[1], pixels.shape[2], 0, 0, 1)
    struct.pack_into("<4I", header, 88, 32, 0xFF0000, 0xFF00, 0xFF)
    struct.pack_into("<I", header, 112, 0xFE00)
    return bytes(header) + pixels.tobytes()


def test_sky_layer_files_read_as_q2rtx_stores_them() -> None:
    volume = np.arange(2 * 3 * 4 * 4, dtype=np.uint8).reshape(2, 3, 4, 4)
    np.testing.assert_array_equal(read_dds(dx10_dds(volume, 87, depth=2)), volume)
    heights = np.arange(6, dtype="<f4").reshape(2, 3)
    np.testing.assert_array_equal(read_dds(dx10_dds(heights, 41)), heights)
    cube = np.arange(6 * 2 * 2, dtype="<f4").reshape(6, 2, 2)
    np.testing.assert_array_equal(read_dds(dx10_dds(cube, 41, cube=True)), cube)
    colours = np.arange(6 * 2 * 2 * 4, dtype=np.uint8).reshape(6, 2, 2, 4)
    np.testing.assert_array_equal(read_dds(legacy_cube_dds(colours)), colours)
    with pytest.raises(FormatError):
        read_dds(dx10_dds(heights, 41)[:-1])
    with pytest.raises(FormatError):
        read_dds(dx10_dds(heights, 2))


def test_terrain_heights_are_tripled_with_a_sunken_border() -> None:
    grid = terrain_heights(np.ones((4, 4), dtype=np.float32))
    assert grid[1, 1] == grid[2, 2] == 3
    assert (grid[0] == -6).all() and (grid[:, -1] == -6).all()


def test_reduced_terrain_averages_only_what_the_terrain_covers() -> None:
    albedo = np.zeros((6, 2, 2, 4), dtype=np.uint8)
    albedo[..., 2] = 255  # red, as BGRA
    normal = np.zeros((6, 2, 2, 4), dtype=np.uint8)
    normal[..., 0] = 255  # blue: an up normal (0, 1, 1) before the flip of green
    normal[..., 1] = 255
    normal[..., 3] = 255
    depth = np.zeros((6, 2, 2), dtype=np.float32)
    depth[5, 0, 0] = 8.0
    terrain = reduce_terrain(albedo, normal, depth, 1)
    assert terrain.coverage[5, 0, 0] == 0.25 and terrain.coverage[0, 0, 0] == 0
    np.testing.assert_allclose(terrain.albedo[5, 0, 0], [1, 0, 0])
    np.testing.assert_allclose(terrain.depth[5, 0, 0], 8.0)
    np.testing.assert_allclose(terrain.normal[5, 0, 0], [-1, -1, 1] / np.sqrt(3))
    assert terrain.occlusion[5, 0, 0] == pytest.approx(1)
    with pytest.raises(FormatError):
        reduce_terrain(albedo, normal, depth, 3)


def test_cube_lookup_follows_vulkans_face_order() -> None:
    directions = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1],
                           [1, 0.9, 0.9]])
    face, row, column = cube_lookup(4, directions)
    assert face.tolist() == [0, 1, 2, 3, 4, 5, 0]
    # +X's top left is towards +Y and +Z
    assert (row[-1], column[-1]) == (0, 0)


def test_cloud_volume_wraps_and_thresholds() -> None:
    volume = np.zeros((2, 2, 2, 2), dtype=np.uint8)
    volume[0, 0, 0, 0] = 255
    corner = _repeat_trilinear(volume, np.array([[0.0, 0.0, 0.0]]), 0)
    # the texel at (0, 0, 0) is shared by the corners that wrap to it
    assert corner[0] == pytest.approx(1 / 8)
    assert _repeat_trilinear(volume, np.array([[0.25, 0.25, 0.25]]), 0)[0] == 1
    dense = np.full((2, 2, 2, 2), 255, dtype=np.uint8)
    thin = np.full((2, 2, 2, 2), 128, dtype=np.uint8)
    point = np.zeros((1, 3))
    assert cloud_density(dense, point, np.zeros(1))[0] > 0.9
    assert cloud_density(thin, point, np.zeros(1))[0] == 0


def test_terrain_shadow_needs_ground_between_the_point_and_the_sun() -> None:
    heights = np.zeros((64, 64))
    sun = np.array([1.0, 0.0, 1.0]) / np.sqrt(2)
    point = np.array([[0.0, 0.0, 0.1]])
    assert terrain_shadow(heights, point, sun)[0] == 1
    heights[:, 40:44] = 5.0  # a ridge on the sun's side
    assert terrain_shadow(heights, point, sun)[0] == 0
    assert terrain_shadow(heights, point, -sun)[0] == 0  # the sun has set


def test_terrain_shadow_agrees_with_marching_every_point_all_the_way() -> None:
    """Points leave the march once shadowed or above the ground: the same
    answer as marching each one every step."""
    rng = np.random.default_rng(3)
    heights = terrain_heights(rng.random((32, 32)) * 2)
    points = np.column_stack([rng.uniform(-TERRAIN_SIZE / 2, TERRAIN_SIZE / 2, (2, 2000)).T,
                              rng.uniform(-6, 8, 2000)])
    sun = np.array([0.4, 0.2, 0.5]) / np.linalg.norm([0.4, 0.2, 0.5])
    size, cell = heights.shape[0], TERRAIN_SIZE / heights.shape[0]
    expected = np.ones(len(points))
    for distance in 0.05 * 1.05 ** np.arange(130):
        if distance >= TERRAIN_SIZE * 1.5:
            break
        point = points + sun * distance
        column = (point[:, 0] + TERRAIN_SIZE / 2) / cell
        row = (point[:, 1] + TERRAIN_SIZE / 2) / cell
        inside = (column >= 0) & (column < size - 1) & (row >= 0) & (row < size - 1)
        c0 = np.clip(column.astype(np.intp), 0, size - 2)
        r0 = np.clip(row.astype(np.intp), 0, size - 2)
        fc, fr = column - c0, row - r0
        ground = ((heights[r0, c0] * (1 - fc) + heights[r0, c0 + 1] * fc) * (1 - fr)
                  + (heights[r0 + 1, c0] * (1 - fc) + heights[r0 + 1, c0 + 1] * fc) * fr)
        expected[inside & (ground > point[:, 2])] = 0.0
    shadow = terrain_shadow(heights, points, sun)
    assert 0 < shadow.sum() < len(points)
    np.testing.assert_array_equal(shadow, expected)


def test_cloud_faces_halve_and_double_within_each_face() -> None:
    faces = np.random.default_rng(1).random((6, 4, 4, 2))
    halved = _halve(faces)
    assert halved.shape == (6, 2, 2, 2)
    np.testing.assert_allclose(halved[3, 1, 0], faces[3, 2:, :2].mean(axis=(0, 1)))
    flat = np.ones((6, 2, 2, 1))
    np.testing.assert_allclose(_double(flat), np.ones((6, 4, 4, 1)))


def test_the_bake_draws_terrain_and_clouds_that_dim_the_sun() -> None:
    atmosphere = Atmosphere(
        PLANETS[0],
        np.broadcast_to(np.float32(0.25), (32, 128, 256, 4)),
        np.broadcast_to(np.float32(0.5), (1, 64, 256, 4)),
        np.broadcast_to(np.float32(0.1), (1, 16, 64, 4)),
    )
    albedo = np.full((6, 4, 4, 4), 255, dtype=np.uint8)
    normal = np.full((6, 4, 4, 4), 255, dtype=np.uint8)
    depth = np.zeros((6, 4, 4), dtype=np.float32)
    # the terrain cube is looked up with y and z swapped: its -Y face is
    # the sky's straight down
    depth[3] = 5.0
    clouds = np.full((2, 4, 4, 4), 255, dtype=np.uint8)
    layers = SkyLayers(clouds, albedo, normal, depth, terrain_heights(np.zeros((8, 8))))
    sun = (0.0, 0.0, 1.0)
    _, clear = atmosphere.bake(sun, (1, 1, 1), edge=4)
    bare = SkyLayers(clouds, albedo, normal, np.zeros_like(depth), layers.heights)
    plain, _ = atmosphere.bake(sun, (1, 1, 1), 4, bare, CloudSettings())
    faces, clouded = atmosphere.bake(sun, (1, 1, 1), 4, layers, CloudSettings())
    assert clouded[0] < clear[0] * 0.01
    _, unclouded = atmosphere.bake(sun, (1, 1, 1), 4, layers, CloudSettings(draw=False))
    assert unclouded == clear
    assert not np.array_equal(faces[5], plain[5])  # the ground is terrain
    assert np.array_equal(faces[4], plain[4])  # and the sky isn't
