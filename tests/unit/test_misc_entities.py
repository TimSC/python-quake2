"""The miscellaneous entities: gibs and debris, path corners, lights, walls,
explosives, the clock and its string, and the teleporters."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common import mathlib
from common.header import shared
from game import g_misc
from game.header import local
from game.header.game import SOLID_BSP, SOLID_NOT, SVF_NOCLIENT, Edict


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


@pytest.fixture
def world(monkeypatch):
    log = []
    configstrings = {}
    spawned = []
    freed = []
    gi = SimpleNamespace(
        configstring=configstrings.__setitem__, linkentity=lambda ent: None,
        setmodel=lambda ent, name: log.append(("model", name)), modelindex=lambda name: name,
        soundindex=lambda name: name, sound=lambda ent, ch, snd, *a: log.append(("sound", snd)),
        dprintf=lambda fmt, *a: log.append(fmt % a if a else fmt), unlinkentity=lambda e: None,
        write_byte=lambda b: log.append(("byte", b)), write_position=lambda p: None,
        multicast=lambda origin, to: None)
    main = g_misc.g_main
    for name, value in (("gi", gi), ("level", SimpleNamespace(time=10.0)),
                        ("deathmatch", SimpleNamespace(value=0)), ("sm_meat_index", 0)):
        monkeypatch.setattr(main, name, value, raising=False)

    def spawn():
        ent = Edict()
        ent.inuse = True
        spawned.append(ent)
        return ent

    monkeypatch.setattr(g_misc.g_utils, "spawn_optional", spawn)
    monkeypatch.setattr(g_misc.g_utils, "spawn", spawn)
    monkeypatch.setattr(g_misc.g_utils, "free_edict", freed.append)
    monkeypatch.setattr(g_misc, "gibsthisframe", 0)
    monkeypatch.setattr(g_misc, "debristhisframe", 0)
    return SimpleNamespace(log=log, configstrings=configstrings, spawned=spawned, freed=freed,
                           monkeypatch=monkeypatch, main=main)


def test_gibs_are_limited_each_frame(world):
    body = Edict()
    body.size[:] = (32, 32, 56)
    for _ in range(local.MAX_GIBS + 5):
        g_misc.throw_gib(body, "models/objects/gibs/sm_meat/tris.md2", 50, local.GIB_ORGANIC)
    assert len(world.spawned) == local.MAX_GIBS
    gib = world.spawned[0]
    assert gib.movetype == local.MOVETYPE_TOSS and gib.touch is g_misc.gib_touch
    # always some upwards, no more than 300 across
    assert 200 <= gib.velocity[2] <= 500 and abs(gib.velocity[0]) <= 300
    assert gib.die is g_misc.gib_die and gib.health == 250


def test_metal_gibs_bounce(world):
    g_misc.throw_gib(Edict(), "models/objects/gibs/sm_metal/tris.md2", 10, local.GIB_METALLIC)
    gib = world.spawned[0]
    assert gib.movetype == local.MOVETYPE_BOUNCE and gib.touch is None


def test_debris_are_limited_each_frame(world):
    for _ in range(local.MAX_DEBRIS + 3):
        g_misc.throw_debris(Edict(), "models/objects/debris1/tris.md2", 1, vec())
    assert len(world.spawned) == local.MAX_DEBRIS
    assert world.spawned[0].classname == "debris" and world.spawned[0].solid == SOLID_NOT


def test_a_switchable_light(world):
    light = Edict()
    light.targetname = "lamp"
    light.style = 32
    light.spawnflags = g_misc.START_OFF
    g_misc.spawn_light(light)
    assert world.configstrings[shared.CS_LIGHTS + 32] == "a"
    light.use(light, None, None)
    assert world.configstrings[shared.CS_LIGHTS + 32] == "m"
    plain = Edict()
    g_misc.spawn_light(plain)  # no targetname: not needed
    assert world.freed == [plain]


def test_a_toggled_wall(world, monkeypatch):
    monkeypatch.setattr(g_misc.g_utils, "kill_box", lambda ent: True)
    wall = Edict()
    wall.spawnflags = g_misc.WALL_START_ON
    g_misc.spawn_func_wall(wall)
    # START_ON needs TOGGLE, and a trigger spawn
    assert wall.spawnflags & g_misc.WALL_TOGGLE and wall.spawnflags & g_misc.WALL_TRIGGER_SPAWN
    assert "func_wall START_ON without TOGGLE\n" in world.log
    assert wall.solid == SOLID_BSP
    wall.use(wall, None, None)
    assert wall.solid == SOLID_NOT and wall.svflags & SVF_NOCLIENT and wall.use


def test_an_explosive_brushes_chunks(world, monkeypatch):
    thrown = []
    monkeypatch.setattr(g_misc, "throw_debris", lambda self, model, speed, origin: thrown.append(
        model))
    monkeypatch.setattr(g_misc.g_utils, "use_targets", lambda ent, activator: None)
    box = Edict()
    box.mass = 250
    box.size[:] = (64, 64, 64)
    g_misc.func_explosive_explode(box, box, Edict(), 100, vec())
    # two big chunks, ten small
    assert thrown.count("models/objects/debris1/tris.md2") == 2
    assert thrown.count("models/objects/debris2/tris.md2") == 10
    assert world.freed == [box]  # no damage: no explosion


def test_the_clock_counts_down_and_fires(world, monkeypatch):
    fired = []
    monkeypatch.setattr(g_misc.g_utils, "use_targets", lambda ent, activator: fired.append(
        ent.target))
    chars = []
    master = Edict()
    master.inuse = True
    master.classname = "target_string"
    previous = master
    for i in range(1, 6):
        char = Edict()
        char.inuse = True
        char.count = i
        previous.teamchain = char
        previous = char
        chars.append(char)
    master.teammaster = master
    clock = Edict()
    clock.target = "display"
    clock.pathtarget = "boom"
    clock.count = 2
    clock.style = g_misc.CLOCK_TYPE_MS
    clock.spawnflags = g_misc.FUNC_CLOCK_SF_DOWN
    clock.enemy = master
    g_misc.spawn_func_clock(clock)
    assert clock.health == 2 and clock.nextthink == 11.0
    g_misc.func_clock_think(clock)
    # " 0:02": blank, 0, colon, 0, 2
    assert [c.s.frame for c in chars] == [g_misc.TARGET_CHAR_BLANK, 0, g_misc.TARGET_CHAR_COLON,
                                          0, 2]
    for _ in range(2):  # 1, 0, then -1: done
        g_misc.func_clock_think(clock)
    assert fired == ["boom"] and clock.target == "display"
    assert clock.think is g_misc.g_utils.free_edict


def test_clock_strings():
    assert g_misc._clock_counter(g_misc.CLOCK_TYPE_S, 7, 16) == " 7"
    assert g_misc._clock_counter(g_misc.CLOCK_TYPE_HMS, 3725, 16) == " 1:02:05"


def test_the_teleporter(world, monkeypatch):
    monkeypatch.setattr(g_misc.g_utils, "kill_box", lambda ent: True)
    dest = Edict()
    dest.s.origin[:] = (100, 200, 300)
    dest.s.angles[:] = (0, 90, 0)
    monkeypatch.setattr(g_misc.g_utils, "find", lambda start, field, match: dest)
    disc = Edict()
    disc.target = "there"
    g_misc.spawn_misc_teleporter(disc)
    trigger = world.spawned[0]
    assert trigger.touch is g_misc.teleporter_touch and trigger.owner is disc
    player = Edict()
    player.client = SimpleNamespace(ps=SimpleNamespace(
        pmove=SimpleNamespace(pm_time=0, pm_flags=0, delta_angles=[0, 0, 0]), viewangles=vec()),
        resp=SimpleNamespace(cmd_angles=vec()), v_angle=vec())
    player.velocity[:] = (50, 0, 0)
    trigger.touch(trigger, player, None, None)
    assert list(player.s.origin) == [100, 200, 310] and not player.velocity.any()
    assert player.s.event == shared.EntityEvent.PLAYER_TELEPORT == disc.s.event
    assert player.client.ps.pmove.pm_time == 20
    assert player.client.ps.pmove.delta_angles[1] == mathlib.angle_to_short(90)


def test_a_dead_soldiers_pose(world):
    soldier = Edict()
    soldier.spawnflags = 8
    g_misc.spawn_misc_deadsoldier(soldier)
    assert soldier.s.frame == 3 and soldier.deadflag == local.DEAD_DEAD
