"""The client's main loop, its cvars and commands (Yamagi's cl_main.c).

``run_frame`` runs each frame of the client: reading the server's packets
and the input, sending the move command, and drawing and sounding the
frame. The client's state is ``cls`` (across levels: the connection, the
key destination, the download) and ``cl`` (the level: wiped by
``clear_state``), with ``entities``, the entities the server sent.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import os
import struct
from dataclasses import dataclass
from typing import Any

from backends.unix import system

# The input backend first: the client's modules import each other in a
# cycle that only resolves when it comes first
from client.input import sdl2  # isort: skip
from client import (
    cl_cin,
    cl_console,
    cl_download,
    cl_effects,
    cl_input,
    cl_keyboard,
    cl_lights,
    cl_network,
    cl_parse,
    cl_prediction,
    cl_screen,
    cl_tempentities,
    cl_view,
)
from client.curl import download
from client.header import client as client_h
from client.menu import menu
from client.sound import ogg
from client.sound import sound as sound_c
from client.sound.header import vorbis
from client.vid import vid
from common import (
    argproc,
    clientserver,
    cmdparser,
    collision,
    cvar,
    entity_delta,
    filesystem,
    frame,
    movemsg,
    netchan,
    szone,
)
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c

CA = client_h.connstate_t
ALLOC_ENTITIES_MIN = 32  # the entities list starts this long
SETENV_SIZE = 999  # the C's buffer, less its \0

# The cvars a multiplayer server doesn't let the client change: (name, value)
CHEAT_CVARS = (
    ("timescale", "1"), ("timedemo", "0"), ("r_drawworld", "1"), ("cl_testlights", "0"),
    ("r_fullbright", "0"), ("gl_drawflat", "0"), ("paused", "0"), ("fixedtime", "0"),
    ("sw_draworder", "0"), ("r_lightmap", "0"), ("gl_saturatelighting", "0"),
    ("cl_kickangles", "1"), ("g_footsteps", "1"), ("g_machinegun_norecoil", "0"),
    ("g_swap_speed", "1"),
)
# Commands the server runs, added only so they complete in the console:
# every unknown command goes to the server
SERVER_COMMANDS = (
    "wave", "inven", "kill", "use", "drop", "say", "say_team", "info", "prog", "give", "god",
    "notarget", "noclip", "invuse", "invprev", "invnext", "invdrop", "weapnext", "weapprev",
    "listentities", "teleport", "spawnentity", "spawnonstart", "cycleweap",
)


@dataclass(slots=True)
class ClientCvars:
    """The client's cvars (made by ``init``); each named for its cvar."""

    add_blend: Any  # cl_blend
    add_lights: Any  # cl_lights
    add_particles: Any  # cl_particles
    add_entities: Any  # cl_entities
    kickangles: Any
    gun: Any
    footsteps: Any
    noskins: Any
    predict: Any
    showfps: Any
    showspeed: Any
    laseralpha: Any
    nodownload_list: Any
    shownet: Any
    showmiss: Any
    showclamp: Any  # showclamp
    timeout: Any
    paused: Any  # paused
    loadpaused: Any
    audiopaused: Any
    unpaused_scvis: Any
    gl1_stereo: Any
    gl1_stereo_separation: Any
    gl1_stereo_convergence: Any
    rcon_password: Any  # rcon_password
    rcon_address: Any  # rcon_address
    lightlevel: Any  # r_lightlevel
    r1q2_lightstyle: Any
    limitsparksounds: Any
    vwep: Any
    # the userinfo
    name: Any
    skin: Any
    rate: Any
    hand: Any
    fov: Any
    horplus: Any
    windowed_mouse: Any
    gender: Any
    gender_auto: Any


# The client's state. Module instances until the client's state moves into
# one object (step 7 of the plan).
cls = client_h.client_static_t()
cl = client_h.client_state_t()
cvars: ClientCvars = None  # type: ignore[assignment]  # made by init
entities: list[client_h.centity_t] = []  # by number, grown by alloc_entity
parse_entities = [shared.entity_state_t() for _ in range(client_h.MAX_PARSE_ENTITIES)]
# The power screen and shield impact sounds this frame: a shotgun into a
# brain would play dozens
num_power_sounds = 0
# whether the game was paused by connecting (cl_loadpaused), not before
paused_at_load = False
_cheat_cvars: list[Any] = []
_log_stats_time = 0  # when the last frame was logged (log_stats)
_shut_down = False


def clear_entities() -> None:
    entities.clear()


def alloc_entity(number: int) -> client_h.centity_t | None:
    """The entity with this number, growing the list (to a power of 2) to hold it."""
    if number < 0 or number > client_h.MAX_CL_ENTNUM:
        return None
    if number >= len(entities):
        if entities or number >= ALLOC_ENTITIES_MIN:
            size = int(shared_c.NextPow2gt(number))
        else:
            size = ALLOC_ENTITIES_MIN
        entities.extend(client_h.centity_t() for _ in range(size - len(entities)))
    return entities[number]


def max_clients() -> int:
    """The players the server takes; 1 if its configstring is bad or empty."""
    count = shared_c.atoi(cl.configstrings[shared.CS_MAXCLIENTS])
    return min(count, shared.MAX_CLIENTS) if count > 0 else 1


def clear_state() -> None:
    """Wipes the level's state, for a new level or a disconnect."""
    sound_c.S_StopAllSounds()
    cl_effects.clear_effects()
    cl_tempentities.temp_entities.clear()
    cl.reset()
    clear_entities()
    szone.SZ_Clear(cls.netchan.message)


def _write_demo_block(data: bytes | bytearray) -> None:
    cls.demofile.write(struct.pack("<i", len(data)))
    cls.demofile.write(data)


def write_demo_message() -> None:
    """Records the packet just read, without its 8 bytes of sequencing."""
    message = netchan.net_message
    _write_demo_block(message.data[8:message.cursize])


def stop_recording() -> None:
    """stop: ends the demo being recorded."""
    if not cls.demorecording:
        clientserver.Com_Printf("Not recording a demo.\n")
        return
    cls.demofile.write(struct.pack("<i", -1))
    cls.demofile.close()
    cls.demofile = None
    cls.demorecording = False
    clientserver.Com_Printf("Stopped demo.\n")


def _record() -> None:
    """record <name>: starts a demo, from the level's state as the server sent it."""
    if cmdparser.Cmd_Argc() != 2:
        clientserver.Com_Printf("record <demoname>\n")
        return
    if cls.demorecording:
        clientserver.Com_Printf("Already recording.\n")
        return
    # a server can stuff this command: keep the file in the game directory
    if ".." in cmdparser.Cmd_Argv(1):
        clientserver.Com_Printf("Refusing to record to a path with ..\n")
        return
    if cls.state != CA.ca_active:
        clientserver.Com_Printf("You must be in a level to record.\n")
        return

    name = f"{filesystem.FS_Gamedir()}/demos/{cmdparser.Cmd_Argv(1)}.dm2"
    clientserver.Com_Printf("recording to %s.\n", name)
    filesystem.FS_CreatePath(name)
    try:
        cls.demofile = open(name, "wb")  # noqa: SIM115 (open until stop)
    except OSError:
        cls.demofile = None
        clientserver.Com_Printf("ERROR: couldn't open.\n")
        return
    cls.demorecording = True
    cls.demowaiting = True  # record from the next full (not delta) frame

    buf = common_h.sizebuf_t()
    szone.SZ_Init(buf, common_h.MAX_MSGLEN)

    def flush_if_short_of(room: int) -> None:
        if buf.cursize + room > buf.maxsize:
            _write_demo_block(buf.data[:buf.cursize])
            buf.cursize = 0

    svc = common_h.svc_ops_e
    movemsg.MSG_WriteByte(buf, svc.svc_serverdata.value)
    movemsg.MSG_WriteLong(buf, common_h.PROTOCOL_VERSION)
    movemsg.MSG_WriteLong(buf, 0x10000 + cl.servercount)
    movemsg.MSG_WriteByte(buf, 1)  # demos are always attract loops
    movemsg.MSG_WriteString(buf, cl.gamedir.encode("ascii"))
    movemsg.MSG_WriteShort(buf, cl.playernum)
    movemsg.MSG_WriteString(buf, cl.configstrings[shared.CS_NAME].encode("ascii"))

    for i, configstring in enumerate(cl.configstrings[:shared.MAX_CONFIGSTRINGS]):
        if configstring:
            flush_if_short_of(len(configstring) + 32)
            movemsg.MSG_WriteByte(buf, svc.svc_configstring.value)
            movemsg.MSG_WriteConfigString(buf, i, configstring)

    for entity in entities:
        if entity.baseline.modelindex:
            flush_if_short_of(64)
            movemsg.MSG_WriteByte(buf, svc.svc_spawnbaseline.value)
            entity_delta.write_delta(None, entity.baseline, buf, True, True)

    movemsg.MSG_WriteByte(buf, svc.svc_stufftext.value)
    movemsg.MSG_WriteString(buf, b"precache\n")
    _write_demo_block(buf.data[:buf.cursize])


def _setenv() -> None:
    """setenv <name> [value ...]: sets an environment variable, or prints it."""
    argc = cmdparser.Cmd_Argc()
    if argc > 2:
        # as the C's putenv("name=v1 v2 "): each word with a space after it
        text = (cmdparser.Cmd_Argv(1) + "=" + "".join(
            cmdparser.Cmd_Argv(i) + " " for i in range(2, argc)))[:SETENV_SIZE]
        variable, _, value = text.partition("=")
        try:
            os.environ[variable] = value
        except (OSError, ValueError) as error:
            clientserver.Com_Printf("%s: putenv is failed: %s\n", "CL_Setenv_f", error)
    elif argc == 2:
        value = os.getenv(cmdparser.Cmd_Argv(1))
        if value:
            clientserver.Com_Printf("%s=%s\n", cmdparser.Cmd_Argv(1), value)
        else:
            clientserver.Com_Printf("%s undefined\n", cmdparser.Cmd_Argv(1))


def _toggle_music(playing: int) -> None:
    if cvar.Cvar_VariableValue("ogg_pausewithgame") == 1 and ogg.OGG_Status() == playing:
        cmdparser.Cbuf_AddText("ogg toggle\n")


def _pause() -> None:
    """pause: toggles the pause, in a single player game only."""
    if cvar.Cvar_VariableValue("maxclients") > 1 or not clientserver.Com_ServerState():
        cvar.Cvar_SetValue("paused", 0)
        return
    cvar.Cvar_SetValue("paused", not cvars.paused.value)
    if cvars.paused.value == 0:
        _toggle_music(vorbis.PAUSE)  # play
    elif cvars.paused.value == 1:
        _toggle_music(vorbis.PLAY)  # pause


def quit_game() -> None:
    cl_network.disconnect()
    clientserver.Com_Quit()


def parse_status_message() -> None:
    """A server's answer to a ping: printed, and added to the menu's server list."""
    status = movemsg.MSG_ReadString(netchan.net_message)
    clientserver.Com_Printf("%s\n", status)
    menu.M_AddToServerList(netchan.net_from, status)


def _skins() -> None:
    """skins: loads (or downloads) every player's model and skin again."""
    for i in range(shared.MAX_CLIENTS):
        player = cl.configstrings[shared.CS_PLAYERSKINS + i]
        if not player:
            continue
        clientserver.Com_Printf("client %i: %s\n", i, player)
        cl_screen.update_screen()
        sdl2.IN_Update()  # keep the window responding
        cl_parse.parse_clientinfo(i)


# The models gender_auto knows: the others are "none"
MODEL_GENDERS = {"male": "male", "cyborg": "male", "female": "female", "crackhor": "female"}


def fix_up_gender() -> None:
    """Sets gender from the skin's model (gender_auto), unless gender was set itself."""
    if not cvars.gender_auto.value:
        return
    if not cvars.gender.modified:
        model = cvars.skin.string[:79].split("/", 1)[0]
        cvar.Cvar_Set("gender", MODEL_GENDERS.get(model.lower(), "none"))
    cvars.gender.modified = False


def _userinfo() -> None:
    clientserver.Com_Printf("User info settings:\n")
    argproc.Info_Print(cvar.Cvar_Userinfo())


def snd_restart() -> None:
    """snd_restart: restarts the sound system, for new settings, and reloads the sounds."""
    ogg.OGG_SaveState()
    sound_c.S_Shutdown()
    sound_c.S_Init()
    cl_parse.register_sounds()
    ogg.OGG_InitTrackList()
    ogg.OGG_RecoverState()


def _precache() -> None:
    """precache <spawncount>: the server's last word before the level starts.

    Without the count (old demos), it just loads the level.
    """
    if cmdparser.Cmd_Argc() < 2:
        collision.CM_LoadMap(cl.configstrings[shared.CS_MODELS + 1], True)
        cl_parse.register_sounds()
        cl_view.prep_refresh()
        return
    cl_download.precacher.start(shared_c.atoi(cmdparser.Cmd_Argv(1)))


def _current_map() -> None:
    clientserver.Com_Printf("%s\n", cl.configstrings[shared.CS_MODELS + 1])


# The client's commands, in the C's order (cmdlist lists them so)
COMMANDS = {
    "cmd": cl_network.COMMANDS["cmd"],
    "pause": _pause,
    "pingservers": cl_network.COMMANDS["pingservers"],
    "skins": _skins,
    "userinfo": _userinfo,
    "snd_restart": snd_restart,
    "changing": cl_network.COMMANDS["changing"],
    "disconnect": cl_network.COMMANDS["disconnect"],
    "record": _record,
    "stop": stop_recording,
    "quit": quit_game,
    "connect": cl_network.COMMANDS["connect"],
    "reconnect": cl_network.COMMANDS["reconnect"],
    "rcon": cl_network.COMMANDS["rcon"],
    "packet": cl_network.COMMANDS["packet"],
    "setenv": _setenv,
    "precache": _precache,
    "download": cl_download.download_command,
    "currentmap": _current_map,
}


def _init_local() -> None:
    """Registers the client's cvars and commands."""
    global cvars
    cls.state = CA.ca_disconnected
    cls.realtime = system.Sys_Milliseconds()
    cl_input.init()

    def get(name: str, default: str, flags: int = 0) -> Any:
        return cvar.Cvar_Get(name, default, flags)

    archive = shared.CVAR_ARCHIVE
    userinfo = shared.CVAR_USERINFO | shared.CVAR_ARCHIVE
    cl_cin.cinematic.force43 = get("cin_force43", "1", archive)
    # (in the C's order: it decides the order cvarlist lists them)
    add_blend = get("cl_blend", "1")
    add_lights = get("cl_lights", "1")
    add_particles = get("cl_particles", "1")
    add_entities = get("cl_entities", "1")
    kickangles = get("cl_kickangles", "1")
    gun = get("cl_gun", "2", archive)
    footsteps = get("cl_footsteps", "1")
    noskins = get("cl_noskins", "0")
    predict = get("cl_predict", "1")
    showfps = get("cl_showfps", "0", archive)
    showspeed = get("cl_showspeed", "0", archive)
    laseralpha = get("cl_laseralpha", "0.3")
    nodownload_list = get("cl_nodownload_list", "", archive)
    movement = cl_input.controls.cvars
    movement.upspeed = get("cl_upspeed", "200")
    movement.forwardspeed = get("cl_forwardspeed", "200")
    movement.sidespeed = get("cl_sidespeed", "200")
    movement.yawspeed = get("cl_yawspeed", "140")
    movement.pitchspeed = get("cl_pitchspeed", "150")
    movement.anglespeedkey = get("cl_anglespeedkey", "1.5")
    movement.run = get("cl_run", "0", archive)
    shownet = get("cl_shownet", "0")
    showmiss = get("cl_showmiss", "0")
    showclamp = get("showclamp", "0")
    timeout = get("cl_timeout", "120")
    paused = get("paused", "0")
    loadpaused = get("cl_loadpaused", "1", archive)
    audiopaused = get("cl_audiopaused", "1", archive)
    unpaused_scvis = get("cl_unpaused_scvis", "1", archive)
    gl1_stereo = get("gl1_stereo", "0", archive)
    gl1_stereo_separation = get("gl1_stereo_separation", "1", archive)
    gl1_stereo_convergence = get("gl1_stereo_convergence", "1.4", archive)
    rcon_password = get("rcon_password", "")
    rcon_address = get("rcon_address", "")
    lightlevel = get("r_lightlevel", "0")
    r1q2_lightstyle = get("cl_r1q2_lightstyle", "1", archive)
    limitsparksounds = get("cl_limitsparksounds", "0", archive)
    name = get("name", "unnamed", userinfo)
    skin = get("skin", "male/grunt", userinfo)
    rate = get("rate", "8000", userinfo)
    hand = get("hand", "0", userinfo)
    fov = get("fov", "90", userinfo)
    horplus = get("horplus", "1", archive)
    windowed_mouse = get("windowed_mouse", "1", userinfo)
    gender = get("gender", "male", userinfo)
    gender_auto = get("gender_auto", "1", archive)
    gender.modified = False
    # these userinfo cvars only need to exist
    get("password", "", shared.CVAR_USERINFO)
    get("spectator", "0", shared.CVAR_USERINFO)
    vwep = get("cl_vwep", "1", archive)
    cvars = ClientCvars(
        add_blend=add_blend, add_lights=add_lights, add_particles=add_particles,
        add_entities=add_entities, kickangles=kickangles, gun=gun, footsteps=footsteps,
        noskins=noskins, predict=predict, showfps=showfps, showspeed=showspeed,
        laseralpha=laseralpha, nodownload_list=nodownload_list, shownet=shownet,
        showmiss=showmiss, showclamp=showclamp, timeout=timeout, paused=paused,
        loadpaused=loadpaused, audiopaused=audiopaused, unpaused_scvis=unpaused_scvis,
        gl1_stereo=gl1_stereo, gl1_stereo_separation=gl1_stereo_separation,
        gl1_stereo_convergence=gl1_stereo_convergence, rcon_password=rcon_password,
        rcon_address=rcon_address, lightlevel=lightlevel, r1q2_lightstyle=r1q2_lightstyle,
        limitsparksounds=limitsparksounds, vwep=vwep, name=name, skin=skin, rate=rate,
        hand=hand, fov=fov, horplus=horplus, windowed_mouse=windowed_mouse, gender=gender,
        gender_auto=gender_auto)

    download.cl_http_verifypeer = get("cl_http_verifypeer", "1", archive)
    download.cl_http_proxy = get("cl_http_proxy", "", archive)
    download.cl_http_filelists = get("cl_http_filelists", "1")
    download.cl_http_downloads = get("cl_http_downloads", "1", archive)
    download.cl_http_max_connections = get("cl_http_max_connections", "4")
    download.cl_http_show_dw_progress = get("cl_http_show_dw_progress", "0")
    download.cl_http_bw_limit_rate = get("cl_http_bw_limit_rate", "0")
    download.cl_http_bw_limit_tmout = get("cl_http_bw_limit_tmout", "0")

    for command_name, command in COMMANDS.items():
        cmdparser.Cmd_AddCommand(command_name, command)
    for command_name in SERVER_COMMANDS:
        cmdparser.Cmd_AddCommand(command_name, None)


def write_configuration() -> None:
    """Writes the binds and the archived cvars to config.cfg."""
    if cls.state == CA.ca_uninitialized:
        return
    path = f"{filesystem.FS_Gamedir()}/config.cfg"[:shared.MAX_OSPATH - 1]
    try:
        with open(path, "w") as f:
            f.write("// generated by quake, do not modify\n")
            cl_keyboard.write_bindings(f)
    except OSError:
        clientserver.Com_Printf("Couldn't write config.cfg.\n")
        return
    cvar.Cvar_WriteVariables(path)


def _fix_cvar_cheats() -> None:
    """Puts the cheat cvars back to their values, in a multiplayer game."""
    maxclients = cl.configstrings[shared.CS_MAXCLIENTS]
    if maxclients == "1" or not maxclients:
        return  # single player can cheat
    if not _cheat_cvars:
        _cheat_cvars.extend(cvar.Cvar_Get(name, value, 0) for name, value in CHEAT_CVARS)
    for (name, value), var in zip(CHEAT_CVARS, _cheat_cvars, strict=True):
        if var.string != value:
            cvar.Cvar_Set(name, value)


def _update_windowed_mouse() -> None:
    """Frees the mouse in the menu and the console, and while not in a level."""
    if cls.disable_screen:
        return
    keydest = client_h.keydest_t
    free = (cls.key_dest in (keydest.key_menu, keydest.key_console)
            or (cls.key_dest == keydest.key_game
                and (cls.state != CA.ca_active or not cl.refresh_prepped)))
    if free and cvars.windowed_mouse.value:
        cvar.Cvar_SetValue("windowed_mouse", 0)
    elif not free and not cvars.windowed_mouse.value:
        cvar.Cvar_SetValue("windowed_mouse", 1)


def _log_frame_time() -> None:
    """log_stats: each frame's time in a level (the first is 0)."""
    global _log_stats_time
    if cls.state != CA.ca_active:
        return
    now = system.Sys_Milliseconds()
    if frame.log_stats_file:
        frame.log_stats_file.write(f"{now - _log_stats_time if _log_stats_time else 0}\n")
    _log_stats_time = now


def run_frame(packetdelta: int, renderdelta: int, timedelta: int, packetframe: bool,
              renderframe: bool) -> None:
    """One frame of the client.

    A packet frame reads the server and sends the move command; a render
    frame draws and sounds. The deltas are the microseconds since each kind
    last ran.
    """
    global num_power_sounds
    if frame.dedicated.value:
        return

    cls.nframetime = min(packetdelta / 1000000.0, 0.5)  # don't extrapolate too far
    cls.rframetime = min(renderdelta / 1000000.0, 0.5)
    cls.realtime = frame.curtime
    cl.time += timedelta // 1000
    if timedelta > 5000000:
        cls.netchan.last_received = system.Sys_Milliseconds()  # don't time out after a pause
    num_power_sounds = 0

    # don't throttle too much while connecting and loading
    if not frame.cl_timedemo.value and cls.state == CA.ca_connected and packetdelta > 100000:
        packetframe = True
    if cls.state == CA.ca_connected:
        download.CL_RunHTTPDownloads()  # more often while connecting

    if packetframe or renderframe:
        cl_network.read_packets()
        _update_windowed_mouse()
        sdl2.IN_Update()
        cmdparser.Cbuf_Execute()
        _fix_cvar_cheats()
        if cls.state.value > CA.ca_connecting.value:
            cl_input.refresh_cmd()
        else:
            cl_input.refresh_move()

    if cls.forcePacket or cvar.registry.userinfo_modified:
        packetframe = True
        cls.forcePacket = False

    if packetframe:
        cl_input.send_cmd()
        cl_network.check_for_resend()
        download.CL_RunHTTPDownloads()

    if renderframe:
        vid.VID_CheckChanges()
        cl_prediction.predict_movement()
        if not cl.refresh_prepped and cls.state == CA.ca_active:
            cl_view.prep_refresh()

        if frame.host_speeds.value:
            frame.time_before_ref = system.Sys_Milliseconds()
        cl_screen.update_screen()
        if frame.host_speeds.value:
            frame.time_after_ref = system.Sys_Milliseconds()

        sound_c.S_Update(cl.refdef.vieworg, cl.v_forward, cl.v_right, cl.v_up)

        # advance the local effects for the next frame
        cl_lights.dynamic_lights.run(cl.time, cls.rframetime)
        cl_lights.light_styles.run(cl.time)
        cl_cin.cinematic.run()
        cl_screen.run_console()
        cls.framecount += 1
        if frame.log_stats.value:
            _log_frame_time()


def init() -> None:
    if frame.dedicated.value:
        return  # no client
    # all archived variables will now be loaded
    cl_console.init()
    sound_c.S_Init()
    cl_screen.init()
    vid.VID_Init()
    sdl2.IN_Init()
    cl_view.init()
    szone.SZ_Init(netchan.net_message, common_h.MAX_MSGLEN)
    menu.M_Init()
    download.CL_InitHTTPDownloads()
    cls.disable_screen = True  # don't draw yet
    _init_local()
    cmdparser.Cbuf_Execute()
    cl_keyboard.read_history()


def shutdown() -> None:
    global _shut_down
    if _shut_down:
        clientserver.Com_Printf("recursive shutdown\n")
        return
    _shut_down = True
    download.CL_HTTP_Cleanup(True)
    write_configuration()
    cl_keyboard.write_history()
    ogg.OGG_Stop()
    sound_c.S_Shutdown()
    sdl2.IN_Shutdown()
    vid.VID_Shutdown()
    clear_entities()
    menu.M_Free()
