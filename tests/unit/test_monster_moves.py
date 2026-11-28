"""The monsters as data: frames and moves, the frame loop, sounds and footsteps,
turning and chasing, and the moves of every monster."""

import importlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import shared
from game import g_monster
from game.header import local
from game.monster import frames as monster_frames
from game.monster import sounds as monster_sounds
from game.monster.boss3 import boss32
from game.monster.frames import Frame, Move, frames
from game.monster.misc import move


def test_frames_pad_and_think():
    think = object()
    got = frames(None, 3, -1.5, count=4, think={1: think})
    assert got == [Frame(None, 3), Frame(None, -1.5, think), Frame(None, 0), Frame(None, 0)]
    assert frames(None, 1, 2) == [Frame(None, 1), Frame(None, 2)]


def test_moves_compare_by_identity():
    # the save games find a move by its name: two alike are still two moves
    a, b = Move(0, 1, frames(None, count=2)), Move(0, 1, frames(None, count=2))
    assert a != b and a == a


def monster(move_, frame, nextframe=0, aiflags=0):
    info = SimpleNamespace(currentmove=move_, nextframe=nextframe, aiflags=aiflags, scale=2.0)
    return SimpleNamespace(monsterinfo=info, s=SimpleNamespace(frame=frame), svflags=0,
                           nextthink=0.0)


@pytest.fixture
def level(monkeypatch):
    monkeypatch.setattr(g_monster.g_main, "level", SimpleNamespace(time=5.0), raising=False)


def test_the_frame_loop(level):
    calls = []
    ai = lambda ent, dist: calls.append(("ai", ent.s.frame, dist))  # noqa: E731
    think = lambda ent: calls.append(("think", ent.s.frame))  # noqa: E731
    ended = []
    walk = Move(10, 12, frames(ai, 1, 2, 3, think={2: think}), ended.append)
    ent = monster(walk, 10)
    for _ in range(4):
        g_monster.move_frame(ent)
    # the distances are scaled; at the last frame the end runs, then it loops
    assert calls == [("ai", 11, 4.0), ("ai", 12, 6.0), ("think", 12), ("ai", 10, 2.0),
                     ("ai", 11, 4.0)]
    assert ended == [ent] and ent.nextthink == pytest.approx(5.1)


def test_a_held_frame_moves_nowhere(level):
    calls = []
    walk = Move(0, 2, frames(lambda ent, dist: calls.append(dist), 5, 5, 5))
    ent = monster(walk, 1, aiflags=local.AI_HOLD_FRAME)
    g_monster.move_frame(ent)
    assert ent.s.frame == 1 and calls == [0]
    ent.monsterinfo.nextframe = 2  # a set next frame clears the hold
    g_monster.move_frame(ent)
    assert ent.s.frame == 2 and not ent.monsterinfo.aiflags & local.AI_HOLD_FRAME


@pytest.fixture
def gi(monkeypatch):
    log = []
    stub = SimpleNamespace(soundindex=lambda path: log.append(path) or len(log),
                           sound=lambda ent, channel, sound, volume, attn, ofs: log.append(
                               ("sound", channel, sound, volume)))
    monkeypatch.setattr(monster_sounds.g_main, "gi", stub, raising=False)
    monkeypatch.setattr(monster_sounds.g_main, "g_monsterfootsteps", SimpleNamespace(value=1),
                        raising=False)
    return log


def test_sounds_load_in_order(gi):
    sounds = monster_sounds.Sounds(pain="a.wav", die="b.wav", sight="c.wav")
    assert sounds.pain == 0  # until the spawn
    sounds.load("sight", "pain")
    assert gi == ["c.wav", "a.wav"] and (sounds.sight, sounds.pain, sounds.die) == (1, 2, 0)
    sounds.load()
    assert gi[2:] == ["a.wav", "b.wav", "c.wav"]
    with pytest.raises(AttributeError):
        sounds.idle  # noqa: B018


def test_footsteps_load_at_the_first_step(gi, monkeypatch):
    steps = monster_sounds.Footsteps("1.wav", "2.wav", volume=0.7)
    monkeypatch.setattr(monster_sounds.rand, "randk", lambda: 3)
    steps.play(object())
    assert gi == ["1.wav", "2.wav", ("sound", shared.CHAN_BODY, 2, 0.7)]
    steps.reset()
    assert steps.indexes == [0, 0]
    monster_sounds.g_main.g_monsterfootsteps.value = 0
    steps.play(object())
    assert len(gi) == 3  # off: nothing looked up or played


def test_turning_by_the_yaw_speed():
    ent = SimpleNamespace(s=SimpleNamespace(angles=np.zeros(3, dtype=np.float32)),
                          ideal_yaw=350.0, yaw_speed=20.0)
    ent.s.angles[shared.YAW] = 10
    move.change_yaw(ent)  # the short way, through 0
    assert ent.s.angles[shared.YAW] == pytest.approx(350, abs=0.01)
    ent.ideal_yaw = 90.0
    move.change_yaw(ent)
    assert ent.s.angles[shared.YAW] == pytest.approx(10, abs=0.01)


def box(lo, hi):
    return SimpleNamespace(absmin=np.array(lo, dtype=np.float32),
                           absmax=np.array(hi, dtype=np.float32))


def test_close_enough():
    ent = box((0, 0, 0), (10, 10, 10))
    assert move.close_enough(ent, box((15, 0, 0), (20, 10, 10)), 5)
    assert not move.close_enough(ent, box((15, 0, 0), (20, 10, 10)), 4)
    assert not move.close_enough(ent, box((0, 0, -30), (10, 10, -20)), 5)


def test_a_cornered_monster_falls_back_to_45_degrees(monkeypatch):
    tried = []
    monkeypatch.setattr(move, "step_direction", lambda ent, yaw, dist: tried.append(yaw))
    monkeypatch.setattr(move, "check_bottom", lambda ent: True)
    monkeypatch.setattr(move.rand, "randk", lambda: 0)
    origin = lambda *v: SimpleNamespace(origin=np.array(v, dtype=np.float32))  # noqa: E731
    actor = SimpleNamespace(ideal_yaw=100.0, s=origin(0, 0, 0), flags=0)
    enemy = SimpleNamespace(s=origin(100, 100, 0))
    move.new_chase_dir(actor, enemy, 10)
    # the C truncates the old direction to 90; the port used 100
    assert actor.ideal_yaw == 90
    assert tried[0] == 45  # straight at the enemy
    assert 270 not in tried[:-1] and tried[-1] == 270  # back, last


def test_makrons_torso_animates(monkeypatch):
    monkeypatch.setattr(boss32.g_main, "level", SimpleNamespace(time=1.0), raising=False)
    torso = SimpleNamespace(owner=None, s=SimpleNamespace(frame=boss32.boss32_h.FRAME_death301),
                            nextthink=0)
    boss32.makron_torso_think(torso)
    assert torso.s.frame == boss32.boss32_h.FRAME_death301 + 1  # the port's ++ left it
    torso.s.frame = boss32.boss32_h.FRAME_death320 - 1
    boss32.makron_torso_think(torso)
    assert torso.s.frame == boss32.boss32_h.FRAME_death301


def monster_modules():
    root = Path(monster_frames.__file__).parent
    for path in sorted(root.glob("*/*.py")):
        if not path.stem.endswith("_h") and path.parent.name != "misc":
            yield importlib.import_module(f"game.monster.{path.parent.name}.{path.stem}")


def test_every_monster_move_is_whole():
    moves = 0
    for module in monster_modules():
        for name, value in vars(module).items():
            if isinstance(value, Move):
                moves += 1
                if name == "boss2_move_fidget":
                    continue  # the C's range is backwards (it's never used)
                assert value.first_frame <= value.last_frame, name
                # each frame of the range has a frame (some C tables have more)
                assert len(value.frames) >= value.last_frame - value.first_frame + 1, name
                assert all(isinstance(f, Frame) for f in value.frames), name
    assert moves == 275
    assert monster_frames.Move is Move
