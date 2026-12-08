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

The file's other half — ``!all_lava``, which turns every LAVA surface with a
downward-facing plane into a light — is not ported. Q2RTX's own
``collect_light_polys`` already makes those surfaces light polygons, and so
does this port's radiance path for any texinfo with an emissive map, so
adding them here would light them twice.
"""

from collections.abc import Callable

import numpy as np

from q2data.bsp import Bsp, SurfaceFlags
from q2data.errors import FormatError
from quake2.client.renderer.vulkan.light_lists import (
    PortalLights,
    triangle_clusters,
)
from quake2.client.renderer.vulkan.mesh import face_ring

# Q2RTX's vkpt.h: MAX_SKY_CLUSTERS, how many entries the file may list.
MAX_SKY_CLUSTERS = 1024

# Q2RTX marks a sky light polygon with a negative colour; the shader reads that
# as "emit the sky" and takes the light's mass from its area.
SKY_RADIANCE = -1.0

EMPTY_PORTALS = PortalLights(
    np.zeros((0, 3, 3), dtype="<f4"), np.zeros(0, dtype=np.int32), np.zeros(0, dtype="<f4")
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


def load_sky_clusters(read: Callable[[str], bytes], map_name: str) -> tuple[int, ...] | None:
    """Read a map's ``maps/sky/<map>.txt``; ``None`` when it lists no cluster.

    A comment's content runs to the end of the line, as in Q2RTX's files, where
    a whole map can be commented out ("nothing here - underground"). Q2RTX logs
    a debug message and carries on when the file is missing, which is the same
    answer as a file that lists nothing.
    """
    try:
        content = read(f"maps/sky/{map_name}.txt")
    except FileNotFoundError:
        return None
    clusters: list[int] = []
    for line in content.decode("latin-1").splitlines():
        for token in line.split("#", 1)[0].split():
            if token == "!all_lava":
                # Parsed and dropped: see the module docstring.
                continue
            if len(clusters) < MAX_SKY_CLUSTERS:
                clusters.append(_atoi(token))
    # Kept in the file's order with its duplicates: Q2RTX scans the list per
    # triangle, and a set would only hide that from a test.
    return tuple(clusters) if clusters else None


def portal_lights(
    bsp: Bsp, sky_clusters: tuple[int, ...] | None, *, bsp_sky_lights: int = 0
) -> PortalLights:
    """The world's SKY surfaces Q2RTX turns into area lights.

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
    """
    if not len(bsp.models):
        raise FormatError("BSP has no world model")
    listed = frozenset(sky_clusters or ())
    world = bsp.models[0]
    first, count = int(world["first_face"]), int(world["num_faces"])
    triangles: list[tuple[int, int, int]] = []
    faces: list[int] = []
    for index in range(first, first + count):
        face = bsp.faces[index]
        texinfo = int(face["texinfo"])
        if not 0 <= texinfo < len(bsp.texinfo):
            # Q2RTX skips a face with no texinfo; a broken one cannot be a sky.
            continue
        flags = int(bsp.texinfo["flags"][texinfo])
        is_sky = bool(flags & SurfaceFlags.SKY)
        if not is_sky or (not listed and bsp_sky_lights <= 0):
            # Neither the file's clusters nor the cvar can admit a non-sky face.
            continue
        ring = face_ring(bsp, index)
        triangles.extend((ring[0], ring[i + 1], ring[i]) for i in range(1, len(ring) - 1))
        faces.extend([index] * (len(ring) - 2))
    if not triangles:
        return EMPTY_PORTALS

    indices = np.asarray(triangles, dtype="<u4")
    positions = np.ascontiguousarray(bsp.vertices["point"], dtype="<f4")
    if np.any(indices >= len(positions)):
        raise FormatError("BSP sky light references an invalid vertex")
    clusters = triangle_clusters(bsp, positions, indices)
    lights = int(bsp_sky_lights)
    keep = np.fromiter(
        (
            (int(cluster) in listed)
            or (lights > 0 and _admitted(int(bsp.faces[face]["texinfo"]), bsp, lights))
            for cluster, face in zip(clusters, faces, strict=True)
        ),
        dtype=bool,
        count=len(clusters),
    )
    if not np.any(keep):
        return EMPTY_PORTALS
    return PortalLights(
        np.ascontiguousarray(positions[indices[keep]], dtype="<f4"),
        clusters[keep].astype(np.int32),
        np.full(int(keep.sum()), SKY_RADIANCE, dtype="<f4"),
    )


def _admitted(texinfo: int, bsp: Bsp, bsp_sky_lights: int) -> bool:
    """Whether ``pt_bsp_sky_lights`` admits a sky face on its own flags: those
    with the LIGHT flag as well, and — only above 1 — the NODRAW ones."""
    flags = int(bsp.texinfo["flags"][texinfo])
    if not flags & SurfaceFlags.LIGHT:
        return False
    return bsp_sky_lights > 1 or not flags & SurfaceFlags.NODRAW
