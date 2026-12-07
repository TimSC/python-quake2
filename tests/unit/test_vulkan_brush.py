"""The Vulkan preview and GL3 use the same transforms for brush models."""

import numpy as np

from quake2.client.renderer.gl3.entities import entity_matrix
from quake2.client.renderer.vulkan.traced import brush_instance
from quake2.client.scene import Entity


def test_brush_instance_matches_gl3_pitch_yaw_roll_and_translation() -> None:
    entity = Entity(origin=np.array([10, 20, 30]), angles=np.array([25, 90, -15]))
    original_angles = entity.angles.copy()
    instance = brush_instance(entity, "*1")

    raster_entity = entity.copy()
    raster_entity.angles[[0, 2]] *= -1
    np.testing.assert_array_equal(instance.transform, entity_matrix(raster_entity).T[:3])
    np.testing.assert_array_equal(entity.angles, original_angles)
