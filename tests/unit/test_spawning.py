"""Spawning a level: the map's strings, fields, skill and deathmatch
filtering, teams, the spawn table, and the world's precaches."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.limits import CS_CDTRACK, CS_LIGHTS, CS_SKY, CS_STATUSBAR
from quake2.game import main
from quake2.game import spawn
from quake2.game.edict import FL_TEAMSLAVE
from quake2.game.spawn import SPAWNFLAG_NOT_DEATHMATCH, SPAWNFLAG_NOT_EASY, SPAWNFLAG_NOT_HARD, SPAWNFLAG_NOT_MEDIUM
from quake2.game.state import SpawnTemp
from quake2.game.edict import Edict
from q2data import entities as q2entities


def test_new_lines_in_strings():
    assert spawn.new_string("one\\ntwo") == "one\ntwo"
    assert spawn.new_string("a\\xb") == "a\\b"  # what follows a backslash goes
    assert spawn.new_string("end\\") == "end\\"
    assert spawn.new_string(None) is None


@pytest.fixture
def game(monkeypatch):
    log = []
    gi = SimpleNamespace(dprintf=lambda fmt, *a: log.append(fmt % a if a else fmt))
    monkeypatch.setattr(main.game, "gi", gi, raising=False)
    monkeypatch.setattr(main.game, "spawn_temp", SpawnTemp(), raising=False)
    return SimpleNamespace(log=log, monkeypatch=monkeypatch)


def test_parsing_fields(game):
    ent = Edict()
    spawn.parse_field(main.game, "origin", "1 -2.5 3e1", ent)
    assert list(ent.s.origin) == [1, -2.5, 30]
    spawn.parse_field(main.game, "angle", "90", ent)
    assert list(ent.s.angles) == [0, 90, 0]
    spawn.parse_field(main.game, "angles", "10 20", ent)  # incomplete: cleared
    assert not np.any(ent.s.angles) and "incomplete 'angles'" in game.log[-1]
    spawn.parse_field(main.game, "message", "hi\\nthere", ent)
    assert ent.message == "hi\nthere"
    spawn.parse_field(main.game, "count", "7", ent)
    assert ent.count == 7
    spawn.parse_field(main.game, "sky", "space", ent)  # a spawn temporary
    assert main.game.spawn_temp.sky == "space"
    spawn.parse_field(main.game, "colour", "red", ent)
    assert game.log[-1] == "'colour' is not a field. Value is 'red'\n"


def test_parsing_an_entity(game):
    ent = Edict()
    data = '{ "classname" "light" "_color" "1 0 0" "style" "3" }'
    (entity,) = q2entities.parse_entities(data)
    spawn.load_fields(main.game, entity, ent)
    assert ent.classname == "light" and ent.style == 3


@pytest.mark.parametrize(("data", "message"), [
    ('"x" "y"', "ED_LoadFromFile: found x when expecting {"),
    ('{ "classname" "light"', "ED_ParseEntity: EOF without closing brace"),
    ('{ "classname" }', "ED_ParseEntity: closing brace without data"),
])
def test_entity_string_errors(game, data, message):
    def error(fmt, *args):
        raise RuntimeError(fmt % args)

    game.monkeypatch.setattr(main.game.gi, "error", error, raising=False)
    with pytest.raises(RuntimeError) as raised:
        list(spawn._entities(main.game, data))
    assert str(raised.value) == message


@pytest.mark.parametrize(("deathmatch", "skill", "flags", "left_out"), [
    (1, 1, SPAWNFLAG_NOT_DEATHMATCH, True),
    (1, 0, SPAWNFLAG_NOT_EASY, False),  # deathmatch ignores the skill
    (0, 0, SPAWNFLAG_NOT_EASY, True),
    (0, 1, SPAWNFLAG_NOT_EASY, False),
    (0, 3, SPAWNFLAG_NOT_HARD, True),  # nightmare is hard
    (0, 2, SPAWNFLAG_NOT_MEDIUM, False),
])
def test_left_out_by_skill_and_deathmatch(game, deathmatch, skill, flags, left_out):
    game.monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=deathmatch),
                             raising=False)
    game.monkeypatch.setattr(main.game, "skill", SimpleNamespace(value=skill),
                             raising=False)
    assert spawn._inhibited(main.game, SimpleNamespace(spawnflags=flags)) == left_out


def test_teams_chain_to_their_master(game):
    edicts = [Edict() for _ in range(5)]
    for i, team in ((1, "door1"), (2, "lift"), (3, "door1"), (4, "door1")):
        edicts[i].inuse = True
        edicts[i].team = team
    edicts[4].inuse = False
    game.monkeypatch.setattr(main.game, "edicts", edicts, raising=False)
    game.monkeypatch.setattr(main.game, "exports", SimpleNamespace(num_edicts=5),
                             raising=False)
    spawn.find_teams(main.game)
    master = edicts[1]
    assert master.teammaster is master and master.teamchain is edicts[3]
    assert edicts[3].teammaster is master and edicts[3].flags & FL_TEAMSLAVE
    assert edicts[2].teammaster is edicts[2] and edicts[2].teamchain is None
    assert game.log == ["2 teams with 3 entities.\n"]


def test_every_spawn_function_is_there():
    for classname in spawn.SPAWNS:
        assert callable(spawn._spawn_function(classname)), classname
    # the aliases
    assert spawn._spawn_function("func_group") is spawn._spawn_function("info_null")
    tank = spawn._spawn_function("monster_tank")
    assert spawn._spawn_function("monster_tank_commander") is tank


def test_items_spawn_first_and_unknowns_are_reported(game, monkeypatch):
    spawned = []
    monkeypatch.setattr(spawn, "_spawn_function", lambda name: spawned.append)
    from quake2.game import items

    monkeypatch.setattr(items, "spawn_item", lambda game, ent, item: spawned.append(item))
    main.game.items.reset()
    ent = Edict()
    ent.classname = "weapon_shotgun"
    spawn.call_spawn(main.game, ent)
    assert spawned == [items.find_item(main.game, "Shotgun")]
    monkeypatch.setattr(spawn, "_spawn_function", lambda name: None)
    ent.classname = "monster_frog"
    spawn.call_spawn(main.game, ent)
    assert game.log == ["monster_frog doesn't have a spawn function\n"]


@pytest.mark.parametrize(("deathmatch", "view_weapons"), [(0, False), (1, True)])
def test_the_view_weapons_only_in_multiplayer(game, monkeypatch, deathmatch, view_weapons):
    models = []
    configstrings = {}
    gi = SimpleNamespace(configstring=configstrings.__setitem__,
                         imageindex=lambda name: len(name), cvar_set=lambda *a: None,
                         soundindex=lambda name: 0, modelindex=models.append,
                         dprintf=lambda *a: None)
    for name, value in (("gi", gi), ("deathmatch", SimpleNamespace(value=deathmatch)),
                        ("coop", SimpleNamespace(value=0)),
                        ("maxclients", SimpleNamespace(value=4)),
                        ("level", SimpleNamespace(mapname="base1"))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    from quake2.game import items
    from quake2.game.player import death

    monkeypatch.setattr(death, "init_body_queue", lambda game: None)
    monkeypatch.setattr(items, "set_item_names", lambda game: None)
    monkeypatch.setattr(items, "precache_item", lambda game, item: None)
    world = Edict()
    world.sounds = 4
    spawn.spawn_worldspawn(main.game, world)
    assert any(m.startswith("#") for m in models) == view_weapons
    assert configstrings[CS_CDTRACK] == "4" and configstrings[CS_SKY] == "unit1_"
    assert configstrings[CS_LIGHTS + 63] == "a"
    statusbar = spawn.dm_statusbar if deathmatch else spawn.single_statusbar
    assert configstrings[CS_STATUSBAR] == statusbar
    assert main.game.level.level_name == "base1" and main.game.level.pic_health == len("i_health")
