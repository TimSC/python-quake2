"""The items: the table, finding items, picking them up, using and spawning them."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import item_table, items, main
from quake2.game.edict import ClientPersistent
from quake2.game.item_flags import DROPPED_ITEM, DROPPED_PLAYER_ITEM
from quake2.shared.game_api import DF_INFINITE_AMMO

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
    for name, value in (("gi", gi), ("level", SimpleNamespace(time=10.0, framenum=100,
                                                               power_cubes=0)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop", SimpleNamespace(value=0)),
                        ("dmflags", SimpleNamespace(value=0)),
                        ("skill", SimpleNamespace(value=1))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    monkeypatch.setattr(items.commands, "validate_selected_item", lambda game, client: None)
    monkeypatch.setattr(items.utils, "free_edict", lambda game, ent: log.append(("free", ent)))
    monkeypatch.setattr(items.utils, "use_targets", lambda game, ent, activator: None)
    monkeypatch.setattr(main.game, "items", items.ItemList(item_table.ITEMS))
    items.set_item_names(main.game)
    return SimpleNamespace(log=log, main=main)


def index(name):
    return main.game.items.index(items.find_item(main.game, name))


def player(**inventory):
    pers = ClientPersistent()
    pers.max_bullets, pers.max_shells, pers.max_cells = 200, 100, 200
    pers.max_rockets = pers.max_grenades = pers.max_slugs = 50
    for name, count in inventory.items():
        pers.inventory[index(name.replace("_", " "))] = count
    client = SimpleNamespace(pers=pers, newweapon=None, quad_framenum=0, bonus_alpha=0.0,
                             ps=SimpleNamespace(stats=[0] * 32), pickup_msg_time=0.0)
    return SimpleNamespace(client=client, health=100, max_health=100, flags=0)


def item_entity(name, **fields):
    s = SimpleNamespace(origin=np.zeros(3, dtype=np.float32), effects=0, renderfx=0)
    ent = SimpleNamespace(item=items.find_item(main.game, name), spawnflags=0, count=0, style=0, flags=0,
                          svflags=0, solid=0, nextthink=0.0, think=None, classname=None, s=s,
                          model=None)
    ent.classname = ent.item.classname
    for field, value in fields.items():
        setattr(ent, field, value)
    return ent


def test_the_table_order(game):
    assert [item.pickup_name for item in main.game.items] == PICKUP_NAMES


def test_finding_items(game):
    assert items.find_item(main.game, "rocket LAUNCHER") is main.game.items[PICKUP_NAMES.index(
        "Rocket Launcher")]
    assert items.find_item_by_classname(main.game, "ITEM_QUAD").pickup_name == "Quad Damage"
    assert items.find_item(main.game, None) is None and items.find_item(main.game, "nothing") is None
    assert items.get_item_by_index(main.game, 0) is None
    assert items.get_item_by_index(main.game, len(PICKUP_NAMES)) is None
    assert items.weapon_ammo_index(main.game, items.find_item(main.game, "Railgun")) == index("Slugs")
    assert items.weapon_ammo_index(main.game, items.find_item(main.game, "Blaster")) == 0


def test_a_game_gets_fresh_items(game):
    main.game.items[1].drop = None  # as coop does to the items that stay
    main.game.items.reset()
    assert main.game.items[1].drop is None and item_table.ITEMS[1].drop is None  # armor has none
    shotgun = items.find_item(main.game, "Shotgun")
    shotgun.drop = None
    main.game.items.reset()
    assert items.find_item(main.game, "Shotgun").drop is not None and items.find_item(main.game, "Shotgun") \
        is not shotgun


def test_ammo_up_to_the_maximum(game):
    ent = player(Shells=95)
    assert items.add_ammo(main.game, ent, items.find_item(main.game, "Shells"), 10)
    assert ent.client.pers.inventory[index("Shells")] == 100
    assert not items.add_ammo(main.game, ent, items.find_item(main.game, "Shells"), 10)  # full
    assert not items.add_ammo(main.game, ent, items.Item(tag=99), 1)  # not an ammo


def test_better_armor_salvages_the_old(game):
    ent = player(Jacket_Armor=40)
    assert items.touch_item(main.game, item_entity("Combat Armor"), ent, None, None) is None
    inventory = ent.client.pers.inventory
    # 50 + 40 * 0.3 / 0.6, the jacket armor gone
    assert inventory[index("Combat Armor")] == pytest.approx(70)
    assert inventory[index("Jacket Armor")] == 0
    assert items.armor_index(main.game, ent) == index("Combat Armor")
    # worse armor adds what it's worth, up to the maximum (100)
    items.pickup_armor(main.game, item_entity("Jacket Armor"), ent)
    assert inventory[index("Combat Armor")] == pytest.approx(70 + 25 * 0.3 / 0.6)
    # a shard adds two to the armor worn
    items.pickup_armor(main.game, item_entity("Armor Shard"), ent)
    assert inventory[index("Combat Armor")] == pytest.approx(84.5)


def test_the_pack_raises_the_limits(game):
    ent = player(Bullets=190)
    assert items.pickup_pack(main.game, item_entity("Ammo Pack"), ent)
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
    items.touch_item(main.game, item_entity("Health", count=count, style=items.HEALTH_IGNORE_MAX),
                       ent, None, None)
    assert ("sound", sound) in game.log and ent.health == 50 + count


def test_a_dropped_quad_keeps_its_time(game):
    game.main.game.deathmatch.value = 1
    ent = player()
    # a dead player's (dropped, and the player's)
    quad = item_entity("Quad Damage", spawnflags=DROPPED_ITEM | DROPPED_PLAYER_ITEM,
                       nextthink=22.0)
    items.touch_item(main.game, quad, ent, None, None)
    # used at once, with the 12 seconds it had left
    assert ent.client.quad_framenum == 100 + 120
    assert ent.client.pers.inventory[index("Quad Damage")] == 0
    items.use_quad(main.game, ent, items.find_item(main.game, "Quad Damage"))
    assert ent.client.quad_framenum == 220 + items.POWERUP_FRAMES


def test_coop_keeps_the_keys_in_place(game):
    game.main.game.coop.value = 1
    ent = player()
    key = item_entity("Blue Key")
    assert items.pickup_key(main.game, key, ent)
    assert not items.pickup_key(main.game, key, ent)  # one each
    items.touch_item(main.game, key, player(), None, None)
    assert ("free", key) not in game.log


def test_the_precache_string():
    names = items._precache_names("a.wav b.md2 ")
    assert names == ["a.wav", "b.md2"]  # a trailing space ends it
    assert items._precache_names("a.wav  b.md2") == ["a.wav", "", "b.md2"]  # an error


def test_bad_precache_strings_are_errors(game):
    item = items.Item("thing", precaches="a.wav  b.md2")
    items.precache_item(main.game, item)
    assert ("error", "PrecacheItem: thing has bad precache string") in game.log


@pytest.mark.parametrize(("name", "kept"), [("Shells", False), ("Grenades", True),
                                            ("BFG10K", False), ("Railgun", True)])
def test_infinite_ammo_takes_away_ammo(game, name, kept):
    game.main.game.deathmatch.value = 1
    game.main.game.dmflags.value = DF_INFINITE_AMMO
    ent = item_entity(name)
    items.spawn_item(main.game, ent, ent.item)
    # as the C: the hand grenades, ammo and a weapon, stay
    assert (("free", ent) not in game.log) == kept
