"""The multiplayer menus: the server list, the map list, starting a server and
the deathmatch flags."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client.menu import menu, multiplayer
from quake2.engine.engine import engine
from quake2.engine.engine import engine
from quake2.engine.cvars import CvarRegistry
from quake2.shared.game_api import DF_MODELTEAMS, DF_NO_FALLING, DF_WEAPONS_STAY


@pytest.fixture
def commands(monkeypatch):
    sent = []
    monkeypatch.setattr(engine.commands, "add_text", sent.append)
    monkeypatch.setattr(menu.MenuStack, "force_menu_off", lambda self: None)
    return sent


@pytest.fixture
def servers(monkeypatch, commands):
    monkeypatch.setattr(multiplayer.network, "address_to_string", lambda address: address.text)
    menu = multiplayer.JoinServerMenu(main.client)
    menu._show_servers()
    return menu


def address(text):
    return SimpleNamespace(text=text)


def test_the_list_shows_the_servers_that_answer(servers):
    assert {entry.name for entry in servers.entries} == {multiplayer.NO_SERVER_STRING}
    servers.add_server(address("10.0.0.1:27910"), "  base1  1/8")
    servers.add_server(address("10.0.0.1:27910"), "base1  1/8")  # the same again
    assert [entry.name for entry in servers.entries[:2]] == ["base1  1/8",
                                                             multiplayer.NO_SERVER_STRING]
    assert servers.entries[0].statusbar == "10.0.0.1:27910"  # the C's shows the address


def test_choosing_a_server_connects(servers, commands):
    servers.add_server(address("10.0.0.1:27910"), "base1")
    servers._join(servers.entries[0])
    servers._join(servers.entries[1])  # no server there
    assert commands == ["connect 10.0.0.1:27910\n"]


def test_at_most_eight_servers(servers):
    for i in range(10):
        servers.add_server(address(f"10.0.0.{i}:27910"), f"server {i}")
    assert len(servers.servers) == multiplayer.MAX_LOCAL_SERVERS


def test_maps_lst(monkeypatch):
    text = b'base1 "Outer Base"\nq2dm1 "The Edge"\n' + b"x" * 70 + b' "too long"\n'
    monkeypatch.setattr(multiplayer.filesystem, "load_file", lambda name: (len(text), text))
    # a short name of 64 or more is skipped, and its long name read as the
    # next map's short name (which then has no long name: the end)
    assert multiplayer.maps_in_list() == ["Outer Base\nBASE1", "The Edge\nQ2DM1"]


def test_maps_in_the_folder_are_added_once(monkeypatch):
    found = ["maps/base1.bsp", "maps/mine.bsp", "maps/.bsp"]
    monkeypatch.setattr(multiplayer.filesystem, "list_files", lambda *args: list(found))
    maps = ["Outer Base\nBASE1"]
    multiplayer.add_maps_in_folder(maps)
    assert maps == ["Outer Base\nBASE1", "mine\nmine"]


@pytest.fixture
def cvars(monkeypatch):
    registry = CvarRegistry()
    monkeypatch.setattr(engine, "cvars", registry)
    monkeypatch.setattr(multiplayer.menu, "is_game", lambda name: False)
    return registry


@pytest.mark.parametrize("rules", [0, 1])  # base1 has no coop start spot
def test_starting_a_server(cvars, commands, rules):
    menu = multiplayer.StartServerMenu(main.client)
    menu.maps = ["Outer Base\nBASE1"]
    menu.rules.curvalue = rules
    for entry, text in ((menu.max_players, "8"), (menu.time_limit, "-5"),
                        (menu.frag_limit, "20"), (menu.hostname, "mine")):
        entry.buffer = text
    menu._start(None)
    assert commands == ["map BASE1\n"]
    assert (cvars.string("maxclients"), cvars.string("timelimit"), cvars.string("hostname")) == (
        "8", "0", "mine")
    assert (cvars.value("deathmatch"), cvars.value("coop")) == (float(not rules), rules)


def test_a_coop_start_map_uses_its_spot(cvars, commands, monkeypatch):
    monkeypatch.setattr(multiplayer.printing, "server_state", lambda: 1)
    menu = multiplayer.StartServerMenu(main.client)
    menu.maps = ["Bunker\nBUNK1"]
    menu.rules.curvalue = 1
    menu._start(None)
    assert commands == ["disconnect\n", 'gamemap "*BUNK1$start"\n']


def test_deathmatch_flags(cvars):
    menu = multiplayer.DMOptionsMenu(main.client)
    falls = multiplayer.FLAG_OPTIONS[0]
    weapons_stay = multiplayer.FLAG_OPTIONS[1]
    cvars.get("dmflags", "0", 0)
    falls.item.curvalue = 0  # no falling damage
    menu._flag_changed(falls)(None)
    weapons_stay.item.curvalue = 1
    menu._flag_changed(weapons_stay)(None)
    flags = int(cvars.value("dmflags"))
    assert flags == DF_NO_FALLING | DF_WEAPONS_STAY
    assert menu.menu.statusbar == f"dmflags = {flags}"
    menu.teamplay.curvalue = 2
    menu._teamplay_changed(None)
    assert int(cvars.value("dmflags")) & DF_MODELTEAMS
