"""The save games: a level and a game written and read back, the callbacks
and moves by their saved names, the pointers by index."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import func, items, main
from quake2.game import doors
from quake2.game import movers
from quake2.game import local
from quake2.game.edict import Edict, GameClient
from quake2.game.monsters import soldier
from quake2.game.savegame import savegame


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
        monkeypatch.setattr(main, name, value, raising=False)
    monkeypatch.setattr(savegame, "_by_name", None)
    monkeypatch.setattr(savegame, "_names_by_list", {})
    return SimpleNamespace(freed=freed, tmp=tmp_path)


def test_a_level_read_back(game):
    door, target = main.g_edicts[2], main.g_edicts[3]
    for ent in (door, target):
        ent.inuse = True
    door.classname = "func_door"
    door.s.origin[:] = (1.5, -2, 300)
    door.speed = 200.0
    door.target = "gate"
    door.think = movers.move_done  # saved as Move_Done
    door.moveinfo.endfunc = doors.door_hit_top
    door.moveinfo.remaining_distance = 12.5
    door.enemy = target
    door.monsterinfo.currentmove = soldier.soldier_move_stand1
    door.item = items.find_item("Shells")
    target.classname = "path_corner"
    main.level.time = 42.5
    main.level.changemap = "base2"
    main.level.sight_client = target

    path = str(game.tmp / "base1.sv2")
    savegame.write_level(path)
    for ent in main.g_edicts:
        ent.clear()
    local.reset(main.level)
    savegame.read_level(path)

    door, target = main.g_edicts[2], main.g_edicts[3]
    assert game.freed == [local.TAG_LEVEL]
    assert door.inuse and door.classname == "func_door" and door.target == "gate"
    assert list(door.s.origin) == [1.5, -2, 300] and door.speed == 200.0
    assert door.think is movers.move_done and door.moveinfo.endfunc is doors.door_hit_top
    assert door.moveinfo.remaining_distance == 12.5
    assert door.enemy is target and door.item is items.find_item("Shells")
    assert door.monsterinfo.currentmove is soldier.soldier_move_stand1
    assert target.classname == "path_corner" and not main.g_edicts[4].inuse
    level = main.level
    assert level.time == 42.5 and level.changemap == "base2" and level.sight_client is target
    assert level.pic_health == 7


def test_a_game_read_back(game):
    client = main.game.clients[0]
    client.pers.netname = "Player"
    client.pers.weapon = items.find_item("Shotgun")
    client.pers.inventory[local.item_index(items.find_item("Shells"))] = 25
    client.resp.coop_respawn.weapon = items.find_item("Blaster")
    main.game.helpmessage1 = "Find the exit"

    path = str(game.tmp / "game.ssv")
    savegame.write_game(path, True)
    main.game.clients = [GameClient()]
    main.game.helpmessage1 = ""
    savegame.read_game(path)

    client = main.game.clients[0]
    assert game.freed == [local.TAG_GAME]
    assert main.game.helpmessage1 == "Find the exit" and main.game.autosaved
    assert client.pers.netname == "Player" and client.pers.weapon is items.find_item("Shotgun")
    assert client.pers.inventory[local.item_index(items.find_item("Shells"))] == 25
    # the coop respawn's weapon, since the third version of the save games
    assert client.resp.coop_respawn.weapon is items.find_item("Blaster")
    assert client.ammo_index == local.item_index(items.find_item("Shells"))


def test_an_incompatible_save_is_refused(game):
    path = game.tmp / "game.ssv"
    savegame.write_game(str(path), True)
    data = bytearray(path.read_bytes())
    data[:6] = b"YQ2-0\0"
    path.write_bytes(bytes(data))
    with pytest.raises(SaveError, match="incompatible"):
        savegame.read_game(str(path))
