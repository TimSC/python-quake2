"""The save games' name table: every name the save games store is in it, and
finds its function or move."""

import quake2.platform.system  # noqa: F401
from quake2.game.monsters.animation import Move
from quake2.game.savegame.tables import functions, names


def saved_function_names():
    return {name for _label, saved in functions.FUNCTIONS.values() for name in saved}


def test_every_saved_name_is_in_the_table():
    tabled = {name for saved in names.SAVED.values() for name in saved}
    assert tabled == saved_function_names() | set(functions.MOVES)
    assert sum(len(saved) for saved in names.SAVED.values()) == len(tabled)  # each once


def test_the_table_finds_each_one():
    found = names.resolve()
    for name in saved_function_names():
        assert callable(found[name]), name
    for name in functions.MOVES:
        assert isinstance(found[name], Move), name


def test_a_renamed_function_keeps_its_saved_name(monkeypatch):
    monkeypatch.setitem(names.RENAMED, "Touch_Item", "drop_item")
    from quake2.game import items
    assert names.resolve()["Touch_Item"] is items.drop_item
