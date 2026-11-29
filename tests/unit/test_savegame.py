"""The save games: a level and a game written and read back, the callbacks
and moves by their saved names, the pointers by index."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from game import g_func, g_items, g_main
from game.header import local
from game.header.game import Edict, GameClient
from game.monster.soldier import soldier
from game.savegame import savegame


class SaveError(Exception):
    pass


@pytest.fixture
def game(monkeypatch, tmp_path):
    freed = []

    def error(fmt, *args):
        raise SaveError(fmt % args)

    gi = SimpleNamespace(free_tags=freed.append, imageindex=lambda name: 7,
                         linkentity=lambda ent: None, error=error, dprintf=lambda *a: None,
                         cvar_forceset=lambda name, value: None)
    edicts = [Edict() for _ in range(8)]
    state = local.GameLocals(maxclients=1, maxentities=8, clients=[GameClient()])
    for name, value in (("gi", gi), ("g_edicts", edicts), ("game", state),
                        ("level", local.LevelLocals()),
                        ("glob", SimpleNamespace(num_edicts=4, edicts=edicts, max_edicts=8)),
                        ("maxclients", SimpleNamespace(value=1)),
                        ("maxentities", SimpleNamespace(value=8))):
        monkeypatch.setattr(g_main, name, value, raising=False)
    monkeypatch.setattr(savegame, "_by_name", None)
    monkeypatch.setattr(savegame, "_names_by_list", {})
    return SimpleNamespace(freed=freed, tmp=tmp_path)


def test_a_level_read_back(game):
    door, target = g_main.g_edicts[2], g_main.g_edicts[3]
    for ent in (door, target):
        ent.inuse = True
    door.classname = "func_door"
    door.s.origin[:] = (1.5, -2, 300)
    door.speed = 200.0
    door.target = "gate"
    door.think = g_func.move_done  # saved as Move_Done
    door.moveinfo.endfunc = g_func.door_hit_top
    door.moveinfo.remaining_distance = 12.5
    door.enemy = target
    door.monsterinfo.currentmove = soldier.soldier_move_stand1
    door.item = g_items.find_item("Shells")
    target.classname = "path_corner"
    g_main.level.time = 42.5
    g_main.level.changemap = "base2"
    g_main.level.sight_client = target

    path = str(game.tmp / "base1.sv2")
    savegame.write_level(path)
    for ent in g_main.g_edicts:
        ent.clear()
    local.reset(g_main.level)
    savegame.read_level(path)

    door, target = g_main.g_edicts[2], g_main.g_edicts[3]
    assert game.freed == [local.TAG_LEVEL]
    assert door.inuse and door.classname == "func_door" and door.target == "gate"
    assert list(door.s.origin) == [1.5, -2, 300] and door.speed == 200.0
    assert door.think is g_func.move_done and door.moveinfo.endfunc is g_func.door_hit_top
    assert door.moveinfo.remaining_distance == 12.5
    assert door.enemy is target and door.item is g_items.find_item("Shells")
    assert door.monsterinfo.currentmove is soldier.soldier_move_stand1
    assert target.classname == "path_corner" and not g_main.g_edicts[4].inuse
    level = g_main.level
    assert level.time == 42.5 and level.changemap == "base2" and level.sight_client is target
    assert level.pic_health == 7


def test_a_game_read_back(game):
    client = g_main.game.clients[0]
    client.pers.netname = "Player"
    client.pers.weapon = g_items.find_item("Shotgun")
    client.pers.inventory[local.item_index(g_items.find_item("Shells"))] = 25
    client.resp.coop_respawn.weapon = g_items.find_item("Blaster")
    g_main.game.helpmessage1 = "Find the exit"

    path = str(game.tmp / "game.ssv")
    savegame.write_game(path, True)
    g_main.game.clients = [GameClient()]
    g_main.game.helpmessage1 = ""
    savegame.read_game(path)

    client = g_main.game.clients[0]
    assert game.freed == [local.TAG_GAME]
    assert g_main.game.helpmessage1 == "Find the exit" and g_main.game.autosaved
    assert client.pers.netname == "Player" and client.pers.weapon is g_items.find_item("Shotgun")
    assert client.pers.inventory[local.item_index(g_items.find_item("Shells"))] == 25
    # the coop respawn's weapon, since the third version of the save games
    assert client.resp.coop_respawn.weapon is g_items.find_item("Blaster")
    assert client.ammo_index == local.item_index(g_items.find_item("Shells"))


def test_an_incompatible_save_is_refused(game):
    path = game.tmp / "game.ssv"
    savegame.write_game(str(path), True)
    data = bytearray(path.read_bytes())
    data[:6] = b"YQ2-0\0"
    path.write_bytes(bytes(data))
    with pytest.raises(SaveError, match="incompatible"):
        savegame.read_game(str(path))
