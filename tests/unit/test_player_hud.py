"""The HUD: the scoreboard's order and layout, the help computer and the stats."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.game_api import STAT_AMMO, STAT_AMMO_ICON, STAT_ARMOR, STAT_ARMOR_ICON, STAT_FRAGS, STAT_HEALTH, STAT_HELPICON, STAT_LAYOUTS, STAT_PICKUP_ICON, STAT_SELECTED_ITEM, STAT_TIMER, STAT_TIMER_ICON
from quake2.game import main
from quake2.game.player import hud


@pytest.fixture
def written(monkeypatch):
    """What the HUD writes, and stand-ins for the game's state."""
    out = []
    gi = SimpleNamespace(write_byte=lambda b: out.append(("byte", b)),
                         write_string=lambda s: out.append(("string", s)),
                         write_short=lambda v: out.append(("short", v)),
                         imageindex=lambda name: f"image:{name}")
    monkeypatch.setattr(main.game, "gi", gi, raising=False)
    level = SimpleNamespace(framenum=1200, time=10.0, level_name="The Outer Base",
                            killed_monsters=3, total_monsters=22, found_goals=1,
                            total_goals=2, found_secrets=0, total_secrets=3,
                            intermissiontime=0, pic_health="image:i_health")
    monkeypatch.setattr(main.game, "level", level, raising=False)
    return SimpleNamespace(out=out, level=level, monkeypatch=monkeypatch)


def players(written, scores, spectators=()):
    clients = [SimpleNamespace(resp=SimpleNamespace(score=score, spectator=i in spectators,
                                                    enterframe=0), ping=50)
               for i, score in enumerate(scores)]
    edicts = [None] + [SimpleNamespace(inuse=True) for _ in scores]
    game = SimpleNamespace(maxclients=len(scores), clients=clients)
    written.monkeypatch.setattr(main.game, "persistent", game, raising=False)
    written.monkeypatch.setattr(main.game, "edicts", edicts, raising=False)
    return edicts


def rows(layout):
    parts = layout.split("client ")[1:]
    return [int(part.split()[2]) for part in parts]


def test_scoreboard_highest_first_and_ties_in_slot_order(written):
    # the port's insertion loop never ended with a higher score after a lower
    edicts = players(written, [1, 5, 3, 5], spectators={2})
    hud.deathmatch_scoreboard_message(main.game, edicts[2], edicts[1])
    kind, layout = written.out[1]
    assert rows(layout) == [1, 3, 0]  # the spectator left out
    assert layout.startswith("xv 32 yv 32 picn tag1 client 0 32 1 5 50 2 ")
    assert "xv 32 yv 96 picn tag2 " in layout  # the killer, third


def test_scoreboard_twelve_at_most_in_two_columns(written):
    players(written, list(range(14)))
    hud.deathmatch_scoreboard_message(main.game, None, None)
    layout = written.out[1][1]
    assert rows(layout) == list(range(13, 1, -1))
    assert "client 160 32 7 " in layout  # the seventh starts the second column


def test_help_computer(written, monkeypatch):
    monkeypatch.setattr(main.game, "skill", SimpleNamespace(value=1.0), raising=False)
    monkeypatch.setattr(main.game, "persistent", SimpleNamespace(helpmessage1="Find the key",
                                                                 helpmessage2=""), raising=False)
    hud.help_computer_message(main.game, SimpleNamespace())
    layout = written.out[1][1]
    assert 'string2 "medium"' in layout and 'cstring2 "The Outer Base"' in layout
    assert layout.endswith('string2 "  3/ 22     1/2       0/3" ')


def test_set_stats(written, monkeypatch):
    items = hud.items
    monkeypatch.setattr(items, "power_armor_type", lambda game, ent: 0)
    monkeypatch.setattr(items, "armor_index", lambda game, ent: 0)
    monkeypatch.setattr(items, "get_item_by_index", lambda game, index: None)
    monkeypatch.setattr(main.game.items, "items", [None, SimpleNamespace(icon="a_shells")])
    monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=0), raising=False)
    client = SimpleNamespace(
        ammo_index=1, pickup_msg_time=0.0, quad_framenum=0, invincible_framenum=1500,
        enviro_framenum=1300, breather_framenum=0, showscores=False, showhelp=True,
        showinventory=True, resp=SimpleNamespace(score=7),
        pers=SimpleNamespace(inventory=[0, 25], selected_item=0, health=100,
                             helpchanged=0, hand=0, weapon=None),
        ps=SimpleNamespace(stats=[9] * 32, fov=90))
    hud.set_stats(main.game, SimpleNamespace(client=client, health=-120, flags=0))
    stats = client.ps.stats
    assert stats[STAT_HEALTH] == -99
    assert (stats[STAT_AMMO_ICON], stats[STAT_AMMO]) == ("image:a_shells", 25)
    assert (stats[STAT_ARMOR_ICON], stats[STAT_ARMOR]) == (0, 0)
    # the first powerup running: invulnerability, 30 frames' tenths left
    assert stats[STAT_TIMER_ICON] == "image:p_invulnerability"
    assert stats[STAT_TIMER] == 30
    assert stats[STAT_SELECTED_ITEM] == -1
    assert stats[STAT_LAYOUTS] == 3  # help and inventory
    assert stats[STAT_FRAGS] == 7 and stats[STAT_HELPICON] == 0
    assert stats[STAT_PICKUP_ICON] == 0  # the pickup message is over
