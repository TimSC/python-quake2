"""Model lights: the Q2RTX ``extract_model_lights`` limitations and the
``instance_model_lights`` transform/cluster pass, checked against synthetic meshes
and the ``box_room`` fixture."""

from __future__ import annotations

import numpy as np
import pytest

from quake2.client.renderer.vulkan import light_lists, model_lights
from quake2.client.renderer.vulkan.model_lights import (
    LightPoly,
    ModelMesh,
    extract_model_lights,
    instance_model_lights,
)
from tests.q2data.builders import ROOM_HALF, WALL, box_room


def _triangle_mesh(**kwargs: object) -> ModelMesh:
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    indices = np.array([[0, 1, 2]], np.uint32)
    return ModelMesh(positions=positions, indices=indices, **kwargs)  # type: ignore[arg-type]


def _extract(meshes: list[ModelMesh], name: str = "m", num_frames: int = 1,
             has_skeleton: bool = False, warnings: list[str] | None = None):
    sink = warnings if warnings is not None else []
    return extract_model_lights(meshes, num_frames, has_skeleton, name, sink.append)


# -- extraction -------------------------------------------------------------


def test_extract_model_lights_pulls_light_triangles():
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [2, 0, 0]], np.float32)
    indices = np.array([[0, 1, 2], [1, 3, 2]], np.uint32)
    mesh = ModelMesh(positions=positions, indices=indices, is_light=True,
                     has_emissive=True, light_color=(0.2, 0.4, 1.0))
    lights = _extract([mesh])
    assert len(lights) == 2
    assert lights[0].color == (0.2, 0.4, 1.0)
    np.testing.assert_allclose(lights[0].positions, positions[[0, 1, 2]])
    np.testing.assert_allclose(lights[1].positions, positions[[1, 3, 2]])
    # The cluster is assigned at instancing, not extraction.
    assert lights[0].cluster == -1
    assert lights[0].emissive_factor == 1.0


def test_extract_model_lights_off_center_matches_cluster_points():
    mesh = _triangle_mesh(is_light=True, has_emissive=True)
    lights = _extract([mesh])
    expected = light_lists.cluster_points(mesh.positions, mesh.indices)[0]
    np.testing.assert_allclose(lights[0].off_center, expected)
    # The normal is +z, so the lookup point sits one unit above the centroid.
    assert lights[0].off_center[2] == pytest.approx(1.0)


def test_extract_model_lights_partial_emissive_dims_by_area():
    mesh = _triangle_mesh(is_light=True, has_emissive=True,
                          entire_texture_emissive=False, light_texcoord_area=0.25)
    lights = _extract([mesh])
    assert lights[0].emissive_factor == pytest.approx(0.25)


def test_extract_model_lights_skips_non_light_meshes():
    light = _triangle_mesh(is_light=True, has_emissive=True)
    plain = _triangle_mesh(is_light=False)
    lights = _extract([plain, light])
    assert len(lights) == 1  # only the light mesh's triangle


def test_extract_model_lights_without_emissive_is_empty():
    assert _extract([_triangle_mesh(is_light=True, has_emissive=False)]) == []


def test_extract_model_lights_without_is_light_is_empty():
    assert _extract([_triangle_mesh(is_light=False, has_emissive=True)]) == []


def test_extract_model_lights_no_lights_is_silent():
    warnings: list[str] = []
    assert _extract([_triangle_mesh(is_light=False)], warnings=warnings) == []
    assert warnings == []


# -- the limitations Q2RTX warns and skips on ------------------------------


def test_extract_model_lights_multi_skin_warns():
    mesh = _triangle_mesh(is_light=True, has_emissive=True, num_skins=2)
    warnings: list[str] = []
    assert _extract([mesh], name="my_model", warnings=warnings) == []
    assert len(warnings) == 1
    assert "more than 1 skin" in warnings[0]
    assert "my_model" in warnings[0]


def test_extract_model_lights_multi_frame_warns():
    mesh = _triangle_mesh(is_light=True, has_emissive=True)
    warnings: list[str] = []
    assert _extract([mesh], num_frames=2, warnings=warnings) == []
    assert len(warnings) == 1
    assert "vertex animation frame" in warnings[0]


def test_extract_model_lights_skeleton_warns():
    mesh = _triangle_mesh(is_light=True, has_emissive=True)
    warnings: list[str] = []
    assert _extract([mesh], has_skeleton=True, warnings=warnings) == []
    assert len(warnings) == 1
    assert "skeletal" in warnings[0]


# -- instancing ------------------------------------------------------------


def _light_at(position: tuple[float, float, float]) -> LightPoly:
    x, y, z = position
    return LightPoly(
        positions=np.array([[x, y, z], [x + 1, y, z], [x, y + 1, z]], np.float32),
        off_center=np.array([x, y, z + 1.0], np.float32),
        color=(1.0, 0.5, 0.0),
    )


def test_instance_model_lights_keeps_interior_lights_in_their_cluster():
    bsp = box_room()
    light = _light_at((0.0, 0.0, 0.0))  # off-centre at (0, 0, 1): the open interior.
    result = instance_model_lights([light], np.eye(4, dtype=np.float32), bsp)
    assert len(result) == 1
    assert result[0].cluster == 0
    np.testing.assert_allclose(result[0].positions, light.positions)
    np.testing.assert_allclose(result[0].off_center, light.off_center)
    assert result[0].color == (1.0, 0.5, 0.0)


def test_instance_model_lights_applies_the_transform():
    bsp = box_room()
    light = _light_at((0.0, 0.0, 0.0))
    transform = np.eye(4, dtype=np.float32)
    transform[:3, 3] = [10.0, 0.0, 0.0]
    result = instance_model_lights([light], transform, bsp)
    np.testing.assert_allclose(result[0].off_center, [10.0, 0.0, 1.0])
    np.testing.assert_allclose(result[0].positions[:, 0], light.positions[:, 0] + 10.0)


def test_instance_model_lights_drops_lights_in_no_cluster():
    bsp = box_room()
    # Buried in the +x wall: the off-centre lands in a solid leaf (cluster -1).
    light = _light_at((ROOM_HALF + WALL / 2, 0.0, 0.0))
    assert instance_model_lights([light], np.eye(4, dtype=np.float32), bsp) == []


def test_instance_model_lights_caps_at_the_maximum(monkeypatch):
    monkeypatch.setattr(model_lights, "MAX_MODEL_LIGHTS", 2)
    bsp = box_room()
    lights = [_light_at((0.0, 0.0, 0.0)) for _ in range(5)]
    result = instance_model_lights(lights, np.eye(4, dtype=np.float32), bsp)
    assert len(result) == 2