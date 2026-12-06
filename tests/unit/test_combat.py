"""Damage and death: armor, power armor, god mode, knockback, the monsters'
anger, killing and radius damage."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.game_api import DF_NO_FRIENDLY_FIRE
from quake2.game import main
from quake2.game import combat, items
from quake2.game.damage import DAMAGE_NO_PROTECTION, MOD_BLASTER, MOD_FRIENDLY_FIRE, MOD_R_SPLASH
from quake2.game.edict import FL_GODMODE, FL_NO_KNOCKBACK, MOVETYPE_PUSH, MOVETYPE_STEP
from quake2.game.item_flags import POWER_ARMOR_NONE, POWER_ARMOR_SCREEN
from quake2.game.edict import SVF_MONSTER


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


class Edict(SimpleNamespace):
    __eq__ = object.__eq__  # as the game's: compared by identity
    __hash__ = object.__hash__


def entity(**fields):
    info = SimpleNamespace(aiflags=0, power_armor_type=POWER_ARMOR_NONE,
                           power_armor_power=0)
    ent = Edict(s=SimpleNamespace(origin=vec(), angles=vec()), monsterinfo=info, client=None,
                takedamage=1, health=100, flags=0, svflags=0, movetype=MOVETYPE_STEP,
                mass=200, velocity=vec(), enemy=None, oldenemy=None, classname="thing",
                deadflag=0, pain=None, die=None, pain_debounce_time=0.0, mins=vec(),
                maxs=vec(), absmin=vec(), absmax=vec(), owner=None, touch=None)
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


def player(**fields):
    inventory = [0] * len(main.game.items)
    pers = SimpleNamespace(inventory=inventory)
    client = SimpleNamespace(pers=pers, invincible_framenum=0, damage_parmor=0, damage_armor=0,
                             damage_blood=0, damage_knockback=0, damage_from=vec(),
                             resp=SimpleNamespace(score=0))
    fields.setdefault("pain", lambda *a: None)
    return entity(client=client, **fields)


@pytest.fixture
def world(monkeypatch):
    events = []
    gi = SimpleNamespace(write_byte=events.append, write_position=lambda p: None,
                         write_dir=lambda d: None, multicast=lambda o, to: None,
                         sound=lambda ent, ch, snd, *a: events.append(("sound", snd)),
                         soundindex=lambda name: name,
                         trace=lambda *a: SimpleNamespace(fraction=1.0, ent=None))
    level = SimpleNamespace(time=10.0, framenum=100, killed_monsters=0)
    for name, value in (("gi", gi), ("level", level), ("skill", SimpleNamespace(value=1)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop", SimpleNamespace(value=0)),
                        ("dmflags", SimpleNamespace(value=0))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    main.game.items.reset()
    for kind in ("jacket", "combat", "body"):
        index = main.game.items.index(items.find_item(main.game, f"{kind.title()} Armor"))
        monkeypatch.setattr(main.game.items, f"{kind}_armor", index)
    return SimpleNamespace(events=events, level=level, monkeypatch=monkeypatch)


def hurt(target, damage, attacker=None, dflags=0, knockback=0, direction=None):
    attacker = attacker or entity()
    combat.deal_damage(main.game, target, attacker, attacker, direction if direction is not None
                         else vec(1, 0, 0), vec(), vec(0, 0, 1), damage, knockback, dflags,
                         MOD_BLASTER)


def test_armor_takes_its_share(world):
    target = player()
    jacket = main.game.items.index(items.find_item(main.game, "Jacket Armor"))
    target.client.pers.inventory[jacket] = 5
    hurt(target, 10)
    # jacket armor takes 30%, rounded up: 3; then the 2 left
    assert target.health == 93 and target.client.pers.inventory[jacket] == 2
    hurt(target, 10)
    assert target.health == 85 and target.client.pers.inventory[jacket] == 0
    assert target.client.damage_armor == 5 and target.client.damage_blood == 15


def test_power_screen_only_from_the_front(world):
    monster = entity(svflags=SVF_MONSTER, pain=lambda game, *a: None)
    monster.monsterinfo.power_armor_type = POWER_ARMOR_SCREEN
    monster.monsterinfo.power_armor_power = 100
    front = vec(10, 0, 0)
    combat.deal_damage(main.game, monster, monster, entity(), vec(), front, vec(), 30, 0, 0, 0)
    # a third of the damage is saved, a cell for each
    assert monster.health == 80 and monster.monsterinfo.power_armor_power == 90
    assert monster.powerarmor_time == pytest.approx(10.2)
    behind = vec(-10, 0, 0)
    combat.deal_damage(main.game, monster, monster, entity(), vec(), behind, vec(), 30, 0, 0, 0)
    assert monster.health == 50


def test_god_mode_and_no_protection(world):
    target = player(flags=FL_GODMODE)
    hurt(target, 50)
    assert target.health == 100 and target.client.damage_armor == 50
    hurt(target, 50, dflags=DAMAGE_NO_PROTECTION)
    assert target.health == 50


def test_easy_halves_a_players_damage(world):
    world.monkeypatch.setattr(main.game, "skill", SimpleNamespace(value=0), raising=False)
    target = player()
    hurt(target, 1)
    assert target.health == 99  # half of 1 is still 1
    hurt(target, 9)
    assert target.health == 95


def test_knockback_by_mass_and_rocket_jumps(world):
    target = entity(mass=10)  # at least 50
    hurt(target, 0, knockback=100)
    assert target.velocity == pytest.approx([1000, 0, 0])
    jumper = player(mass=200)
    hurt(jumper, 0, attacker=jumper, knockback=100)
    assert jumper.velocity == pytest.approx([800, 0, 0])
    fixed = entity(movetype=MOVETYPE_PUSH)
    hurt(fixed, 0, knockback=100)
    assert not fixed.velocity.any()


def test_a_surprised_monster_takes_double(world, monkeypatch):
    monkeypatch.setattr(combat.ai, "found_target", lambda game, ent: None)
    monkeypatch.setattr(combat.ai, "visible", lambda game, a, b: True)
    monster = entity(svflags=SVF_MONSTER, pain=lambda game, *a: None)
    hurt(monster, 10, attacker=player())
    assert monster.health == 80
    hurt(monster, 10, attacker=player())  # now it has an enemy
    assert monster.health == 70


def test_killing_a_monster(world, monkeypatch):
    deaths = []
    used = []
    monkeypatch.setattr(combat.common, "monster_death_use", lambda game, x: used.append(x))
    medic = entity(classname="monster_medic", svflags=SVF_MONSTER)
    victim = entity(svflags=SVF_MONSTER, health=5, touch=object(),
                    die=lambda game, *a: deaths.append(a[3]))
    hurt(victim, 20, attacker=medic)
    assert deaths == [20] and used == [victim] and victim.touch is None
    assert victim.enemy is medic and victim.owner is medic  # it won't heal its own kill
    assert world.level.killed_monsters == 1 and victim.flags & FL_NO_KNOCKBACK


def test_friendly_fire(world, monkeypatch):
    monkeypatch.setattr(main.game, "coop", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(combat.commands, "on_same_team", lambda game, a, b: True)
    friend = player()
    hurt(friend, 10, attacker=player())
    assert friend.health == 90 and main.game.means_of_death == (
        MOD_BLASTER | MOD_FRIENDLY_FIRE)
    monkeypatch.setattr(main.game, "dmflags",
                        SimpleNamespace(value=DF_NO_FRIENDLY_FIRE), raising=False)
    hurt(friend, 10, attacker=player())
    assert friend.health == 90


def test_monsters_turn_on_whoever_hurts_them(world, monkeypatch):
    found = []
    monkeypatch.setattr(combat.ai, "found_target", lambda game, x: found.append(x))
    monkeypatch.setattr(combat.ai, "visible", lambda game, a, b: True)
    gunner = entity(svflags=SVF_MONSTER, classname="monster_gunner")
    soldier = entity(svflags=SVF_MONSTER, classname="monster_soldier")
    combat.react_to_damage(main.game, soldier, gunner)
    assert soldier.enemy is gunner and found == [soldier]
    tank = entity(svflags=SVF_MONSTER, classname="monster_tank")
    other = entity(svflags=SVF_MONSTER, classname="monster_berserk")
    combat.react_to_damage(main.game, other, tank)  # a tank sprays: not meant
    assert other.enemy is None
    tank.enemy = target = player()
    combat.react_to_damage(main.game, other, tank)  # helps the tank instead
    assert other.enemy is target
    # in coop, keeps at a player it can see
    second = player()
    combat.react_to_damage(main.game, other, second)
    assert other.enemy is target and other.oldenemy is second


def test_radius_damage_falls_off(world, monkeypatch):
    got = []
    monkeypatch.setattr(combat, "deal_damage",
                        lambda game, target, inflictor, attacker, d, p, n, damage, *a: got.append(
                            (target, damage)))
    near = entity(solid=3)
    near.s.origin[:] = (40, 0, 0)
    far = entity(solid=3)
    far.s.origin[:] = (300, 0, 0)
    bomb = entity()
    found = iter([near, far, bomb, None])
    monkeypatch.setattr(combat.utils, "find_radius", lambda game, start, origin, r: next(found))
    combat.deal_radius_damage(main.game, bomb, bomb, 120, None, 200, MOD_R_SPLASH)
    # 120 less half the distance; the attacker (the bomb itself) half again
    assert got == [(near, 100), (bomb, 60)]


@pytest.mark.parametrize(("armor", "damage", "saved"), [
    ("Jacket Armor", 50, 16),  # the C's ceil(0.3f * 50): the port's double gave 15
    ("Jacket Armor", 10, 3),
    ("Combat Armor", 25, 16),  # 0.6f * 25: 15 in double
    ("Body Armor", 50, 40),
])
def test_armor_works_in_float_as_the_c(world, armor, damage, saved):
    target = player(health=1000)
    index = main.game.items.index(items.find_item(main.game, armor))
    target.client.pers.inventory[index] = 100
    hurt(target, damage)
    assert 100 - target.client.pers.inventory[index] == saved
