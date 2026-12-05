"""The game's state: entities and clients cleared in place, the state's
structures, the field tables the spawns and the save games share."""

import numpy as np

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import local
from quake2.game.edict import SOLID_NOT, Edict, GameClient, Solid
from quake2.game.savegame.tables import fields, functions, names


def test_an_entity_cleared_in_place():
    ent = Edict()
    monsterinfo = ent.monsterinfo
    ent.classname = "monster_soldier"
    ent.s.origin[:] = (1, 2, 3)
    ent.velocity[:] = (4, 5, 6)
    ent.health = 20
    ent.inuse = True
    ent.clear()
    assert ent.classname is None and not ent.s.origin.any() and not ent.velocity.any()
    assert ent.health == 0 and not ent.inuse and ent.solid == SOLID_NOT
    # fresh parts, not the old ones emptied
    assert ent.monsterinfo is not monsterinfo and ent.gravity == 1.0
    assert ent.velocity.dtype == np.float32


def test_a_client_cleared_in_place():
    client = GameClient()
    client.pers.inventory[3] = 10
    client.weaponstate = local.WeaponState.FIRING
    client.clear()
    assert client.pers.inventory[3] == 0 and client.weaponstate == local.WeaponState.READY
    assert client.flood_when == [0.0] * 10


def test_the_state_is_compared_by_identity():
    # as the C's structs: never compared by value, and usable as keys
    a, b = local.MoveInfo(), local.MoveInfo()
    assert a != b and len({a, b}) == 2


def test_a_reset_keeps_the_object():
    level = local.LevelLocals()
    level.time = 12.5
    level.intermission_origin[:] = (1, 1, 1)
    origin = level.intermission_origin
    local.reset(level)
    assert level.time == 0.0 and not level.intermission_origin.any()
    assert level.intermission_origin is not origin


def test_a_persistent_copy_shares_the_items():
    pers = local.ClientPersistent()
    pers.weapon = object()
    copy = pers.copy()
    copy.inventory[0] = 5
    assert pers.inventory[0] == 0 and copy.weapon is pers.weapon


def test_the_constants_are_ints():
    assert local.MOVETYPE_PUSH == local.MoveType.PUSH == 2 and type(local.MOVETYPE_PUSH) is int
    assert Solid.BSP == 3 and local.DAMAGE_AIM == 2


def test_the_field_tables():
    by_name = {f.name: f for f in fields.ENTITY}
    origin = by_name["origin"]
    assert origin.path == "s.origin" and origin.type == local.FieldType.VECTOR
    assert by_name["think"].flags & local.FFL_NOSPAWN
    assert by_name["light"].path is None and by_name["light"].type == local.FieldType.IGNORE
    assert by_name["classname"].path == "classname"
    assert [f.name for f in fields.LEVEL] == ["changemap", "sight_client", "sight_entity",
                                                "sound_entity", "sound2_entity"]
    # every field of an entity's or a spawn's is somewhere in its object
    ent, st = Edict(), local.SpawnTemp()
    for table, obj in ((fields.ENTITY, ent), (fields.SPAWN_TEMP, st)):
        for field in table:
            if field.path:
                target = obj
                for part in field.path.split("."):
                    target = getattr(target, part)


def test_every_saved_callback_is_found():
    found = names.resolve()
    for _label, saved in functions.FUNCTIONS.values():
        for name in saved:
            assert callable(found[name]), name
    for name in functions.MOVES:
        assert found[name] is not None


def test_every_header_name_the_game_uses_is_there():
    # the paths the unit tests don't run (loading a game) use them too
    import ast
    import pathlib

    from quake2.game import edict

    modules = {"local": local, "game_h": edict}
    root = pathlib.Path(__file__).resolve().parents[2] / "quake2" / "game"
    missing = set()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id in modules
                    and not hasattr(modules[node.value.id], node.attr)):
                missing.add(f"{path.name}: {node.value.id}.{node.attr}")
    assert not missing
