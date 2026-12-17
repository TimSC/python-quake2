"""Sky portal lights, ported from Q2RTX's ``bsp_mesh.c``.

A room lit only from its sky openings looks black to a path tracer that never
sees the skybox: the sky is not geometry here, so rays leave through the
opening and get the environment. Q2RTX instead ships a ``maps/sky/<map>.txt``
per map that lists the visibility clusters whose SKY surfaces are openings, and
every sky surface in one of them becomes an *analytic area light* — a light
polygon that emits the sky along the direction to the sampled point
(``collect_sky_and_lava_light_polys``, and the negative-colour case in
``shader/light_lists.h``). The shader samples them from the light list of the
cluster the hit surface belongs to, like any other light.

``pt_bsp_sky_lights`` widens the choice: 0 (Q2RTX's default) takes only the
clusters the file lists, 1 also every surface with both the SKY and LIGHT
flags, and 2 also the NODRAW ones, which map makers use as invisible portals.
Q2RTX's own comment says the nonzero settings are for custom maps whose sky
surfaces are marked properly, so the shipped maps rely on the file.

Some maps also ship ``maps/sky/<map>.obj``, polygons for openings the BSP's
own sky surfaces do not describe (a window brought inwards to reduce noise, an
opening above a courtyard). Q2RTX appends those to the light polygons directly,
without consulting the cluster file (``bsp_mesh_create_custom_sky_prims``).
They also join the sky geometry used by bounce rays, so a bounce can tell
the difference between a sky surface and a ray that missed the scene.

The file's other half is ``!all_lava``. Q2RTX's
``collect_sky_and_lava_light_polys`` also makes LAVA faces with an emissive map
into light polygons, whole and in their map's average colour, separately from
``collect_light_polys`` (which takes only light materials, and the shipped lava
is none): in a map whose file says ``!all_lava`` every lava face whose plane
faces down in its ring's winding (a floor), elsewhere the lava triangles that
look into a listed cluster (``lava_lights``).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np

from q2data.bsp import Bsp, SurfaceFlags
from q2data.errors import FormatError
from quake2.client.renderer.vulkan.light_lists import (
    LavaLights,
    PortalLights,
    assign_clusters,
    cluster_points,
)
from quake2.client.renderer.vulkan.mesh import face_ring, surface_plane_z, without_collinear

# Q2RTX's vkpt.h: MAX_SKY_CLUSTERS, how many entries the file may list.
MAX_SKY_CLUSTERS = 1024

# Q2RTX marks a sky light polygon with a negative colour; the shader reads that
# as "emit the sky" and takes the light's mass from its area.
SKY_RADIANCE = -1.0

# Q2RTX's bsp_mesh_create_from_bsp reads the demo levels' sky from the base
# level each one reuses.
SKY_NAME_FALLBACK = {"demo1": "base1", "demo2": "base2", "demo3": "base3"}

EMPTY_PORTALS = PortalLights(
    np.zeros((0, 3, 3), dtype="<f4"), np.zeros(0, dtype=np.int32), np.zeros(0, dtype="<f4")
)
EMPTY_LAVA = LavaLights(
    np.zeros((0, 3, 3), dtype="<f4"), np.zeros(0, dtype=np.int32), np.zeros((0, 3), dtype="<f4")
)


def _atoi(token: str) -> int:
    """C's ``atoi``: the leading integer of the token, or 0 when it has none."""
    sign = -1 if token.startswith("-") else 1
    number = ""
    for char in token.lstrip("+-"):
        if not char.isdigit():
            break
        number += char
    return sign * int(number) if number else 0


def sky_file_name(map_name: str) -> str:
    """The map whose sky definition a level's own sky file describes."""
    return SKY_NAME_FALLBACK.get(map_name, map_name)


@dataclass(slots=True)
class SkyFile:
    """A map's ``maps/sky/<map>.txt``: the clusters whose sky surfaces are
    lights (None when it lists none), and whether every lava floor is one
    (``!all_lava``)."""

    clusters: tuple[int, ...] | None = None
    all_lava: bool = False


def load_sky_file(read: Callable[[str], bytes], map_name: str) -> SkyFile:
    """Read a map's ``maps/sky/<map>.txt``.

    A comment's content runs to the end of the line, as in Q2RTX's files, where
    a whole map can be commented out ("nothing here - underground"). Q2RTX logs
    a debug message and carries on when the file is missing, which is the same
    answer as a file that lists nothing.
    """
    try:
        content = read(f"maps/sky/{sky_file_name(map_name)}.txt")
    except FileNotFoundError:
        return SkyFile()
    clusters: list[int] = []
    all_lava = False
    for line in content.decode("latin-1").splitlines():
        for token in line.split("#", 1)[0].split():
            if token == "!all_lava":
                all_lava = True
            elif len(clusters) < MAX_SKY_CLUSTERS:
                clusters.append(_atoi(token))
    # Kept in the file's order with its duplicates: Q2RTX scans the list per
    # triangle, and a set would only hide that from a test.
    return SkyFile(tuple(clusters) if clusters else None, all_lava)


def load_sky_obj(read: Callable[[str], bytes], map_name: str) -> np.ndarray | None:
    """A map's ``maps/sky/<map>.obj`` sky polygons as ``(n, 3, 3)`` triangles.

    Q2RTX parses these with tinyobj and the triangulate flag
    (``bsp_mesh_load_custom_sky``); the fan below is that triangulation. Only
    the vertices and the faces are read, which is all the light polygons need:
    a face with more than three corners becomes a fan from its first corner.

    ``None`` when the map has no sky file, or one with no usable polygon.
    """
    try:
        raw = read(f"maps/sky/{sky_file_name(map_name)}.obj")
    except FileNotFoundError:
        return None
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    for line in raw.decode("latin-1").splitlines():
        line = line.strip()
        if line.startswith("v "):
            numbers = [float(part) for part in line.split()[1:4]]
            vertices.append((numbers[0], numbers[1], numbers[2]))
        elif line.startswith("f "):
            corners = [_corner(part, len(vertices)) for part in line.split()[1:]]
            triangles.extend(
                (corners[0], corners[i], corners[i + 1]) for i in range(1, len(corners) - 1)
            )
    if not vertices or not triangles:
        return None
    return np.asarray(
        [[vertices[corner] for corner in triangle] for triangle in triangles], dtype="<f4"
    )


def _corner(token: str, count: int) -> int:
    """One OBJ face corner: a 1-based vertex index, which may carry texture and
    normal indices after slashes. Q2RTX parses these with tinyobj; the shipped
    sky files number their vertices from one, and a negative one is left alone
    rather than guessed at."""
    index = int(token.split("/")[0])
    if not 1 <= index <= count:
        raise FormatError(f"OBJ face refers to vertex {index}, which is not defined")
    return index - 1


def portal_lights(
    bsp: Bsp,
    sky_clusters: tuple[int, ...] | None,
    *,
    bsp_sky_lights: int = 0,
    custom: np.ndarray | None = None,
) -> PortalLights:
    return bounce_sky_geometry(
        bsp, sky_clusters, bsp_sky_lights=bsp_sky_lights, custom=custom
    )[1]


def bounce_sky_geometry(
    bsp: Bsp,
    sky_clusters: tuple[int, ...] | None,
    *,
    bsp_sky_lights: int = 0,
    custom: np.ndarray | None = None,
) -> tuple[np.ndarray, PortalLights]:
    """The world's SKY surfaces Q2RTX turns into area lights.

    Returns ordinary sky triangles alongside the analytic sky lights.
    Every world face with the SKY flag is fanned into triangles, each joining
    the visibility cluster that contains the point a little along its normal
    from its centroid (``triangle_clusters``, Q2RTX's
    ``get_triangle_off_center``). A triangle becomes a light when that cluster
    is one the file lists.

    The fan runs the way Q2RTX's light polygons and traced primitives run:
    ``collect_sky_and_lava_light_polys`` and ``create_poly`` both take
    ``(p0, p[i + 2], p[i + 1])``, which turns the light's normal — and so the
    lookup point and the side it emits from — to the side the BSP's plane
    faces, the room. The ring's own order runs the other way, into the solid.

    ``bsp_sky_lights`` (Q2RTX's ``pt_bsp_sky_lights``) admits faces on their own
    flags as well: at 1 the ones with both the SKY and LIGHT flags, at 2 the
    NODRAW ones too.

    ``custom`` is ``load_sky_obj``'s triangles, which join whatever the file
    gave and are never filtered by it.
    """
    listed = frozenset(sky_clusters or ())
    triangles, faces = _world_fans(
        bsp, lambda texinfo: bool(int(bsp.texinfo["flags"][texinfo]) & SurfaceFlags.SKY)
    )
    groups: list[PortalLights] = []
    ordinary = np.empty((0, 3, 3), dtype="<f4")
    if len(triangles):
        ordinary, lights = _face_lights(bsp, triangles, faces, listed, bsp_sky_lights)
        groups.append(lights)
    if custom is not None and len(custom):
        groups.append(_custom_lights(bsp, custom))
    return ordinary, _merge(groups)


def lava_lights(
    bsp: Bsp,
    sky_clusters: tuple[int, ...] | None,
    colors: Mapping[int, np.ndarray],
    *,
    all_lava: bool = False,
) -> LavaLights:
    """Q2RTX's lava light polygons (``collect_sky_and_lava_light_polys``).

    ``colors`` gives each LAVA texinfo with an emissive map its light colour:
    the map's average glow times the material's emissive factor, as Q2RTX
    uploads it. Every world face with one is fanned like a sky face, and a
    triangle is kept when the point a unit off it is in a cluster and, in an
    ``!all_lava`` map, its face's plane points down in the ring's winding,
    otherwise that cluster is a listed sky cluster (``is_sky_or_lava_cluster``,
    which asks the sky list for lava as for sky).
    """
    triangles, faces = _world_fans(bsp, lambda texinfo: texinfo in colors)
    if not len(triangles):
        return EMPTY_LAVA
    positions = np.ascontiguousarray(bsp.vertices["point"], dtype="<f4")
    clusters = assign_clusters(bsp, cluster_points(positions, triangles, 1.0))
    listed = frozenset(sky_clusters or ())
    floors: dict[int, bool] = {}
    keep = np.zeros(len(triangles), dtype=bool)
    for k, (cluster, face) in enumerate(zip(clusters.tolist(), faces, strict=True)):
        if cluster < 0:
            continue
        if all_lava:
            if face not in floors:
                z = surface_plane_z(face_ring(bsp, face), positions)
                floors[face] = z is not None and z < 0.0
            keep[k] = floors[face]
        else:
            keep[k] = cluster in listed
    texinfos = bsp.faces["texinfo"][np.asarray(faces, dtype=np.int64)[keep]]
    return LavaLights(
        np.ascontiguousarray(positions[triangles[keep]], dtype="<f4"),
        clusters[keep].astype(np.int32),
        np.array([colors[int(texinfo)] for texinfo in texinfos], dtype="<f4").reshape(-1, 3),
    )


def _world_fans(bsp: Bsp, chosen: Callable[[int], bool]) -> tuple[np.ndarray, list[int]]:
    """The world model's faces whose texinfo is ``chosen``, fanned as Q2RTX
    fans its sky and lava light polygons, and the face of each triangle.

    The ring loses its collinear corners first (``without_collinear``), and a
    triangle with no area is dropped, as ``get_triangle_off_center`` refuses
    it. The fan runs ``(p0, p[i + 2], p[i + 1])``: see ``bounce_sky_geometry``.
    """
    if not len(bsp.models):
        raise FormatError("BSP has no world model")
    world = bsp.models[0]
    first, count = int(world["first_face"]), int(world["num_faces"])
    positions = np.ascontiguousarray(bsp.vertices["point"], dtype="<f4")
    triangles: list[tuple[int, int, int]] = []
    faces: list[int] = []
    for index in range(first, first + count):
        texinfo = int(bsp.faces[index]["texinfo"])
        if not 0 <= texinfo < len(bsp.texinfo):
            # Q2RTX skips a face with no texinfo; a broken one is neither sky
            # nor lava.
            continue
        if not chosen(texinfo):
            continue
        ring = face_ring(bsp, index)
        if any(corner >= len(positions) for corner in ring):
            raise FormatError("BSP sky light references an invalid vertex")
        ring = without_collinear(ring, positions)
        triangles.extend((ring[0], ring[i + 1], ring[i]) for i in range(1, len(ring) - 1))
        faces.extend([index] * max(len(ring) - 2, 0))
    indices = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    corners = positions[indices]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    solid = np.any(normals != 0, axis=1)
    return indices[solid], [face for face, kept in zip(faces, solid.tolist(), strict=True) if kept]


def _face_lights(
    bsp: Bsp,
    triangles: np.ndarray,
    faces: list[int],
    listed: frozenset[int],
    bsp_sky_lights: int,
) -> tuple[np.ndarray, PortalLights]:
    """Partition the sky into ordinary surfaces and analytic lights. Q2RTX
    looks each triangle up a whole unit off its face
    (``get_triangle_off_center(..., 1.f)``)."""
    positions = np.ascontiguousarray(bsp.vertices["point"], dtype="<f4")
    if not listed and bsp_sky_lights <= 0:
        return positions[triangles], EMPTY_PORTALS
    clusters = assign_clusters(bsp, cluster_points(positions, triangles, 1.0))
    lights = int(bsp_sky_lights)
    keep = np.fromiter(
        (
            (cluster >= 0 and cluster in listed)
            or (lights > 0 and _admitted(int(bsp.faces[face]["texinfo"]), bsp, lights))
            for cluster, face in zip(clusters.tolist(), faces, strict=True)
        ),
        dtype=bool,
        count=len(clusters),
    )
    return positions[triangles[~keep]], PortalLights(
        np.ascontiguousarray(positions[triangles[keep]], dtype="<f4"),
        clusters[keep].astype(np.int32),
        np.full(int(keep.sum()), SKY_RADIANCE, dtype="<f4"),
    )


def _custom_lights(bsp: Bsp, triangles: np.ndarray) -> PortalLights:
    """A map's own sky polygons, which the cluster file never filters.

    Q2RTX takes each triangle's cluster from the point a unit along its normal
    (``get_triangle_off_center(..., 1.f)``) and appends the light polygon
    whatever that cluster says.
    """
    positions = np.ascontiguousarray(triangles.reshape(-1, 3), dtype="<f4")
    indices = np.arange(len(positions), dtype="<u4").reshape(-1, 3)
    clusters = assign_clusters(bsp, cluster_points(positions, indices, 1.0))
    return PortalLights(
        np.ascontiguousarray(triangles, dtype="<f4"),
        clusters.astype(np.int32),
        np.full(len(clusters), SKY_RADIANCE, dtype="<f4"),
    )


def _merge(groups: list[PortalLights]) -> PortalLights:
    """Sky lights from the file and from the map's own polygons, in one group."""
    if not groups:
        return EMPTY_PORTALS
    if len(groups) == 1:
        return groups[0]
    return PortalLights(
        np.concatenate([group.vertices for group in groups]),
        np.concatenate([group.clusters for group in groups]),
        np.concatenate([group.radiance for group in groups]),
    )


def _admitted(texinfo: int, bsp: Bsp, bsp_sky_lights: int) -> bool:
    """Whether ``pt_bsp_sky_lights`` admits a sky face on its own flags: those
    with the LIGHT flag as well, and — only above 1 — the NODRAW ones."""
    flags = int(bsp.texinfo["flags"][texinfo])
    if not flags & SurfaceFlags.LIGHT:
        return False
    return bsp_sky_lights > 1 or not flags & SurfaceFlags.NODRAW
