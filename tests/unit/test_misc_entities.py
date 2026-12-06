"""The miscellaneous entities: gibs and debris, path corners, lights, walls,
explosives, the clock and its string, and the teleporters."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared import vectors
from quake2.shared.effects import EntityEvent
from quake2.shared.limits import CS_LIGHTS
from quake2.game import main
from quake2.game.entities import misc
from quake2.game.entities import clock
from quake2.game import gibs
from quake2.game.entities import props
from quake2.game.damage import GIB_METALLIC, GIB_ORGANIC, MAX_DEBRIS, MAX_GIBS
from quake2.game.edict import DEAD_DEAD, MOVETYPE_BOUNCE, MOVETYPE_TOSS
from quake2.game.edict import SOLID_BSP, SOLID_NOT, SVF_NOCLIENT, Edict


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
    for name, value in (("gi", gi), ("level", SimpleNamespace(time=10.0)),
                        ("deathmatch", SimpleNamespace(value=0)), ("sm_meat_index", 0)):
        monkeypatch.setattr(main.game, name, value, raising=False)

    def spawn(game):
        ent = Edict()
        ent.inuse = True
        spawned.append(ent)
        return ent

    monkeypatch.setattr(misc.utils, "spawn_optional", spawn)
    monkeypatch.setattr(misc.utils, "spawn", spawn)
    monkeypatch.setattr(misc.utils, "free_edict", lambda game, x: freed.append(x))
    monkeypatch.setattr(main.game, "gibs_this_frame", 0)
    monkeypatch.setattr(main.game, "debris_this_frame", 0)
    return SimpleNamespace(log=log, configstrings=configstrings, spawned=spawned, freed=freed,
                           monkeypatch=monkeypatch, main=main)


def test_gibs_are_limited_each_frame(world):
    body = Edict()
    body.size[:] = (32, 32, 56)
    for _ in range(MAX_GIBS + 5):
        gibs.throw_gib(main.game, body, "models/objects/gibs/sm_meat/tris.md2", 50,
                       GIB_ORGANIC)
    assert len(world.spawned) == MAX_GIBS
    gib = world.spawned[0]
    assert gib.movetype == MOVETYPE_TOSS and gib.touch is gibs.gib_touch
    # always some upwards, no more than 300 across
    assert 200 <= gib.velocity[2] <= 500 and abs(gib.velocity[0]) <= 300
    assert gib.die is gibs.gib_die and gib.health == 250


def test_metal_gibs_bounce(world):
    gibs.throw_gib(main.game, Edict(), "models/objects/gibs/sm_metal/tris.md2", 10,
                   GIB_METALLIC)
    gib = world.spawned[0]
    assert gib.movetype == MOVETYPE_BOUNCE and gib.touch is None


def test_debris_are_limited_each_frame(world):
    for _ in range(MAX_DEBRIS + 3):
        gibs.throw_debris(main.game, Edict(), "models/objects/debris1/tris.md2", 1, vec())
    assert len(world.spawned) == MAX_DEBRIS
    assert world.spawned[0].classname == "debris" and world.spawned[0].solid == SOLID_NOT


def test_a_switchable_light(world):
    light = Edict()
    light.targetname = "lamp"
    light.style = 32
    light.spawnflags = misc.START_OFF
    misc.spawn_light(main.game, light)
    assert world.configstrings[CS_LIGHTS + 32] == "a"
    light.use(main.game, light, None, None)
    assert world.configstrings[CS_LIGHTS + 32] == "m"
    plain = Edict()
    misc.spawn_light(main.game, plain)  # no targetname: not needed
    assert world.freed == [plain]


def test_a_toggled_wall(world, monkeypatch):
    monkeypatch.setattr(misc.utils, "kill_box", lambda game, ent: True)
    wall = Edict()
    wall.spawnflags = misc.WALL_START_ON
    misc.spawn_func_wall(main.game, wall)
    # START_ON needs TOGGLE, and a trigger spawn
    assert wall.spawnflags & misc.WALL_TOGGLE and wall.spawnflags & misc.WALL_TRIGGER_SPAWN
    assert "func_wall START_ON without TOGGLE\n" in world.log
    assert wall.solid == SOLID_BSP
    wall.use(main.game, wall, None, None)
    assert wall.solid == SOLID_NOT and wall.svflags & SVF_NOCLIENT and wall.use


def test_an_explosive_brushes_chunks(world, monkeypatch):
    thrown = []
    monkeypatch.setattr(gibs, "throw_debris", lambda game, self, model, speed,
                        origin: thrown.append(
        model))
    monkeypatch.setattr(misc.utils, "use_targets", lambda game, ent, activator: None)
    box = Edict()
    box.mass = 250
    box.size[:] = (64, 64, 64)
    misc.func_explosive_explode(main.game, box, box, Edict(), 100, vec())
    # two big chunks, ten small
    assert thrown.count("models/objects/debris1/tris.md2") == 2
    assert thrown.count("models/objects/debris2/tris.md2") == 10
    assert world.freed == [box]  # no damage: no explosion


def test_the_clock_counts_down_and_fires(world, monkeypatch):
    fired = []
    monkeypatch.setattr(misc.utils, "use_targets", lambda game, ent, activator: fired.append(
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
    timer = Edict()
    timer.target = "display"
    timer.pathtarget = "boom"
    timer.count = 2
    timer.style = clock.CLOCK_TYPE_MS
    timer.spawnflags = clock.FUNC_CLOCK_SF_DOWN
    timer.enemy = master
    clock.spawn_func_clock(main.game, timer)
    assert timer.health == 2 and timer.nextthink == 11.0
    clock.func_clock_think(main.game, timer)
    # " 0:02": blank, 0, colon, 0, 2
    assert [c.s.frame for c in chars] == [clock.TARGET_CHAR_BLANK, 0, clock.TARGET_CHAR_COLON,
                                          0, 2]
    for _ in range(2):  # 1, 0, then -1: done
        clock.func_clock_think(main.game, timer)
    assert fired == ["boom"] and timer.target == "display"
    assert timer.think is misc.utils.free_edict


def test_clock_strings():
    assert clock._clock_counter(clock.CLOCK_TYPE_S, 7, 16) == " 7"
    assert clock._clock_counter(clock.CLOCK_TYPE_HMS, 3725, 16) == " 1:02:05"


def test_the_teleporter(world, monkeypatch):
    monkeypatch.setattr(misc.utils, "kill_box", lambda game, ent: True)
    dest = Edict()
    dest.s.origin[:] = (100, 200, 300)
    dest.s.angles[:] = (0, 90, 0)
    monkeypatch.setattr(misc.utils, "find", lambda game, start, field, match: dest)
    disc = Edict()
    disc.target = "there"
    misc.spawn_misc_teleporter(main.game, disc)
    trigger = world.spawned[0]
    assert trigger.touch is misc.teleporter_touch and trigger.owner is disc
    player = Edict()
    player.client = SimpleNamespace(ps=SimpleNamespace(
        pmove=SimpleNamespace(pm_time=0, pm_flags=0, delta_angles=[0, 0, 0]), viewangles=vec()),
        resp=SimpleNamespace(cmd_angles=vec()), v_angle=vec())
    player.velocity[:] = (50, 0, 0)
    trigger.touch(main.game, trigger, player, None, None)
    assert list(player.s.origin) == [100, 200, 310] and not player.velocity.any()
    assert player.s.event == EntityEvent.PLAYER_TELEPORT == disc.s.event
    assert player.client.ps.pmove.pm_time == 20
    assert player.client.ps.pmove.delta_angles[1] == vectors.angle_to_short(90)


def test_a_dead_soldiers_pose(world):
    soldier = Edict()
    soldier.spawnflags = 8
    props.spawn_misc_deadsoldier(main.game, soldier)
    assert soldier.s.frame == 3 and soldier.deadflag == DEAD_DEAD
