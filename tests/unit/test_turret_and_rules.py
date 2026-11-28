"""The turrets (aiming, the driver, the rockets) and the game's frame rules
(the deathmatch limits, the map list, needpass)."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import shared
from game import g_main, g_turret
from game.header.local import FRAMETIME


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


def test_snap_to_eighths():
    assert g_turret._snap_to_eighths(1.06) == 1.0
    assert g_turret._snap_to_eighths(1.07) == 1.125
    assert g_turret._snap_to_eighths(-1.07) == -1.125


def gun(**fields):
    ent = SimpleNamespace(s=SimpleNamespace(angles=vec(), origin=vec()), move_angles=vec(),
                          pos1=vec(30, 0, 0), pos2=vec(-30, 360, 0), speed=50.0,
                          avelocity=vec(), owner=None, teamchain=None, spawnflags=0,
                          nextthink=0.0)
    ent.teammaster = ent
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


@pytest.fixture
def level(monkeypatch):
    monkeypatch.setattr(g_main, "level", SimpleNamespace(time=5.0), raising=False)


def test_the_gun_turns_at_its_speed(level):
    breach = gun()
    breach.move_angles[:] = (-80, 90, 0)  # beyond its pitch: held at 30 up
    g_turret.turret_breach_think(breach)
    assert breach.move_angles[0] == -30
    # 50 degrees a second, a tenth of it a frame
    assert list(breach.avelocity) == pytest.approx([-50, 50, 0])
    assert breach.nextthink == pytest.approx(5.0 + FRAMETIME)


def test_the_yaw_goes_to_the_nearer_limit(level):
    breach = gun(pos1=vec(30, 100, 0), pos2=vec(-30, 200, 0))
    breach.move_angles[1] = 220
    g_turret.turret_breach_think(breach)
    assert breach.move_angles[1] == 200
    breach.move_angles[1] = 60
    g_turret.turret_breach_think(breach)
    assert breach.move_angles[1] == 100


def test_the_rockets_damage_is_whole(monkeypatch):
    fired = []
    monkeypatch.setattr(g_turret.g_weapon, "fire_rocket",
                        lambda owner, start, d, damage, speed, radius, radius_damage:
                        fired.append((damage, speed, radius_damage)))
    monkeypatch.setattr(g_turret.local, "random", lambda: 0.37)
    monkeypatch.setattr(g_main, "skill", SimpleNamespace(value=1.0), raising=False)
    monkeypatch.setattr(g_main, "gi", SimpleNamespace(positioned_sound=lambda *a: None,
                                                      soundindex=lambda name: 0),
                        raising=False)
    breach = gun(move_origin=vec(10, 0, 0))
    breach.owner = object()
    g_turret._fire(breach)
    # as the C's ints: 118, not 118.5
    assert fired == [(118, 600, 118)]
    assert all(isinstance(value, int) for value in fired[0])


@pytest.fixture
def rules(monkeypatch):
    began = []
    monkeypatch.setattr(g_main.p_hud, "begin_intermission", began.append)
    changes = []

    def spawn():
        ent = SimpleNamespace()
        changes.append(ent)
        return ent

    monkeypatch.setattr(g_main.g_utils, "spawn", spawn)
    monkeypatch.setattr(g_main.g_utils, "find", lambda start, field, match: None)
    level = SimpleNamespace(mapname="base2", nextmap=None, intermissiontime=0, time=0.0)
    monkeypatch.setattr(g_main, "level", level)
    for name in ("dmflags", "sv_maplist"):
        monkeypatch.setattr(g_main, name, SimpleNamespace(value=0, string=""))
    return SimpleNamespace(began=began, level=level, monkeypatch=monkeypatch)


@pytest.mark.parametrize(("maplist", "mapname", "nextmap"), [
    ("base1 base2 base3", "base2", "base3"),
    ("base1,base2,base3", "BASE3", "base1"),  # round to the first
    ("BASE2", "base2", "base2"),  # only this map: as it's named now
    ("base1 base3", "base2", "base2"),  # not in it: the same map
])
def test_the_map_list(rules, maplist, mapname, nextmap):
    g_main.sv_maplist.string = maplist
    rules.level.mapname = mapname
    g_main.end_dm_level()
    assert rules.began[0].map == nextmap


def test_same_level_and_the_next_map(rules):
    g_main.dmflags.value = shared.DF_SAME_LEVEL
    g_main.end_dm_level()
    assert rules.began[0].map == "base2"
    g_main.dmflags.value = 0
    rules.level.nextmap = "base4"
    g_main.end_dm_level()
    assert rules.began[1].map == "base4"


def test_need_pass(monkeypatch):
    set_to = []
    monkeypatch.setattr(g_main, "gi", SimpleNamespace(cvar_set=lambda name, value: set_to.append(
        (name, value))), raising=False)
    monkeypatch.setattr(g_main, "password", SimpleNamespace(modified=True, string="secret"),
                        raising=False)
    monkeypatch.setattr(g_main, "spectator_password",
                        SimpleNamespace(modified=False, string="none"), raising=False)
    g_main.check_need_pass()
    assert set_to == [("needpass", "1")] and not g_main.password.modified
    g_main.check_need_pass()
    assert len(set_to) == 1  # only when one changes
