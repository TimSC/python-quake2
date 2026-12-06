"""The turrets (aiming, the driver, the rockets) and the game's frame rules
(the deathmatch limits, the map list, needpass)."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.game_api import DF_SAME_LEVEL
from quake2.game import main
from quake2.game.entities import turret
from quake2.game.state import FRAMETIME


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


def test_snap_to_eighths():
    assert turret._snap_to_eighths(1.06) == 1.0
    assert turret._snap_to_eighths(1.07) == 1.125
    assert turret._snap_to_eighths(-1.07) == -1.125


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
    monkeypatch.setattr(main.game, "level", SimpleNamespace(time=5.0), raising=False)


def test_the_gun_turns_at_its_speed(level):
    breach = gun()
    breach.move_angles[:] = (-80, 90, 0)  # beyond its pitch: held at 30 up
    turret.turret_breach_think(main.game, breach)
    assert breach.move_angles[0] == -30
    # 50 degrees a second, a tenth of it a frame
    assert list(breach.avelocity) == pytest.approx([-50, 50, 0])
    assert breach.nextthink == pytest.approx(5.0 + FRAMETIME)


def test_the_yaw_goes_to_the_nearer_limit(level):
    breach = gun(pos1=vec(30, 100, 0), pos2=vec(-30, 200, 0))
    breach.move_angles[1] = 220
    turret.turret_breach_think(main.game, breach)
    assert breach.move_angles[1] == 200
    breach.move_angles[1] = 60
    turret.turret_breach_think(main.game, breach)
    assert breach.move_angles[1] == 100


def test_the_rockets_damage_is_whole(monkeypatch):
    fired = []
    monkeypatch.setattr(turret.shots, "fire_rocket",
                        lambda game, owner, start, d, damage, speed, radius, radius_damage:
                        fired.append((damage, speed, radius_damage)))
    monkeypatch.setattr(turret, "random", lambda game: 0.37)
    monkeypatch.setattr(main.game, "skill", SimpleNamespace(value=1.0), raising=False)
    monkeypatch.setattr(main.game, "gi", SimpleNamespace(positioned_sound=lambda *a: None,
                                                         soundindex=lambda name: 0),
                        raising=False)
    breach = gun(move_origin=vec(10, 0, 0))
    breach.owner = object()
    turret._fire(main.game, breach)
    # as the C's ints: 118, not 118.5
    assert fired == [(118, 600, 118)]
    assert all(isinstance(value, int) for value in fired[0])


@pytest.fixture
def rules(monkeypatch):
    began = []
    monkeypatch.setattr(main.p_hud, "begin_intermission", lambda game, x: began.append(x))
    changes = []

    def spawn(game):
        ent = SimpleNamespace()
        changes.append(ent)
        return ent

    monkeypatch.setattr(main.utils, "spawn", spawn)
    monkeypatch.setattr(main.utils, "find", lambda game, start, field, match: None)
    level = SimpleNamespace(mapname="base2", nextmap=None, intermissiontime=0, time=0.0)
    monkeypatch.setattr(main.game, "level", level)
    for name in ("dmflags", "sv_maplist"):
        monkeypatch.setattr(main.game, name, SimpleNamespace(value=0, string=""))
    return SimpleNamespace(began=began, level=level, monkeypatch=monkeypatch)


@pytest.mark.parametrize(("maplist", "mapname", "nextmap"), [
    ("base1 base2 base3", "base2", "base3"),
    ("base1,base2,base3", "BASE3", "base1"),  # round to the first
    ("BASE2", "base2", "base2"),  # only this map: as it's named now
    ("base1 base3", "base2", "base2"),  # not in it: the same map
])
def test_the_map_list(rules, maplist, mapname, nextmap):
    main.game.sv_maplist.string = maplist
    rules.level.mapname = mapname
    main.end_dm_level(main.game)
    assert rules.began[0].map == nextmap


def test_same_level_and_the_next_map(rules):
    main.game.dmflags.value = DF_SAME_LEVEL
    main.end_dm_level(main.game)
    assert rules.began[0].map == "base2"
    main.game.dmflags.value = 0
    rules.level.nextmap = "base4"
    main.end_dm_level(main.game)
    assert rules.began[1].map == "base4"


def test_need_pass(monkeypatch):
    set_to = []
    monkeypatch.setattr(main.game, "gi", SimpleNamespace(cvar_set=lambda name,
                                                         value: set_to.append(
        (name, value))), raising=False)
    monkeypatch.setattr(main.game, "password", SimpleNamespace(modified=True, string="secret"),
                        raising=False)
    monkeypatch.setattr(main.game, "spectator_password",
                        SimpleNamespace(modified=False, string="none"), raising=False)
    main.check_need_pass(main.game)
    assert set_to == [("needpass", "1")] and not main.game.password.modified
    main.check_need_pass(main.game)
    assert len(set_to) == 1  # only when one changes
