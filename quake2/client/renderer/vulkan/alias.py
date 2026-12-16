"""Prepare ray geometry and skin coordinates from the same MD2 and MD3 poses
used by the raster drawing."""

import math
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any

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
from quake2.client.renderer.vulkan.buffer import (
    SHADER_DEVICE_ADDRESS_USAGE,
    Buffer,
    allocate_buffer,
)
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.renderer.vulkan.effects import EFFECTS_MASK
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
class MeshFrames:
    """A mesh's animation frames, as alias_animate.comp blends them on the
    GPU (Q2RTX keeps them in its model vertex buffers): each frame's points,
    which a pose takes to its positions (PoseBlend); its vertices' unit
    normals, or None for flat ones (an MD2 whose normals are all the same,
    as Q2RTX's); and its tangents, one a corner vertex (corner_vertices),
    with the mesh's handedness (1, or -1 for a mirrored skin)."""

    points: np.ndarray  # (frames, vertices, 3) float32
    normals: np.ndarray | None  # (frames, vertices, 3) float32
    tangents: np.ndarray  # (frames, corner vertices, 3) float32
    handedness: float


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
    # its animation frames (made on first use: alias_frames, part_frames)
    frames: MeshFrames | None = None


@dataclass(slots=True)
class PoseBlend:
    """Where a pose is between its mesh's frames, as GL3's frame_lerp puts
    it: a point is move + its oldframe point * back + its frame point *
    front. Its normals and tangents are the two frames' blended by
    normal_lerp (the entity's backlerp; 0 for one frame) and made unit."""

    frame: int = 0
    oldframe: int = 0
    move: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float32))
    front: np.ndarray = field(default_factory=lambda: np.ones(3, dtype=np.float32))
    back: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float32))
    normal_lerp: float = 0.0

    def key(self) -> tuple[int, int, bytes, float]:
        """What the blended pose depends on, to compare and share poses by."""
        numbers = np.concatenate((self.move, self.front, self.back)).astype("<f4")
        return self.frame, self.oldframe, numbers.tobytes(), self.normal_lerp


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
    """A model pose with GL3's orientation and a compact triangle topology:
    its mesh (whose frames it blends), where it is between them, and the
    transform that places it."""

    mesh: TracedMesh
    blend: PoseBlend
    transform: list[list[float]]
    skin: str = ""
    entity_id: int = 0
    primary: bool = False
    # An explosion or flash model (explosions.py): its emission's strength,
    # in place of the skin's emissive strength. Traced as Q2RTX's explosion
    # any-hit, seen by the effects rays only.
    radiance: float | None = None
    # an explosion model's (not the flash's): Q2RTX's MATERIAL_KIND_EXPLOSION,
    # whose colour mixes into the fire's
    fire: bool = False
    # How many animation frames the model has. Q2RTX refuses to extract light
    # polygons from multi-frame or skinned models (models.c), so the tracer
    # uses this to decide whether a model can light anything.
    num_frames: int = 1
    # The view weapon (Q2RTX's AS_FLAG_VIEWER_WEAPON): seen by the camera
    # and by its own shadow and bounce rays only.
    weapon: bool = False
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
    # The affine (3x4) that places the blended points in the world, when it
    # isn't the transform: the view weapon's, whose world positions are its
    # vertices, under an identity transform (view_weapon_pose).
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
# An explosion or flash model's instance (world.comp's INSTANCE_EXPLOSION),
# under EFFECTS_MASK, and an explosion model's fire (INSTANCE_FIRE). Only
# models have them, never the sky's shadow-only instances, whose flags use
# the same bits.
INSTANCE_EXPLOSION = 4
INSTANCE_FIRE = 8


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
    if pose.radiance is not None:
        flags |= INSTANCE_EXPLOSION | (INSTANCE_FIRE if pose.fire else 0)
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
    so the whole of it is the pose's placement, which alias_animate.comp
    puts into the vertices, under an identity transform."""
    matrix = np.asarray(pose.transform, dtype=np.float64)
    forward, right, up = np.zeros(3), np.zeros(3), np.zeros(3)
    angle_vectors(refdef.viewangles, forward, right, up)
    origin = np.asarray(refdef.vieworg, dtype=np.float64)
    tan_y = math.tan(math.radians(refdef.fov_y if gun_fov < 0 else gun_fov) * 0.5)
    tan_x = tan_y * refdef.width / refdef.height
    scale_x = math.tan(math.radians(refdef.fov_x) * 0.5) / tan_x
    scale_y = math.tan(math.radians(refdef.fov_y) * 0.5) / tan_y
    if mirror:
        scale_x = -scale_x
    # the view-space scaling, as a matrix on the vectors from the eye
    view_scale = (np.outer(forward, forward) + scale_x * np.outer(right, right)
                  + scale_y * np.outer(up, up))
    linear = view_scale @ matrix[:, :3] * VIEW_WEAPON_SCALE
    pose.placement = np.column_stack((linear, view_scale @ (matrix[:, 3] - origin) + origin))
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
    """Each vertex's tangent (corner_vertices numbers them) in each frame,
    and the mesh's handedness (1, or -1 when the skin is mirrored), as
    Q2RTX's compute_missing_model_tangents makes them from the frames'
    corner points and normals: (..., num_tris, 3, 3) for any frames before
    the triangles, the tangents (..., vertices, 3) for the same frames.

    A triangle's tangent is its position's derivative along the skin's s,
    made unit; each vertex sums its triangles' and is made unit again. A
    triangle whose skin coordinates have no area adds nothing. The
    handedness is the first triangle's that decides it, frame by frame:
    whether its normal (its first corner's), crossed with its tangent,
    points along its t derivative."""
    leading = points.shape[:-3]
    triangles = len(mesh.indices)
    if not triangles:
        return np.zeros((*leading, 0, 3), dtype=np.float32), 1.0
    p = points.astype(np.float64).reshape(-1, triangles, 3, 3)
    n = np.broadcast_to(normals, points.shape).reshape(p.shape)
    frames = len(p)
    uv = mesh.texcoords.astype(np.float64)
    dp0, dp1 = p[:, :, 1] - p[:, :, 0], p[:, :, 2] - p[:, :, 0]
    dt0, dt1 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    inv_r = dt0[:, 0] * dt1[:, 1] - dt1[:, 0] * dt0[:, 1]
    mapped = inv_r != 0.0
    r = np.where(mapped, 1.0 / np.where(mapped, inv_r, 1.0), 0.0)[:, None]
    tangent = (dt1[:, 1, None] * dp0 - dt0[:, 1, None] * dp1) * r
    tangent = _unit(tangent) * mapped[:, None]

    vertices = corner_vertices(mesh)
    count = int(vertices.max()) + 1 if vertices.size else 0
    # each frame's vertices numbered after the last frame's
    ids = (vertices.reshape(1, -1) + count * np.arange(frames)[:, None]).reshape(-1)
    summed = np.zeros((frames * count, 3))
    for axis in range(3):
        summed[:, axis] = np.bincount(ids, np.repeat(tangent[..., axis], 3, axis=1).reshape(-1),
                                      minlength=frames * count)

    handedness = 1.0
    if mapped.any():
        bitangent = (dt0[:, 0, None] * dp1 - dt1[:, 0, None] * dp0) * r
        side = np.einsum("...j,...j->...", cross(n[:, :, 0], tangent), _unit(bitangent))
        decided = np.flatnonzero(mapped & (side != 0.0))
        if decided.size and side.reshape(-1)[decided[0]] < 0.0:
            handedness = -1.0
    tangents = _unit(summed).astype(np.float32).reshape(*leading, count, 3)
    return tangents, handedness


def _unit(vectors: np.ndarray) -> np.ndarray:
    """Vectors made unit, as Quake II's VectorNormalize: zero stays zero."""
    # np.linalg.norm's sums, without its checks
    length = np.sqrt(np.add.reduce(vectors * vectors, axis=-1, keepdims=True))
    return np.asarray(np.divide(vectors, length, out=np.zeros_like(vectors), where=length > 0.0))


def mesh_frames(
    mesh: TracedMesh, points: np.ndarray, positions: np.ndarray, normals: np.ndarray | None,
) -> MeshFrames:
    """A mesh's frames from each frame's points (frames, vertices, 3), the
    positions they stand for (the points scaled and moved by the frame's
    own scale and translate, which the tangents are made from) and its
    normals (None: flat)."""
    corners = positions[:, mesh.indices]
    if normals is None:
        flat = _unit(cross(corners[:, :, 1] - corners[:, :, 0],
                           corners[:, :, 2] - corners[:, :, 0]))
        corner_normals = np.repeat(flat[:, :, None], 3, axis=2)
    else:
        corner_normals = normals[:, mesh.indices]
    tangents, handedness = model_tangents(mesh, corners, corner_normals)
    return MeshFrames(np.ascontiguousarray(points, dtype=np.float32),
                      None if normals is None else np.ascontiguousarray(normals, np.float32),
                      tangents, handedness)


def _frame_placement(frames: Sequence[Any]) -> tuple[np.ndarray, np.ndarray]:
    """The frames' scales and translations, (frames, 1, 3) each."""
    scale = np.array([frame.scale for frame in frames], dtype=np.float32)[:, None]
    translate = np.array([frame.translate for frame in frames], dtype=np.float32)[:, None]
    return scale, translate


def alias_frames(model: AliasModel) -> TracedMesh:
    """The MD2's mesh with its frames (made once): the points are the
    files' bytes. Its normals are flat when all its first frame's are the
    same, as Q2RTX's MOD_LoadMD2_RTX decides (players' w_ models)."""
    mesh = alias_mesh(model)
    if mesh.frames is None:
        verts = np.stack([frame.verts for frame in model.frames])
        points = verts[..., :3].astype(np.float32)
        scale, translate = _frame_placement(model.frames)
        normal_indices = verts[..., 3]
        first = normal_indices[0][mesh.indices]
        normals = None
        if first.size and np.any(first != first.flat[0]):
            normals = VERTEX_NORMALS[normal_indices % len(VERTEX_NORMALS)]
        mesh.frames = mesh_frames(mesh, points, points * scale + translate, normals)
    return mesh


def part_frames(model: MeshModel, part: MeshPart) -> TracedMesh:
    """An MD3 mesh with its frames (made once)."""
    mesh = part_mesh(part)
    if mesh.frames is None:
        points = np.asarray(part.points, dtype=np.float32)
        scale, translate = _frame_placement(model.frames)
        mesh.frames = mesh_frames(mesh, points, points * scale + translate,
                                  np.asarray(part.normals, dtype=np.float32))
    return mesh


def still_pose(
    mesh: TracedMesh, positions: np.ndarray, transform: list[list[float]],
    normals: np.ndarray | None = None,
) -> AliasShadow:
    """A pose of a mesh made of one frame, at these positions (vertices, 3)
    with these unit normals (None: flat)."""
    points = np.asarray(positions, dtype=np.float32)[None]
    mesh.frames = mesh_frames(mesh, points, points,
                              None if normals is None else np.asarray(normals, np.float32)[None])
    return AliasShadow(mesh, PoseBlend(), transform)


def _frames(pose: AliasShadow) -> MeshFrames:
    frames = pose.mesh.frames
    assert frames is not None, "a pose's mesh has its frames"
    return frames


def _blend_unit(current: np.ndarray, previous: np.ndarray, weight: float) -> np.ndarray:
    """Two frames' unit vectors blended (weight on the previous) and made
    unit again, as alias_animate.comp's."""
    blended = current if weight == 0.0 else current * (1.0 - weight) + previous * weight
    return np.asarray(blended, dtype=np.float32)


def pose_points(pose: AliasShadow) -> np.ndarray:
    """The pose's vertices (vertices, 3) float32 as its acceleration
    structure holds them: blended (GL3's lerp_vertices), and placed in the
    world when the pose has its own placement. alias_animate.comp computes
    them on the GPU; this is the same on the CPU."""
    frames, blend = _frames(pose), pose.blend
    points = (blend.move + frames.points[blend.oldframe] * blend.back
              + frames.points[blend.frame] * blend.front)
    if pose.placement is not None:
        points = points @ pose.placement[:, :3].T + pose.placement[:, 3]
    return np.asarray(points, dtype=np.float32)


def normal_matrix(placement: np.ndarray) -> np.ndarray:
    """What turns a placed model's normals: its linear part's inverse
    transpose (3, 3)."""
    return np.asarray(np.linalg.inv(placement[:, :3]).T)


def pose_normals(pose: AliasShadow) -> np.ndarray | None:
    """The pose's unit vertex normals (vertices, 3), or None for flat ones."""
    frames, blend = _frames(pose), pose.blend
    if frames.normals is None:
        return None
    normals = _blend_unit(frames.normals[blend.frame], frames.normals[blend.oldframe],
                          blend.normal_lerp)
    if pose.placement is not None:
        normals = normals @ normal_matrix(pose.placement).T
    length = np.linalg.norm(normals, axis=-1, keepdims=True)
    return np.asarray(normals / np.maximum(length, 1e-6), dtype=np.float32)


def pose_tangents(pose: AliasShadow) -> np.ndarray:
    """The pose's unit tangents, one a corner vertex (corner vertices, 3):
    the frames' blended, as Q2RTX's instance_geometry.comp blends them,
    not made again from the blended pose."""
    frames, blend = _frames(pose), pose.blend
    tangents = _blend_unit(frames.tangents[blend.frame], frames.tangents[blend.oldframe],
                           blend.normal_lerp)
    if pose.placement is not None:
        tangents = tangents @ pose.placement[:, :3].T
    return np.asarray(_unit(tangents), dtype=np.float32)


# below this sine between its sides a model triangle is collapsed
# (alias_animate.comp's COLLAPSED_SINE)
COLLAPSED_SINE = 1e-5


def alias_surfaces(
    pose: AliasShadow, texture: AliasTexture, stride: int,
) -> bytes:
    """The pose's surface records, as alias_animate.comp writes them: each
    triangle's normal, its skin's gradients in the pose's space (from its
    corners, seams and all), the skin's base, emissive and normal atlas
    slots and material factors, and its corners' normals and tangents.
    The CPU's reference of the shader's."""
    points = pose_points(pose)[pose.mesh.indices]
    uv = pose.mesh.texcoords
    a = points[:, 1] - points[:, 0]
    b = points[:, 2] - points[:, 0]
    normal = cross(a, b)
    squared_area = np.einsum("ij,ij->i", normal, normal)
    # A collapsed triangle has no hit, but still needs a record for its
    # primitive index. Its sides are as good as in line when the sine
    # between them is below COLLAPSED_SINE: the shader's rounding (fused
    # multiply-adds) leaves exactly collinear points a sliver of area.
    lengths = np.einsum("ij,ij->i", a, a) * np.einsum("ij,ij->i", b, b)
    collapsed = squared_area <= COLLAPSED_SINE**2 * lengths
    normal[collapsed] = 0.0
    divisor = np.where(collapsed, 1.0, squared_area)[:, None]
    dual_a = cross(b, normal) / divisor
    dual_b = cross(normal, a) / divisor
    gradient = ((uv[:, 1] - uv[:, 0])[:, :, None] * dual_a[:, None, :]
                + (uv[:, 2] - uv[:, 0])[:, :, None] * dual_b[:, None, :])
    surfaces = np.empty((len(uv), SURFACE_ROWS, 4), dtype="<f4")
    surfaces[:, 0, :3] = normal / np.sqrt(divisor)
    surfaces[:, 0, 3] = surface_radiance(pose, texture)
    surfaces[:, 1:3, :3] = gradient
    surfaces[:, 1:3, 3] = uv[:, 0] - np.einsum("ijk,ik->ij", gradient, points[:, 0])
    # the skin's rows, the same on every triangle, and no normals or
    # tangents until they are filled in below
    surfaces[:, 3:] = _skin_rows(texture)
    normals = pose_normals(pose)
    if normals is not None:
        surfaces[:, NORMAL_ROW, :3].view("<u4")[:] = octahedral(normals)[pose.mesh.indices]
    if texture.normal[1]:
        # Q2RTX's model tangents, for the normal map
        tangents = pose_tangents(pose)
        words = octahedral(tangents)
        # A vertex whose triangles all have collapsed skin coordinates has no
        # tangent: 0, which world.comp reads as Q2RTX's zero tangent
        words[~np.any(tangents, axis=-1)] = 0
        surfaces[:, TANGENT_ROW, :3].view("<u4")[:] = words[corner_vertices(pose.mesh)]
        surfaces[:, TANGENT_ROW, 3] = _frames(pose).handedness
    if stride < SURFACE_ROWS:
        surfaces = stock_rows(surfaces)
    return surfaces.tobytes()


def surface_radiance(pose: AliasShadow, texture: AliasTexture) -> float:
    """A surface record's first row's last word: a transparent surface's
    code, negated, where others keep their radiance (as the world's): the
    pose's own (an explosion's), else the skin's emissive strength."""
    if pose.transparency:
        return float(-pose.transparency)
    if pose.radiance is not None:
        return pose.radiance
    return texture.material.emissive_factor if texture.emissive[1] else 0.0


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


def pose_blend(entity: Entity, num_frames: int, frames: Sequence[Any]) -> PoseBlend:
    """Where the entity's model is between its frames (a bad frame shows
    the first, as GL3's). One frame shows as itself: a fixed pose doesn't
    refit just because the interpolation fraction changes."""
    frame, oldframe = _valid_frames(entity, num_frames)
    current, previous = frames[frame], frames[oldframe]
    if _fixed_pose(entity):
        return PoseBlend(frame, frame, np.asarray(current.translate, dtype=np.float32),
                         np.asarray(current.scale, dtype=np.float32))
    move, front, back = mesh.frame_lerp(entity, current, previous, entity.backlerp)
    return PoseBlend(frame, oldframe, move, front, back, float(entity.backlerp))


def alias_shadow(entity: Entity, model: AliasModel) -> AliasShadow:
    """The MD2's pose, without any color-shell extrusion."""
    return AliasShadow(alias_frames(model), pose_blend(entity, model.num_frames, model.frames),
                       _model_transform(entity), num_frames=model.num_frames)


def part_shadows(entity: Entity, model: MeshModel) -> list[AliasShadow]:
    """An MD3's meshes, each posed as alias_shadow poses an MD2."""
    blend = pose_blend(entity, model.num_frames, model.frames)
    transform = _model_transform(entity)
    return [AliasShadow(part_frames(model, part), blend, [row[:] for row in transform],
                        num_frames=model.num_frames)
            for part in model.parts]


@dataclass(slots=True)
class AliasGeometry:
    """Reusable GPU geometry for one visible model slot: its vertices, which
    alias_animate.comp writes (at vertex_address), and its acceleration
    structure."""

    mesh: TracedMesh
    resources: ExitStack
    buffer: Buffer
    build: AccelerationBuild
    address: int
    vertex_address: int

    def refit(self, device: ComputeDevice) -> None:
        """Take another pose of the same mesh: the shader writes its vertices,
        then the structure is refitted in place."""
        self.build.info.mode = device.vk.VK_BUILD_ACCELERATION_STRUCTURE_MODE_UPDATE_KHR
        self.build.info.srcAccelerationStructure = self.build.handle

    def instance(
        self, device: ComputeDevice, pose: AliasShadow, surface: int = SHADOW_ONLY_INSTANCE,
    ) -> bytes:
        return instance_data(device, TriangleInstance(
            self.address, surface, pose.transform, instance_mask(pose, surface),
            pose_flags(pose), alias_facing(pose)))


def instance_mask(pose: AliasShadow, surface: int) -> int:
    """Which rays see a pose's instance (surface: its records' offset)."""
    traced = surface != SHADOW_ONLY_INSTANCE
    if pose.radiance is not None:
        # Q2RTX's explosions are in its effects TLAS: they cast no shadow
        # and hide nothing, the effects rays pass through them
        return EFFECTS_MASK if traced and pose.primary else 0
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
    """Allocate GPU buffers for a model with drawable triangles; its
    vertices are left for alias_animate.comp to write."""
    indices = pose.mesh.indices
    if not len(indices):
        return None
    vertex_count = _frames(pose).points.shape[1]
    with ExitStack() as resources:
        buffer, build = prepare_triangle_buffer(
            device,
            resources,
            bytes(12 * vertex_count),
            indices.tobytes(),
            allow_update=True,
        )
        address = acceleration_address(device, build.handle)
        return AliasGeometry(pose.mesh, resources.pop_all(), buffer, build, address,
                             buffer.address())


# alias_animate.comp's animation records (its Record): one a pose that has
# work, ANIMATION_RECORD_ROWS rows of four words. NO_TARGET leaves a part of
# the work out (no vertices, surfaces or corners to write; no normals).
ANIMATION_RECORD_ROWS = 24
NO_TARGET = 0xFFFFFFFF
# the record's flags: the pose has its own placement; its skin a normal map
ANIMATE_PLACED = 1
ANIMATE_NORMAL_MAP = 2


@dataclass(slots=True)
class MeshBuffer:
    """A mesh's frames on the GPU (frame_data's), read by their address."""

    resources: ExitStack
    address: int
    layout: "FrameLayout"


@dataclass(slots=True)
class FrameLayout:
    """Where a mesh's frame data lie, in words: the points first (each
    frame's vertices), then the normals (NO_TARGET: flat), the tangents
    (each frame's corner vertices), the triangles' vertex indices, their
    corners' vertices and their skin coordinates."""

    vertices: int
    corner_vertices: int
    triangles: int
    normals: int
    tangents: int
    indices: int
    corners: int
    texcoords: int


def frame_data(mesh: TracedMesh) -> tuple[bytes, FrameLayout]:
    """A mesh's frames packed for alias_animate.comp, and where each part is."""
    frames = mesh.frames
    assert frames is not None, "a mesh's frames are made before they are packed"
    parts: list[np.ndarray] = [frames.points]
    if frames.normals is not None:
        parts.append(frames.normals)
    parts += [frames.tangents, mesh.indices.astype("<u4"),
              corner_vertices(mesh).astype("<u4"), mesh.texcoords]
    starts = np.cumsum([0] + [part.size for part in parts])
    normals = NO_TARGET
    if frames.normals is not None:
        normals = int(starts[1])
    first = 2 if frames.normals is not None else 1
    tangents, indices, corners, texcoords = (int(start) for start in starts[first:first + 4])
    layout = FrameLayout(frames.points.shape[1], frames.tangents.shape[1], len(mesh.indices),
                         normals, tangents, indices, corners, texcoords)
    data = b"".join(np.ascontiguousarray(part).astype(
        "<u4" if part.dtype.kind == "u" else "<f4", copy=False).tobytes() for part in parts)
    return data, layout


def animation_record(
    pose: AliasShadow, mesh: MeshBuffer, *,
    vertex_address: int = 0,
    surface_row: int = NO_TARGET,
    texture: AliasTexture | None = None,
    stride: int = SURFACE_ROWS,
    corner_word: int = NO_TARGET,
    previous: tuple[PoseBlend, np.ndarray] | None = None,
) -> np.ndarray:
    """A pose's record for alias_animate.comp, (ANIMATION_RECORD_ROWS, 4)
    words: write its vertices at vertex_address (0: none), its surface
    records from row surface_row of the world buffer with the texture's
    skin rows (stride rows each), and where its triangles' corners were in
    the last frame from word corner_word of the clusters buffer, from the
    previous blend and world placement."""
    layout, frames, blend = mesh.layout, _frames(pose), pose.blend
    record = np.zeros((ANIMATION_RECORD_ROWS, 4), dtype="<u4")
    floats = record.view("<f4")
    record[0] = (mesh.address & 0xFFFFFFFF, mesh.address >> 32, layout.vertices,
                 layout.triangles)
    record[1] = (layout.normals, layout.tangents, layout.indices, layout.corners)
    record[2] = (layout.texcoords, layout.corner_vertices, blend.frame, blend.oldframe)
    record[3] = (vertex_address & 0xFFFFFFFF, vertex_address >> 32, surface_row, corner_word)
    floats[4, :3], floats[4, 3] = blend.move, blend.normal_lerp
    floats[5, :3] = blend.front
    floats[6, :3], floats[6, 3] = blend.back, frames.handedness
    flags = 0
    placement = pose.placement
    if placement is not None:
        flags |= ANIMATE_PLACED
        floats[7:10] = placement
        floats[10:13, :3] = normal_matrix(placement)
    if texture is not None:
        floats[5, 3] = surface_radiance(pose, texture)
        floats[13:17] = _skin_rows(texture)[:4]
        if texture.normal[1]:
            flags |= ANIMATE_NORMAL_MAP
    record[17, 2:] = stride, flags
    if previous is not None:
        before, world = previous
        record[17, :2] = before.frame, before.oldframe
        floats[18, :3], floats[19, :3], floats[20, :3] = before.move, before.front, before.back
        floats[21:24] = world
    return record


def load_mesh_buffer(device: ComputeDevice, mesh: TracedMesh) -> MeshBuffer:
    """Upload a mesh's frames for alias_animate.comp."""
    data, layout = frame_data(mesh)
    with ExitStack() as resources:
        buffer = resources.enter_context(allocate_buffer(
            device, len(data),
            device.vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | SHADER_DEVICE_ADDRESS_USAGE,
            host_visible=True,
        ))
        with buffer.mapped() as mapped:
            mapped[:] = data
        return MeshBuffer(resources.pop_all(), buffer.address(), layout)
