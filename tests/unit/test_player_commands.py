"""The players' commands: the dispatch, cheats, give, the inventory, weapon
cycling, chat and its flood protection, teams, and the lists."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.game_api import DF_MODELTEAMS, DF_SKINTEAMS
from quake2.game import main
from quake2.game import commands, items
from quake2.game.damage import MOD_SUICIDE
from quake2.game.edict import ANIM_WAVE, FL_GODMODE, MOVETYPE_NOCLIP, MOVETYPE_WALK


class Edict(SimpleNamespace):
    __eq__ = object.__eq__  # as the game's: compared by identity
    __hash__ = object.__hash__


def player(name="Player", skin="male/grunt"):
    inventory = [0] * len(main.game.items)
    pers = SimpleNamespace(inventory=inventory, selected_item=-1, weapon=None, lastweapon=None,
                           netname=name, userinfo=f"\\skin\\{skin}", connected=True,
                           helpchanged=1)
    client = SimpleNamespace(pers=pers, chase_target=None, newweapon=None, showscores=False,
                             showhelp=False, showinventory=False, flood_when=[0.0] * 10,
                             flood_whenhead=0, flood_locktill=0.0, respawn_time=0.0,
                             resp=SimpleNamespace(spectator=False, score=0, enterframe=0),
                             ps=SimpleNamespace(stats=[0] * 32,
                                                pmove=SimpleNamespace(pm_flags=0)),
                             anim_priority=0, anim_end=0, ping=5, pickup_msg_time=0.0)
    return Edict(client=client, flags=0, health=50, max_health=100, inuse=True,
                 movetype=MOVETYPE_WALK, s=SimpleNamespace(frame=0, origin=np.zeros(3)),
                 enemy=None)


@pytest.fixture
def game(monkeypatch):
    printed = []
    args = []
    gi = SimpleNamespace(
        cprintf=lambda ent, level, fmt, *a: printed.append((ent, level, fmt % a if a else fmt)),
        dprintf=lambda fmt, *a: printed.append((None, None, fmt % a if a else fmt)),
        argc=lambda: len(args), argv=lambda i: args[i] if i < len(args) else "",
        args=lambda: " ".join(args[1:]), imageindex=lambda name: 7,
        cvar_forceset=lambda *a: None, unicast=lambda ent, reliable: None)
    you = player()
    edicts = [Edict(), you]
    for name, value in (("gi", gi), ("deathmatch", SimpleNamespace(value=0)),
                        ("coop", SimpleNamespace(value=0)),
                        ("sv_cheats", SimpleNamespace(value=0)),
                        ("dmflags", SimpleNamespace(value=0)),
                        ("g_quick_weap", SimpleNamespace(value=0)),
                        ("dedicated", SimpleNamespace(value=0)),
                        ("flood_msgs", SimpleNamespace(value=4)),
                        ("flood_persecond", SimpleNamespace(value=4)),
                        ("flood_waitdelay", SimpleNamespace(value=10)),
                        ("maxclients", SimpleNamespace(value=1)),
                        ("persistent", SimpleNamespace(maxclients=1, clients=[you.client])),
                        ("level", SimpleNamespace(time=10.0, intermissiontime=0, framenum=0)),
                        ("edicts", edicts)):
        monkeypatch.setattr(main.game, name, value, raising=False)
    main.game.items.reset()

    def run(*words, ent=you):
        args[:] = list(words)
        printed.clear()
        commands.client_command(main.game, ent)
        return [text for _, _, text in printed]

    return SimpleNamespace(run=run, you=you, printed=printed, edicts=edicts,
                           monkeypatch=monkeypatch, main=main)


def test_cheats_in_single_player_only(game):
    assert game.run("god") == ["godmode ON\n"] and game.you.flags & FL_GODMODE
    assert game.run("GOD") == ["godmode OFF\n"]  # any case
    assert game.run("notarget") == ["notarget ON\n"]
    assert game.run("noclip") == ["noclip ON\n"]
    assert game.you.movetype == MOVETYPE_NOCLIP
    game.main.game.coop.value = 1
    assert game.run("god") == [commands.CHEATS_OFF]


def test_give(game):
    you = game.you
    game.run("give", "health", "0")
    assert you.health == 1
    game.run("give", "health")
    assert you.health == 100
    shells = main.game.items.index(items.find_item(main.game, "Shells"))
    game.run("give", "shells", "33")
    assert you.client.pers.inventory[shells] == 33
    game.run("give", "armor")
    body = main.game.items.index(items.find_item(main.game, "Body Armor"))
    assert you.client.pers.inventory[body] == 200
    assert game.run("give", "frobnicator") == ["unknown item\n"]


def test_the_inventory_selection(game):
    you = game.you
    inventory = you.client.pers.inventory
    for name in ("Shotgun", "Quad Damage", "Machinegun"):
        inventory[main.game.items.index(items.find_item(main.game, name))] = 1
    shotgun = main.game.items.index(items.find_item(main.game, "Shotgun"))
    machinegun = main.game.items.index(items.find_item(main.game, "Machinegun"))
    quad = main.game.items.index(items.find_item(main.game, "Quad Damage"))
    game.run("invnext")
    assert you.client.pers.selected_item == shotgun
    game.run("invnextw")
    assert you.client.pers.selected_item == machinegun
    game.run("invnextp")
    assert you.client.pers.selected_item == quad
    game.run("invprevw")  # as the C, any item back
    assert you.client.pers.selected_item == machinegun
    assert game.run("use", "Rocket Launcher") == ["Out of item: Rocket Launcher\n"]
    assert game.run("drop", "Blaster") == ["Item is not dropable.\n"]


def test_weapnext_wraps_through_the_weapons(game, monkeypatch):
    you = game.you
    inventory = you.client.pers.inventory
    names = ("Blaster", "Shotgun", "Railgun")
    weapons = [items.find_item(main.game, name) for name in names]
    for weapon in weapons:
        inventory[main.game.items.index(weapon)] = 1
    used = []
    for weapon in weapons:
        monkeypatch.setattr(weapon, "use", lambda game, ent, item: (
            used.append(item.pickup_name), setattr(ent.client, "newweapon", item)))
    you.client.pers.weapon = weapons[2]
    game.run("weapnext")
    assert used == ["Blaster"]
    you.client.pers.weapon = weapons[0]
    game.run("weapprev")
    assert used[-1] == "Railgun"


def test_cycleweap_and_prefweap(game, monkeypatch):
    you = game.you
    inventory = you.client.pers.inventory
    shotgun = items.find_item(main.game, "Shotgun")
    railgun = items.find_item(main.game, "Railgun")
    for weapon in (shotgun, railgun):
        inventory[main.game.items.index(weapon)] = 1
        monkeypatch.setattr(weapon, "use", lambda game, ent, item: setattr(ent.client, "newweapon",
                                                                           item))
    shells = main.game.items.index(items.find_item(main.game, "Shells"))
    inventory[shells] = 5
    # the railgun has no slugs: the shotgun
    game.run("prefweap", "weapon_railgun", "weapon_shotgun")
    assert you.client.newweapon is shotgun
    # from the shotgun the next is the railgun, without slugs; round again the
    # shotgun is the current one: the railgun, for its use to say so
    you.client.pers.weapon = shotgun
    you.client.newweapon = None
    game.run("cycleweap", "weapon_shotgun", "weapon_railgun")
    assert you.client.newweapon is railgun
    assert game.run("cycleweap") == ["Usage: cycleweap classname1 classname2 .. classnameN\n"]


def test_say_and_flood_protection(game):
    game.main.game.deathmatch.value = 1
    lines = [game.run("say", '"hello there"')[-1] for _ in range(3)]
    assert lines == ["Player: hello there\n"] * 3
    game.run("say", "four")
    assert game.run("say", "five") == ["Flood protection: You can't talk for 10 seconds.\n"]
    assert game.run("say", "six") == ["You can't talk for 10 more seconds\n"]


def test_unknown_commands_are_said(game):
    assert game.run("hello", "world") == ["Player: hello world\n"]
    game.main.game.level.intermissiontime = 5.0
    assert game.run("god") == []  # not in the intermission
    assert game.run("say", "gg") == ["Player: gg\n"]


@pytest.mark.parametrize(("dmflags", "same"), [
    (0, False), (DF_MODELTEAMS, True),
    (DF_SKINTEAMS, False),  # as Yamagi: the whole model/skin is compared
])
def test_teams(game, dmflags, same):
    game.main.game.dmflags.value = dmflags
    assert commands.on_same_team(main.game, player(skin="male/grunt"),
                                 player(skin="male/viper")) == same


def test_waves(game):
    game.run("wave", "2")
    assert game.printed[-1][2] == "taunt\n"
    assert game.you.client.anim_priority == ANIM_WAVE
    game.you.client.anim_priority = 0
    game.run("wave", "9")
    assert game.printed[-1][2] == "point\n"


def test_players_and_kill(game, monkeypatch):
    assert game.run("players") == ["  0 Player\n\n1 players\n"]
    died = []
    monkeypatch.setattr(commands.death, "player_die", lambda game, *a: died.append(a[3]))
    game.you.client.respawn_time = 8.0
    game.run("kill")  # within five seconds of the respawn
    assert died == []
    game.you.client.respawn_time = 4.0
    game.run("kill")
    assert died == [100000] and game.main.game.means_of_death == MOD_SUICIDE


def test_teleport_places_the_player_and_may_turn_the_view(game):
    from quake2.game import utils
    from quake2.shared.movement import PMF_TIME_TELEPORT

    linked = []
    game.monkeypatch.setattr(game.main.game.gi, "unlinkentity", lambda ent: linked.append("out"),
                             raising=False)
    game.monkeypatch.setattr(game.main.game.gi, "linkentity", lambda ent: linked.append("in"),
                             raising=False)
    game.monkeypatch.setattr(utils, "kill_box", lambda g, ent: True)
    you = game.you
    you.velocity = np.array([5.0, 0.0, 0.0])
    you.s.angles = np.array([1.0, 2.0, 3.0])
    client = you.client
    client.v_angle = np.array([1.0, 2.0, 3.0])
    client.ps.viewangles = np.array([1.0, 2.0, 3.0])
    client.ps.pmove.delta_angles = [11, 22, 33]
    client.ps.pmove.pm_time = 0
    client.resp.cmd_angles = np.array([0.0, 90.0, 0.0])

    assert game.run("teleport", "1") == ["Usage: teleport x y z [pitch yaw roll]\n"]
    assert game.run("teleport", "10", "20", "30") == []
    np.testing.assert_array_equal(you.s.origin, [10, 20, 40])  # 10 above, as Q2RTX's
    assert not you.velocity.any() and not client.v_angle.any() and not you.s.angles.any()
    assert client.ps.pmove.pm_flags & PMF_TIME_TELEPORT and linked == ["out", "in"]
    assert client.ps.pmove.delta_angles == [11, 22, 33]  # the view keeps its angles

    # With angles, the delta takes the view from the client's angles to them,
    # as a teleporter's does.
    assert game.run("teleport", "0", "0", "0", "-10", "135", "0") == []
    # in 65536ths of a turn: -10 and 135 - 90 degrees
    assert client.ps.pmove.delta_angles == [-1820, 8192, 0]
