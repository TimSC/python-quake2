"""The spectators' chase camera: stepping through the players and placing the
view behind the one chased."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.movement import PMF_NO_PREDICTION, PmType
from quake2.game import main
from quake2.game import chase


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


class Edict(SimpleNamespace):
    __eq__ = object.__eq__  # as the game's: the edicts are found by identity
    __hash__ = object.__hash__


def player(spectator=False, inuse=True):
    pmove = SimpleNamespace(pm_flags=0, pm_type=0, delta_angles=[0, 0, 0])
    client = SimpleNamespace(resp=SimpleNamespace(spectator=spectator, cmd_angles=vec()),
                             chase_target=None, update_chase=False, v_angle=vec(),
                             ps=SimpleNamespace(pmove=pmove, viewangles=vec()), killer_yaw=0.0)
    return Edict(inuse=inuse, client=client, s=SimpleNamespace(origin=vec()),
                 viewheight=22, groundentity=object(), deadflag=0)


@pytest.fixture
def players(monkeypatch):
    # the world, then four players: 1 and 3 play, 2 spectates, 4 is empty
    edicts = [object(), player(), player(spectator=True), player(), player(inuse=False)]
    linked = []
    centered = []
    gi = SimpleNamespace(trace=lambda start, mins, maxs, end, *a: SimpleNamespace(
                             fraction=1.0, endpos=np.array(end, dtype=np.float32)),
                         linkentity=linked.append,
                         centerprintf=lambda ent, msg: centered.append(msg))
    monkeypatch.setattr(main.game, "edicts", edicts, raising=False)
    monkeypatch.setattr(main.game, "maxclients", SimpleNamespace(value=4), raising=False)
    monkeypatch.setattr(main.game, "gi", gi, raising=False)
    return SimpleNamespace(edicts=edicts, linked=linked, centered=centered)


def test_stepping_skips_spectators_and_wraps(players):
    e = players.edicts
    watcher = e[2]
    watcher.client.chase_target = e[1]
    chase.chase_next(main.game, watcher)
    assert watcher.client.chase_target is e[3] and watcher.client.update_chase
    chase.chase_next(main.game, watcher)  # past the empty slot, round to the first
    assert watcher.client.chase_target is e[1]
    chase.chase_prev(main.game, watcher)
    assert watcher.client.chase_target is e[3]


def test_the_only_player_is_chased_again(players):
    e = players.edicts
    e[3].inuse = False
    watcher = e[2]
    watcher.client.chase_target = e[1]
    chase.chase_next(main.game, watcher)
    assert watcher.client.chase_target is e[1]


def test_the_camera_is_behind_and_above(players):
    e = players.edicts
    target = e[1]
    target.s.origin[:] = (100, 0, 0)
    target.client.v_angle[:] = (80, 90, 0)  # looking far down: held at 56
    watcher = e[2]
    chase.get_chase_target(main.game, watcher)
    assert watcher.client.chase_target is target
    origin = watcher.s.origin
    # behind (the target faces +y), at least 20 above its feet
    assert origin[1] < 0 and origin[2] >= 20
    pmove = watcher.client.ps.pmove
    assert pmove.pm_type == PmType.FREEZE
    assert pmove.pm_flags & PMF_NO_PREDICTION and watcher.viewheight == 0
    assert list(watcher.client.ps.viewangles) == [80, 90, 0] and players.linked == [watcher]


def test_a_dead_target_is_seen_looking_at_its_killer(players):
    e = players.edicts
    e[1].deadflag = 1
    e[1].client.killer_yaw = 45.0
    chase.get_chase_target(main.game, e[2])
    view = e[2].client.ps.viewangles
    assert list(view) == [-15, 45, 40]
    assert e[2].client.ps.pmove.pm_type == PmType.DEAD


def test_the_chase_stops_when_no_one_is_left(players):
    e = players.edicts
    watcher = e[2]
    watcher.client.chase_target = e[1]
    watcher.client.ps.pmove.pm_flags = PMF_NO_PREDICTION
    e[1].client.resp.spectator = True
    e[3].inuse = False
    chase.update_chase_cam(main.game, watcher)
    assert watcher.client.chase_target is None and not watcher.client.ps.pmove.pm_flags
    chase.get_chase_target(main.game, watcher)
    assert players.centered == ["No other players to chase."]
