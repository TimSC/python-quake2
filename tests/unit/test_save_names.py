"""The save games' name table: every name the save games store is in it, and
finds its function or move."""

import backends.unix.system  # noqa: F401
from game.monster.frames import Move
from game.savegame.tables import gamefunc_list, gamemmove_list, names


def saved_function_names():
    found = []
    for key, value in vars(gamefunc_list).items():
        if key.startswith("fnentries_"):
            found += value
    return set(found)


def test_every_saved_name_is_in_the_table():
    tabled = {name for saved in names.SAVED.values() for name in saved}
    assert tabled == saved_function_names() | set(gamemmove_list.mmoveList)
    assert sum(len(saved) for saved in names.SAVED.values()) == len(tabled)  # each once


def test_the_table_finds_each_one():
    found = names.resolve()
    for name in saved_function_names():
        assert callable(found[name]), name
    for name in gamemmove_list.mmoveList:
        assert isinstance(found[name], Move), name


def test_a_renamed_function_keeps_its_saved_name(monkeypatch):
    monkeypatch.setitem(names.RENAMED, "Touch_Item", "drop_item")
    from game import g_items
    assert names.resolve()["Touch_Item"] is g_items.drop_item
