"""The monsters' AI and common code: noticing players, deciding to attack,
water levels, drowning and starting up."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.contents import CONTENTS_WATER
from quake2.shared.vectors import YAW
from quake2.game import main
from quake2.game.monsters import ai, common
from quake2.game.edict import FL_INWATER, FL_NOTARGET, FL_SWIM
from quake2.game.monsters.info import AI_BRUTAL, AI_GOOD_GUY, AI_SOUND_TARGET, AS_MISSILE, EnemyCheck, RANGE_NEAR
from quake2.game.monsters.animation import Move, frames


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


def entity(**fields):
    info = SimpleNamespace(aiflags=0, attack=None, melee=None, attack_finished=0.0,
                           attack_state=0, checkattack=None, currentmove=None, sight=None,
                           search_time=0.0, last_sighting=vec(), trail_time=0.0, pausetime=0.0,
                           stand=lambda game, e: None, run=lambda game, e: None, walk=lambda game, e: None)
    ent = SimpleNamespace(s=SimpleNamespace(origin=vec(), angles=vec(), old_origin=vec(),
                                            renderfx=0, effects=0, skinnum=0, frame=0),
                          monsterinfo=info, enemy=None, oldenemy=None, goalentity=None,
                          movetarget=None, inuse=True, health=100, flags=0, svflags=0,
                          spawnflags=0, client=None, viewheight=25, light_level=128,
                          show_hostile=0.0, combattarget=None, classname="monster_x",
                          ideal_yaw=0.0, yaw_speed=20.0, areanum=1, waterlevel=0, watertype=0,
                          air_finished=0.0, pain_debounce_time=0.0, damage_debounce_time=0.0,
                          absmin=vec(-16, -16, -24), absmax=vec(16, 16, 32), mins=vec(),
                          maxs=vec())
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


@pytest.fixture
def world(monkeypatch):
    level = SimpleNamespace(time=10.0, framenum=100, sight_entity=None, sight_entity_framenum=0,
                            sound_entity=None, sound_entity_framenum=0, sound2_entity=None,
                            sound2_entity_framenum=0, sight_client=None, intermissiontime=0,
                            total_monsters=0)
    clear = SimpleNamespace(fraction=1.0, ent=None)
    log = []
    gi = SimpleNamespace(trace=lambda *a: clear, in_phs=lambda a, b: True,
                         areas_connected=lambda a, b: True, pointcontents=lambda p: 0,
                         sound=lambda ent, ch, snd, *a: log.append(snd),
                         soundindex=lambda name: name, dprintf=lambda *a: log.append(a))
    for module in (ai, common):
        monkeypatch.setattr(main.game, "level", level, raising=False)
        monkeypatch.setattr(main.game, "gi", gi, raising=False)
        monkeypatch.setattr(main.game, "skill", SimpleNamespace(value=1), raising=False)
        monkeypatch.setattr(main.game, "coop", SimpleNamespace(value=0), raising=False)
    return SimpleNamespace(level=level, gi=gi, clear=clear, log=log, monkeypatch=monkeypatch)


def test_an_ambush_monster_waits_to_see_a_player(world):
    player = entity(client=object(), classname="player")
    player.s.origin[:] = (100, 0, 0)
    world.level.sight_client = player
    world.level.sound_entity = noise = entity(classname="player_noise", owner=player)
    world.level.sound_entity_framenum = 100
    seen = []
    ambusher = entity(spawnflags=1)
    ambusher.monsterinfo.sight = lambda game, e, other: seen.append(other)
    # the noise is heard, but an ambush monster must see what made it
    world.gi.trace = lambda *a: SimpleNamespace(fraction=0.5, ent=None)
    assert not ai.find_target(main.game, ambusher)
    world.gi.trace = lambda *a: world.clear
    assert ai.find_target(main.game, ambusher)
    assert ambusher.enemy is noise and ambusher.monsterinfo.aiflags & AI_SOUND_TARGET
    assert seen == []  # no sight sound for a sound


def test_a_monster_sees_a_player_in_front(world):
    player = entity(client=object(), classname="player")
    player.s.origin[:] = (300, 0, 0)  # near, in front
    world.level.sight_client = player
    seen = []
    monster = entity()
    monster.monsterinfo.sight = lambda game, e, other: seen.append(other)
    assert ai.find_target(main.game, monster)
    assert monster.enemy is player and seen == [player] and monster.goalentity is player
    world.level.sight_entity_framenum = 0  # not through the monster that saw it
    behind = entity()
    behind.s.angles[YAW] = 180
    assert not ai.find_target(main.game, behind)  # near, behind, not hostile lately
    player.show_hostile = 11.0
    assert ai.find_target(main.game, behind)  # it just fought: noticed anyway


def test_good_guys_and_notarget(world):
    player = entity(client=object(), flags=FL_NOTARGET)
    world.level.sight_client = player
    assert not ai.find_target(main.game, entity())
    player.flags = 0
    good = entity()
    good.monsterinfo.aiflags = AI_GOOD_GUY
    assert not ai.find_target(main.game, good)


@pytest.mark.parametrize(("skill", "attack"), [(0, False), (1, True), (3, True)])
def test_the_default_checkattack(world, monkeypatch, skill, attack):
    world.monkeypatch.setattr(main.game, "skill", SimpleNamespace(value=skill), raising=False)
    enemy = entity(client=object())
    monster = entity(enemy=enemy)
    monster.monsterinfo.attack = lambda game, e: None
    world.gi.trace = lambda *a: SimpleNamespace(fraction=1.0, ent=enemy)
    monkeypatch.setattr(main.game, "last_check", EnemyCheck(range=RANGE_NEAR))
    # near: a 0.1 chance, halved in easy and doubled on hard
    monkeypatch.setattr(ai, "random", lambda game: 0.15)
    assert ai.check_attack(main.game, monster) == (skill >= 2)
    monkeypatch.setattr(ai, "random", lambda game: 0.07)
    monster.monsterinfo.attack_finished = 0.0
    assert ai.check_attack(main.game, monster) == attack
    assert (monster.monsterinfo.attack_state == AS_MISSILE) == attack


def test_a_dead_enemy_is_forgotten(world):
    stood = []
    monster = entity(enemy=entity(health=0, client=object()))
    monster.monsterinfo.stand = lambda game, x: stood.append(x)
    assert ai.ai_checkattack(main.game, monster)
    assert monster.enemy is None and stood == [monster]
    assert monster.monsterinfo.pausetime > 1e7  # stands until it sees something
    brutal = entity(enemy=entity(health=-50))
    brutal.monsterinfo.aiflags = AI_BRUTAL
    assert not ai.enemy_is_dead(main.game,
                                brutal)  # a brutal monster keeps at a corpse till it's gibs


def test_water_levels(world):
    heights = {}
    world.gi.pointcontents = lambda p: CONTENTS_WATER if p[2] < heights["surface"] else 0
    for surface, level in ((-30, 0), (-20, 1), (10, 2), (40, 3)):
        heights["surface"] = surface
        ent = entity()
        common.categorize_position(main.game, ent)
        assert ent.waterlevel == level, surface


def test_drowning_by_the_second(world, monkeypatch):
    hurt = []
    monkeypatch.setattr(common.combat, "deal_damage",
                        lambda game, target, inflictor, attacker, *a: hurt.append((inflictor,
                                                                                   a[3])))
    monkeypatch.setattr(main.game, "edicts", ["world"], raising=False)
    ent = entity(waterlevel=3, air_finished=4.5, flags=FL_INWATER,
                 watertype=CONTENTS_WATER)
    common.world_effects(main.game, ent)
    assert hurt == [("world", 12)] and ent.pain_debounce_time == 11.0
    common.world_effects(main.game, ent)
    assert len(hurt) == 1  # a second between
    fish = entity(flags=FL_SWIM | FL_INWATER, waterlevel=0, air_finished=0.0)
    common.world_effects(main.game, fish)
    assert hurt[-1] == ("world", 15)  # out of water, at most 15


def test_starting_a_monster(world, monkeypatch):
    monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=0), raising=False)
    monkeypatch.setattr(main.game, "spawn_temp", SimpleNamespace(item=None), raising=False)
    monkeypatch.setattr(main.game, "g_fix_triggered", SimpleNamespace(value=0),
                        raising=False)
    monkeypatch.setattr(main.game.random, "randk", lambda: 7)
    monster = entity(spawnflags=common.SPAWN_SIGHT, max_health=0)
    monster.monsterinfo.currentmove = Move(10, 14, frames(None, count=5))
    assert common.monster_start(main.game, monster)
    assert monster.spawnflags == common.SPAWN_AMBUSH  # the old sight flag
    assert monster.max_health == 100 and world.level.total_monsters == 1
    assert monster.monsterinfo.checkattack is ai.check_attack
    assert monster.s.frame == 12  # a random frame of the move
