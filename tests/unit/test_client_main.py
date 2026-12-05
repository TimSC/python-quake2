"""The client's entity list, max clients, gender_auto, setenv and the cheat cvars."""

import os
from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_main, context
from client.header import client as client_h
from common.header import shared
from common.engine import engine


@pytest.fixture
def entities(monkeypatch):
    monkeypatch.setattr(cl_main.client, "entities", [])
    return cl_main.client.entities


def test_entities_grow_to_powers_of_two(entities):
    first = cl_main.client.alloc_entity(3)
    assert len(entities) == context.ALLOC_ENTITIES_MIN
    assert cl_main.client.alloc_entity(3) is first
    cl_main.client.alloc_entity(40)
    assert len(entities) == 64
    assert entities[3] is first  # kept as it grows
    assert cl_main.client.alloc_entity(-1) is None
    assert cl_main.client.alloc_entity(client_h.MAX_CL_ENTNUM + 1) is None
    cl_main.client.clear_entities()
    assert entities == []


@pytest.mark.parametrize(("value", "expected"), [("4", 4), ("", 1), ("0", 1), ("-3", 1),
                                                 ("9999", shared.MAX_CLIENTS)])
def test_max_clients(value, expected):
    client = context.Client()
    client.level.configstrings[shared.CS_MAXCLIENTS] = value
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
    monkeypatch.setattr(cl_main.client, "cvars", cvars)
    cl_main.fix_up_gender()
    assert set_to == ([gender] if gender else [])
    assert not cvars.gender.modified


def test_setenv_as_the_c(monkeypatch):
    args = ["setenv", "Q2_TEST_VAR", "a", "b"]
    monkeypatch.setattr(engine.commands, "argc", lambda: len(args))
    monkeypatch.setattr(engine.commands, "arg", lambda i: args[i])
    monkeypatch.delenv("Q2_TEST_VAR", raising=False)
    cl_main._setenv()
    assert os.environ["Q2_TEST_VAR"] == "a b "  # each word with a space after it
    printed = []
    monkeypatch.setattr(cl_main.clientserver, "printf",
                        lambda fmt, *a: printed.append(fmt % a))
    args[:] = ["setenv", "Q2_TEST_VAR"]
    cl_main._setenv()
    assert printed == ["Q2_TEST_VAR=a b \n"]
    os.environ.pop("Q2_TEST_VAR")


def test_cheat_cvars_reset_in_multiplayer(monkeypatch):
    client = context.Client()
    cl = client.level
    monkeypatch.setattr(cl_main, "client", client)
    monkeypatch.setattr(cl_main, "cl", cl)
    values = {name: fake_cvar(value) for name, value in cl_main.CHEAT_CVARS}
    values["timescale"].string = "2"
    monkeypatch.setattr(engine.cvars, "get", lambda name, value, flags: values[name])
    set_to = []
    monkeypatch.setattr(engine.cvars, "set", lambda name, value: set_to.append((name, value)))
    cl.configstrings[shared.CS_MAXCLIENTS] = "1"
    cl_main._fix_cvar_cheats()  # single player can cheat
    cl.configstrings[shared.CS_MAXCLIENTS] = "8"
    cl_main._fix_cvar_cheats()
    assert set_to == [("timescale", "1")]
