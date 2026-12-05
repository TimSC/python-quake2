"""Spawning a level: the map's strings, fields, skill and deathmatch
filtering, teams, the spawn table, and the world's precaches."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import shared
from game import g_spawn
from game.header import local
from game.header.game import Edict
from q2data import entities as q2entities


def test_new_lines_in_strings():
    assert g_spawn.new_string("one\\ntwo") == "one\ntwo"
    assert g_spawn.new_string("a\\xb") == "a\\b"  # what follows a backslash goes
    assert g_spawn.new_string("end\\") == "end\\"
    assert g_spawn.new_string(None) is None


@pytest.fixture
def game(monkeypatch):
    log = []
    gi = SimpleNamespace(dprintf=lambda fmt, *a: log.append(fmt % a if a else fmt))
    monkeypatch.setattr(g_spawn.g_main, "gi", gi, raising=False)
    monkeypatch.setattr(g_spawn.g_main, "st", local.SpawnTemp(), raising=False)
    return SimpleNamespace(log=log, monkeypatch=monkeypatch)


def test_parsing_fields(game):
    ent = Edict()
    g_spawn.parse_field("origin", "1 -2.5 3e1", ent)
    assert list(ent.s.origin) == [1, -2.5, 30]
    g_spawn.parse_field("angle", "90", ent)
    assert list(ent.s.angles) == [0, 90, 0]
    g_spawn.parse_field("angles", "10 20", ent)  # incomplete: cleared
    assert not np.any(ent.s.angles) and "incomplete 'angles'" in game.log[-1]
    g_spawn.parse_field("message", "hi\\nthere", ent)
    assert ent.message == "hi\nthere"
    g_spawn.parse_field("count", "7", ent)
    assert ent.count == 7
    g_spawn.parse_field("sky", "space", ent)  # a spawn temporary
    assert g_spawn.g_main.st.sky == "space"
    g_spawn.parse_field("colour", "red", ent)
    assert game.log[-1] == "'colour' is not a field. Value is 'red'\n"


def test_parsing_an_entity(game):
    ent = Edict()
    data = '{ "classname" "light" "_color" "1 0 0" "style" "3" }'
    (entity,) = q2entities.parse_entities(data)
    g_spawn.load_fields(entity, ent)
    assert ent.classname == "light" and ent.style == 3


@pytest.mark.parametrize(("data", "message"), [
    ('"x" "y"', "ED_LoadFromFile: found x when expecting {"),
    ('{ "classname" "light"', "ED_ParseEntity: EOF without closing brace"),
    ('{ "classname" }', "ED_ParseEntity: closing brace without data"),
])
def test_entity_string_errors(game, data, message):
    def error(fmt, *args):
        raise RuntimeError(fmt % args)

    game.monkeypatch.setattr(g_spawn.g_main.gi, "error", error, raising=False)
    with pytest.raises(RuntimeError) as raised:
        list(g_spawn._entities(data))
    assert str(raised.value) == message


@pytest.mark.parametrize(("deathmatch", "skill", "flags", "left_out"), [
    (1, 1, local.SPAWNFLAG_NOT_DEATHMATCH, True),
    (1, 0, local.SPAWNFLAG_NOT_EASY, False),  # deathmatch ignores the skill
    (0, 0, local.SPAWNFLAG_NOT_EASY, True),
    (0, 1, local.SPAWNFLAG_NOT_EASY, False),
    (0, 3, local.SPAWNFLAG_NOT_HARD, True),  # nightmare is hard
    (0, 2, local.SPAWNFLAG_NOT_MEDIUM, False),
])
def test_left_out_by_skill_and_deathmatch(game, deathmatch, skill, flags, left_out):
    game.monkeypatch.setattr(g_spawn.g_main, "deathmatch", SimpleNamespace(value=deathmatch),
                             raising=False)
    game.monkeypatch.setattr(g_spawn.g_main, "skill", SimpleNamespace(value=skill),
                             raising=False)
    assert g_spawn._inhibited(SimpleNamespace(spawnflags=flags)) == left_out


def test_teams_chain_to_their_master(game):
    edicts = [Edict() for _ in range(5)]
    for i, team in ((1, "door1"), (2, "lift"), (3, "door1"), (4, "door1")):
        edicts[i].inuse = True
        edicts[i].team = team
    edicts[4].inuse = False
    game.monkeypatch.setattr(g_spawn.g_main, "g_edicts", edicts, raising=False)
    game.monkeypatch.setattr(g_spawn.g_main, "glob", SimpleNamespace(num_edicts=5),
                             raising=False)
    g_spawn.find_teams()
    master = edicts[1]
    assert master.teammaster is master and master.teamchain is edicts[3]
    assert edicts[3].teammaster is master and edicts[3].flags & local.FL_TEAMSLAVE
    assert edicts[2].teammaster is edicts[2] and edicts[2].teamchain is None
    assert game.log == ["2 teams with 3 entities.\n"]


def test_every_spawn_function_is_there():
    for classname in g_spawn.SPAWNS:
        assert callable(g_spawn._spawn_function(classname)), classname
    # the aliases
    assert g_spawn._spawn_function("func_group") is g_spawn._spawn_function("info_null")
    tank = g_spawn._spawn_function("monster_tank")
    assert g_spawn._spawn_function("monster_tank_commander") is tank


def test_items_spawn_first_and_unknowns_are_reported(game, monkeypatch):
    spawned = []
    monkeypatch.setattr(g_spawn, "_spawn_function", lambda name: spawned.append)
    from game import g_items

    monkeypatch.setattr(g_items, "spawn_item", lambda ent, item: spawned.append(item))
    g_items.items.reset()
    ent = Edict()
    ent.classname = "weapon_shotgun"
    g_spawn.call_spawn(ent)
    assert spawned == [g_items.find_item("Shotgun")]
    monkeypatch.setattr(g_spawn, "_spawn_function", lambda name: None)
    ent.classname = "monster_frog"
    g_spawn.call_spawn(ent)
    assert game.log == ["monster_frog doesn't have a spawn function\n"]


@pytest.mark.parametrize(("deathmatch", "view_weapons"), [(0, False), (1, True)])
def test_the_view_weapons_only_in_multiplayer(game, monkeypatch, deathmatch, view_weapons):
    models = []
    configstrings = {}
    gi = SimpleNamespace(configstring=configstrings.__setitem__,
                         imageindex=lambda name: len(name), cvar_set=lambda *a: None,
                         soundindex=lambda name: 0, modelindex=models.append,
                         dprintf=lambda *a: None)
    main = g_spawn.g_main
    for name, value in (("gi", gi), ("deathmatch", SimpleNamespace(value=deathmatch)),
                        ("coop", SimpleNamespace(value=0)),
                        ("maxclients", SimpleNamespace(value=4)),
                        ("level", SimpleNamespace(mapname="base1"))):
        monkeypatch.setattr(main, name, value, raising=False)
    from game import g_items
    from game.player import client as p_client

    monkeypatch.setattr(p_client, "init_body_queue", lambda: None)
    monkeypatch.setattr(g_items, "set_item_names", lambda: None)
    monkeypatch.setattr(g_items, "precache_item", lambda item: None)
    world = Edict()
    world.sounds = 4
    g_spawn.spawn_worldspawn(world)
    assert any(m.startswith("#") for m in models) == view_weapons
    assert configstrings[shared.CS_CDTRACK] == "4" and configstrings[shared.CS_SKY] == "unit1_"
    assert configstrings[shared.CS_LIGHTS + 63] == "a"
    statusbar = g_spawn.dm_statusbar if deathmatch else g_spawn.single_statusbar
    assert configstrings[shared.CS_STATUSBAR] == statusbar
    assert main.level.level_name == "base1" and main.level.pic_health == len("i_health")
