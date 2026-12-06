"""The player's trail: the ring of markers monsters follow."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import main
from quake2.game.player import trail as p_trail


def marker(game):
    return SimpleNamespace(classname="", timestamp=0.0,
                           s=SimpleNamespace(origin=np.zeros(3), angles=np.zeros(3)))


@pytest.fixture
def trail(monkeypatch):
    level = SimpleNamespace(time=0.0)
    monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=0), raising=False)
    monkeypatch.setattr(main.game, "level", level, raising=False)
    monkeypatch.setattr(p_trail.utils, "spawn", marker)
    seen = set()
    monkeypatch.setattr(p_trail.ai, "visible", lambda game, monster, other: id(other) in seen)
    trail = p_trail.PlayerTrail()
    trail.init(main.game)
    return SimpleNamespace(trail=trail, level=level, seen=seen)


def monster(trail_time):
    return SimpleNamespace(monsterinfo=SimpleNamespace(trail_time=trail_time))


def walk(t, count):
    for step in range(count):
        t.level.time = float(step + 1)
        t.trail.add(main.game, np.array([step * 10.0, 0.0, 0.0]))


def test_markers_face_away_from_the_last(trail):
    walk(trail, 3)
    last = trail.trail.last_spot()
    assert list(last.s.origin) == [20, 0, 0] and last.timestamp == 3.0
    assert last.s.angles[1] == 0  # east, from the marker at 10
    assert [m.classname for m in trail.trail.markers] == ["player_trail"] * p_trail.TRAIL_LENGTH


def test_the_ring_wraps(trail):
    walk(trail, p_trail.TRAIL_LENGTH + 2)
    assert trail.trail.head == 2
    assert trail.trail.last_spot().timestamp == p_trail.TRAIL_LENGTH + 2


def test_a_monster_takes_the_first_marker_newer_than_its_last(trail):
    walk(trail, 5)  # markers 0..4 at times 1..5; 5..7 unused, at time 0
    # from the oldest (the head, marker 5) on to the first newer than 2.0: marker 2
    first_newer = trail.trail.pick_next(monster(2.0))
    assert first_newer.timestamp == 3.0
    # can't see it, but can see the one before
    before = trail.trail.markers[1]
    trail.seen.add(id(before))
    assert trail.trail.pick_first(main.game, monster(2.0)) is before
    trail.seen.clear()
    assert trail.trail.pick_first(main.game, monster(2.0)) is first_newer


def test_no_trail_in_deathmatch(monkeypatch):
    monkeypatch.setattr(main.game, "deathmatch", SimpleNamespace(value=1), raising=False)
    trail = p_trail.PlayerTrail()
    trail.init(main.game)
    assert not trail.active and trail.pick_next(monster(0)) is None
    trail.add(main.game, np.zeros(3))  # ignored
    assert trail.head == 0
