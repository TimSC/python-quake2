"""Prepare shadow geometry from the same MD2 poses used by GL3."""

from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np

from quake2.client.renderer import mesh
from quake2.client.renderer.files.models import AliasModel
from quake2.client.renderer.gl3.entities import rotation_zyx
from quake2.client.renderer.gl3.mesh import fan_strip_triangles
from quake2.client.renderer.vulkan.acceleration import (
    AccelerationBuild,
    TriangleInstance,
    acceleration_address,
    instance_data,
    prepare_triangle_buffer,
)
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.scene import Entity

# Reserved instance index in world.comp. It has no entry in the surface table.
SHADOW_ONLY_INSTANCE = 0xFFFFFF


@dataclass(slots=True)
class AliasShadow:
    """A model pose with GL3's orientation and a compact triangle topology."""

    model: AliasModel
    vertices: bytes
    transform: list[list[float]]


def alias_shadow(entity: Entity, model: AliasModel) -> AliasShadow:
    """Build the ordinary silhouette without any color-shell extrusion."""
    frame, oldframe = entity.frame, entity.oldframe
    if not (0 <= frame < model.num_frames and 0 <= oldframe < model.num_frames):
        frame = oldframe = 0
    current, previous = model.frames[frame], model.frames[oldframe]
    if entity.backlerp == 0.0 or (
        frame == oldframe and np.array_equal(entity.origin, entity.oldorigin)
    ):
        # A fixed pose must not refit just because the interpolation fraction changes.
        positions = current.verts[:, :3] * current.scale + current.translate
    else:
        move, front, back = mesh.frame_lerp(entity, current, previous, entity.backlerp)
        positions = np.empty((model.num_xyz, 3), dtype="<f4")
        mesh.lerp_vertices(False, model.num_xyz, current, previous, positions, move, front, back)
    pitch, yaw, roll = entity.angles
    matrix = rotation_zyx(yaw, pitch, -roll)
    matrix[3, :3] = entity.origin
    return AliasShadow(model, positions.astype("<f4", copy=False).tobytes(), matrix.T[:3].tolist())


@dataclass(slots=True)
class AliasGeometry:
    """Reusable GPU geometry for one visible model slot."""

    model: AliasModel
    resources: ExitStack
    buffer: Buffer
    build: AccelerationBuild
    address: int
    vertices: bytes

    def update(self, device: ComputeDevice, vertices: bytes) -> None:
        """Replace vertex positions and schedule an in-place refit."""
        with self.buffer.mapped() as mapped:
            mapped[: len(vertices)] = vertices
        self.vertices = vertices
        self.build.info.mode = device.vk.VK_BUILD_ACCELERATION_STRUCTURE_MODE_UPDATE_KHR
        self.build.info.srcAccelerationStructure = self.build.handle

    def instance(self, device: ComputeDevice, pose: AliasShadow) -> bytes:
        # Alias triangles are present for shadow rays only. GL3 draws their skins.
        return instance_data(
            device,
            TriangleInstance(self.address, SHADOW_ONLY_INSTANCE, pose.transform, 0x02),
        )


def load_alias_geometry(device: ComputeDevice, pose: AliasShadow) -> AliasGeometry | None:
    """Allocate GPU buffers for a model with drawable triangles."""
    model = pose.model
    if model.glcmds_tris is None:
        model.glcmds_tris = fan_strip_triangles(model.glcmds_counts)
    if not len(model.glcmds_tris):
        return None
    indices = np.asarray(model.glcmds_xyz[model.glcmds_tris], dtype="<u4")
    with ExitStack() as resources:
        buffer, build = prepare_triangle_buffer(
            device,
            resources,
            pose.vertices,
            indices.tobytes(),
            allow_update=True,
        )
        address = acceleration_address(device, build.handle)
        return AliasGeometry(model, resources.pop_all(), buffer, build, address, pose.vertices)
