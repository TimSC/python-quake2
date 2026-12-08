"""Sky portal lights: the map's sky file, the surfaces it admits, and their
place in the per-cluster light lists."""

import numpy as np
import pytest

from q2data.bsp import Bsp, SurfaceFlags
from q2data.errors import FormatError
from quake2.client.renderer.vulkan.light_lists import build_light_lists
from quake2.client.renderer.vulkan.mesh import face_ring, world_mesh
from quake2.client.renderer.vulkan.sky_lights import load_sky_clusters, portal_lights
from tests.q2data.builders import box_room


def _source(files: dict[str, bytes]):
    """A read function over a dict of file contents, as a pack or a directory."""

    def read(name: str) -> bytes:
        try:
            return files[name]
        except KeyError:
            raise FileNotFoundError(name) from None

    return read


def _sky_room(flags: int = SurfaceFlags.SKY, face: int = 2) -> Bsp:
    """A room with one of its walls a sky opening.

    The opening is face 2, the +Y wall, whose edge ring runs the other way from
    its plane — as the real maps' rings do — so that the light polygon's normal,
    and the point a unit along it, land in the room rather than in the wall.
    """
    bsp = box_room()
    bsp.texinfo["flags"][face] = flags
    return bsp


# -- the map's sky file -----------------------------------------------------


def test_load_sky_clusters_reads_the_clusters_and_skips_comments() -> None:
    # The shipped files: a comment header, clusters a line at a time, and
    # trailing comments after the numbers.
    content = (
        b"# This file is part of the Q2RTX lighting system.\n"
        b"\n"
        b"104 361 362 # the shaft\n"
        b"96 98\n"
        b"# 415 430\n"
        b"528"
    )

    assert load_sky_clusters(_source({"maps/sky/q2dm1.txt": content}), "q2dm1") == (
        104, 361, 362, 96, 98, 528,
    )


def test_load_sky_clusters_has_nothing_without_a_file_or_a_cluster() -> None:
    # A missing file and a file with only comments are both no sky lights.
    assert load_sky_clusters(_source({}), "q2dm1") is None
    assert load_sky_clusters(
        _source({"maps/sky/lab.txt": b"# nothing here - underground\n"}), "lab"
    ) is None


def test_load_sky_clusters_takes_the_lava_mark_and_the_cluster_cap() -> None:
    # !all_lava is parsed and dropped (the lava surfaces already light through
    # their emissive maps), and the list stops at Q2RTX's MAX_SKY_CLUSTERS.
    content = b"!all_lava\n" + b" ".join(b"%d" % i for i in range(2000))
    clusters = load_sky_clusters(_source({"maps/sky/q2dm6.txt": content}), "q2dm6")

    assert clusters is not None
    assert clusters[:3] == (0, 1, 2)
    assert len(clusters) == 1024


# -- the surfaces they collect ----------------------------------------------


def test_portal_lights_take_the_triangles_of_a_listed_sky_surface() -> None:
    bsp = _sky_room()
    mesh = world_mesh(bsp)

    portals = portal_lights(bsp, (0,))

    # The room's one visibility cluster holds every face, so the sky face is in
    # it; a quad becomes two triangles, and world_mesh leaves the sky out.
    assert len(mesh.indices) == 10
    assert portals.vertices.shape == (2, 3, 3)
    assert np.all(portals.radiance == -1.0)
    assert np.all(portals.clusters == 0)
    # The corners are the face's own vertices, fanned the way Q2RTX's light
    # polygons are — (p0, p[i + 2], p[i + 1]), the reverse of world_mesh's fan,
    # which is what puts the light's normal on the side its plane faces.
    points = bsp.vertices["point"][face_ring(bsp, 2)]
    np.testing.assert_allclose(
        portals.vertices,
        [[points[0], points[2], points[1]], [points[0], points[3], points[2]]],
    )


def test_portal_lights_ignore_a_sky_surface_in_no_listed_cluster() -> None:
    portals = portal_lights(_sky_room(), (7, 8))

    assert not len(portals.vertices)


def test_portal_lights_keep_out_faces_that_are_not_sky() -> None:
    # A LIGHT surface in a listed cluster is not a sky opening.
    bsp = box_room()
    bsp.texinfo["flags"][1] = SurfaceFlags.LIGHT

    assert not len(portal_lights(bsp, (0,)).vertices)


def test_bsp_sky_lights_admits_sky_and_light_surfaces_on_their_flags() -> None:
    lit = _sky_room(SurfaceFlags.SKY | SurfaceFlags.LIGHT)
    plain = _sky_room()
    hidden = _sky_room(SurfaceFlags.SKY | SurfaceFlags.LIGHT | SurfaceFlags.NODRAW)

    # 0 takes only the file's clusters, 1 the SKY and LIGHT surfaces, and 2 the
    # NODRAW portals too.
    assert not len(portal_lights(lit, None).vertices)
    assert len(portal_lights(lit, None, bsp_sky_lights=1).vertices) == 2
    assert not len(portal_lights(plain, None, bsp_sky_lights=1).vertices)
    assert not len(portal_lights(hidden, None, bsp_sky_lights=1).vertices)
    assert len(portal_lights(hidden, None, bsp_sky_lights=2).vertices) == 2


def test_portal_lights_need_a_world_model() -> None:
    bsp = box_room()
    bsp.models = bsp.models[:0]

    with pytest.raises(FormatError, match="world model"):
        portal_lights(bsp, (0,))


# -- the light lists --------------------------------------------------------


def test_portals_join_the_cluster_light_lists() -> None:
    bsp = _sky_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), dtype="<f4")
    portals = portal_lights(bsp, (0,))

    lists = build_light_lists(
        bsp, mesh.positions, mesh.indices, radiance, 7, portals=portals
    )

    # The room has no emissive surface, so the portal is the only light: its row
    # carries emitter -1 and the sky's negative radiance, and the interior
    # cluster's list holds it.
    assert len(lists.polygons) == 2
    np.testing.assert_allclose(lists.polygons[0, :3, :3], portals.vertices[0])
    assert lists.polygons[0, 3, 0] == -1.0
    assert lists.polygons[0, 3, 1] == -1.0
    assert lists.lights.tolist() == [0, 1, 0, 1]
    # The vertices' .w components stay zero: the shader reads the sky itself.
    assert not np.any(lists.polygons[:, :3, 3])


def test_portals_come_after_the_surface_lights() -> None:
    bsp = _sky_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), dtype="<f4")
    radiance[0] = 2.0
    portals = portal_lights(bsp, (0,))

    lists = build_light_lists(
        bsp, mesh.positions, mesh.indices, radiance, 7, portals=portals
    )

    # The surface light's row keeps its emitter, and the portals follow it.
    assert lists.polygons[0, 3, 0] == 0.0
    assert lists.polygons[0, 3, 1] == 2.0
    assert lists.polygons[1, 3, 0] == -1.0
    assert lists.polygons[2, 3, 0] == -1.0
