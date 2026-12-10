"""The client's entity list, max clients, gender_auto, setenv and the cheat cvars."""

import os
from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client import state
from quake2.shared.game_api import EntityState
from quake2.shared.limits import CS_MAXCLIENTS, MAX_CLIENTS
from tests.unit.shared_engine import engine


@pytest.fixture
def entities(monkeypatch):
    monkeypatch.setattr(engine.client, "entities", [])
    return engine.client.entities


def test_entities_grow_to_powers_of_two(entities):
    first = engine.client.alloc_entity(3)
    assert len(entities) == main.ALLOC_ENTITIES_MIN
    assert engine.client.alloc_entity(3) is first
    engine.client.alloc_entity(40)
    assert len(entities) == 64
    assert entities[3] is first  # kept as it grows
    assert engine.client.alloc_entity(-1) is None
    assert engine.client.alloc_entity(state.MAX_CL_ENTNUM + 1) is None
    engine.client.clear_entities()
    assert entities == []


@pytest.mark.parametrize(("value", "expected"), [("4", 4), ("", 1), ("0", 1), ("-3", 1),
                                                 ("9999", MAX_CLIENTS)])
def test_max_clients(value, expected):
    client = main.Client(engine)
    client.level.configstrings[CS_MAXCLIENTS] = value
    assert client.max_clients() == expected


def fake_cvar(string, modified=False):
    return SimpleNamespace(string=string, value=float(string) if string.isdigit() else 0,
                           modified=modified)


@pytest.mark.parametrize(("skin", "modified", "gender"), [
    ("female/athena", False, "female"),
    ("Cyborg/oni911", False, "male"),
    ("ogro/grunt", False, "none"),
    ("female/athena", True, None),  # gender set by the player: kept
])
def test_gender_from_the_skin(monkeypatch, skin, modified, gender):
    set_to = []
    monkeypatch.setattr(engine.cvars, "set", lambda name, value: set_to.append(value))
    cvars = SimpleNamespace(gender_auto=fake_cvar("1"), gender=fake_cvar("male", modified),
                            skin=fake_cvar(skin))
    monkeypatch.setattr(engine.client, "cvars", cvars)
    engine.client.fix_up_gender()
    assert set_to == ([gender] if gender else [])
    assert not cvars.gender.modified


def test_setenv_as_the_c(monkeypatch):
    args = ["setenv", "Q2_TEST_VAR", "a", "b"]
    monkeypatch.setattr(engine.commands, "argc", lambda: len(args))
    monkeypatch.setattr(engine.commands, "arg", lambda i: args[i])
    monkeypatch.delenv("Q2_TEST_VAR", raising=False)
    engine.client._setenv()
    assert os.environ["Q2_TEST_VAR"] == "a b "  # each word with a space after it
    printed = []
    monkeypatch.setattr(main.printing, "printf",
                        lambda fmt, *a: printed.append(fmt % a))
    args[:] = ["setenv", "Q2_TEST_VAR"]
    engine.client._setenv()
    assert printed == ["Q2_TEST_VAR=a b \n"]
    os.environ.pop("Q2_TEST_VAR")


def test_cheat_cvars_reset_in_multiplayer(monkeypatch):
    client = main.Client(engine)
    cl = client.level
    values = {name: fake_cvar(value) for name, value in main.CHEAT_CVARS}
    values["timescale"].string = "2"
    monkeypatch.setattr(engine.cvars, "get", lambda name, value, flags: values[name])
    set_to = []
    monkeypatch.setattr(engine.cvars, "set", lambda name, value: set_to.append((name, value)))
    cl.configstrings[CS_MAXCLIENTS] = "1"
    client._fix_cvar_cheats()  # single player can cheat
    cl.configstrings[CS_MAXCLIENTS] = "8"
    client._fix_cvar_cheats()
    assert set_to == [("timescale", "1")]


def test_an_entity_keeps_its_id_until_it_starts_afresh(entities, monkeypatch):
    # Q2RTX's centity id, which the path tracer's motion vectors follow: a
    # new one each time the entity is not in the last frame
    client = engine.client
    monkeypatch.setattr(client, "level", state.ClientState())
    monkeypatch.setattr(client, "last_entity_id", 0)

    def receive(server_frame: int, number: int = 5) -> int:
        client.level.frame.server_frame = server_frame
        client.parser.delta_entity(state.Frame(), number, EntityState(), 0)
        return entities[number].id

    first = receive(10)
    assert first and receive(11) == first
    other = receive(11, number=6)
    assert other not in (0, first)
    assert receive(13) not in (0, first, other)  # missed frame 12
