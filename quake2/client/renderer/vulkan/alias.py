"""Prepare ray geometry and skin coordinates from the same MD2 and MD3 poses
used by the raster drawing."""

from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np

from quake2.client.renderer import mesh
from quake2.client.renderer.files.models import AliasModel, MeshModel, MeshPart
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
from quake2.client.renderer.vulkan.materials import Material
from quake2.client.scene import Entity

# Reserved instance index in world.comp. It has no entry in the surface table.
SHADOW_ONLY_INSTANCE = 0xFFFFFF


@dataclass(slots=True)
class TracedMesh:
    """A model's triangles as the tracer takes them (an MD2's, or one MD3
    mesh's): vertex indices, and each corner's skin coordinates."""

    indices: np.ndarray  # (num_tris, 3) <u4
    texcoords: np.ndarray  # (num_tris, 3, 2) float32


@dataclass(slots=True)
class AliasTexture:
    """A model skin's atlas layout: the base, emissive and normal texture slots,
    and the Q2RTX material whose factors the surface records carry."""

    base: tuple[int, int, int]
    emissive: tuple[int, int, int]
    normal: tuple[int, int, int]
    material: Material
    # Q2RTX's per-image emissive statistics (textures.c), computed from the
    # emissive texture when the skin is loaded: the mean sRGB-decoded colour of
    # the non-zero texels normalised by their bounding-box area, whether every
    # texel is emissive, and the emissive bounding box's texture-coordinate area.
    # Model lights bake these into their polygon rows.
    light_color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    entire_texture_emissive: bool = False
    light_texcoord_area: float = 0.0


@dataclass(slots=True)
class AliasShadow:
    """A model pose with GL3's orientation and a compact triangle topology."""

    mesh: TracedMesh
    vertices: bytes
    transform: list[list[float]]
    skin: str = ""
    entity_id: int = 0
    primary: bool = False
    # The radiance the surface emits (world.comp's triangles[surface].w): the
    # world's light surfaces take theirs from their texinfo, a model's from its
    # entity (an explosion's alpha, as explosions.explosion_radiance).
    radiance: float = 0.0
    # How many animation frames the model has. Q2RTX refuses to extract light
    # polygons from multi-frame or skinned models (models.c), so the tracer
    # uses this to decide whether a model can light anything.
    num_frames: int = 1


def alias_mesh(model: AliasModel) -> TracedMesh:
    """The MD2's GL command triangles, made once."""
    if model.traced is None:
        if model.glcmds_tris is None:
            model.glcmds_tris = fan_strip_triangles(model.glcmds_counts)
        triangles = np.asarray(model.glcmds_tris).reshape(-1, 3)
        model.traced = TracedMesh(np.asarray(model.glcmds_xyz[triangles], dtype="<u4"),
                                  model.glcmds_st[triangles])
    return model.traced


def part_mesh(part: MeshPart) -> TracedMesh:
    """The MD3 mesh's triangles, made once."""
    if part.traced is None:
        part.traced = TracedMesh(part.triangles.astype("<u4"), part.texcoords[part.triangles])
    return part.traced


def alias_surfaces(
    pose: AliasShadow, texture: AliasTexture, stride: int,
) -> bytes:
    """Build local-space UV gradients from each triangle's corners, including seams,
    and carry the skin's base, emissive and normal atlas slots and material factors."""
    positions = np.frombuffer(pose.vertices, "<f4").reshape(-1, 3)
    points = positions[pose.mesh.indices]
    uv = pose.mesh.texcoords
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
    surfaces = np.zeros((len(uv), stride, 4), dtype="<f4")
    surfaces[:, 0, :3] = normal / np.sqrt(divisor)
    surfaces[:, 0, 3] = pose.radiance
    surfaces[:, 1:3, :3] = gradient
    surfaces[:, 1:3, 3] = uv[:, 0] - np.einsum("ijk,ik->ij", gradient, points[:, 0])
    material = texture.material
    surfaces[:, 3, :3].view("<u4")[:] = texture.base
    surfaces[:, 3, 3] = material.base_factor
    surfaces[:, 4, :3].view("<u4")[:] = texture.emissive
    surfaces[:, 5, :3].view("<u4")[:] = texture.normal
    surfaces[:, 5, 3] = material.bump_scale
    if stride >= 7:
        surfaces[:, 6, 0] = (
            material.specular_factor if texture.normal[1] or material.chrome else 0.0
        )
        surfaces[:, 6, 1] = material.metalness_factor
        surfaces[:, 6, 2] = material.roughness_override
        surfaces[:, 6, 3] = float(material.chrome)
    return surfaces.tobytes()


def _fixed_pose(entity: Entity) -> bool:
    """Whether the entity shows one frame: a fixed pose must not refit just
    because the interpolation fraction changes."""
    return entity.backlerp == 0.0 or (
        entity.frame == entity.oldframe and np.array_equal(entity.origin, entity.oldorigin))


def _model_transform(entity: Entity) -> list[list[float]]:
    pitch, yaw, roll = entity.angles
    matrix = rotation_zyx(yaw, pitch, -roll)
    matrix[3, :3] = entity.origin
    return matrix.T[:3].tolist()


def _valid_frames(entity: Entity, num_frames: int) -> tuple[int, int]:
    frame, oldframe = entity.frame, entity.oldframe
    if not (0 <= frame < num_frames and 0 <= oldframe < num_frames):
        return 0, 0
    return frame, oldframe


def alias_shadow(entity: Entity, model: AliasModel) -> AliasShadow:
    """Build the ordinary silhouette without any color-shell extrusion."""
    frame, oldframe = _valid_frames(entity, model.num_frames)
    current, previous = model.frames[frame], model.frames[oldframe]
    if _fixed_pose(entity):
        positions = current.verts[:, :3] * current.scale + current.translate
    else:
        move, front, back = mesh.frame_lerp(entity, current, previous, entity.backlerp)
        positions = np.empty((model.num_xyz, 3), dtype="<f4")
        mesh.lerp_vertices(False, model.num_xyz, current, previous, positions, move, front, back)
    return AliasShadow(alias_mesh(model), positions.astype("<f4", copy=False).tobytes(),
                       _model_transform(entity), num_frames=model.num_frames)


def part_shadows(entity: Entity, model: MeshModel) -> list[AliasShadow]:
    """An MD3's meshes, each posed as alias_shadow poses an MD2."""
    frame, oldframe = _valid_frames(entity, model.num_frames)
    current, previous = model.frames[frame], model.frames[oldframe]
    transform = _model_transform(entity)
    if _fixed_pose(entity):
        move, front, back = current.translate, current.scale, np.zeros(3, dtype=np.float32)
    else:
        move, front, back = mesh.frame_lerp(entity, current, previous, entity.backlerp)
    shadows = []
    for part in model.parts:
        positions = move + part.points[oldframe] * back + part.points[frame] * front
        shadows.append(AliasShadow(part_mesh(part), positions.astype("<f4").tobytes(),
                                   transform, num_frames=model.num_frames))
    return shadows


@dataclass(slots=True)
class AliasGeometry:
    """Reusable GPU geometry for one visible model slot."""

    mesh: TracedMesh
    resources: ExitStack
    buffer: Buffer
    build: AccelerationBuild
    address: int
    vertices: bytes
    surface_texture: AliasTexture | None = None
    surface_radiance: float = 0.0
    surface_records: bytes = b""

    def update(self, device: ComputeDevice, vertices: bytes) -> None:
        """Replace vertex positions and schedule an in-place refit."""
        with self.buffer.mapped() as mapped:
            mapped[: len(vertices)] = vertices
        self.vertices = vertices
        self.surface_texture = None
        self.surface_radiance = 0.0
        self.surface_records = b""
        self.build.info.mode = device.vk.VK_BUILD_ACCELERATION_STRUCTURE_MODE_UPDATE_KHR
        self.build.info.srcAccelerationStructure = self.build.handle

    def surfaces(self, pose: AliasShadow, texture: AliasTexture, stride: int) -> bytes:
        """Reuse packed surfaces when the pose, skin and radiance stay put."""
        if self.surface_texture != texture or self.surface_radiance != pose.radiance:
            self.surface_records = alias_surfaces(pose, texture, stride)
            self.surface_texture = texture
            self.surface_radiance = pose.radiance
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
    indices = pose.mesh.indices
    if not len(indices):
        return None
    with ExitStack() as resources:
        buffer, build = prepare_triangle_buffer(
            device,
            resources,
            pose.vertices,
            indices.tobytes(),
            allow_update=True,
        )
        address = acceleration_address(device, build.handle)
        return AliasGeometry(pose.mesh, resources.pop_all(), buffer, build, address,
                             pose.vertices)
