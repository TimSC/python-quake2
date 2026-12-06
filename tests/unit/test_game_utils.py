"""The game's utilities: finding entities, firing targets, spawning and
freeing, and the vector helpers."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.limits import CS_CDTRACK
from quake2.game import main
from quake2.game import utils
from quake2.game.damage import MOD_TELEFRAG
from quake2.game.state import BODY_QUEUE_SIZE
from quake2.game.edict import SVF_MONSTER, Edict


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


@pytest.fixture
def world(monkeypatch):
    edicts = [Edict() for _ in range(12)]
    for i, ent in enumerate(edicts):
        ent.s.number = i
    log = []
    level = SimpleNamespace(time=10.0, total_secrets=2, total_goals=2, found_goals=1)
    gi = SimpleNamespace(
        dprintf=lambda fmt, *a: log.append(("dprintf", fmt % a if a else fmt)),
        centerprintf=lambda ent, fmt, *a: log.append(("center", fmt % a)),
        sound=lambda ent, channel, sound, *a: log.append(("sound", sound)),
        soundindex=lambda name: name, configstring=lambda i, s: log.append(("cs", i, s)),
        unlinkentity=lambda ent: None, error=lambda fmt, *a: log.append(("error", fmt % a)))
    monkeypatch.setattr(main.game, "edicts", edicts, raising=False)
    monkeypatch.setattr(main.game, "exports", SimpleNamespace(num_edicts=4), raising=False)
    monkeypatch.setattr(main.game, "persistent", SimpleNamespace(maxclients=1, maxentities=12),
                        raising=False)
    monkeypatch.setattr(main.game, "maxclients", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=0), raising=False)
    monkeypatch.setattr(main.game, "coop", SimpleNamespace(value=0), raising=False)
    monkeypatch.setattr(main.game, "level", level, raising=False)
    monkeypatch.setattr(main.game, "gi", gi, raising=False)
    return SimpleNamespace(edicts=edicts, log=log, level=level, glob=main.game.exports,
                           monkeypatch=monkeypatch)


def placed(world, i, **fields):
    ent = world.edicts[i]
    ent.inuse = True
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


def test_find_ignores_case_and_unused(world):
    a = placed(world, 1, targetname="Door")
    placed(world, 2, targetname="door").inuse = False
    c = placed(world, 3, targetname="DOOR")
    assert list(utils.find_all(main.game, "targetname", "door")) == [a, c]
    assert utils.find(main.game, a, "targetname", "door") is c
    assert utils.find(main.game, None, "targetname", None) is None


def test_find_radius_by_the_centre(world):
    near = placed(world, 1, solid=1, mins=vec(-16, -16, 0), maxs=vec(16, 16, 64))
    near.s.origin[:] = (100, 0, -32)  # its centre is (100, 0, 0)
    placed(world, 2, solid=0)  # not solid: never found
    assert utils.find_radius(main.game, None, vec(), 100) is near
    assert utils.find_radius(main.game, None, vec(), 99) is None


def test_a_delayed_use_waits(world):
    world.glob.num_edicts = 2
    source = placed(world, 1, delay=1.5, message="hi", target="t", killtarget="k")
    activator = placed(world, 0, svflags=0)
    utils.use_targets(main.game, source, activator)
    delayed = world.edicts[2]
    assert delayed.classname == "DelayedUse" and delayed.nextthink == 11.5
    assert delayed.think is utils.think_delay and delayed.activator is activator
    assert (delayed.message, delayed.target, delayed.killtarget) == ("hi", "t", "k")
    assert world.log == []  # nothing until it thinks


def test_using_targets(world):
    used = []
    activator = placed(world, 0, svflags=0)
    source = placed(world, 1, target="t", killtarget="k", message="Go", classname="trigger")
    secret = placed(world, 2, targetname="k", classname="target_secret")
    target = placed(world, 3, targetname="t", use=lambda game, *a: used.append(a))
    utils.use_targets(main.game, source, activator)
    assert ("center", "Go") in world.log and ("sound", "misc/talk1.wav") in world.log
    assert not secret.inuse and secret.classname == "freed" and world.level.total_secrets == 1
    assert used == [(target, source, activator)]
    # a monster isn't shown the message
    world.log.clear()
    activator.svflags = SVF_MONSTER
    utils.use_targets(main.game, source, activator)
    assert not [entry for entry in world.log if entry[0] == "center"]


def test_doors_leave_their_area_portals(world):
    used = []
    door = placed(world, 1, target="p", classname="func_door")
    placed(world, 2, targetname="p", classname="func_areaportal", use=lambda game,
           x: used.append(x))
    utils.use_targets(main.game, door, None)
    assert used == []


def test_the_last_goal_removed_stops_the_music(world):
    source = placed(world, 1, killtarget="g")
    placed(world, 2, targetname="g", classname="target_goal")
    utils.use_targets(main.game, source, None)
    assert world.level.total_goals == 1 and ("cs", CS_CDTRACK, "0") in world.log


@pytest.mark.parametrize(("vector", "angles"), [
    ((1, 0, 0), (0, 0, 0)), ((0, 1, 0), (0, 90, 0)), ((0, -1, 0), (0, 270, 0)),
    ((0, 0, 1), (-90, 0, 0)), ((0, 0, -1), (-270, 0, 0)),
    ((1, 1, 1), (-35, 45, 0)),  # truncated, as the C
    ((-1, -0.01, 0), (0, 181, 0)),  # -179.4 truncated to -179, then +360
])
def test_vector_to_angles(vector, angles):
    got = utils.vector_to_angles(vec(*vector))
    assert got.dtype == np.float32 and list(got) == list(angles)


def test_vector_to_yaw():
    assert utils.vector_to_yaw(vec(0, 5, 0)) == 90
    assert utils.vector_to_yaw(vec(0, -5, 0)) == -90  # as the C: not 270
    assert utils.vector_to_yaw(vec(-1, -1, 0)) == 225


def test_project_source():
    got = utils.project_source(vec(10, 20, 30), vec(8, 4, 2), vec(1, 0, 0), vec(0, -1, 0))
    assert got.dtype == np.float32 and list(got) == [18, 16, 32]


def test_set_movedir():
    ent = SimpleNamespace(s=SimpleNamespace(angles=vec(0, -1, 0)), movedir=vec())
    utils.set_movedir(ent)
    assert list(ent.movedir) == [0, 0, 1] and not ent.s.angles.any()
    ent.s.angles[:] = (0, -2, 0)
    utils.set_movedir(ent)
    assert list(ent.movedir) == [0, 0, -1]
    ent.s.angles[:] = (0, 90, 0)
    utils.set_movedir(ent)
    assert ent.movedir == pytest.approx([0, 1, 0], abs=1e-6)


def test_spawn_waits_before_reusing(world):
    freed = placed(world, 2)
    placed(world, 3)
    utils.free_edict(main.game, freed)
    assert not freed.inuse and freed.freetime == 10.0
    new = utils.spawn(main.game)
    assert new is world.edicts[4] and world.glob.num_edicts == 5  # not the one just freed
    world.level.time = 10.6
    assert utils.spawn(main.game) is freed and freed.classname == "noclass"


def test_when_full_the_recently_freed_are_used(world):
    world.glob.num_edicts = 12
    for i in range(2, 12):
        placed(world, i)
    utils.free_edict(main.game, world.edicts[5])
    assert utils.spawn_optional(main.game) is world.edicts[5]
    assert utils.spawn_optional(main.game) is None
    utils.spawn(main.game)
    assert world.log[-1] == ("error", "G_Spawn: no free edicts")


def test_players_and_bodies_are_never_freed(world):
    player = placed(world, 1)
    utils.free_edict(main.game, player)
    assert player.inuse
    body = placed(world, 3)
    world.monkeypatch.setattr(main.game, "coop", SimpleNamespace(value=1), raising=False)
    utils.free_edict(main.game, body)  # in the body queue
    assert body.inuse
    last_body = 1 + BODY_QUEUE_SIZE
    other = placed(world, last_body + 1)
    utils.free_edict(main.game, other)
    assert not other.inuse


def test_the_dead_touch_no_triggers(world):
    touched = []
    trigger = placed(world, 2, touch=lambda game, *a: touched.append(a))
    gone = placed(world, 3, touch=lambda game, *a: touched.append(a))
    gone.inuse = False

    def box_edicts(mins, maxs, out, size, area):
        out[:2] = [trigger, gone]
        return 2

    world.monkeypatch.setattr(main.game.gi, "box_edicts", box_edicts, raising=False)
    player = placed(world, 1, client=object(), health=0)
    utils.touch_triggers(main.game, player)
    assert touched == []
    player.health = 1
    utils.touch_triggers(main.game, player)
    assert touched == [(trigger, player, None, None)]


def test_kill_box(world, monkeypatch):
    victims = [SimpleNamespace(solid=0), SimpleNamespace(solid=3)]
    hit = []
    monkeypatch.setattr(utils.combat, "deal_damage",
                        lambda game, target, *a: hit.append((target, a[5], a[8])))
    queue = list(victims)
    world.monkeypatch.setattr(main.game.gi, "trace",
                              lambda *a: SimpleNamespace(ent=queue.pop(0) if queue else None),
                              raising=False)
    ent = placed(world, 1, mins=vec(), maxs=vec())
    # the first dies (no longer solid), the second survives: no room
    assert not utils.kill_box(main.game, ent)
    assert hit == [(victims[0], 100000, MOD_TELEFRAG), (victims[1], 100000,
                                                              MOD_TELEFRAG)]
    assert utils.kill_box(main.game, ent)
