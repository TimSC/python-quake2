"""The traced instances' motion since the last frame, which the denoiser and
the TAA reproject by (Q2RTX's motion vectors)."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from quake2.client.renderer.vulkan import world
from quake2.client.renderer.vulkan.alias import AliasShadow, TracedMesh
from quake2.client.renderer.vulkan.world import (
    IDENTITY_PLACEMENT,
    BrushInstance,
    WorldTracer,
    instance_motion,
    previous_corners,
    world_vertices,
)


def _placement(yaw: float, origin: tuple[float, float, float]) -> np.ndarray:
    turn = np.radians(yaw)
    rotation = np.array([[np.cos(turn), -np.sin(turn), 0.0],
                         [np.sin(turn), np.cos(turn), 0.0],
                         [0.0, 0.0, 1.0]])
    return np.column_stack((rotation, origin))


def _apply(affine: np.ndarray, point: np.ndarray) -> np.ndarray:
    return affine[:, :3] @ point + affine[:, 3]


def test_a_moved_instance_takes_its_points_back_to_where_they_were() -> None:
    before = _placement(30.0, (100.0, 0.0, 8.0))
    now = _placement(75.0, (96.0, 12.0, 8.0))
    motion = instance_motion([("door", now)], {"door": before})
    assert motion.dtype == np.dtype("<f4") and motion.shape == (1, 3, 4)
    local = np.array([5.0, -7.0, 2.0])
    np.testing.assert_allclose(_apply(motion[0], _apply(now, local)),
                               _apply(before, local), atol=1e-4)


def test_an_instance_without_a_last_frame_stays_put() -> None:
    now = _placement(10.0, (1.0, 2.0, 3.0))
    motion = instance_motion(
        [(None, IDENTITY_PLACEMENT), ((7, 1, 0), now), ("*3", now)],
        {(8, 1, 0): _placement(0.0, (0.0, 0.0, 0.0))},
    )
    for rows in motion:
        np.testing.assert_array_equal(rows, IDENTITY_PLACEMENT)


def test_a_scaled_placement_is_undone_too() -> None:
    # the view weapon's placement scales and mirrors its model
    before = np.array([[0.25, 0.0, 0.0, 4.0], [0.0, -0.3, 0.0, 1.0], [0.0, 0.0, 0.2, 2.0]])
    now = before.copy()
    now[:, 3] += (3.0, -1.0, 0.5)
    motion = instance_motion([((1, 2, 0), now)], {(1, 2, 0): before})
    np.testing.assert_allclose(motion[0, :, 3], (-3.0, 1.0, -0.5), atol=1e-6)
    np.testing.assert_allclose(motion[0, :, :3], np.eye(3), atol=1e-6)


def test_the_tracer_and_the_denoiser_keep_the_motion_in_the_same_row() -> None:
    shaders = Path(world.__file__).parent / "shaders"
    rows = {}
    for name in ("world.comp", "asvgf.comp"):
        shader = (shaders / name).read_text()
        found = [re.search(rf"\b{row} = (\d+)u?[,;]", shader)
                 for row in ("R_MOTION", "R_GOD_RAYS", "FRAME_ROWS")]
        assert all(found)
        rows[name] = tuple(int(match.group(1)) for match in found if match)
    assert rows["world.comp"] == rows["asvgf.comp"]
    # the last of the denoiser's rows
    motion, god_rays, frame_rows = rows["world.comp"]
    assert (motion, god_rays) == (frame_rows - 2, frame_rows - 1)
    assert world.MOTION_BYTES == 4 * 16


class _FakeBuffer:
    def __init__(self, size: int) -> None:
        self.data = bytearray(size)
        self.writes = 0

    @contextmanager
    def mapped(self) -> Iterator[bytearray]:
        self.writes += 1
        yield self.data


def test_the_instances_motion_follows_their_order() -> None:
    # the world's instances, then each brush model's, then the models'
    tracer = WorldTracer.__new__(WorldTracer)
    tracer.static_clusters = [-1, -1]
    tracer.brush_models = {"*1": [(0, 0, 1), (0, 0, 4)]}
    tracer.instance_motion_start = 3
    tracer.surface_clusters = _FakeBuffer(  # type: ignore[assignment]
        4 + 4 * 3 + 5 * world.MOTION_BYTES + 4 * 64)
    tracer.corner_start = 3 + 5 * world.MOTION_BYTES // 4
    tracer.previous_placements = {}
    tracer.previous_vertices = {}
    tracer.instance_motion_rows = b""
    door = BrushInstance("*1", _placement(0.0, (0.0, 0.0, 0.0)).tolist())
    tracer._update_motion([door], [_monster((5.0, 0.0, 0.0))])
    assert tracer.motion_count == 5
    door = BrushInstance("*1", _placement(0.0, (0.0, 0.0, 16.0)).tolist())
    tracer._update_motion([door], [_monster((7.0, 0.0, 0.0))])
    data = tracer.surface_clusters.data  # type: ignore[attr-defined]
    rows = np.frombuffer(bytes(data[16:16 + 5 * world.MOTION_BYTES]), "<f4").reshape(5, 4, 4)
    np.testing.assert_array_equal(rows[:2, :3], [IDENTITY_PLACEMENT] * 2)
    np.testing.assert_allclose(rows[2:4, :3, 3], [[0.0, 0.0, -16.0]] * 2)
    np.testing.assert_allclose(rows[4, :3, 3], [-2.0, 0.0, 0.0])
    # only the model moved its vertices: its triangle's last corners follow
    corners = rows[:, 3, 0].view("<i4")
    assert corners[:4].tolist() == [-1] * 4 and corners[4] == tracer.corner_start
    start = 4 + 4 * tracer.corner_start
    last = np.frombuffer(bytes(data[start:start + 36]), "<f4").reshape(3, 3)
    np.testing.assert_allclose(last, _TRIANGLE + (5.0, 0.0, 0.0))


_TRIANGLE = np.array([[0.0, 0.0, 0.0], [8.0, 0.0, 0.0], [0.0, 8.0, 4.0]])


def _monster(origin: tuple[float, float, float], triangle: np.ndarray = _TRIANGLE) -> AliasShadow:
    mesh = TracedMesh(np.array([[0, 1, 2]], "<u4"), np.zeros((1, 3, 2), "<f4"))
    transform = _placement(0.0, origin).tolist()
    pose = AliasShadow(mesh, np.asarray(triangle, "<f4").tobytes(), transform)
    pose.motion_key = (9, 1, 0)
    return pose


def test_an_animated_models_corners_are_where_its_vertices_were() -> None:
    before = _monster((0.0, 0.0, 0.0))
    still = previous_corners(before, world_vertices(before), world_vertices(before))
    assert still is None  # the affine motion covers it
    assert previous_corners(before, world_vertices(before), None) is None
    bent = _TRIANGLE.copy()
    bent[2] += (0.0, 1.0, 2.0)
    now = _monster((0.0, 0.0, 3.0), bent)
    corners = previous_corners(now, world_vertices(now), world_vertices(before))
    assert corners is not None
    np.testing.assert_allclose(corners, [_TRIANGLE])


def test_the_last_frames_light_list_lengths_follow_the_offsets() -> None:
    # Q2RTX's light_counts_history: the gradient samples choose by them
    tracer = WorldTracer.__new__(WorldTracer)
    tracer.light_count_start = 4
    tracer.cluster_offsets = _FakeBuffer(4 * 7)  # type: ignore[assignment]
    tracer.written_lengths = np.array([0, 0, 0], "<i4")
    tracer._write_last_lengths(np.array([2, 5, 1], "<i4"))
    data = tracer.cluster_offsets.data  # type: ignore[attr-defined]
    assert np.frombuffer(bytes(data[16:]), "<i4").tolist() == [2, 5, 1]
    tracer._write_last_lengths(np.array([2, 5, 1], "<i4"))
    assert tracer.cluster_offsets.writes == 1  # type: ignore[attr-defined]


def test_the_tracer_finds_the_last_lengths_where_the_frame_says() -> None:
    shader = (Path(world.__file__).parent / "shaders" / "world.comp").read_text()
    block = shader[shader.index("buffer World {"):shader.index("vec4 triangles[];")]
    declared = re.findall(r"^\s*u?vec4 (\w+)(?:\[(\d+)\])?;", block, re.MULTILINE)
    rows = sum(int(count or 1) for _, count in declared[:-1])
    assert declared[-1][0] == "light_counts" and rows == world.LIGHT_COUNTS_ROW
    assert world.FRAME_ROWS == world.LIGHT_COUNTS_ROW + 1


def test_the_denoiser_filters_the_god_rays_where_the_tracer_traced_them() -> None:
    # Q2RTX's GetRotatedGridOffset: one pixel of each 2x2 block, a different
    # corner in neighbouring blocks
    shaders = Path(world.__file__).parent / "shaders"
    offsets = set()
    for name in ("world.comp", "asvgf.comp"):
        shader = (shaders / name).read_text()
        start = shader.index("ivec2 god_ray_offset(ivec2 block) {")
        offsets.add(shader[start:shader.index("}", start)])
    assert len(offsets) == 1
    assert "ivec2(block.y & 1, 1 - (block.x & 1))" in offsets.pop()


def test_the_shadowing_statistics_are_where_the_tracer_counts_them() -> None:
    # Q2RTX's pt_light_stats: two counts for six orientations per static
    # list entry, three frames' worth, at a binding past the shared sets'
    shader = (Path(world.__file__).parent / "shaders" / "world.comp").read_text()
    binding = re.search(r"binding = (\d+)\) buffer LightStats", shader)
    assert binding and int(binding.group(1)) == world.LIGHT_STATS_BINDING
    assert "+ entry * 12 + int(primary_direction(normal)) * 2" in shader
    assert world.LIGHT_STATS_PER_ENTRY == 6 * 2 and world.LIGHT_STATS_REGIONS == 3
    assert "% 3u" in shader
