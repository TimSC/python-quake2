"""The entities' physics: thinking, sliding along planes, the brush models'
real bounds, pushing and carrying, tossing and bouncing, and the monsters'
friction."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import main
from quake2.game import physics
from quake2.game.edict import MOVETYPE_BOUNCE, MOVETYPE_NONE, MOVETYPE_PUSH, MOVETYPE_STEP, MOVETYPE_TOSS
from quake2.game.edict import SOLID_BSP, SOLID_NOT


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


class Edict(SimpleNamespace):
    __eq__ = object.__eq__  # as the game's: compared by identity
    __hash__ = object.__hash__


def entity(**fields):
    ent = Edict(s=SimpleNamespace(origin=vec(), angles=vec(), effects=0, number=0),
                velocity=vec(), avelocity=vec(), mins=vec(), maxs=vec(), absmin=vec(),
                absmax=vec(), inuse=True, solid=SOLID_NOT, touch=None, think=None,
                nextthink=0.0, groundentity=None, flags=0, svflags=0, clipmask=0,
                classname="thing", health=0, teamchain=None, movetype=MOVETYPE_TOSS,
                gravity=1.0, watertype=0, waterlevel=0, prethink=None, blocked=None,
                linkcount=0, area=SimpleNamespace(prev=True), client=None)
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


def plane(*normal, kind=0):
    return SimpleNamespace(normal=vec(*normal), type=kind)


def trace(fraction=1.0, endpos=(0, 0, 0), normal=(0, 0, 1), ent=None, **fields):
    values = dict(fraction=fraction, endpos=vec(*endpos), plane=plane(*normal), ent=ent,
                  allsolid=False, startsolid=False, surface=None, contents=0)
    values.update(fields)
    return SimpleNamespace(**values)


@pytest.fixture
def world(monkeypatch):
    log = []
    traces = []
    gi = SimpleNamespace(trace=lambda *a: traces.pop(0) if traces else trace(),
                         linkentity=lambda ent: None, pointcontents=lambda p: 0,
                         positioned_sound=lambda *a: log.append(("splash", a[3])),
                         sound=lambda ent, ch, snd, *a: log.append(("sound", snd)),
                         soundindex=lambda name: name, dprintf=lambda *a: log.append(a),
                         box_edicts=lambda *a: 0)
    for name, value in (("gi", gi), ("level", SimpleNamespace(time=10.0, framenum=50)),
                        ("sv_gravity", SimpleNamespace(value=800)),
                        ("sv_maxvelocity", SimpleNamespace(value=2000)),
                        ("edicts", [entity(classname="worldspawn")]),
                        ("exports", SimpleNamespace(num_edicts=1)),
                        ("maxclients", SimpleNamespace(value=1))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    return SimpleNamespace(traces=traces, log=log, monkeypatch=monkeypatch, main=main)


def test_run_think_on_time(world):
    thought = []
    ent = entity(think=lambda game, x: thought.append(x),
                 nextthink=10.0005)  # within a millisecond
    assert not physics.run_think(main.game, ent) and thought == [ent] and ent.nextthink == 0
    ent.nextthink = 10.2
    assert physics.run_think(main.game, ent) and len(thought) == 1


def test_clip_velocity():
    # along the floor; with a bounce, off it
    assert list(physics.clip_velocity(vec(100, 0, -50), vec(0, 0, 1), 1)) == [100, 0, 0]
    assert list(physics.clip_velocity(vec(100, 0, -50), vec(0, 0, 1), 1.5)) == [100, 0, 25]
    # the tiny components stop
    assert list(physics.clip_velocity(vec(0.05, 0, -50), vec(0, 0, 1), 1)) == [0, 0, 0]


def test_fly_move_slides_and_lands(world):
    floor = entity(solid=SOLID_BSP, linkcount=7)
    ent = entity(velocity=vec(100, 0, -100))
    world.traces[:] = [trace(0.5, (5, 0, -5), (0, 0, 1), ent=floor), trace(1.0, (10, 0, -5))]
    blocked = physics.fly_move(main.game, ent, 0.1, 0)
    assert blocked == physics.BLOCKED_FLOOR
    assert ent.groundentity is floor and ent.groundentity_linkcount == 7
    assert list(ent.velocity) == [100, 0, 0] and list(ent.s.origin) == [10, 0, -5]


def test_fly_move_trapped(world):
    ent = entity(velocity=vec(100, 0, 0))
    world.traces[:] = [trace(0.0, allsolid=True)]
    assert physics.fly_move(main.game, ent, 0.1, 0) == physics.TRAPPED and not ent.velocity.any()


def test_a_turned_brush_models_real_bounds():
    door = entity(mins=vec(0, 0, 0), maxs=vec(100, 10, 50))
    door.s.origin[:] = (10, 20, 30)
    door.s.angles[:] = (0, 90, 0)  # a quarter turn round z
    mins, maxs = physics.real_bounding_box(door)
    assert mins == pytest.approx([0, 20, 30], abs=1e-4)
    assert maxs == pytest.approx([10, 120, 80], abs=1e-4)


def test_a_push_snaps_to_eighths_and_carries_riders(world):
    lift = entity(movetype=MOVETYPE_PUSH, mins=vec(-64, -64, 0), maxs=vec(64, 64, 8))
    rider = entity(movetype=MOVETYPE_STEP, groundentity=lift)
    rider.s.origin[:] = (0, 0, 32)
    world.main.game.edicts[:] = [world.main.game.edicts[0], lift, rider]
    world.main.game.exports.num_edicts = 3
    move = vec(0, 0, 10.06)
    physics.pushed.clear()
    assert physics.push(main.game, lift, move, vec()) is None
    assert move[2] == 10.0  # the nearest eighth
    assert lift.s.origin[2] == 10 and rider.s.origin[2] == 42


def test_a_blocked_push_puts_everything_back(world):
    door = entity(movetype=MOVETYPE_PUSH, maxs=vec(64, 64, 64),
                  blocked=lambda game, part, other: blocked.append(other), nextthink=11.0)
    blocked = []
    crate = entity(movetype=MOVETYPE_TOSS, absmin=vec(10, 10, 10), absmax=vec(20, 20, 20))
    world.main.game.edicts[:] = [world.main.game.edicts[0], door, crate]
    world.main.game.exports.num_edicts = 3
    door.velocity[:] = (100, 0, 0)
    # the crate is in the way wherever it goes
    world.main.game.gi.trace = lambda *a: trace(startsolid=True)
    physics.physics_pusher(main.game, door)
    assert blocked == [crate] and list(door.s.origin) == [0, 0, 0]
    assert list(crate.s.origin) == [0, 0, 0] and door.nextthink == pytest.approx(11.1)


def test_a_toss_falls_and_rests(world):
    floor = entity(solid=SOLID_BSP, linkcount=3)
    gib = entity(velocity=vec(0, 0, -100))
    world.traces[:] = [trace(0.5, (0, 0, -5), (0, 0, 1), ent=floor, plane=plane(0, 0, 1,
                                                                              kind=2))]
    physics.physics_toss(main.game, gib)
    assert gib.groundentity is floor and not gib.velocity.any()
    assert list(gib.s.origin) == [0, 0, -5]


def test_a_bounce_keeps_going_while_fast(world):
    grenade = entity(movetype=MOVETYPE_BOUNCE, velocity=vec(0, 0, -400))
    world.traces[:] = [trace(0.5, (0, 0, -20), ent=entity())]
    physics.physics_toss(main.game, grenade)
    # gravity first (-80), then bounced at 1.5: up at 240
    assert grenade.groundentity is None and grenade.velocity[2] == pytest.approx(240)


def test_splashes_but_not_at_the_start(world):
    ent = entity(velocity=vec(0, 0, -10))
    world.main.game.gi.pointcontents = lambda p: 8  # CONTENTS_WATER
    physics.physics_toss(main.game, ent)
    assert ("splash", "misc/h2ohit1.wav") in world.log and ent.waterlevel == 1
    world.log.clear()
    world.main.game.level.framenum = 2
    fresh = entity(velocity=vec(0, 0, -10))
    physics.physics_toss(main.game, fresh)
    assert world.log == []


def test_monsters_slow_on_the_ground(world, monkeypatch):
    monkeypatch.setattr(physics.common, "check_ground", lambda game, ent: None)
    monster = entity(movetype=MOVETYPE_STEP, groundentity=entity(), health=100,
                     velocity=vec(300, 0, 0))
    physics.physics_step(main.game, monster)
    # 300 less 0.1 * 300 * 6
    assert monster.velocity[0] == pytest.approx(120)


def test_a_bad_movetype_becomes_none(world):
    thought = []
    ent = entity(movetype=99, think=lambda game, x: thought.append(x), nextthink=1.0)
    physics.run_entity(main.game, ent)
    assert ent.movetype == MOVETYPE_NONE and thought == [ent]
