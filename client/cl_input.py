"""The player's movement commands (Yamagi's cl_input.c).

The movement keys are console commands in pairs (``+forward``,
``-forward``, ...), bound to keys; each pair drives a ``Button``, which
keeps how long it was held this frame. Each frame ``refresh_cmd`` builds
the frame's ``usercmd_t`` from the buttons and the mouse, and
``send_cmd`` sends it to the server with the two before it (so one lost
packet loses nothing).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from dataclasses import dataclass, field
from typing import Any

from client import cl_cin, cl_keyboard, cl_main
from client.header import client as client_h
from client.input import sdl2
from common import (
    clientserver,
    cmdparser,
    crc,
    cvar,
    frame,
    movemsg,
    netchan,
    szone,
    usercmd_delta,
)
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c

# a button's state bits
DOWN = 1
IMPULSE_DOWN = 2  # pressed this frame
IMPULSE_UP = 4  # released this frame
# the most a frame's command covers (ms)
MAX_FRAME_MSEC = 200


def to_short(value: float) -> int:
    """A value stored in one of the C's ``short`` fields: cut toward zero, to 16 bits."""
    return ((int(value) + 0x8000) & 0xFFFF) - 0x8000


@dataclass(slots=True)
class Button:
    """A movement key, which up to two keys can hold down."""

    down: list[int] = field(default_factory=lambda: [0, 0])  # the keys holding it
    downtime: int = 0  # when it went down (ms)
    msec: int = 0  # how long it was down this frame
    state: int = 0  # DOWN, IMPULSE_DOWN, IMPULSE_UP

    def press(self, key: int, time: int, now: int) -> None:
        """``key`` (-1 typed at the console: down until released) went down at ``time``."""
        if key in self.down:
            return  # a repeating key
        if not self.down[0]:
            self.down[0] = key
        elif not self.down[1]:
            self.down[1] = key
        else:
            clientserver.Com_Printf("Three keys down for a button!\n")
            return
        if self.state & DOWN:
            return  # still down
        self.downtime = time or now - 100
        self.state |= DOWN | IMPULSE_DOWN

    def release(self, key: int | None, time: int) -> None:
        """``key`` went up at ``time``; None (typed at the console) releases every key."""
        if key is None:
            # to unstick it
            self.down[:] = [0, 0]
            self.state = IMPULSE_UP
            return
        if self.down[0] == key:
            self.down[0] = 0
        elif self.down[1] == key:
            self.down[1] = 0
        else:
            return  # up without a down (a key passed on from the menu)
        if self.down[0] or self.down[1]:
            return  # another key still holds it
        if not self.state & DOWN:
            return  # already up (shouldn't happen)
        self.msec += time - self.downtime if time else 10
        self.state &= ~DOWN
        self.state |= IMPULSE_UP

    def fraction(self, now: int, frame_msec: int) -> float:
        """How much of the frame it was down for, from 0 to 1; clears the impulses."""
        self.state &= DOWN
        msec = self.msec
        self.msec = 0
        if self.state:
            # still down
            msec += now - self.downtime
            self.downtime = now
        return min(max(msec / frame_msec, 0), 1)


# the buttons, by their console command (+name and -name)
BUTTON_COMMANDS = {
    "moveup": "up", "movedown": "down", "left": "left", "right": "right",
    "forward": "forward", "back": "back", "lookup": "lookup", "lookdown": "lookdown",
    "strafe": "strafe", "moveleft": "moveleft", "moveright": "moveright", "speed": "speed",
    "attack": "attack", "use": "use", "klook": "klook",
}


@dataclass(slots=True)
class InputCvars:
    """The movement cvars: ``nodelta`` and ``centertime`` are made by ``init``, the speeds
    and ``run`` by cl_main."""

    nodelta: Any = None
    centertime: Any = None
    upspeed: Any = None
    forwardspeed: Any = None
    sidespeed: Any = None
    yawspeed: Any = None
    pitchspeed: Any = None
    anglespeedkey: Any = None
    run: Any = None


class Controls:
    """The movement buttons and what goes with building a command from them."""

    def __init__(self) -> None:
        self.buttons = {name: Button() for name in BUTTON_COMMANDS.values()}
        self.impulse = 0
        self.frame_msec = 0  # the time the command being built covers
        self.old_frame_time = 0
        # centerview easing back to level over cl_centertime ms
        self.center_target = 0.0
        self.center_progress = 1.0  # 0 to 1
        self.center_start = 0
        self.cvars = InputCvars()

    def held(self, name: str) -> bool:
        return bool(self.buttons[name].state & DOWN)

    def fraction(self, name: str) -> float:
        return self.buttons[name].fraction(sdl2.backend.frame_time, self.frame_msec)


# the client's controls (one client per process)
controls = Controls()


def center_progress(elapsed: float, duration: float) -> float:
    """How far centering the view has got: ``1 - (1 - x)^2`` (eased out), up to 1."""
    progress = elapsed / duration
    if progress >= 1.0:
        return 1.0
    progress = 1.0 - progress
    return 1.0 - progress * progress


def _adjust_angles() -> None:
    """Turns the view with the turning keys, and eases a centerview along."""
    cvars = controls.cvars
    viewangles = cl_main.cl.viewangles
    speed = cl_main.cls.net_frame_time
    if controls.held("speed"):
        speed *= cvars.anglespeedkey.value
    if not controls.held("strafe"):
        viewangles[shared.YAW] -= speed * cvars.yawspeed.value * controls.fraction("right")
        viewangles[shared.YAW] += speed * cvars.yawspeed.value * controls.fraction("left")
    if controls.held("klook"):
        viewangles[shared.PITCH] -= speed * cvars.pitchspeed.value * controls.fraction("forward")
        viewangles[shared.PITCH] += speed * cvars.pitchspeed.value * controls.fraction("back")
    up = controls.fraction("lookup")
    down = controls.fraction("lookdown")
    viewangles[shared.PITCH] -= speed * cvars.pitchspeed.value * up
    viewangles[shared.PITCH] += speed * cvars.pitchspeed.value * down

    if controls.center_progress < 1.0 and cvars.centertime.value > 0:
        progress = center_progress(sdl2.backend.frame_time - controls.center_start,
                                   cvars.centertime.value)
        viewangles[shared.PITCH] -= (progress - controls.center_progress) * controls.center_target
        controls.center_progress = progress


def _move(cmd: shared.usercmd_t, attr: str, amount: float) -> None:
    """Adds to one of the command's moves, a short in the C, cut after each step."""
    setattr(cmd, attr, to_short(getattr(cmd, attr) + amount))


def base_move(cmd: shared.usercmd_t) -> None:
    """Fills a fresh command from the movement keys."""
    _adjust_angles()
    cvars = controls.cvars
    cmd.reset()
    # the C copies the float angles into the short fields
    cmd.angles = [to_short(angle) for angle in cl_main.cl.viewangles]
    if controls.held("strafe"):
        _move(cmd, "sidemove", cvars.sidespeed.value * controls.fraction("right"))
        _move(cmd, "sidemove", -cvars.sidespeed.value * controls.fraction("left"))
    _move(cmd, "sidemove", cvars.sidespeed.value * controls.fraction("moveright"))
    _move(cmd, "sidemove", -cvars.sidespeed.value * controls.fraction("moveleft"))
    _move(cmd, "upmove", cvars.upspeed.value * controls.fraction("up"))
    _move(cmd, "upmove", -cvars.upspeed.value * controls.fraction("down"))
    if not controls.held("klook"):
        _move(cmd, "forwardmove", cvars.forwardspeed.value * controls.fraction("forward"))
        _move(cmd, "forwardmove", -cvars.forwardspeed.value * controls.fraction("back"))
    # the speed key, or always run
    if (controls.buttons["speed"].state & DOWN) ^ int(cvars.run.value):
        cmd.forwardmove = to_short(cmd.forwardmove * 2)
        cmd.sidemove = to_short(cmd.sidemove * 2)
        cmd.upmove = to_short(cmd.upmove * 2)


def clamp_pitch(pitch: float, delta_pitch: float) -> float:
    """The view's pitch, kept within 89 degrees up and down of level.

    ``delta_pitch`` is the server's offset to the view (from spawns and
    teleporters).
    """
    if delta_pitch > 180:
        delta_pitch -= 360
    if pitch + delta_pitch < -360:
        pitch += 360
    if pitch + delta_pitch > 360:
        pitch -= 360
    if pitch + delta_pitch > 89:
        pitch = 89 - delta_pitch
    if pitch + delta_pitch < -89:
        pitch = -89 - delta_pitch
    return pitch


def _current_cmd() -> shared.usercmd_t:
    return cl_main.cl.cmds[cl_main.cls.netchan.outgoing_sequence & (client_h.CMD_BACKUP - 1)]


def _start_frame() -> bool:
    """Sets the time the command covers; False when less than 1 ms has passed."""
    controls.frame_msec = sdl2.backend.frame_time - controls.old_frame_time
    if controls.frame_msec < 1:
        return False
    controls.frame_msec = min(controls.frame_msec, MAX_FRAME_MSEC)
    return True


def refresh_cmd() -> None:
    """Builds the command to send this packet frame."""
    cmd = _current_cmd()
    if not _start_frame():
        return
    base_move(cmd)
    sdl2.backend.move(cmd)
    # the angles, clamped for prediction
    viewangles = cl_main.cl.viewangles
    delta_pitch = shared.SHORT2ANGLE(
        cl_main.cl.frame.player_state.pmove.delta_angles[shared.PITCH])
    viewangles[shared.PITCH] = clamp_pitch(viewangles[shared.PITCH], delta_pitch)
    cmd.angles = [to_short(shared.ANGLE2SHORT(angle)) for angle in viewangles]
    # the time, for prediction
    ms = int(cl_main.cls.net_frame_time * 1000.0)
    cmd.msec = 100 if ms > 250 else ms
    controls.old_frame_time = sdl2.backend.frame_time
    # firing and using are sent at once
    if controls.buttons["attack"].state & IMPULSE_DOWN or (
            controls.buttons["use"].state & IMPULSE_DOWN):
        cl_main.cls.force_packet = True


def refresh_move() -> None:
    """Adds this render frame's movement to the command being built."""
    cmd = _current_cmd()
    if not _start_frame():
        return
    base_move(cmd)
    sdl2.backend.move(cmd)
    controls.old_frame_time = sdl2.backend.frame_time


def _finalize_cmd() -> None:
    """The buttons, impulse and light level, just before the command is sent."""
    cmd = _current_cmd()
    for name, bit in (("attack", shared.BUTTON_ATTACK), ("use", shared.BUTTON_USE)):
        button = controls.buttons[name]
        if button.state & (DOWN | IMPULSE_DOWN):
            cmd.buttons |= bit
        button.state &= ~IMPULSE_DOWN
    if cl_keyboard.keys.any_down and cl_main.cls.key_dest == client_h.KeyDest.GAME:
        cmd.buttons |= shared.BUTTON_ANY
    cmd.impulse = controls.impulse
    controls.impulse = 0
    # the light level, for the muzzle flash
    cmd.lightlevel = int(cl_main.client.cvars.lightlevel.value) & 0xFF


def send_cmd() -> None:
    """Sends the command (and the two before it) to the server."""
    cl = cl_main.cl
    cls = cl_main.cls
    index = cls.netchan.outgoing_sequence & (client_h.CMD_BACKUP - 1)
    cmd = cl.cmds[index]
    cl.cmd_time[index] = cls.realtime  # for the netgraph's ping
    _finalize_cmd()
    cl.cmd = copy.copy(cmd)
    cl.cmd.angles = list(cmd.angles)

    if cls.state in (client_h.ConnectionState.DISCONNECTED, client_h.ConnectionState.CONNECTING):
        return
    if cls.state == client_h.ConnectionState.CONNECTED:
        if cls.netchan.message.cursize or frame.curtime - cls.netchan.last_sent > 1000:
            netchan.Netchan_Transmit(cls.netchan, b"")
        return

    # the userinfo, when it has changed
    if cvar.registry.userinfo_modified:
        cl_main.fix_up_gender()
        cvar.registry.userinfo_modified = False
        movemsg.MSG_WriteByte(cls.netchan.message, common_h.clc_ops_e.clc_userinfo.value)
        movemsg.MSG_WriteString(cls.netchan.message, cvar.Cvar_Userinfo().encode("ascii"))

    if (cls.realtime > cl_cin.cinematic.abort_time and cl.cinematic_time > 0
            and not cl.attract_loop and cls.realtime - cl.cinematic_time > 1000
            and cls.key_dest == client_h.KeyDest.GAME):
        # skip the rest of the cinematic
        cl_cin.cinematic.finish()

    buf = common_h.sizebuf_t()
    szone.SZ_Init(buf, 128)
    movemsg.MSG_WriteByte(buf, common_h.clc_ops_e.clc_move.value)
    checksum_index = buf.cursize
    movemsg.MSG_WriteByte(buf, 0)  # the checksum, filled in below
    # the last frame received, for the server to delta the next one from
    if controls.cvars.nodelta.value or not cl.frame.valid or cls.demo_waiting:
        movemsg.MSG_WriteLong(buf, -1)
    else:
        movemsg.MSG_WriteLong(buf, cl.frame.server_frame)

    # this command and the two before it, each a delta from the last
    previous = shared.usercmd_t()
    for back in (2, 1, 0):
        cmd = cl.cmds[(cls.netchan.outgoing_sequence - back) & (client_h.CMD_BACKUP - 1)]
        usercmd_delta.write_delta(buf, previous, cmd)
        previous = cmd
    buf.data[checksum_index] = crc.COM_BlockSequenceCRCByte(
        buf, checksum_index + 1, buf.cursize - checksum_index - 1,
        cls.netchan.outgoing_sequence)[0]
    netchan.Netchan_Transmit(cls.netchan, buf.data[:buf.cursize])

    # a fresh command for the next frame
    _current_cmd().reset()


def center_view() -> None:
    """centerview: levels the view, at once or eased over cl_centertime ms."""
    viewangles = cl_main.cl.viewangles
    delta_pitch = shared.SHORT2ANGLE(
        cl_main.cl.frame.player_state.pmove.delta_angles[shared.PITCH])
    if controls.cvars.centertime.value <= 0:
        # vanilla
        viewangles[shared.PITCH] = -delta_pitch
    else:
        controls.center_target = viewangles[shared.PITCH] - delta_pitch
        controls.center_progress = 0.0
        controls.center_start = sdl2.backend.frame_time


def _force_center_view() -> None:
    cl_main.cl.viewangles[shared.PITCH] = 0


def _button_command(name: str, down: bool) -> Any:
    """The +name or -name command: the key number and time are its arguments."""
    button = controls.buttons[name]

    def command() -> None:
        key = cmdparser.Cmd_Argv(1)
        time = shared_c.atoi(cmdparser.Cmd_Argv(2))
        if down:
            # no key: typed at the console, down until released
            button.press(shared_c.atoi(key) if key else -1, time, sdl2.backend.frame_time)
        else:
            button.release(shared_c.atoi(key) if key else None, time)
    return command


def _impulse() -> None:
    controls.impulse = shared_c.atoi(cmdparser.Cmd_Argv(1))


def init() -> None:
    commands = {"centerview": center_view, "force_centerview": _force_center_view}
    for command, name in BUTTON_COMMANDS.items():
        if command == "klook":
            continue  # registered last, after impulse, as the C does
        commands[f"+{command}"] = _button_command(name, True)
        commands[f"-{command}"] = _button_command(name, False)
    commands["impulse"] = _impulse
    commands["+klook"] = _button_command("klook", True)
    commands["-klook"] = _button_command("klook", False)
    for command, function in commands.items():
        cmdparser.Cmd_AddCommand(command, function)
    controls.cvars.nodelta = cvar.Cvar_Get("cl_nodelta", "0", 0)
    controls.cvars.centertime = cvar.Cvar_Get("cl_centertime", "180", shared.CVAR_ARCHIVE)
