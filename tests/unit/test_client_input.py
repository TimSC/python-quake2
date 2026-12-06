"""The movement commands: buttons, the command's moves and the pitch clamp."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from tests.unit.shared_engine import engine
from quake2.client import move_commands, main
from quake2.client.input import sdl2
from quake2.shared.movement import UserCmd


def test_to_short_cuts_toward_zero_and_wraps():
    assert [move_commands.to_short(v) for v in (67.9, -67.9, 0.5, 32767.5, 32768, -32769)] == [
        67, -67, 0, 32767, -32768, 32767]


def test_button_held_by_two_keys():
    button = move_commands.Button()
    button.press(10, 1000, now=2000)
    button.press(10, 1010, now=2000)  # repeat: ignored
    button.press(11, 1020, now=2000)
    assert button.down == [10, 11] and button.downtime == 1000
    button.release(10, 1100)
    assert button.state & move_commands.DOWN  # 11 still holds it
    button.release(11, 1150)
    assert not button.state & move_commands.DOWN and button.msec == 150
    assert button.state & move_commands.IMPULSE_UP


def test_button_without_a_time_and_from_the_console():
    button = move_commands.Button()
    button.press(-1, 0, now=500)  # typed at the console
    assert button.downtime == 400
    button.release(None, 0)  # unsticks it
    assert button.down == [0, 0] and button.state == move_commands.IMPULSE_UP


def test_button_fraction_of_the_frame():
    button = move_commands.Button(down=[5, 0], downtime=1000, state=move_commands.DOWN)
    assert button.fraction(now=1025, frame_msec=50) == 0.5
    assert button.downtime == 1025
    button.release(5, 1035)
    assert button.fraction(now=1100, frame_msec=50) == pytest.approx(0.2)
    assert button.fraction(now=1100, frame_msec=50) == 0


def test_clamp_pitch():
    assert move_commands.clamp_pitch(10, 0) == 10
    assert move_commands.clamp_pitch(100, 0) == 89
    assert move_commands.clamp_pitch(-100, 0) == -89
    assert move_commands.clamp_pitch(80, 350) == 80  # 350 is -10: 70 in all
    assert move_commands.clamp_pitch(400, 0) == 40  # wrapped


def test_center_progress_eases_out():
    assert move_commands.center_progress(0, 180) == 0
    assert move_commands.center_progress(90, 180) == 0.75
    assert move_commands.center_progress(200, 180) == 1.0


def speed(value):
    return SimpleNamespace(value=value)


def test_base_move_cuts_the_moves_as_the_c_does(monkeypatch):
    controls = move_commands.Controls(engine.client)
    controls.cvars = move_commands.InputCvars(
        nodelta=speed(0), centertime=speed(0), upspeed=speed(200), forwardspeed=speed(200),
        sidespeed=speed(200), yawspeed=speed(140), pitchspeed=speed(150),
        anglespeedkey=speed(1.5), run=speed(1))
    controls.frame_msec = 1000
    monkeypatch.setattr(engine.client, "controls", controls)
    monkeypatch.setattr(sdl2.backend, "frame_time", 10000)
    monkeypatch.setattr(engine.client.persistent, "net_frame_time", 0.0)
    monkeypatch.setattr(engine.client.level, "viewangles", [10.7, -20.7, 0.0])
    # forward down for 337 ms of the frame, back for 153
    controls.buttons["forward"].msec = 337
    controls.buttons["back"].msec = 153
    cmd = UserCmd()
    engine.client.controls.base_move(cmd)
    # 200 * 0.337 = 67.4 -> 67; 67 - 30.6 = 36.4 -> 36; doubled (running): 72.
    # Without the C's cuts it would be (67.4 - 30.6) * 2 = 73.6 -> 73.
    assert cmd.forwardmove == 72
    assert cmd.angles == [10, -20, 0]
