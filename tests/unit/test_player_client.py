"""The players: spawn points, the coop respawn state, bodies, connecting and obituaries."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common import infostring
from common.engine import engine
from common.header import shared
from game.header import local
from game.player import client as p_client


def spot(x, classname="info_player_deathmatch"):
    s = shared.EntityState()
    s.origin[:] = (x, 0, 0)
    return SimpleNamespace(classname=classname, s=s, targetname=None)


@pytest.fixture
def world(monkeypatch):
    spots = [spot(x) for x in (0, 100, 200, 300, 400)]
    players = [SimpleNamespace(inuse=True, health=100, s=spot(5).s)]  # by the first spot

    def find(after, field, classname):
        found = [s for s in spots if s.classname == classname]
        if after is None:
            return found[0] if found else None
        index = found.index(after) + 1
        return found[index] if index < len(found) else None

    monkeypatch.setattr(p_client.g_utils, "find", find)
    monkeypatch.setattr(p_client.g_main, "maxclients", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(p_client.g_main, "g_edicts", [None, *players], raising=False)
    printed = []
    monkeypatch.setattr(p_client.g_main, "gi", SimpleNamespace(
        bprintf=lambda level, text: printed.append(text)), raising=False)
    return SimpleNamespace(spots=spots, printed=printed, monkeypatch=monkeypatch)


@pytest.mark.parametrize(("random", "chosen"), [(0, 2), (1, 3), (2, 4)])
def test_random_deathmatch_spot_skips_the_two_nearest(world, random, chosen):
    # the player is by spots 0 and 1: as the C's do-while, those are skipped
    # (the port stopped one spot early, and could pick spot 0)
    world.monkeypatch.setattr(p_client.rand, "randk", lambda: random)
    assert p_client.select_random_deathmatch_spawn_point() is world.spots[chosen]


def test_farthest_deathmatch_spot(world):
    assert p_client.select_farthest_deathmatch_spawn_point() is world.spots[4]


def test_the_coop_respawn_state_is_a_copy(monkeypatch):
    # the port shared one: the keys kept at death were cleared with the inventory
    weapon = object()
    client = SimpleNamespace(pers=local.ClientPersistent())
    client.pers.weapon = weapon
    client.pers.inventory[5] = 1
    monkeypatch.setattr(p_client.g_main, "level", SimpleNamespace(framenum=7), raising=False)
    p_client.init_client_resp(client)
    kept = client.resp.coop_respawn
    assert kept is not client.pers and kept.inventory == client.pers.inventory
    client.pers.inventory[5] = 0
    assert kept.inventory[5] == 1
    assert kept.weapon is weapon  # the items are shared, not copied


def test_a_body_gets_its_own_state(monkeypatch):
    player_s = shared.EntityState()
    player_s.origin[:] = (1, 2, 3)
    player_s.number = 1
    vec = lambda: np.zeros(3, dtype=np.float32)  # noqa: E731
    player = SimpleNamespace(s=player_s, svflags=0, mins=vec(), maxs=vec(), absmin=vec(),
                             absmax=vec(), size=vec(), solid=2, clipmask=0, owner=None,
                             movetype=0)
    body = SimpleNamespace(s=shared.EntityState(), mins=vec(), maxs=vec(), absmin=vec(),
                           absmax=vec(), size=vec())
    edicts = [None, player, body]
    monkeypatch.setattr(p_client.g_main, "g_edicts", edicts, raising=False)
    monkeypatch.setattr(p_client.g_main, "maxclients", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(p_client.g_main, "level", SimpleNamespace(body_que=0), raising=False)
    monkeypatch.setattr(p_client.g_main, "gi", SimpleNamespace(
        unlinkentity=lambda e: None, linkentity=lambda e: None), raising=False)
    p_client._copy_to_body_queue(player)
    # the port shared the player's state: the body moved with it, and it was renumbered
    assert body.s is not player.s and body.s.number == 2 and player.s.number == 1
    assert list(body.s.origin) == [1, 2, 3]
    player.s.origin[0] = 50
    assert body.s.origin[0] == 1


def test_a_refused_client_gets_the_reason(monkeypatch):
    monkeypatch.setattr(p_client.g_main, "deathmatch", SimpleNamespace(value=0), raising=False)
    monkeypatch.setattr(p_client.g_main, "filterban", SimpleNamespace(value=1), raising=False)
    passwords = {"password": "secret"}
    monkeypatch.setattr(engine.cvars, "string", passwords.get)
    accepted, userinfo = p_client.client_connect(SimpleNamespace(), "\\name\\Player")
    # the server reads rejmsg from the userinfo it gets back
    assert not accepted
    assert infostring.value_for_key(userinfo, "rejmsg") == "Password required or incorrect."


def victim(name="Player", gender="male"):
    return SimpleNamespace(client=SimpleNamespace(pers=SimpleNamespace(
        netname=name, userinfo=f"\\gender\\{gender}"), resp=SimpleNamespace(score=0)),
        enemy=None)


@pytest.mark.parametrize(("mod", "gender", "message"), [
    (local.MOD_FALLING, "male", "Player cratered.\n"),
    (local.MOD_R_SPLASH, "female", "Player blew herself up.\n"),
    (local.MOD_HG_SPLASH, "cyborg", "Player tripped on its own grenade.\n"),
    (local.MOD_BLASTER, "male", "Player killed himself.\n"),
])
def test_obituaries_for_oneself(world, mod, gender, message):
    world.monkeypatch.setattr(p_client.g_main, "deathmatch", SimpleNamespace(value=1),
                              raising=False)
    world.monkeypatch.setattr(p_client.g_main, "coop", SimpleNamespace(value=0), raising=False)
    world.monkeypatch.setattr(p_client.g_main, "means_of_death", mod, raising=False)
    player = victim(gender=gender)
    world_entity = None if mod == local.MOD_FALLING else player
    p_client.client_obituary(player, world_entity, world_entity)
    assert world.printed == [message] and player.client.resp.score == -1


def test_obituary_for_a_kill(world):
    world.monkeypatch.setattr(p_client.g_main, "deathmatch", SimpleNamespace(value=1),
                              raising=False)
    world.monkeypatch.setattr(p_client.g_main, "coop", SimpleNamespace(value=0), raising=False)
    world.monkeypatch.setattr(p_client.g_main, "means_of_death", local.MOD_ROCKET, raising=False)
    player, killer = victim(), victim("Killer")
    p_client.client_obituary(player, killer, killer)
    assert world.printed == ["Player ate Killer's rocket\n"]
    assert killer.client.resp.score == 1 and player.enemy is killer
