"""The weapons' shots: missiles' touches, grenades, the rail and the BFG's
explosion."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.contents import SURF_SKY
from quake2.shared.effects import TempEvent
from quake2.game import main
from quake2.game import shots
from quake2.game.damage import MOD_BFG_EFFECT, MOD_HANDGRENADE, MOD_HELD_GRENADE, MOD_HG_SPLASH, MOD_HYPERBLASTER, MOD_RAILGUN, MOD_ROCKET, MOD_R_SPLASH
from quake2.game.edict import SOLID_BBOX, SVF_MONSTER


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


class Edict(SimpleNamespace):
    __eq__ = object.__eq__  # as the game's: compared by identity
    __hash__ = object.__hash__


def entity(**fields):
    ent = Edict(s=SimpleNamespace(origin=vec(), angles=vec(), old_origin=vec(), effects=0,
                                  renderfx=0, modelindex=0, sound=0, frame=0, skinnum=0),
                velocity=vec(), avelocity=vec(), movedir=vec(), mins=vec(), maxs=vec(),
                absmin=vec(), absmax=vec(), size=vec(), owner=None, client=None, svflags=0,
                takedamage=0, flags=0, solid=0, classname="thing", spawnflags=0, enemy=None,
                waterlevel=0, groundentity=None, health=100)
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


@pytest.fixture
def world(monkeypatch):
    log = []
    gi = SimpleNamespace(
        write_byte=lambda b: log.append(("byte", b)), write_position=lambda p: None,
        write_dir=lambda d: None, multicast=lambda origin, to: log.append(("multicast", to)),
        sound=lambda ent, ch, snd, *a: log.append(("sound", snd)), soundindex=lambda s: s,
        modelindex=lambda m: m, linkentity=lambda ent: None, pointcontents=lambda p: 0,
        trace=lambda *a: SimpleNamespace(fraction=1.0, ent=None, endpos=vec(), contents=0,
                                         surface=None, plane=SimpleNamespace(normal=vec())))
    hurt = []
    radius = []
    freed = []
    spawned = []
    for name, value in (("gi", gi), ("level", SimpleNamespace(time=10.0)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop", SimpleNamespace(value=0))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    monkeypatch.setattr(shots.combat, "deal_damage",
                        lambda game, target, inflictor, attacker, d, p, n, damage, kick, dflags, mod:
                        hurt.append((target, damage, mod)))
    monkeypatch.setattr(shots.combat, "deal_radius_damage",
                        lambda game, inflictor, attacker, damage, ignore, r, mod:
                        radius.append((damage, ignore, mod)))
    monkeypatch.setattr(shots.utils, "free_edict", lambda game, x: freed.append(x))

    def spawn(game):
        ent = entity()
        spawned.append(ent)
        return ent

    monkeypatch.setattr(shots.utils, "spawn", spawn)
    return SimpleNamespace(log=log, hurt=hurt, radius=radius, freed=freed, spawned=spawned,
                           gi=gi, monkeypatch=monkeypatch)


def test_a_missile_passes_its_owner_and_is_lost_in_the_sky(world):
    owner = entity()
    rocket = entity(owner=owner, dmg=100, radius_dmg=120, dmg_radius=120)
    shots.rocket_touch(main.game, rocket, owner, None, None)
    assert world.freed == [] and world.hurt == []
    sky = SimpleNamespace(flags=SURF_SKY)
    shots.rocket_touch(main.game, rocket, entity(), None, sky)
    assert world.freed == [rocket] and world.radius == []


def test_a_rocket_hits(world):
    target = entity(takedamage=1)
    rocket = entity(dmg=100, radius_dmg=120, dmg_radius=120)
    shots.rocket_touch(main.game, rocket, target, None, None)
    assert world.hurt == [(target, 100, MOD_ROCKET)]
    # the radius damage passes over what it hit
    assert world.radius == [(120, target, MOD_R_SPLASH)] and world.freed == [rocket]
    assert ("byte", TempEvent.ROCKET_EXPLOSION) in world.log


def test_a_hyperblaster_bolt(world):
    target = entity(takedamage=1)
    bolt = entity(dmg=15, spawnflags=shots.HYPERBLASTER_BOLT)
    shots.blaster_touch(main.game, bolt, target, None, None)
    assert world.hurt == [(target, 15, MOD_HYPERBLASTER)]


def test_a_grenade_bounces_then_explodes(world, monkeypatch):
    monkeypatch.setattr(shots, "random", lambda game: 0.7)
    grenade = entity(spawnflags=shots.HAND_GRENADE, dmg=125, dmg_radius=165)
    shots.grenade_touch(main.game, grenade, entity(), None, None)
    assert ("sound", "weapons/hgrenb1a.wav") in world.log and world.freed == []
    target = entity(takedamage=1, maxs=vec(16, 16, 32), mins=vec(-16, -16, -24))
    target.s.origin[:] = (40, 0, -4)  # its centre 40 away
    shots.grenade_touch(main.game, grenade, target, None, None)
    assert world.hurt == [(target, 105, MOD_HANDGRENADE)]
    assert world.radius == [(125, target, MOD_HG_SPLASH)] and world.freed == [grenade]


def test_a_held_grenade_goes_off_in_the_hand(world):
    thrower = entity()
    shots.fire_grenade2(main.game, thrower, vec(), vec(1, 0, 0), 125, 400, 0.0, 165, True)
    grenade = world.spawned[0]
    assert grenade.spawnflags == shots.HAND_GRENADE | shots.HELD_GRENADE
    assert world.radius[0][2] == MOD_HELD_GRENADE and world.freed == [grenade]


def test_a_rocket_is_fired(world):
    shooter = entity()
    shots.fire_rocket(main.game, shooter, vec(1, 2, 3), vec(1, 0, 0), 100, 650, 120, 120)
    rocket = world.spawned[0]
    assert list(rocket.s.origin) == [1, 2, 3] and list(rocket.velocity) == [650, 0, 0]
    assert rocket.touch is shots.rocket_touch and rocket.owner is shooter
    assert rocket.nextthink == pytest.approx(10.0 + 8000 / 650)
    assert rocket.s.modelindex == "models/objects/rocket/tris.md2"
    assert rocket.s.sound == "weapons/rockfly.wav" and rocket.classname == "rocket"


def test_the_rail_goes_through_monsters(world):
    first = entity(svflags=SVF_MONSTER, takedamage=1)
    second = entity(solid=SOLID_BBOX, takedamage=1)  # a gib, say
    wall = entity()
    hits = iter([first, second, wall])

    def trace(*a):
        return SimpleNamespace(fraction=0.5, ent=next(hits), endpos=vec(), contents=0,
                               plane=SimpleNamespace(normal=vec()))

    world.gi.trace = trace
    shooter = entity()
    shots.fire_rail(main.game, shooter, vec(), vec(1, 0, 0), 100, 200)
    assert world.hurt == [(first, 100, MOD_RAILGUN), (second, 100, MOD_RAILGUN)]


def test_the_bfg_explosion_spares_its_owner(world, monkeypatch):
    owner = entity(takedamage=1)
    near = entity(takedamage=1)
    near.s.origin[:] = (100, 0, 0)
    found = iter([owner, near, None])
    monkeypatch.setattr(shots.utils, "find_radius", lambda game, start, origin, r: next(found))
    monkeypatch.setattr(shots.combat, "can_damage", lambda game, target, inflictor: True)
    bfg = entity(owner=owner, radius_dmg=200, dmg_radius=1000)
    shots.bfg_explode(main.game, bfg)
    # 200 * (1 - sqrt(100 / 1000))
    assert world.hurt == [(near, 136, MOD_BFG_EFFECT)]
    assert bfg.s.frame == 1 and bfg.nextthink == pytest.approx(10.1)
