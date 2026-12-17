"""Convert Quake II BSP world faces into indexed tracing geometry."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import IntEnum

import numpy as np

from q2data.bsp import Bsp, SurfaceFlags
from q2data.errors import FormatError
from quake2.client.renderer.vulkan.materials import (
    TRANSPARENT_KINDS,
    Material,
    MaterialKind,
    surface_kind,
)


class Transparency(IntEnum):
    """How the tracer passes through a translucent surface (world.comp's
    TRANSPARENCY_* codes). TRANS33 and TRANS66 are Q2RTX's TRANSPARENT kind
    with its alpha of 0.33 or 0.66 (bsp_mesh.c's create_poly)."""

    NONE = 0
    WATER = 1
    SLIME = 2
    GLASS = 3
    TRANS33 = 4
    TRANS66 = 5


# Added to a water or slime code: the surface flows (SURF_FLOWING), and so do
# its waves (water.glsl's MATERIAL_FLAG_FLOWING).
TRANSPARENCY_FLOWING = 8


def transparency(kind: MaterialKind, flags: int) -> int:
    """A resolved transparent kind's code, with the flowing flag."""
    match kind:
        case MaterialKind.WATER:
            code = Transparency.WATER
        case MaterialKind.SLIME:
            code = Transparency.SLIME
        case MaterialKind.GLASS:
            code = Transparency.GLASS
        case MaterialKind.TRANSPARENT:
            # Q2RTX tests TRANS33 first.
            code = Transparency.TRANS33 if flags & SurfaceFlags.TRANS33 else Transparency.TRANS66
        case _:
            return Transparency.NONE
    return code + (TRANSPARENCY_FLOWING if flags & SurfaceFlags.FLOWING else 0)


@dataclass(slots=True)
class WorldMesh:
    """Indexed positions and per-triangle attributes in build order."""

    positions: np.ndarray
    indices: np.ndarray
    normals: np.ndarray
    material_indices: np.ndarray
    light_styles: np.ndarray
    # each triangle's Transparency code (with TRANSPARENCY_FLOWING)
    transparency: np.ndarray = field(
        default_factory=lambda: np.zeros(0, dtype=np.uint8))
    # each triangle's face in the BSP (Q2RTX picks a monitor's camera by face)
    faces: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.intp))


def _texinfo_material(
    materials: Mapping[str, Material] | None, bsp: Bsp, texinfo: int
) -> Material:
    """A texinfo's Q2RTX material, or the REGULAR default Q2RTX gives a
    texture with no definition (MAT_Find always finds one)."""
    if materials is None:
        return Material()
    name = bsp.texinfo["texture"][texinfo].decode("latin-1")
    return materials.get(f"textures/{name}".lower(), Material())


def face_ring(bsp: Bsp, face_index: int) -> list[int]:
    """A face's vertex indices, in ring order.

    The edges' signs pick the vertex's side, and the ring runs around the face
    in the winding the BSP stored it with. That winding runs the other way from
    the face's normal: on a floor of q2dm1 the ring's cross product points down
    into the solid while the plane's normal points up into the room. Fanning the
    ring as it comes gives inside-out triangles, so callers that need an
    outward normal fan it the other way (``world_mesh`` and
    ``sky_lights.portal_lights`` both do, as Q2RTX's primitives are wound).
    """
    face = bsp.faces[face_index]
    start, size = int(face["first_edge"]), int(face["num_edges"])
    if start < 0 or size < 3 or start + size > len(bsp.surf_edges):
        raise FormatError(f"BSP face {face_index} has an invalid edge range")
    signed = bsp.surf_edges[start : start + size].astype(np.int64)
    edges = np.abs(signed)
    if np.any(edges >= len(bsp.edges)):
        raise FormatError(f"BSP face {face_index} references an invalid edge")
    return bsp.edges["v"][edges, (signed < 0).astype(np.intp)].tolist()


def without_collinear(ring: list[int], points: np.ndarray) -> list[int]:
    """The ring without the corners that sit on a straight edge, as Q2RTX's
    remove_collinear_edges drops them before fanning a face.

    Its walk is kept: the first corner always stays, a corner goes when it
    repeats the one before or when the edges either side of it turn by less
    than acos(0.999), and the next corner is tested against the one before
    the removed corner. The arithmetic is float32, as the C's is.
    """
    corners = list(ring)
    i = 1
    while i < len(corners):
        p0 = points[corners[i - 1]].astype(np.float32)
        p1 = points[corners[i % len(corners)]].astype(np.float32)
        p2 = points[corners[(i + 1) % len(corners)]].astype(np.float32)
        e1, e2 = p1 - p0, p2 - p1
        l1, l2 = np.float32(np.linalg.norm(e1)), np.float32(np.linalg.norm(e2))
        remove = l1 == 0 or (l2 > 0 and float(np.dot(e1 / l1, e2 / l2)) > 0.999)
        if remove:
            del corners[i]
        else:
            i += 1
    return corners


def surface_plane_z(ring: list[int], points: np.ndarray) -> float | None:
    """The z of the normal Q2RTX's get_surf_plane_equation gives a face: the
    ring's corner triple with the longest cross product, in the ring's own
    winding (into the solid). None for a face with no area."""
    longest = 0.0
    z: float | None = None
    for i in range(len(ring) - 1):
        v0, v1, v2 = (points[ring[(i + k) % len(ring)]].astype(np.float32) for k in range(3))
        normal = np.cross(v1 - v0, v2 - v1)
        length = float(np.linalg.norm(normal))
        if length > longest:
            longest, z = length, float(normal[2]) / length
    return z


def world_mesh(
    bsp: Bsp,
    model_index: int = 0,
    *,
    drop_nodraw: bool = False,
    materials: Mapping[str, Material] | None = None,
    transparent: bool = False,
) -> WorldMesh:
    """Fan triangulate the convex faces of one BSP model.

    Q2RTX traces the SURF_NODRAW surfaces by default; ``drop_nodraw``
    (its ``pt_enable_nodraw`` cvar) removes them, for maps that use them
    as fake lighting blocks. SURF_SKY surfaces are left out for the sky
    pass, and so are the surfaces Q2RTX draws in its transparent pass --
    water, slime, glass and transparent -- through ``materials``, the
    Q2RTX material definitions that resolve each texinfo's kind. Without
    them every surface keeps Q2RTX's REGULAR default, and the transparent
    flag alone decides, as it did before kinds existed. With ``transparent``
    it gives those transparent-pass surfaces instead, and their codes.
    """
    if not len(bsp.models):
        raise FormatError("BSP has no world model")
    world = bsp.models[model_index]
    first, count = int(world["first_face"]), int(world["num_faces"])
    if first < 0 or count < 0 or first + count > len(bsp.faces):
        raise FormatError("BSP model face range is invalid")

    triangles: list[tuple[int, int, int]] = []
    face_indices: list[int] = []
    codes: list[int] = []
    for index in range(first, first + count):
        face = bsp.faces[index]
        texinfo = int(face["texinfo"])
        if not 0 <= texinfo < len(bsp.texinfo):
            raise FormatError(f"BSP face {index} references an invalid material")
        flags = int(bsp.texinfo["flags"][texinfo])
        if drop_nodraw and flags & SurfaceFlags.NODRAW:
            continue
        material = _texinfo_material(materials, bsp, texinfo)
        kind = surface_kind(material.kind, material.is_light, flags)
        if flags & SurfaceFlags.SKY or (kind in TRANSPARENT_KINDS) != transparent:
            continue
        ring = face_ring(bsp, index)
        # Q2RTX's create_poly winds a face's fan (p0, p[i + 2], p[i + 1]), the
        # reverse of the ring's own order, so that a triangle's normal is the
        # face's normal: the light lists look each surface up by the point a
        # little along it, and the ring's own order points into the solid.
        triangles.extend((ring[0], ring[i + 1], ring[i]) for i in range(1, len(ring) - 1))
        face_indices.extend([index] * (len(ring) - 2))
        codes.extend([transparency(kind, flags)] * (len(ring) - 2))

    indices = np.asarray(triangles, dtype="<u4").reshape(-1, 3)
    faces = bsp.faces[face_indices]
    if np.any(indices >= len(bsp.vertices)) or np.any(faces["plane"] >= len(bsp.planes)):
        raise FormatError("BSP model mesh references an invalid vertex or plane")
    normals = bsp.planes["normal"][faces["plane"]].copy()
    normals[faces["side"] != 0] *= -1
    # Q2RTX selects the first animated style and reserves 0 for steady light.
    styles = np.zeros(len(faces), dtype=np.uint8)
    for column in faces["styles"].T:
        selected = (styles == 0) & (column != 255)
        styles[selected] = column[selected]
    return WorldMesh(
        np.ascontiguousarray(bsp.vertices["point"], dtype="<f4"),
        indices,
        normals,
        faces["texinfo"].astype(np.intp),
        styles,
        np.asarray(codes, dtype=np.uint8),
        np.asarray(face_indices, dtype=np.intp),
    )
