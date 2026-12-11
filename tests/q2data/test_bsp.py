import struct

import numpy as np
import pytest

from q2data import FormatError, bsp
from q2data.entities import parse_entities
from tests.q2data.builders import ROOM_HALF, TEXTURE, box_room


@pytest.fixture
def room_bytes():
    return bsp.write_bsp(box_room())


def test_round_trip(room_bytes):
    original = box_room()
    loaded = bsp.load_bsp(room_bytes)
    for name in bsp.LUMP_FIELDS:
        a, b = getattr(original, name), getattr(loaded, name)
        if isinstance(a, np.ndarray):
            assert a.dtype == b.dtype and np.array_equal(a, b), name
        elif isinstance(a, bsp.Visibility):
            assert a.data == b.data and np.array_equal(a.offsets, b.offsets)
        else:
            assert a == b, name
    assert bsp.write_bsp(loaded) == room_bytes


def test_record_sizes_match_the_file_format():
    sizes = {bsp.PLANE: 20, bsp.VERTEX: 12, bsp.NODE: 28, bsp.TEXINFO: 76, bsp.FACE: 20,
             bsp.LEAF: 28, bsp.EDGE: 4, bsp.MODEL: 48, bsp.BRUSH: 12, bsp.BRUSH_SIDE: 4,
             bsp.AREA: 8, bsp.AREA_PORTAL: 8}
    for dtype, size in sizes.items():
        assert dtype.itemsize == size


def test_lumps_are_aligned(room_bytes):
    for info in bsp.read_header(room_bytes):
        assert info.offset % 4 == 0


def test_room_contents(room_bytes):
    room = bsp.load_bsp(room_bytes)
    assert room.texture_names() == [TEXTURE] * 6
    assert room.leafs["contents"][0] == bsp.Contents.SOLID  # leaf 0 must be solid
    assert len(room.models) == 1 and room.models[0]["head_node"] == 0
    assert room.vertices["point"].max() == ROOM_HALF
    entities = parse_entities(room.entities)
    assert [e.classname for e in entities] == ["worldspawn", "info_player_start"]


def test_bad_ident_and_version(room_bytes):
    with pytest.raises(FormatError, match="ident"):
        bsp.load_bsp(b"XBSP" + room_bytes[4:])
    wrong_version = room_bytes[:4] + struct.pack("<i", 37) + room_bytes[8:]
    with pytest.raises(FormatError, match="version"):
        bsp.load_bsp(wrong_version)
    with pytest.raises(FormatError):
        bsp.load_bsp(room_bytes[:10])


def test_funny_lump_size(room_bytes):
    data = bytearray(room_bytes)
    # shorten the planes lump by one byte
    offset_pos = 8 + 8 * bsp.Lump.PLANES
    length = struct.unpack_from("<i", data, offset_pos + 4)[0]
    struct.pack_into("<i", data, offset_pos + 4, length - 1)
    with pytest.raises(FormatError, match="funny lump size in planes"):
        bsp.load_bsp(bytes(data))


def test_lump_outside_file(room_bytes):
    with pytest.raises(FormatError, match="outside"):
        bsp.load_bsp(room_bytes[:-8])


def test_visibility_round_trip():
    rows = [[0, 1], [1, 2, 9], [], list(range(10))]
    vis = bsp.build_visibility(rows + [[]] * 6)
    loaded = bsp.Visibility.from_bytes(vis.data)
    assert loaded.num_clusters == 10
    for cluster, row in enumerate(rows):
        expected = np.zeros(10, bool)
        expected[row] = True
        assert np.array_equal(loaded.cluster_vis(cluster), expected)
        assert np.array_equal(loaded.cluster_vis(cluster, bsp.VisType.PHS), expected)


def test_visibility_zero_runs_are_compressed():
    vis = bsp.build_visibility([[0]] + [[]] * 99)
    # 100 clusters is 13 bytes a row: one data byte, then a run of 12 zeros.
    row = vis.data[vis.offsets[0, 0]:vis.offsets[1, 0]]
    assert row == bytes((1, 0, 12))


def test_empty_visibility():
    vis = bsp.Visibility.from_bytes(b"")
    assert vis.num_clusters == 0


def test_visibility_errors_and_short_rows():
    with pytest.raises(FormatError, match="too short"):
        bsp.Visibility.from_bytes(b"\1\0")
    with pytest.raises(FormatError, match="visibility offsets"):
        bsp.Visibility.from_bytes(struct.pack("<i", 100))
    # a row cut off by the end of the lump reads as not visible
    vis = bsp.build_visibility([[0, 9]] + [[]] * 9)
    cut = bsp.Visibility(vis.data[:int(vis.offsets[0, 0]) + 1], vis.offsets)
    assert cut.cluster_vis(0, num_clusters=10).tolist() == [True] + [False] * 9


def test_an_empty_map_round_trips():
    loaded = bsp.load_bsp(bsp.write_bsp(bsp.Bsp()))
    assert loaded.entities == "" and len(loaded.planes) == 0
    assert loaded.visibility.num_clusters == 0


def test_many_points_find_the_leaves_one_point_does(room_bytes):
    room = bsp.load_bsp(room_bytes)
    rng = np.random.default_rng(3)
    # inside the room, in each wall and beyond, and exactly on a plane
    points = np.concatenate([rng.uniform(-ROOM_HALF - 40, ROOM_HALF + 40, (200, 3)),
                             [(ROOM_HALF, 0.0, 0.0), (0.0, 0.0, 0.0)]])
    leaves = bsp.point_leaves(room, points)
    assert leaves.tolist() == [bsp.point_leaf(room, point) for point in points]
    assert bsp.point_clusters(room, points).tolist() == [
        bsp.point_cluster(room, point) for point in points]
    assert bsp.point_clusters(room, [(0, 0, 0)]).tolist() == [0]
    assert len(bsp.point_leaves(room, np.zeros((0, 3)))) == 0
