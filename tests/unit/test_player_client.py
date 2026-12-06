"""The players: spawn points, the coop respawn state, bodies, connecting and obituaries."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import main, utils
from quake2.game.damage import MOD_BLASTER, MOD_FALLING, MOD_HG_SPLASH, MOD_ROCKET, MOD_R_SPLASH
from quake2.game.edict import ANIM_DEATH, ClientPersistent, DAMAGE_NO
from quake2.game.player import client as p_client
from quake2.game.player import death, spawn_points
from quake2.shared import infostring, rand
from quake2.shared.game_api import EntityState


def spot(x, classname="info_player_deathmatch"):
    s = EntityState()
    s.origin[:] = (x, 0, 0)
    return SimpleNamespace(classname=classname, s=s, targetname=None)


@pytest.fixture
def world(monkeypatch):
    spots = [spot(x) for x in (0, 100, 200, 300, 400)]
    players = [SimpleNamespace(inuse=True, health=100, s=spot(5).s)]  # by the first spot

    def find(game, after, field, classname):
        found = [s for s in spots if s.classname == classname]
        if after is None:
            return found[0] if found else None
        index = found.index(after) + 1
        return found[index] if index < len(found) else None

    monkeypatch.setattr(utils, "find", find)
    monkeypatch.setattr(main.game, "maxclients", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(main.game, "edicts", [None, *players], raising=False)
    printed = []
    monkeypatch.setattr(main.game, "gi", SimpleNamespace(
        bprintf=lambda level, text: printed.append(text)), raising=False)
    return SimpleNamespace(spots=spots, printed=printed, monkeypatch=monkeypatch)


@pytest.mark.parametrize(("random", "chosen"), [(0, 2), (1, 3), (2, 4)])
def test_random_deathmatch_spot_skips_the_two_nearest(world, random, chosen):
    # the player is by spots 0 and 1: as the C's do-while, those are skipped
    # (the port stopped one spot early, and could pick spot 0)
    world.monkeypatch.setattr(main.game.random, "randk", lambda: random)
    assert spawn_points.select_random_deathmatch_spawn_point(main.game) is world.spots[chosen]


def test_farthest_deathmatch_spot(world):
    assert spawn_points.select_farthest_deathmatch_spawn_point(main.game) is world.spots[4]


def test_the_coop_respawn_state_is_a_copy(monkeypatch):
    # the port shared one: the keys kept at death were cleared with the inventory
    weapon = object()
    client = SimpleNamespace(pers=ClientPersistent())
    client.pers.weapon = weapon
    client.pers.inventory[5] = 1
    monkeypatch.setattr(main.game, "level", SimpleNamespace(framenum=7), raising=False)
    p_client.init_client_resp(main.game, client)
    kept = client.resp.coop_respawn
    assert kept is not client.pers and kept.inventory == client.pers.inventory
    client.pers.inventory[5] = 0
    assert kept.inventory[5] == 1
    assert kept.weapon is weapon  # the items are shared, not copied


def test_a_body_gets_its_own_state(monkeypatch):
    player_s = EntityState()
    player_s.origin[:] = (1, 2, 3)
    player_s.number = 1
    vec = lambda: np.zeros(3, dtype=np.float32)  # noqa: E731
    player = SimpleNamespace(s=player_s, svflags=0, mins=vec(), maxs=vec(), absmin=vec(),
                             absmax=vec(), size=vec(), solid=2, clipmask=0, owner=None,
                             movetype=0)
    body = SimpleNamespace(s=EntityState(), mins=vec(), maxs=vec(), absmin=vec(),
                           absmax=vec(), size=vec())
    edicts = [None, player, body]
    monkeypatch.setattr(main.game, "edicts", edicts, raising=False)
    monkeypatch.setattr(main.game, "maxclients", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(main.game, "level", SimpleNamespace(body_que=0), raising=False)
    monkeypatch.setattr(main.game, "gi", SimpleNamespace(
        unlinkentity=lambda e: None, linkentity=lambda e: None), raising=False)
    death.copy_to_body_queue(main.game, player)
    # the port shared the player's state: the body moved with it, and it was renumbered
    assert body.s is not player.s and body.s.number == 2 and player.s.number == 1
    assert list(body.s.origin) == [1, 2, 3]
    player.s.origin[0] = 50
    assert body.s.origin[0] == 1


def test_a_refused_client_gets_the_reason(monkeypatch):
    monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=0), raising=False)
    monkeypatch.setattr(main.game, "filterban", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(main.game, "password", SimpleNamespace(string="secret"),
                        raising=False)
    monkeypatch.setattr(main.game, "spectator_password", SimpleNamespace(string=""),
                        raising=False)
    accepted, userinfo = p_client.client_connect(main.game, SimpleNamespace(), "\\name\\Player")
    # the server reads rejmsg from the userinfo it gets back
    assert not accepted
    assert infostring.value_for_key(userinfo, "rejmsg") == "Password required or incorrect."


def victim(name="Player", gender="male"):
    return SimpleNamespace(client=SimpleNamespace(pers=SimpleNamespace(
        netname=name, userinfo=f"\\gender\\{gender}"), resp=SimpleNamespace(score=0)),
        enemy=None)


@pytest.mark.parametrize(("mod", "gender", "message"), [
    (MOD_FALLING, "male", "Player cratered.\n"),
    (MOD_R_SPLASH, "female", "Player blew herself up.\n"),
    (MOD_HG_SPLASH, "cyborg", "Player tripped on its own grenade.\n"),
    (MOD_BLASTER, "male", "Player killed himself.\n"),
])
def test_obituaries_for_oneself(world, mod, gender, message):
    world.monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=1),
                              raising=False)
    world.monkeypatch.setattr(main.game, "coop", SimpleNamespace(value=0), raising=False)
    world.monkeypatch.setattr(main.game, "means_of_death", mod, raising=False)
    player = victim(gender=gender)
    world_entity = None if mod == MOD_FALLING else player
    death.client_obituary(main.game, player, world_entity, world_entity)
    assert world.printed == [message] and player.client.resp.score == -1


def test_obituary_for_a_kill(world):
    world.monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=1),
                              raising=False)
    world.monkeypatch.setattr(main.game, "coop", SimpleNamespace(value=0), raising=False)
    world.monkeypatch.setattr(main.game, "means_of_death", MOD_ROCKET, raising=False)
    player, killer = victim(), victim("Killer")
    death.client_obituary(main.game, player, killer, killer)
    assert world.printed == ["Player ate Killer's rocket\n"]
    assert killer.client.resp.score == 1 and player.enemy is killer


def dying_player(health, deadflag=0):
    client = SimpleNamespace(
        weapon_sound=1, respawn_time=0, anim_priority=0, anim_end=0,
        ps=SimpleNamespace(pmove=SimpleNamespace(pm_type=0, pm_flags=0)),
        pers=SimpleNamespace(inventory=[]), resp=None)
    player = SimpleNamespace(
        client=client, health=health, deadflag=deadflag, flags=0, svflags=0, sounds=0,
        takedamage=0, movetype=0, avelocity=np.ones(3, dtype=np.float32),
        maxs=np.zeros(3, dtype=np.float32),
        s=SimpleNamespace(modelindex2=1, angles=np.ones(3, dtype=np.float32), sound=1, frame=0))
    return player


@pytest.fixture
def dying(monkeypatch):
    thrown = []
    gi = SimpleNamespace(soundindex=lambda name: name, linkentity=lambda ent: None)
    monkeypatch.setattr(main.game, "gi", gi, raising=False)
    for name, value in (("level", SimpleNamespace(time=5.0)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop", SimpleNamespace(value=0))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    for name in ("look_at_killer", "client_obituary", "toss_client_weapon"):
        monkeypatch.setattr(death, name, lambda *a: None)
    monkeypatch.setattr(death.gibs, "throw_gib", lambda game, ent, model, damage,
                        kind: thrown.append(
        model))
    monkeypatch.setattr(death.gibs, "throw_client_head", lambda game, ent,
                        damage: thrown.append("head"))
    monkeypatch.setattr(main.game, "items", [])
    monkeypatch.setattr(death.death_animations, "next", 0)
    return thrown


def test_a_player_below_gib_health_gibs(dying):
    player = dying_player(death.GIB_HEALTH - 1)
    death.player_die(main.game, player, player, player, 50, None)
    assert dying == [death.GIB_MODEL] * 4 + ["head"]
    assert player.sounds == "misc/udeath.wav" and player.takedamage == DAMAGE_NO


def test_the_death_animations_go_round(dying):
    first_frames = []
    for _ in range(4):
        player = dying_player(0)
        player.sounds = "set"
        death.player_die(main.game, player, player, player, 10, None)
        first_frames.append(player.s.frame + 1)
        assert player.client.anim_priority == ANIM_DEATH and not dying
    starts = [first for first, last in death.DEATH_ANIMATIONS]
    assert first_frames == [starts[1], starts[2], starts[0], starts[1]]
