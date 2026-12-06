"""The collision model on a map built in code: a floor slab, z from -64 to 0
and x, y from -512 to 512, split from the space above by one node."""

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.engine import collision
from quake2.shared.contents import CONTENTS_MONSTER, CONTENTS_SOLID, MASK_PLAYERSOLID, MASK_SOLID, MASK_WATER
from tests.unit.shared_engine import engine
from q2data import bsp as q2bsp

SOLID = CONTENTS_SOLID
PLAYER_MINS = (-16, -16, -24)
PLAYER_MAXS = (16, 16, 32)


def vec(*v):
    return np.array(v, dtype=np.float32)


def floor_map() -> bytes:
    planes = np.array([((0, 0, 1), 0, 2), ((0, 0, -1), 64, 5), ((1, 0, 0), 512, 0),
                       ((-1, 0, 0), 512, 3), ((0, 1, 0), 512, 1), ((0, -1, 0), 512, 4)],
                      dtype=q2bsp.PLANE)
    nodes = np.zeros(1, dtype=q2bsp.NODE)
    nodes[0]["plane"] = 0
    nodes[0]["children"] = (-2, -1)  # above: leaf 1 (empty), below: leaf 0 (solid)
    leafs = np.zeros(2, dtype=q2bsp.LEAF)
    leafs[0]["contents"] = SOLID
    leafs[0]["num_leaf_brushes"] = 1
    leafs[1]["area"] = 1
    texinfo = np.zeros(1, dtype=q2bsp.TEXINFO)
    texinfo[0]["texture"] = b"e1u1/floor"
    brushes = np.array([(0, 6, SOLID)], dtype=q2bsp.BRUSH)
    sides = np.array([(i, 0) for i in range(6)], dtype=q2bsp.BRUSH_SIDE)
    models = np.zeros(1, dtype=q2bsp.MODEL)
    models[0]["mins"] = (-512, -512, -64)
    models[0]["maxs"] = (512, 512, 0)
    areas = np.zeros(2, dtype=q2bsp.AREA)
    return q2bsp.write_bsp(q2bsp.Bsp(
        entities='{\n"classname" "worldspawn"\n}\n', planes=planes, nodes=nodes,
        texinfo=texinfo, leafs=leafs, leaf_brushes=np.array([0], dtype="<u2"),
        models=models, brushes=brushes, brush_sides=sides, areas=areas))


@pytest.fixture(scope="module")
def world():
    data = floor_map()
    mp = pytest.MonkeyPatch()
    mp.setattr(engine.filesystem, "load_file", lambda name: (len(data), data))
    model = collision.CollisionModel(engine)
    cmodel, checksum = model.load_map("maps/floor.bsp", False)
    mp.undo()
    model.cmodel = cmodel
    model.checksum = checksum
    return model


def test_the_map_loads(world):
    assert world.numcmodels == 1 and world.cmodel is world.cmodels[0]
    assert list(world.cmodel.mins) == [-513, -513, -65]  # spread by a pixel
    assert world.entity_string.startswith("{") and world.checksum
    assert world.surfaces[0].c.name == "e1u1/floor"


def test_the_contents_and_leafs(world):
    assert world.point_contents(vec(0, 0, 10), 0) == 0
    assert world.point_contents(vec(0, 0, -10), 0) == SOLID
    assert world.point_leafnum(vec(0, 0, 10)) == 1 and world.leaf_area(1) == 1
    leafs, topnode = world.box_leafnums(vec(-8, -8, -8), vec(8, 8, 8), 64)
    assert sorted(leafs) == [0, 1] and topnode == 0  # it straddles the floor
    leafs, topnode = world.box_leafnums(vec(-8, -8, 8), vec(8, 8, 16), 64)
    assert leafs == [1] and topnode == -1


def test_a_player_falls_onto_the_floor(world):
    trace = world.box_trace(vec(0, 0, 100), vec(0, 0, -100), vec(*PLAYER_MINS),
                            vec(*PLAYER_MAXS), 0, MASK_PLAYERSOLID)
    # stopped 1/32 above it, on the floor's top plane
    assert trace.endpos[2] == pytest.approx(24 + collision.DIST_EPSILON, abs=1e-3)
    assert list(trace.plane.normal) == [0, 0, 1] and trace.contents == SOLID
    assert not trace.startsolid and 0 < trace.fraction < 1


def test_a_point_trace(world):
    trace = world.box_trace(vec(10, 0, 50), vec(10, 0, -50), vec(0, 0, 0), vec(0, 0, 0), 0,
                            MASK_SOLID)
    assert trace.endpos[2] == pytest.approx(collision.DIST_EPSILON, abs=1e-3)
    clear = world.box_trace(vec(0, 0, 50), vec(100, 0, 50), vec(0, 0, 0), vec(0, 0, 0), 0,
                            MASK_SOLID)
    assert clear.fraction == 1 and list(clear.endpos) == [100, 0, 50]


def test_starting_inside_the_floor(world):
    stuck = world.box_trace(vec(0, 0, -30), vec(0, 0, -30), vec(*PLAYER_MINS), vec(*PLAYER_MAXS),
                            0, MASK_PLAYERSOLID)
    assert stuck.startsolid and stuck.allsolid and stuck.fraction == 0
    # the contents mask decides what blocks
    water_only = world.box_trace(vec(0, 0, 100), vec(0, 0, -100), vec(0, 0, 0), vec(0, 0, 0),
                                 0, MASK_WATER)
    assert water_only.fraction == 1


def test_each_trace_is_its_own(world):
    first = world.box_trace(vec(0, 0, 100), vec(0, 0, -100), vec(0, 0, 0), vec(0, 0, 0), 0,
                            MASK_SOLID)
    world.box_trace(vec(0, 0, 100), vec(0, 0, 200), vec(0, 0, 0), vec(0, 0, 0), 0,
                    MASK_SOLID)
    assert first.fraction < 1  # a copy, as the C returns it by value


def test_a_box_hull(world):
    # an entity without a model of its own: a box of monster contents
    headnode = world.headnode_for_box(vec(-10, -10, 0), vec(10, 10, 20))
    trace = world.transformed_box_trace(vec(-100, 0, 10), vec(100, 0, 10), vec(0, 0, 0),
                                        vec(0, 0, 0), headnode, MASK_PLAYERSOLID,
                                        vec(200, 0, 0), vec(0, 0, 0))
    assert trace.fraction == 1  # the box is at x 190..210
    trace = world.transformed_box_trace(vec(100, 0, 10), vec(300, 0, 10), vec(0, 0, 0),
                                        vec(0, 0, 0), headnode, MASK_PLAYERSOLID,
                                        vec(200, 0, 0), vec(0, 0, 0))
    assert trace.endpos[0] == pytest.approx(190 - collision.DIST_EPSILON, abs=1e-3)
    assert list(trace.plane.normal) == [-1, 0, 0]
    contents = world.transformed_point_contents(vec(200, 0, 10), headnode, vec(200, 0, 0),
                                                vec(0, 0, 0))
    assert contents == CONTENTS_MONSTER


def test_the_areas(world):
    assert world.areas_connected(1, 1)
    bits = bytearray(4)
    assert world.write_area_bits(bits, 1) == 1 and bits[0] & 2
