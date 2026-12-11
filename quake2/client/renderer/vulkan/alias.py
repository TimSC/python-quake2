"""Prepare ray geometry and skin coordinates from the same MD2 and MD3 poses
used by the raster drawing."""

import math
from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np

from quake2.client.renderer import mesh
from quake2.client.renderer.files.models import AliasModel, MeshModel, MeshPart
from quake2.client.renderer.gl3.entities import rotation_zyx
from quake2.client.renderer.gl3.mesh import fan_strip_triangles
from quake2.client.renderer.vulkan.acceleration import (
    AccelerationBuild,
    InstanceFlags,
    TriangleInstance,
    acceleration_address,
    instance_data,
    prepare_triangle_buffer,
)
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.renderer.vulkan.materials import Material
from quake2.client.scene import Entity, RefDef
from quake2.engine.vertex_normals import VERTEX_NORMALS as NORMAL_TABLE
from quake2.shared.effects import (
    RF_IR_VISIBLE,
    RF_SHELL_BLUE,
    RF_SHELL_DOUBLE,
    RF_SHELL_GREEN,
    RF_SHELL_HALF_DAM,
    RF_SHELL_RED,
)
from quake2.shared.vectors import angle_vectors

# Quake II's vertex normals table, which an MD2's normal indices look up
VERTEX_NORMALS = np.array(NORMAL_TABLE, dtype=np.float32)

# Reserved instance index in world.comp. It has no entry in the surface table.
SHADOW_ONLY_INSTANCE = 0xFFFFFF


@dataclass(slots=True)
class TracedMesh:
    """A model's triangles as the tracer takes them (an MD2's, or one MD3
    mesh's): vertex indices, and each corner's skin coordinates."""

    indices: np.ndarray  # (num_tris, 3) <u4
    texcoords: np.ndarray  # (num_tris, 3, 2) float32
    # Each corner's vertex as Q2RTX's model loaders number them: one per
    # position and skin coordinate pair, so a skin seam splits a vertex and
    # the tangents on its two sides aren't summed (made on first use)
    corner_vertices: np.ndarray | None = None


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
    # Explosions override the skin's normal emissive strength with their alpha.
    radiance: float | None = None
    # How many animation frames the model has. Q2RTX refuses to extract light
    # polygons from multi-frame or skinned models (models.c), so the tracer
    # uses this to decide whether a model can light anything.
    num_frames: int = 1
    # The view weapon (Q2RTX's AS_FLAG_VIEWER_WEAPON): seen by the camera
    # and by its own shadow and bounce rays only.
    weapon: bool = False
    # Each vertex's unit normal, as the vertices (None: the triangles' flat
    # normals, as Q2RTX's for an MD2 whose normals are all the same).
    normals: np.ndarray | None = None
    # A see-through mesh's world.comp transparency code (mesh.Transparency:
    # the health packs' GLASS): traced as Q2RTX's transparent geometry,
    # which casts no shadow
    transparency: int = 0
    # The player's own model (RF_VIEWERMODEL): traced under VIEWER_MASK.
    viewer: bool = False
    # A translucent entity's alpha (RF_TRANSLUCENT): below 1, the camera
    # sees it as Q2RTX's MATERIAL_KIND_TRANSP_MODEL, and it casts no shadow
    alpha: float = 1.0
    # Its colour shell (shell_bits): Q2RTX's glow on the model itself
    shell: int = 0
    # The view weapon drawn for the left hand: its vertices are mirrored,
    # which turns its triangles' winding round.
    mirrored: bool = False
    # Where the pose was in the last frame, for the motion vectors: Q2RTX's
    # entity hash (the scene entity's id, its model and the mesh part), or
    # None for an entity without an id.
    motion_key: tuple[int, int, int] | None = None
    # The affine (3x4) that places the vertices in the world, when it isn't
    # the transform: the view weapon's, whose world positions are its
    # vertices (view_weapon_pose).
    placement: np.ndarray | None = None

    def world_placement(self) -> np.ndarray:
        """The affine (3x4) that places the pose's vertices in the world."""
        if self.placement is not None:
            return self.placement
        return np.asarray(self.transform, dtype=np.float64)


# A surface record's rows (world.comp's SURFACE_VECTORS): the normal and
# radiance, two texture gradients, the base, emissive and normal map slots,
# the specular settings (SPECULAR_ROW), the vertex normals (NORMAL_ROW) and
# the vertex tangents (TANGENT_ROW, the last). The stock shader's records
# leave out the specular row.
SURFACE_ROWS = 9
SPECULAR_ROW = 6
NORMAL_ROW = 7
TANGENT_ROW = 8


def stock_rows(surfaces: np.ndarray) -> np.ndarray:
    """Full surface records (n, SURFACE_ROWS, 4) without the specular row,
    as the stock shader reads them."""
    return np.ascontiguousarray(np.delete(surfaces, SPECULAR_ROW, axis=1))


def octahedral(normals: np.ndarray) -> np.ndarray:
    """Unit normals (..., 3) packed as GLSL's packSnorm2x16 of their
    octahedral coordinates: one uint32 each, never 0 (world.comp reads 0 as
    no normal)."""
    n = normals / np.maximum(np.abs(normals).sum(axis=-1, keepdims=True), 1e-12)
    xy = n[..., :2].copy()
    below = n[..., 2] < 0.0
    folded = (1.0 - np.abs(xy[..., ::-1])) * np.where(xy >= 0.0, 1.0, -1.0)
    xy[below] = folded[below]
    packed = np.round(np.clip(xy, -1.0, 1.0) * 32767.0).astype(np.int16).view(np.uint16)
    words = packed[..., 0].astype(np.uint32) | (packed[..., 1].astype(np.uint32) << 16)
    # (0, 0) is the +z or -z pole's fold at the equator: one step off it
    return np.where(words == 0, np.uint32(1), words)


# the view weapon's instance mask and flag (world.comp's WEAPON_MASK and
# INSTANCE_WEAPON)
WEAPON_MASK = 0x08
# world.py's: Q2RTX's transparent surfaces, which only the camera's rays and
# the reflected or refracted rays see
TRANSPARENT_MASK = 0x04
# the player's own model (world.comp's VIEWER_MASK, Q2RTX's
# AS_FLAG_VIEWER_MODELS): seen by the world's shadow and bounce rays and by
# reflections, never by the camera's rays
VIEWER_MASK = 0x20
INSTANCE_WEAPON = 1
# A translucent brush entity's instance (world.comp's INSTANCE_TRANSLUCENT):
# its alpha, in 255ths, is in the flags' second byte (translucent_flags)
INSTANCE_TRANSLUCENT = 2


def translucent_flags(alpha: float) -> int:
    """The instance flags of an entity drawn with alpha (Q2RTX's
    alpha_and_frame, which holds it as a half float)."""
    return INSTANCE_TRANSLUCENT | round(min(1.0, max(0.0, alpha)) * 255) << 8


# A model's colour shell, in its instance flags' third byte (world.comp's
# SHELL_* and shell_emission, Q2RTX's constants.h)
SHELL_RED = 0x01
SHELL_GREEN = 0x02
SHELL_BLUE = 0x04
SHELL_HALF_DAM = 0x08
SHELL_DOUBLE = 0x10
SHELL_SHIFT = 16
_SHELL_FLAGS = (
    (RF_SHELL_RED, SHELL_RED),
    (RF_SHELL_GREEN, SHELL_GREEN),
    (RF_SHELL_BLUE, SHELL_BLUE),
    (RF_SHELL_HALF_DAM, SHELL_HALF_DAM),
    (RF_SHELL_DOUBLE, SHELL_DOUBLE),
)


def shell_bits(flags: int, ir_goggles: bool) -> int:
    """An entity's shell, as Q2RTX's compute_mesh_material_flags gives it:
    under the IR goggles a warm (RF_IR_VISIBLE) one glows red whatever its
    shell, else its RF_SHELL_* flags."""
    if ir_goggles and flags & RF_IR_VISIBLE:
        return SHELL_RED
    return sum(bit for flag, bit in _SHELL_FLAGS if flags & flag)


def pose_flags(pose: AliasShadow) -> int:
    """A pose's instance flags: the weapon's, its alpha and its shell."""
    flags = INSTANCE_WEAPON if pose.weapon else 0
    if pose.alpha < 1.0:
        flags |= translucent_flags(pose.alpha)
    return flags | pose.shell << SHELL_SHIFT
IDENTITY_TRANSFORM = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
# Q2RTX's cl_gunscale default: the view weapon is shrunk about its origin so
# that it stays out of walls in the traced scene. The origin is the eye before
# the client's 1/16 unit nudge of vieworg, so the shrinking shows: the gun
# turns a little against the unscaled one.
VIEW_WEAPON_SCALE = 0.25


def view_weapon_pose(pose: AliasShadow, refdef: RefDef, gun_fov: float, mirror: bool) -> None:
    """Pose the view weapon in the world as Q2RTX's create_viewweapon_matrix
    does: in view space its sideways and upward offsets are scaled so that it
    looks drawn with its own field of view (gun_fov, vertical, as r_gunfov;
    below zero, the view's), and mirrored for the left hand. As Q2RTX's
    CL_AddViewWeapon, the model is first shrunk by VIEW_WEAPON_SCALE about
    the entity's origin.

    The scaling isn't rigid, and the tracer's instances only turn and move,
    so the world positions go into the vertices, with no transform."""
    local = np.frombuffer(pose.vertices, "<f4").reshape(-1, 3)
    matrix = np.asarray(pose.transform, dtype=np.float64)
    points = local @ (matrix[:, :3].T * VIEW_WEAPON_SCALE) + matrix[:, 3]
    forward, right, up = np.zeros(3), np.zeros(3), np.zeros(3)
    angle_vectors(refdef.viewangles, forward, right, up)
    origin = np.asarray(refdef.vieworg, dtype=np.float64)
    tan_y = math.tan(math.radians(refdef.fov_y if gun_fov < 0 else gun_fov) * 0.5)
    tan_x = tan_y * refdef.width / refdef.height
    scale_x = math.tan(math.radians(refdef.fov_x) * 0.5) / tan_x
    scale_y = math.tan(math.radians(refdef.fov_y) * 0.5) / tan_y
    if mirror:
        scale_x = -scale_x
    relative = points - origin
    # the view-space scaling, as a matrix on the vectors from the eye
    view_scale = (np.outer(forward, forward) + scale_x * np.outer(right, right)
                  + scale_y * np.outer(up, up))
    points = origin + relative @ view_scale.T
    # the whole of it as one affine on the model's vertices, for the motion
    # vectors
    linear = view_scale @ matrix[:, :3] * VIEW_WEAPON_SCALE
    pose.placement = np.column_stack((linear, view_scale @ (matrix[:, 3] - origin) + origin))
    pose.vertices = points.astype("<f4").tobytes()
    if pose.normals is not None:
        # normals go through the inverse transpose of the view-space scaling
        normals = pose.normals @ matrix[:, :3].T
        normals = (np.outer(normals @ forward, forward)
                   + np.outer(normals @ right / scale_x, right)
                   + np.outer(normals @ up / scale_y, up))
        length = np.linalg.norm(normals, axis=-1, keepdims=True)
        pose.normals = (normals / np.maximum(length, 1e-6)).astype(np.float32)
    pose.transform = [row[:] for row in IDENTITY_TRANSFORM]
    pose.weapon = True
    pose.mirrored = mirror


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


def corner_vertices(mesh: TracedMesh) -> np.ndarray:
    """Each corner's vertex, (num_tris, 3): Q2RTX's, one per position and
    skin coordinate pair (MOD_LoadMD2_RTX's remap; an MD3's vertices are
    already so)."""
    if mesh.corner_vertices is None:
        keys = np.empty((mesh.indices.size, 3), dtype=np.float64)
        keys[:, 0] = mesh.indices.reshape(-1)
        keys[:, 1:] = mesh.texcoords.reshape(-1, 2)
        _, inverse = np.unique(keys, axis=0, return_inverse=True)
        mesh.corner_vertices = inverse.reshape(mesh.indices.shape)
    return mesh.corner_vertices


def vertex_tangents(
    mesh: TracedMesh, points: np.ndarray, normals: np.ndarray,
) -> tuple[np.ndarray, float]:
    """Each corner's vertex tangent, (num_tris, 3, 3), and the mesh's
    handedness, as model_tangents gives them for each vertex."""
    tangents, handedness = model_tangents(mesh, points, normals)
    return tangents[corner_vertices(mesh)], handedness


def model_tangents(
    mesh: TracedMesh, points: np.ndarray, normals: np.ndarray,
) -> tuple[np.ndarray, float]:
    """Each vertex's tangent (corner_vertices numbers them), and the mesh's
    handedness (1, or -1 when the skin is mirrored), as Q2RTX's
    compute_missing_model_tangents makes them for the pose's corner points
    and normals.

    A triangle's tangent is its position's derivative along the skin's s,
    made unit; each vertex sums its triangles' and is made unit again. A
    triangle whose skin coordinates have no area adds nothing. The
    handedness is the first such triangle's: whether its normal (its first
    corner's), crossed with its tangent, points along its t derivative."""
    uv = mesh.texcoords.astype(np.float64)
    p = points.astype(np.float64)
    dp0, dp1 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    dt0, dt1 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    inv_r = dt0[:, 0] * dt1[:, 1] - dt1[:, 0] * dt0[:, 1]
    mapped = inv_r != 0.0
    r = np.where(mapped, 1.0 / np.where(mapped, inv_r, 1.0), 0.0)[:, None]
    tangent = (dt1[:, 1, None] * dp0 - dt0[:, 1, None] * dp1) * r
    tangent = _unit(tangent) * mapped[:, None]

    vertices = corner_vertices(mesh)
    count = int(vertices.max()) + 1 if vertices.size else 0
    summed = np.zeros((count, 3))
    for axis in range(3):
        summed[:, axis] = np.bincount(vertices.reshape(-1), np.repeat(tangent[:, axis], 3),
                                      minlength=count)

    handedness = 1.0
    first = np.flatnonzero(mapped)
    if first.size:
        bitangent = (dt0[:, 0, None] * dp1 - dt1[:, 0, None] * dp0) * r
        side = np.einsum("ij,ij->i", cross(normals[:, 0], tangent), _unit(bitangent))
        decided = np.flatnonzero(mapped & (side != 0.0))
        if decided.size and side[decided[0]] < 0.0:
            handedness = -1.0
    return _unit(summed).astype(np.float32), handedness


def _unit(vectors: np.ndarray) -> np.ndarray:
    """Vectors made unit, as Quake II's VectorNormalize: zero stays zero."""
    # np.linalg.norm's sums, without its checks
    length = np.sqrt(np.add.reduce(vectors * vectors, axis=-1, keepdims=True))
    return np.asarray(np.divide(vectors, length, out=np.zeros_like(vectors), where=length > 0.0))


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
    normal = cross(a, b)
    squared_area = np.einsum("ij,ij->i", normal, normal)
    # A collapsed triangle has no hit, but still needs a record for its primitive index.
    divisor = np.where(squared_area > 0.0, squared_area, 1.0)[:, None]
    dual_a = cross(b, normal) / divisor
    dual_b = cross(normal, a) / divisor
    gradient = ((uv[:, 1] - uv[:, 0])[:, :, None] * dual_a[:, None, :]
                + (uv[:, 2] - uv[:, 0])[:, :, None] * dual_b[:, None, :])
    surfaces = np.empty((len(uv), SURFACE_ROWS, 4), dtype="<f4")
    surfaces[:, 0, :3] = normal / np.sqrt(divisor)
    radiance = pose.radiance
    if radiance is None:
        radiance = texture.material.emissive_factor if texture.emissive[1] else 0.0
    # a transparent surface keeps its code, negated, where others keep their
    # radiance (as the world's)
    surfaces[:, 0, 3] = -pose.transparency if pose.transparency else radiance
    surfaces[:, 1:3, :3] = gradient
    surfaces[:, 1:3, 3] = uv[:, 0] - np.einsum("ijk,ik->ij", gradient, points[:, 0])
    # the skin's rows, the same on every triangle, and no normals or
    # tangents until they are filled in below
    surfaces[:, 3:] = _skin_rows(texture)
    # the normals and tangents are packed once a vertex, then spread to the
    # corners: a model has several corners to a vertex
    if pose.normals is not None:
        surfaces[:, NORMAL_ROW, :3].view("<u4")[:] = (
            octahedral(pose.normals)[pose.mesh.indices])
    if texture.normal[1]:
        # Q2RTX's model tangents, for the normal map; the flat normals stand
        # in for the vertex normals of an MD2 that has none
        if pose.normals is not None:
            corner_normals = pose.normals[pose.mesh.indices]
        else:
            corner_normals = np.repeat(surfaces[:, None, 0, :3], 3, axis=1)
        tangents, handedness = model_tangents(pose.mesh, points, corner_normals)
        words = octahedral(tangents)
        # A vertex whose triangles all have collapsed skin coordinates has no
        # tangent: 0, which world.comp reads as Q2RTX's zero tangent
        words[~np.any(tangents, axis=-1)] = 0
        surfaces[:, TANGENT_ROW, :3].view("<u4")[:] = words[corner_vertices(pose.mesh)]
        surfaces[:, TANGENT_ROW, 3] = handedness
    if stride < SURFACE_ROWS:
        surfaces = stock_rows(surfaces)
    return surfaces.tobytes()


def _skin_rows(texture: AliasTexture) -> np.ndarray:
    """A surface record's rows from the base texture's on (3 to the end):
    the skin's atlas slots and its material's factors, and zero vertex
    normals and tangents."""
    material = texture.material
    rows = np.zeros((SURFACE_ROWS - 3, 4), dtype="<f4")
    rows[0, :3].view("<u4")[:] = texture.base
    rows[0, 3] = material.base_factor
    rows[1, :3].view("<u4")[:] = texture.emissive
    rows[2, :3].view("<u4")[:] = texture.normal
    rows[2, 3] = material.bump_scale
    # Q2RTX's get_material: every surface has a dielectric highlight.
    rows[SPECULAR_ROW - 3] = (material.specular_factor, material.metalness_factor,
                              material.roughness_override, material.mirror)
    return rows


def cross(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """np.cross of (..., 3) vectors, the same sums in the same order, without
    its axis handling, which costs more than the sums on a model's few
    hundred triangles (it runs for every animated model every frame)."""
    a0, a1, a2 = a[..., 0], a[..., 1], a[..., 2]
    b0, b1, b2 = b[..., 0], b[..., 1], b[..., 2]
    out = np.empty(np.broadcast_shapes(a.shape, b.shape), dtype=np.result_type(a, b))
    np.subtract(a1 * b2, a2 * b1, out=out[..., 0])
    np.subtract(a2 * b0, a0 * b2, out=out[..., 1])
    np.subtract(a0 * b1, a1 * b0, out=out[..., 2])
    return out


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
    normals = None
    indices = current.verts[:, 3]
    # Q2RTX's MD2 normals, unless they are all the same (then flat)
    if len(indices) and np.any(indices != indices[0]):
        normals = _lerp_normals(VERTEX_NORMALS[indices % len(VERTEX_NORMALS)],
                                VERTEX_NORMALS[previous.verts[:, 3] % len(VERTEX_NORMALS)],
                                0.0 if _fixed_pose(entity) else entity.backlerp)
    return AliasShadow(alias_mesh(model), positions.astype("<f4", copy=False).tobytes(),
                       _model_transform(entity), num_frames=model.num_frames, normals=normals)


def _lerp_normals(current: np.ndarray, previous: np.ndarray, backlerp: float) -> np.ndarray:
    """The frames' normals blended as the positions are, and made unit again."""
    blended = current if backlerp == 0.0 else current * (1.0 - backlerp) + previous * backlerp
    length = np.linalg.norm(blended, axis=-1, keepdims=True)
    return (blended / np.maximum(length, 1e-6)).astype(np.float32)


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
        normals = _lerp_normals(part.normals[frame], part.normals[oldframe],
                                0.0 if _fixed_pose(entity) else entity.backlerp)
        shadows.append(AliasShadow(part_mesh(part), positions.astype("<f4").tobytes(),
                                   transform, num_frames=model.num_frames, normals=normals))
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
    surface_radiance: float | None = None
    surface_records: bytes = b""

    def update(self, device: ComputeDevice, vertices: bytes) -> None:
        """Replace vertex positions and schedule an in-place refit."""
        with self.buffer.mapped() as mapped:
            mapped[: len(vertices)] = vertices
        self.vertices = vertices
        self.surface_texture = None
        self.surface_radiance = None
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
        return instance_data(device, TriangleInstance(
            self.address, surface, pose.transform, instance_mask(pose, surface),
            pose_flags(pose), alias_facing(pose)))


def instance_mask(pose: AliasShadow, surface: int) -> int:
    """Which rays see a pose's instance (surface: its records' offset)."""
    traced = surface != SHADOW_ONLY_INSTANCE
    if pose.weapon:
        return WEAPON_MASK if traced else 0
    if pose.viewer:
        return VIEWER_MASK
    if pose.transparency or pose.alpha < 1.0:
        # seen, reflected and refracted, but casting no shadow (Q2RTX's
        # AS_FLAG_TRANSPARENT); a model the raster draws keeps its glass
        # there too
        return TRANSPARENT_MASK if traced and pose.primary else 0
    return 0x03 if traced and pose.primary else 0x02


def alias_facing(pose: AliasShadow) -> InstanceFlags:
    """How a pose's triangles face the tracer's culling rays. Q2RTX turns
    every MD2's and MD3's triangles round as it loads them (models.c), and
    the port keeps the files' order, so the instance takes anticlockwise for
    the front instead; the left hand's mirrored weapon is turned round once
    more. Q2RTX sees the player's own model and the explosions from both
    sides (path_tracer.c's AS_FLAG_VIEWER_MODELS instance, and its effects
    rays, which cull nothing)."""
    if pose.viewer or pose.radiance is not None:
        return InstanceFlags.CULL_DISABLE
    if pose.mirrored:
        return InstanceFlags(0)
    return InstanceFlags.FRONT_COUNTERCLOCKWISE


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
