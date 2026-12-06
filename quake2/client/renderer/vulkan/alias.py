"""Prepare ray geometry and skin coordinates from the same MD2 poses used by GL3."""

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
    skin: str = ""
    entity_id: int = 0
    primary: bool = False


def alias_triangles(model: AliasModel) -> np.ndarray:
    if model.glcmds_tris is None:
        model.glcmds_tris = fan_strip_triangles(model.glcmds_counts)
    return np.asarray(model.glcmds_tris).reshape(-1, 3)


def alias_surfaces(
    pose: AliasShadow, texture: tuple[int, int, int], stride: int,
) -> bytes:
    """Build local-space UV gradients from the MD2 command vertices, including seams."""
    triangles = alias_triangles(pose.model)
    positions = np.frombuffer(pose.vertices, "<f4").reshape(-1, 3)
    points = positions[pose.model.glcmds_xyz[triangles]]
    uv = pose.model.glcmds_st[triangles]
    a = points[:, 1] - points[:, 0]
    b = points[:, 2] - points[:, 0]
    normal = np.cross(a, b)
    squared_area = np.einsum("ij,ij->i", normal, normal)
    # A collapsed triangle has no hit, but still needs a record for its primitive index.
    divisor = np.where(squared_area > 0.0, squared_area, 1.0)[:, None]
    dual_a = np.cross(b, normal) / divisor
    dual_b = np.cross(normal, a) / divisor
    gradient = ((uv[:, 1] - uv[:, 0])[:, :, None] * dual_a[:, None, :]
                + (uv[:, 2] - uv[:, 0])[:, :, None] * dual_b[:, None, :])
    surfaces = np.zeros((len(triangles), stride, 4), dtype="<f4")
    surfaces[:, 0, :3] = normal / np.sqrt(divisor)
    surfaces[:, 1:3, :3] = gradient
    surfaces[:, 1:3, 3] = uv[:, 0] - np.einsum("ijk,ik->ij", gradient, points[:, 0])
    surfaces[:, 3, :3].view("<u4")[:] = texture
    surfaces[:, 3, 3] = 1.0
    return surfaces.tobytes()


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
    surface_texture: tuple[int, int, int] | None = None
    surface_records: bytes = b""

    def update(self, device: ComputeDevice, vertices: bytes) -> None:
        """Replace vertex positions and schedule an in-place refit."""
        with self.buffer.mapped() as mapped:
            mapped[: len(vertices)] = vertices
        self.vertices = vertices
        self.surface_texture = None
        self.surface_records = b""
        self.build.info.mode = device.vk.VK_BUILD_ACCELERATION_STRUCTURE_MODE_UPDATE_KHR
        self.build.info.srcAccelerationStructure = self.build.handle

    def surfaces(self, pose: AliasShadow, texture: tuple[int, int, int], stride: int) -> bytes:
        """Reuse packed surfaces when the pose and skin remain stationary."""
        if self.surface_texture != texture:
            self.surface_records = alias_surfaces(pose, texture, stride)
            self.surface_texture = texture
        return self.surface_records

    def instance(
        self, device: ComputeDevice, pose: AliasShadow, surface: int = SHADOW_ONLY_INSTANCE,
    ) -> bytes:
        mask = 0x03 if surface != SHADOW_ONLY_INSTANCE and pose.primary else 0x02
        return instance_data(
            device,
            TriangleInstance(self.address, surface, pose.transform, mask),
        )


def load_alias_geometry(device: ComputeDevice, pose: AliasShadow) -> AliasGeometry | None:
    """Allocate GPU buffers for a model with drawable triangles."""
    model = pose.model
    triangles = alias_triangles(model)
    if not len(triangles):
        return None
    indices = np.asarray(model.glcmds_xyz[triangles], dtype="<u4")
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
