"""Sky portal lights: the map's sky file, the surfaces it admits, and their
place in the per-cluster light lists."""

from pathlib import Path

import numpy as np
import pytest

from q2data.bsp import Bsp, SurfaceFlags
from q2data.errors import FormatError
from quake2.client.renderer.vulkan.light_lists import build_light_lists
from quake2.client.renderer.vulkan.mesh import face_ring, world_mesh
from quake2.client.renderer.vulkan.sky_lights import (
    SkyFile,
    bounce_sky_geometry,
    lava_lights,
    load_sky_file,
    load_sky_obj,
    portal_lights,
    sky_file_name,
)
from quake2.client.renderer.vulkan.world import (
    BOUNCE_SKY_MASK,
    SKY_INSTANCE,
    SKY_LIGHT_INDEX_SHIFT,
    SKY_LIGHT_INSTANCE,
)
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


def test_load_sky_file_reads_the_clusters_and_skips_comments() -> None:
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

    assert load_sky_file(_source({"maps/sky/q2dm1.txt": content}), "q2dm1") == SkyFile(
        (104, 361, 362, 96, 98, 528)
    )


def test_load_sky_file_has_nothing_without_a_file_or_a_cluster() -> None:
    # A missing file and a file with only comments are both no sky lights.
    assert load_sky_file(_source({}), "q2dm1") == SkyFile()
    assert load_sky_file(
        _source({"maps/sky/lab.txt": b"# nothing here - underground\n"}), "lab"
    ) == SkyFile()


def test_load_sky_file_takes_the_lava_mark_and_the_cluster_cap() -> None:
    # !all_lava marks the map's lava floors as lights, and the list stops at
    # Q2RTX's MAX_SKY_CLUSTERS.
    content = b"!all_lava\n" + b" ".join(b"%d" % i for i in range(2000))
    sky = load_sky_file(_source({"maps/sky/q2dm6.txt": content}), "q2dm6")
    clusters = sky.clusters

    assert sky.all_lava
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


def test_bounce_sky_keeps_surfaces_that_are_not_analytic_lights() -> None:
    ordinary, lights = bounce_sky_geometry(_sky_room(), (7, 8))
    assert ordinary.shape == (2, 3, 3)
    assert not len(lights.vertices)
    ordinary, lights = bounce_sky_geometry(_sky_room(), (0,))
    assert not len(ordinary)
    assert lights.vertices.shape == (2, 3, 3)


def test_bounce_sky_instances_match_the_shader_layout() -> None:
    source = Path("quake2/client/renderer/vulkan/shaders/world.comp").read_text()
    assert f"const uint BOUNCE_SKY_MASK = {BOUNCE_SKY_MASK:#04x}u;" in source
    assert f"const uint SKY_INSTANCE = {SKY_INSTANCE}u;" in source
    assert f"const uint SKY_LIGHT_INSTANCE = {SKY_LIGHT_INSTANCE}u;" in source
    assert f"const uint SKY_LIGHT_INDEX_SHIFT = {SKY_LIGHT_INDEX_SHIFT}u;" in source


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


def test_custom_sky_lights_are_lights_whatever_the_file_lists() -> None:
    # Q2RTX appends maps/sky/<map>.obj's polygons to the light polygons without
    # consulting the cluster file, so a map with no file still gets them.
    bsp = _sky_room()
    triangle = np.asarray([[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0]]], "<f4")

    portals = portal_lights(bsp, None, custom=triangle)

    assert portals.vertices.shape == (1, 3, 3)
    np.testing.assert_allclose(portals.vertices[0], triangle[0])
    assert np.all(portals.radiance == -1.0)
    # The cluster is the one holding the triangle's centroid, here the room.
    assert portals.clusters.tolist() == [0]


def test_custom_sky_lights_merge_with_the_files_ones() -> None:
    bsp = _sky_room()
    triangle = np.asarray([[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0]]], "<f4")

    portals = portal_lights(bsp, (0,), custom=triangle)

    # The sky surface's two triangles and the map's own polygon.
    assert len(portals.vertices) == 3
    assert np.all(portals.radiance == -1.0)


# -- the map's own sky polygons ----------------------------------------------


def test_load_sky_obj_triangulates_each_face_from_its_first_corner() -> None:
    content = (
        b"# a window in the first hall\n"
        b"v 0 0 0\n"
        b"v 0 1 0\n"
        b"v 1 1 0\n"
        b"v 1 0 0\n"
        b"f 1 2 3 4\n"
        b"f 2 3 4\n"
    )

    triangles = load_sky_obj(_source({"maps/sky/fact2.obj": content}), "fact2")

    assert triangles is not None
    assert triangles.shape == (3, 3, 3)
    np.testing.assert_allclose(
        triangles,
        [
            [[0, 0, 0], [0, 1, 0], [1, 1, 0]],
            [[0, 0, 0], [1, 1, 0], [1, 0, 0]],
            [[0, 1, 0], [1, 1, 0], [1, 0, 0]],
        ],
    )


def test_load_sky_obj_takes_slash_corner_indices() -> None:
    # tinyobj reads v/vt/vn; only the vertex index matters here.
    content = b"v 0 0 0\nv 0 1 0\nv 1 1 0\nf 3/1/1 2/2/2 1/3/3\n"

    triangles = load_sky_obj(_source({"maps/sky/x.obj": content}), "x")

    assert triangles is not None
    np.testing.assert_allclose(triangles, [[[1, 1, 0], [0, 1, 0], [0, 0, 0]]])


def test_load_sky_obj_has_nothing_without_a_file_or_a_polygon() -> None:
    assert load_sky_obj(_source({}), "q2dm1") is None
    assert load_sky_obj(_source({"maps/sky/lab.obj": b"# nothing here\n"}), "lab") is None
    assert load_sky_obj(_source({"maps/sky/lab.obj": b"v 0 0 0\n"}), "lab") is None


def test_load_sky_obj_rejects_a_corner_that_is_not_defined() -> None:
    content = b"v 0 0 0\nv 0 1 0\nf 1 2 9\n"

    with pytest.raises(FormatError, match="vertex 9"):
        load_sky_obj(_source({"maps/sky/x.obj": content}), "x")


def test_sky_file_name_falls_back_for_the_demo_levels() -> None:
    # Q2RTX reads the demo levels' sky from the base level each one reuses.
    assert sky_file_name("demo1") == "base1"
    assert sky_file_name("q2dm1") == "q2dm1"

    read = _source({"maps/sky/base1.obj": b"v 0 0 0\nv 0 1 0\nv 1 1 0\nf 1 2 3\n"})

    assert load_sky_obj(read, "demo1") is not None
    assert load_sky_file(read, "demo1") == SkyFile()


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


# -- lava light polygons ------------------------------------------------------

LAVA_COLOR = np.array([0.5, 0.25, 0.0], dtype="<f4")


def test_lava_lights_take_the_floors_of_an_all_lava_map() -> None:
    # Face 5 is the room's floor and face 4 its ceiling. With !all_lava,
    # Q2RTX takes a lava face whose ring's plane points down, whatever the
    # sky list says, and leaves the ceiling.
    bsp = box_room()
    colors = {5: LAVA_COLOR, 4: LAVA_COLOR}

    lava = lava_lights(bsp, None, colors, all_lava=True)

    assert lava.vertices.shape == (2, 3, 3)
    np.testing.assert_allclose(lava.vertices[:, :, 2], -bsp.vertices["point"][:, 2].max())
    np.testing.assert_allclose(lava.colors, [LAVA_COLOR, LAVA_COLOR])
    assert lava.clusters.tolist() == [0, 0]


def test_lava_lights_elsewhere_follow_the_sky_clusters() -> None:
    # Without !all_lava Q2RTX asks the sky list for lava as for sky: a lava
    # triangle is a light where it looks into a listed cluster.
    bsp = box_room()
    colors = {4: LAVA_COLOR}

    assert len(lava_lights(bsp, (0,), colors).vertices) == 2
    assert not len(lava_lights(bsp, (7,), colors).vertices)
    assert not len(lava_lights(bsp, None, colors).vertices)
    # a face that is not lava is never one
    assert not len(lava_lights(bsp, (0,), {}).vertices)


def test_lava_lights_join_the_lists_between_the_surfaces_and_the_sky() -> None:
    bsp = _sky_room()
    mesh = world_mesh(bsp)
    radiance = np.zeros(len(mesh.indices), dtype="<f4")
    radiance[0] = 2.0
    portals = portal_lights(bsp, (0,))
    lava = lava_lights(bsp, None, {5: LAVA_COLOR}, all_lava=True)

    lists = build_light_lists(
        bsp, mesh.positions, mesh.indices, radiance, 7, portals=portals, lava=lava
    )

    # surface light, two lava triangles, then the two sky triangles: the sky
    # stays the table's tail, where the sky instances index it from
    assert len(lists.polygons) == 5
    assert lists.polygons[0, 3, 0] == 0.0
    for row in lists.polygons[1:3]:
        assert row[3, 0] == -1.0
        # no emitter, so no light style: the shader takes the vertices' colours
        assert row[3, 2] == 0.0
        np.testing.assert_allclose(row[:3, 3], LAVA_COLOR)
        assert row[3, 1] == pytest.approx(LAVA_COLOR @ [0.2126, 0.7152, 0.0722])
    assert lists.polygons[3, 3, 1] == -1.0
    assert lists.polygons[4, 3, 1] == -1.0


def test_lava_colors_are_the_glow_times_the_emissive_factor() -> None:
    from quake2.client.renderer.vulkan.light_lists import emissive_region
    from quake2.client.renderer.vulkan.world import SurfaceMaterials, SurfaceTraits, lava_colors

    glow = np.zeros((2, 2, 4), dtype=np.uint8)
    glow[..., 0] = 255
    glow[..., 3] = 255
    texels = np.concatenate((np.zeros(1, dtype="<u4"), glow.reshape(-1).view("<u4")))
    layouts = np.zeros((3, 4, 4), dtype="<f4")
    for index in (0, 1):
        layouts[index, 1, :3].view("<u4")[:] = (1, 2, 2)
    traits = np.array([SurfaceTraits.LAVA, 0, SurfaceTraits.LAVA], dtype="<f4")
    materials = SurfaceMaterials(
        layouts, np.zeros((3, 2, 4), dtype="<f4"), np.ones(3, dtype="<f4"),
        np.zeros(3, dtype=bool), traits, emissive_factor=np.array([0.2, 1, 1], dtype="<f4"),
    )

    colors = lava_colors(materials, texels, {})

    # texinfo 1 is no lava and texinfo 2 has no emissive map
    assert list(colors) == [0]
    region = emissive_region(glow)
    assert region is not None
    np.testing.assert_allclose(colors[0], region.color * np.float32(0.2))
