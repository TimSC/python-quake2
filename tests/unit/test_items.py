"""The items: the table, finding items, picking them up, using and spawning them."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import shared
from game import g_items
from game.header import local

# the table's order is the inventories', the configstrings' and the save games'
PICKUP_NAMES = [
    None, "Body Armor", "Combat Armor", "Jacket Armor", "Armor Shard", "Power Screen",
    "Power Shield", "Blaster", "Shotgun", "Super Shotgun", "Machinegun", "Chaingun",
    "Grenades", "Grenade Launcher", "Rocket Launcher", "HyperBlaster", "Railgun", "BFG10K",
    "Shells", "Bullets", "Cells", "Rockets", "Slugs", "Quad Damage", "Invulnerability",
    "Silencer", "Rebreather", "Environment Suit", "Ancient Head", "Adrenaline", "Bandolier",
    "Ammo Pack", "Data CD", "Power Cube", "Pyramid Key", "Data Spinner", "Security Pass",
    "Blue Key", "Red Key", "Commander's Head", "Airstrike Marker", "Health"]


@pytest.fixture
def game(monkeypatch):
    log = []
    gi = SimpleNamespace(
        sound=lambda ent, channel, sound, *a: log.append(("sound", sound)),
        soundindex=lambda name: name, imageindex=lambda name: name,
        modelindex=lambda name: log.append(("model", name)),
        cprintf=lambda ent, level, text: log.append(("print", text)),
        dprintf=lambda fmt, *a: log.append(("dprint", fmt % a)),
        linkentity=lambda ent: None, configstring=lambda index, text: None,
        error=lambda fmt, *a: log.append(("error", fmt % a)))
    main = g_items.g_main
    for name, value in (("gi", gi), ("level", SimpleNamespace(time=10.0, framenum=100,
                                                               power_cubes=0)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop", SimpleNamespace(value=0)),
                        ("dmflags", SimpleNamespace(value=0)),
                        ("skill", SimpleNamespace(value=1))):
        monkeypatch.setattr(main, name, value, raising=False)
    monkeypatch.setattr(g_items.g_cmds, "validate_selected_item", lambda client: None)
    monkeypatch.setattr(g_items.g_utils, "free_edict", lambda ent: log.append(("free", ent)))
    monkeypatch.setattr(g_items.g_utils, "use_targets", lambda ent, activator: None)
    monkeypatch.setattr(g_items, "items", g_items.ItemList())
    g_items.set_item_names()
    return SimpleNamespace(log=log, main=main)


def index(name):
    return local.ITEM_INDEX(g_items.find_item(name))


def player(**inventory):
    pers = local.client_persistant_t()
    pers.max_bullets, pers.max_shells, pers.max_cells = 200, 100, 200
    pers.max_rockets = pers.max_grenades = pers.max_slugs = 50
    for name, count in inventory.items():
        pers.inventory[index(name.replace("_", " "))] = count
    client = SimpleNamespace(pers=pers, newweapon=None, quad_framenum=0, bonus_alpha=0.0,
                             ps=SimpleNamespace(stats=[0] * 32), pickup_msg_time=0.0)
    return SimpleNamespace(client=client, health=100, max_health=100, flags=0)


def item_entity(name, **fields):
    s = SimpleNamespace(origin=np.zeros(3, dtype=np.float32), effects=0, renderfx=0)
    ent = SimpleNamespace(item=g_items.find_item(name), spawnflags=0, count=0, style=0, flags=0,
                          svflags=0, solid=0, nextthink=0.0, think=None, classname=None, s=s,
                          model=None)
    ent.classname = ent.item.classname
    for field, value in fields.items():
        setattr(ent, field, value)
    return ent


def test_the_table_order(game):
    assert [item.pickup_name for item in g_items.items] == PICKUP_NAMES


def test_finding_items(game):
    assert g_items.find_item("rocket LAUNCHER") is g_items.items[PICKUP_NAMES.index(
        "Rocket Launcher")]
    assert g_items.find_item_by_classname("ITEM_QUAD").pickup_name == "Quad Damage"
    assert g_items.find_item(None) is None and g_items.find_item("nothing") is None
    assert g_items.get_item_by_index(0) is None
    assert g_items.get_item_by_index(len(PICKUP_NAMES)) is None
    assert g_items.weapon_ammo_index(g_items.find_item("Railgun")) == index("Slugs")
    assert g_items.weapon_ammo_index(g_items.find_item("Blaster")) == 0


def test_a_game_gets_fresh_items(game):
    g_items.items[1].drop = None  # as coop does to the items that stay
    g_items.items.reset()
    assert g_items.items[1].drop is None and g_items.ITEMS[1].drop is None  # armor has none
    shotgun = g_items.find_item("Shotgun")
    shotgun.drop = None
    g_items.items.reset()
    assert g_items.find_item("Shotgun").drop is not None and g_items.find_item("Shotgun") \
        is not shotgun


def test_ammo_up_to_the_maximum(game):
    ent = player(Shells=95)
    assert g_items.add_ammo(ent, g_items.find_item("Shells"), 10)
    assert ent.client.pers.inventory[index("Shells")] == 100
    assert not g_items.add_ammo(ent, g_items.find_item("Shells"), 10)  # full
    assert not g_items.add_ammo(ent, g_items.Item(tag=99), 1)  # not an ammo


def test_better_armor_salvages_the_old(game):
    ent = player(Jacket_Armor=40)
    assert g_items.Touch_Item(item_entity("Combat Armor"), ent, None, None) is None
    inventory = ent.client.pers.inventory
    # 50 + 40 * 0.3 / 0.6, the jacket armor gone
    assert inventory[index("Combat Armor")] == pytest.approx(70)
    assert inventory[index("Jacket Armor")] == 0
    assert g_items.armor_index(ent) == index("Combat Armor")
    # worse armor adds what it's worth, up to the maximum (100)
    g_items.pickup_armor(item_entity("Jacket Armor"), ent)
    assert inventory[index("Combat Armor")] == pytest.approx(70 + 25 * 0.3 / 0.6)
    # a shard adds two to the armor worn
    g_items.pickup_armor(item_entity("Armor Shard"), ent)
    assert inventory[index("Combat Armor")] == pytest.approx(84.5)


def test_the_pack_raises_the_limits(game):
    ent = player(Bullets=190)
    assert g_items.pickup_pack(item_entity("Ammo Pack"), ent)
    pers = ent.client.pers
    assert (pers.max_bullets, pers.max_rockets, pers.max_slugs) == (300, 100, 100)
    assert pers.inventory[index("Bullets")] == 240
    assert pers.inventory[index("Slugs")] == 10


@pytest.mark.parametrize(("count", "sound"), [(2, "items/s_health.wav"),
                                              (10, "items/n_health.wav"),
                                              (25, "items/l_health.wav"),
                                              (100, "items/m_health.wav")])
def test_health_sounds_by_size(game, count, sound):
    ent = player()
    ent.health = 50
    g_items.Touch_Item(item_entity("Health", count=count, style=g_items.HEALTH_IGNORE_MAX),
                       ent, None, None)
    assert ("sound", sound) in game.log and ent.health == 50 + count


def test_a_dropped_quad_keeps_its_time(game):
    game.main.deathmatch.value = 1
    ent = player()
    # a dead player's (dropped, and the player's)
    quad = item_entity("Quad Damage", spawnflags=local.DROPPED_ITEM | local.DROPPED_PLAYER_ITEM,
                       nextthink=22.0)
    g_items.Touch_Item(quad, ent, None, None)
    # used at once, with the 12 seconds it had left
    assert ent.client.quad_framenum == 100 + 120
    assert ent.client.pers.inventory[index("Quad Damage")] == 0
    g_items.use_quad(ent, g_items.find_item("Quad Damage"))
    assert ent.client.quad_framenum == 220 + g_items.POWERUP_FRAMES


def test_coop_keeps_the_keys_in_place(game):
    game.main.coop.value = 1
    ent = player()
    key = item_entity("Blue Key")
    assert g_items.pickup_key(key, ent)
    assert not g_items.pickup_key(key, ent)  # one each
    g_items.Touch_Item(key, player(), None, None)
    assert ("free", key) not in game.log


def test_the_precache_string():
    names = g_items._precache_names("a.wav b.md2 ")
    assert names == ["a.wav", "b.md2"]  # a trailing space ends it
    assert g_items._precache_names("a.wav  b.md2") == ["a.wav", "", "b.md2"]  # an error


def test_bad_precache_strings_are_errors(game):
    item = g_items.Item("thing", precaches="a.wav  b.md2")
    g_items.precache_item(item)
    assert ("error", "PrecacheItem: thing has bad precache string") in game.log


@pytest.mark.parametrize(("name", "kept"), [("Shells", False), ("Grenades", True),
                                            ("BFG10K", False), ("Railgun", True)])
def test_infinite_ammo_takes_away_ammo(game, name, kept):
    game.main.deathmatch.value = 1
    game.main.dmflags.value = shared.DF_INFINITE_AMMO
    ent = item_entity(name)
    g_items.spawn_item(ent, ent.item)
    # as the C: the hand grenades, ammo and a weapon, stay
    assert (("free", ent) not in game.log) == kept
