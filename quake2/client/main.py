"""The client (Yamagi's cl_main.c): its state, its parts, its main loop,
its cvars and commands.

``Client`` holds what the C keeps in its client globals: the level being
played (``level``, the C's ``cl``, wiped by ``clear_state``), the state
that lasts across connections (``persistent``, the C's ``cls``: the
connection, where the keys go, the download, the demo being recorded), the
cvars, the entities the server sent, and its parts (the console, the
screen, the view, the sound system, the menus, ...), each made when first
used and given the client. ``run_frame`` runs each frame of the client:
reading the server's packets and the input, sending the move command, and
drawing and sounding the frame.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
import os
from typing import TYPE_CHECKING, Any

from quake2.platform import system

# The input backend first: the client's modules import each other in a
# cycle that only resolves when it comes first
from quake2.client.input import sdl2  # isort: skip
from q2data import demo as q2demo
from quake2.client import (
    context,
    network,
    state,
)
from quake2.client.curl import download as http_download
from quake2.client.sound import music
from quake2.client.vid import vid
from quake2.engine import entity_delta, filesystem, printing, protocol
from quake2.engine.engine import engine
from quake2.engine.messages import SizeBuffer
from quake2.shared import infostring, vectors
from quake2.shared import text as stringlib
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_USERINFO, EntityState
from quake2.shared.limits import (
    CS_MAXCLIENTS,
    CS_MODELS,
    CS_NAME,
    CS_PLAYERSKINS,
    MAX_CLIENTS,
    MAX_CONFIGSTRINGS,
    MAX_OSPATH,
)

if TYPE_CHECKING:
    from quake2.client import (
        cinematic,
        console,
        download,
        effects,
        entities,
        entity_effects,
        inventory,
        keyboard,
        lights,
        move_commands,
        muzzle_flashes,
        parse,
        particles,
        prediction,
        screen,
        temp_entities,
        view,
    )
    from quake2.client.menu import menus
    from quake2.client.sound import sound

CA = state.ConnectionState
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

ALLOC_ENTITIES_MIN = 32  # the entities list starts this long


class Client:
    """The client: the level, the persistent client state, the cvars and
    the entities, and its parts (the console, screen, view and scene, lights,
    temporary entities and the sound system)."""

    def __init__(self) -> None:
        self.level = state.ClientState()
        self.persistent = state.ClientStatic()
        self.cvars: context.ClientCvars = None  # type: ignore[assignment]  # made by cl_main.init
        self.entities: list[state.ClientEntity] = []  # by number, grown by alloc_entity
        # the entities of the last frames, for deltas
        self.parse_entities = [EntityState()
                               for _ in range(state.MAX_PARSE_ENTITIES)]
        # the power screen and shield impact sounds this frame: a shotgun
        # into a brain would play dozens
        self.power_sounds = 0
        # whether connecting paused the game (cl_loadpaused), not the player
        self.paused_at_load = False
        self.cheat_cvars: list[Any] = []  # made at the first check
        self.log_stats_time = 0  # when the last frame was logged (log_stats)
        self.shut_down = False

    # The client's parts are made when first used, not with the client: their
    # modules import the client's main, which makes the client as it loads.

    @functools.cached_property
    def light_styles(self) -> "lights.LightStyles":
        from quake2.client import lights

        return lights.LightStyles(self)

    @functools.cached_property
    def dynamic_lights(self) -> "lights.DynamicLights":
        from quake2.client import lights

        return lights.DynamicLights(self)

    @functools.cached_property
    def temp_entities(self) -> "temp_entities.TempEntities":
        from quake2.client import temp_entities

        return temp_entities.TempEntities(self)

    @functools.cached_property
    def console(self) -> "console.Console":
        from quake2.client import console

        return console.Console(self)

    @functools.cached_property
    def screen(self) -> "screen.Screen":
        from quake2.client import screen

        return screen.Screen(self)

    @functools.cached_property
    def view(self) -> "view.View":
        from quake2.client import view

        return view.View(self)

    @functools.cached_property
    def scene(self) -> "view.Scene":
        from quake2.client import view

        return view.Scene()

    @functools.cached_property
    def sound(self) -> "sound.SoundSystem":
        """The sound system (the process has one: there is one audio device)."""
        from quake2.client.sound import sound

        return sound.SoundSystem(self)

    @functools.cached_property
    def particles(self) -> "particles.ParticleSystem":
        from quake2.client import particles

        return particles.ParticleSystem(self)

    @functools.cached_property
    def cinematic(self) -> "cinematic.Cinematic":
        from quake2.client import cinematic

        return cinematic.Cinematic(self)

    @functools.cached_property
    def keys(self) -> "keyboard.Keys":
        from quake2.client import keyboard

        return keyboard.Keys(self)

    @functools.cached_property
    def command_line(self) -> "keyboard.CommandLine":
        """The console's input line."""
        from quake2.client import keyboard

        return keyboard.CommandLine(self)

    @functools.cached_property
    def chat(self) -> "keyboard.Chat":
        from quake2.client import keyboard

        return keyboard.Chat(self)

    @functools.cached_property
    def controls(self) -> "move_commands.Controls":
        from quake2.client import move_commands

        return move_commands.Controls(self)

    @functools.cached_property
    def precacher(self) -> "download.Precacher":
        from quake2.client import download

        return download.Precacher(self)

    @functools.cached_property
    def http_downloads(self) -> "http_download.HttpDownloads":
        from quake2.client.curl import download as http_download

        return http_download.HttpDownloads(self)

    @functools.cached_property
    def music(self) -> "music.MusicPlayer":
        """The music player (the process has one: there is one audio device)."""
        return music.MusicPlayer(self)

    @functools.cached_property
    def menus(self) -> "menus.Menus":
        from quake2.client.menu import menus

        return menus.Menus(self)

    @functools.cached_property
    def effects(self) -> "effects.Effects":
        from quake2.client import effects

        return effects.Effects(self)

    @functools.cached_property
    def entity_effects(self) -> "entity_effects.EntityEffects":
        from quake2.client import entity_effects

        return entity_effects.EntityEffects(self)

    @functools.cached_property
    def inventory(self) -> "inventory.Inventory":
        from quake2.client import inventory

        return inventory.Inventory(self)

    @functools.cached_property
    def prediction(self) -> "prediction.Prediction":
        from quake2.client import prediction

        return prediction.Prediction(self)

    @functools.cached_property
    def muzzle_flashes(self) -> "muzzle_flashes.MuzzleFlashes":
        from quake2.client import muzzle_flashes

        return muzzle_flashes.MuzzleFlashes(self)

    @functools.cached_property
    def connection(self) -> "network.Connection":
        from quake2.client import network

        return network.Connection(self)

    @functools.cached_property
    def frame_entities(self) -> "entities.FrameEntities":
        from quake2.client import entities

        return entities.FrameEntities(self)

    @functools.cached_property
    def parser(self) -> "parse.ServerMessageParser":
        from quake2.client import parse

        return parse.ServerMessageParser(self)

    def clear_entities(self) -> None:
        self.entities.clear()

    def alloc_entity(self, number: int) -> state.ClientEntity | None:
        """The entity with this number, growing the list (to a power of 2) to hold it."""
        if number < 0 or number > state.MAX_CL_ENTNUM:
            return None
        entities = self.entities
        if number >= len(entities):
            if entities or number >= ALLOC_ENTITIES_MIN:
                size = int(vectors.next_pow2_above(number))
            else:
                size = ALLOC_ENTITIES_MIN
            entities.extend(state.ClientEntity() for _ in range(size - len(entities)))
        return entities[number]

    def max_clients(self) -> int:
        """The players the server takes; 1 if its configstring is bad or empty."""
        count = stringlib.parse_int(self.level.configstrings[CS_MAXCLIENTS])
        return min(count, MAX_CLIENTS) if count > 0 else 1

    def clear_state(self) -> None:
        """Wipes the level's state, for a new level or a disconnect."""
        self.sound.stop_all_sounds()
        self.effects.clear_effects()
        self.temp_entities.clear()
        self.level.reset()
        self.clear_entities()
        self.persistent.netchan.message.clear()

    def write_demo_message(self) -> None:
        """Records the packet just read, without its 8 bytes of sequencing."""
        message = engine.net_message
        q2demo.write_block(self.persistent.demo_file, message.data[8:message.cursize])

    def stop_recording(self) -> None:
        """stop: ends the demo being recorded."""
        cls = self.persistent
        if not cls.demo_recording:
            printing.printf("Not recording a demo.\n")
            return
        q2demo.write_end(cls.demo_file)
        cls.demo_file.close()
        cls.demo_file = None
        cls.demo_recording = False
        printing.printf("Stopped demo.\n")

    def _record(self) -> None:
        """record <name>: starts a demo, from the level's state as the server sent it."""
        cl = self.level
        cls = self.persistent
        if engine.commands.argc() != 2:
            printing.printf("record <demoname>\n")
            return
        if cls.demo_recording:
            printing.printf("Already recording.\n")
            return
        # a server can stuff this command: keep the file in the game directory
        if ".." in engine.commands.arg(1):
            printing.printf("Refusing to record to a path with ..\n")
            return
        if cls.state != CA.ACTIVE:
            printing.printf("You must be in a level to record.\n")
            return

        name = f"{filesystem.gamedir()}/demos/{engine.commands.arg(1)}.dm2"
        printing.printf("recording to %s.\n", name)
        filesystem.create_path(name)
        try:
            cls.demo_file = open(name, "wb")
        except OSError:
            cls.demo_file = None
            printing.printf("ERROR: couldn't open.\n")
            return
        cls.demo_recording = True
        cls.demo_waiting = True  # record from the next full (not delta) frame

        buf = SizeBuffer()
        buf.init(protocol.MAX_MSGLEN)

        def flush_if_short_of(room: int) -> None:
            if buf.cursize + room > buf.maxsize:
                q2demo.write_block(cls.demo_file, buf.data[:buf.cursize])
                buf.cursize = 0

        svc = protocol.SvcOp
        buf.write_byte(svc.SERVERDATA)
        buf.write_long(protocol.PROTOCOL_VERSION)
        buf.write_long(0x10000 + cl.server_count)
        buf.write_byte(1)  # demos are always attract loops
        buf.write_string(cl.gamedir.encode("ascii"))
        buf.write_short(cl.player_number)
        buf.write_string(cl.configstrings[CS_NAME].encode("ascii"))

        for i, configstring in enumerate(cl.configstrings[:MAX_CONFIGSTRINGS]):
            if configstring:
                flush_if_short_of(len(configstring) + 32)
                buf.write_byte(svc.CONFIGSTRING)
                buf.write_config_string(i, configstring)

        for entity in self.entities:
            if entity.baseline.modelindex:
                flush_if_short_of(64)
                buf.write_byte(svc.SPAWNBASELINE)
                entity_delta.write_delta(None, entity.baseline, buf, True, True)

        buf.write_byte(svc.STUFFTEXT)
        buf.write_string(b"precache\n")
        q2demo.write_block(cls.demo_file, buf.data[:buf.cursize])

    def _toggle_music(self, playing: int) -> None:
        if engine.cvars.value("ogg_pausewithgame") == 1 and self.music.status == playing:
            engine.commands.add_text("ogg toggle\n")

    def _pause(self) -> None:
        """pause: toggles the pause, in a single player game only."""
        if engine.cvars.value("maxclients") > 1 or not printing.server_state():
            engine.cvars.set_value("paused", 0)
            return
        engine.cvars.set_value("paused", not self.cvars.paused.value)
        if self.cvars.paused.value == 0:
            self._toggle_music(music.MusicStatus.PAUSE)  # play
        elif self.cvars.paused.value == 1:
            self._toggle_music(music.MusicStatus.PLAY)  # pause

    def quit_game(self) -> None:
        self.connection.disconnect()
        printing.quit_game()

    def parse_status_message(self) -> None:
        """A server's answer to a ping: printed, and added to the menu's server list."""
        status = engine.net_message.read_string()
        printing.printf("%s\n", status)
        self.menus.join_server.add_server(engine.netchan.net_from, status)

    def _skins(self) -> None:
        """skins: loads (or downloads) every player's model and skin again."""
        for i in range(MAX_CLIENTS):
            player = self.level.configstrings[CS_PLAYERSKINS + i]
            if not player:
                continue
            printing.printf("client %i: %s\n", i, player)
            self.screen.update_screen()
            sdl2.backend.update()  # keep the window responding
            self.parser.parse_clientinfo(i)

    def fix_up_gender(self) -> None:
        """Sets gender from the skin's model (gender_auto), unless gender was set itself."""
        if not self.cvars.gender_auto.value:
            return
        if not self.cvars.gender.modified:
            model = self.cvars.skin.string[:79].split("/", 1)[0]
            engine.cvars.set("gender", MODEL_GENDERS.get(model.lower(), "none"))
        self.cvars.gender.modified = False

    def snd_restart(self) -> None:
        """snd_restart: restarts the sound system, for new settings, and reloads the sounds."""
        self.music.save_state()
        self.sound.shutdown()
        self.sound.init()
        self.parser.register_sounds()
        self.music.init_track_list()
        self.music.recover_state()

    def _precache(self) -> None:
        """precache <spawncount>: the server's last word before the level starts.

        Without the count (old demos), it just loads the level.
        """
        if engine.commands.argc() < 2:
            engine.collision.load_map(self.level.configstrings[CS_MODELS + 1], True)
            self.parser.register_sounds()
            self.view.prep_refresh()
            return
        self.precacher.start(stringlib.parse_int(engine.commands.arg(1)))

    def _current_map(self) -> None:
        printing.printf("%s\n", self.level.configstrings[CS_MODELS + 1])

    def _init_local(self) -> None:
        """Registers the client's cvars and commands."""
        cls = self.persistent
        cls.state = CA.DISCONNECTED
        cls.realtime = system.milliseconds()
        self.controls.init()

        def get(name: str, default: str, flags: int = 0) -> Any:
            return engine.cvars.get(name, default, flags)

        archive = CVAR_ARCHIVE
        userinfo = CVAR_USERINFO | CVAR_ARCHIVE
        self.cinematic.force43 = get("cin_force43", "1", archive)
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
        movement = self.controls.cvars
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
        get("password", "", CVAR_USERINFO)
        get("spectator", "0", CVAR_USERINFO)
        vwep = get("cl_vwep", "1", archive)
        self.cvars = context.ClientCvars(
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

        self.http_downloads.cvars = http_download.HttpCvars(
            verifypeer=get("cl_http_verifypeer", "1", archive),
            proxy=get("cl_http_proxy", "", archive),
            filelists=get("cl_http_filelists", "1"),
            downloads=get("cl_http_downloads", "1", archive),
            max_connections=get("cl_http_max_connections", "4"),
            show_dw_progress=get("cl_http_show_dw_progress", "0"),
            bw_limit_rate=get("cl_http_bw_limit_rate", "0"),
            bw_limit_tmout=get("cl_http_bw_limit_tmout", "0"))

        connection = self.connection
        commands = {  # in the C's order (cmdlist lists them so)
            "cmd": connection.cmd_command,
            "pause": self._pause,
            "pingservers": network.ping_servers,
            "skins": self._skins,
            "userinfo": _userinfo,
            "snd_restart": self.snd_restart,
            "changing": connection.changing_command,
            "disconnect": network.disconnect_command,
            "record": self._record,
            "stop": self.stop_recording,
            "quit": self.quit_game,
            "connect": connection.connect_command,
            "reconnect": connection.reconnect_command,
            "rcon": connection.rcon_command,
            "packet": network.packet_command,
            "setenv": _setenv,
            "precache": self._precache,
            "download": self.precacher.download_command,
            "currentmap": self._current_map,
        }
        for command_name, command in commands.items():
            engine.commands.add_command(command_name, command)
        for command_name in SERVER_COMMANDS:
            engine.commands.add_command(command_name, None)

    def write_configuration(self) -> None:
        """Writes the binds and the archived cvars to config.cfg."""
        if self.persistent.state == CA.UNINITIALIZED:
            return
        path = f"{filesystem.gamedir()}/config.cfg"[:MAX_OSPATH - 1]
        try:
            with open(path, "w") as f:
                f.write("// generated by quake, do not modify\n")
                self.keys.write_bindings(f)
        except OSError:
            printing.printf("Couldn't write config.cfg.\n")
            return
        engine.cvars.write_archived(path)

    def _fix_cvar_cheats(self) -> None:
        """Puts the cheat cvars back to their values, in a multiplayer game."""
        maxclients = self.level.configstrings[CS_MAXCLIENTS]
        if maxclients == "1" or not maxclients:
            return  # single player can cheat
        if not self.cheat_cvars:
            self.cheat_cvars.extend(engine.cvars.get(name, value, 0) for name,
                                    value in CHEAT_CVARS)
        for (name, value), var in zip(CHEAT_CVARS, self.cheat_cvars, strict=True):
            if var.string != value:
                engine.cvars.set(name, value)

    def _update_windowed_mouse(self) -> None:
        """Frees the mouse in the menu and the console, and while not in a level."""
        cls = self.persistent
        if cls.disable_screen:
            return
        keydest = state.KeyDest
        free = (cls.key_dest in (keydest.MENU, keydest.CONSOLE)
                or (cls.key_dest == keydest.GAME
                    and (cls.state != CA.ACTIVE or not self.level.refresh_prepped)))
        if free and self.cvars.windowed_mouse.value:
            engine.cvars.set_value("windowed_mouse", 0)
        elif not free and not self.cvars.windowed_mouse.value:
            engine.cvars.set_value("windowed_mouse", 1)

    def _log_frame_time(self) -> None:
        """log_stats: each frame's time in a level (the first is 0)."""
        if self.persistent.state != CA.ACTIVE:
            return
        now = system.milliseconds()
        if engine.frame_state.log_stats_file:
            last = self.log_stats_time
            engine.frame_state.log_stats_file.write(f"{now - last if last else 0}\n")
        self.log_stats_time = now

    def run_frame(self, packetdelta: int, renderdelta: int, timedelta: int, packetframe: bool,
                  renderframe: bool) -> None:
        """One frame of the client.

        A packet frame reads the server and sends the move command; a render
        frame draws and sounds. The deltas are the microseconds since each kind
        last ran.
        """
        cl = self.level
        cls = self.persistent
        if engine.frame_cvars.dedicated.value:
            return

        cls.net_frame_time = min(packetdelta / 1000000.0, 0.5)  # don't extrapolate too far
        cls.render_frame_time = min(renderdelta / 1000000.0, 0.5)
        cls.realtime = engine.frame_state.curtime
        cl.time += timedelta // 1000
        if timedelta > 5000000:
            cls.netchan.last_received = system.milliseconds()  # don't time out after a pause
        self.power_sounds = 0

        # don't throttle too much while connecting and loading
        if (not engine.frame_cvars.timedemo.value and cls.state == CA.CONNECTED
                and packetdelta > 100000):
            packetframe = True
        if cls.state == CA.CONNECTED:
            self.http_downloads.run()  # more often while connecting

        if packetframe or renderframe:
            self.connection.read_packets()
            self._update_windowed_mouse()
            sdl2.backend.update()
            engine.commands.execute()
            self._fix_cvar_cheats()
            if cls.state.value > CA.CONNECTING.value:
                self.controls.refresh_cmd()
            else:
                self.controls.refresh_move()

        if cls.force_packet or engine.cvars.userinfo_modified:
            packetframe = True
            cls.force_packet = False

        if packetframe:
            self.controls.send_cmd()
            self.connection.check_for_resend()
            self.http_downloads.run()

        if renderframe:
            vid.video.check_changes()
            self.prediction.predict_movement()
            if not cl.refresh_prepped and cls.state == CA.ACTIVE:
                self.view.prep_refresh()

            if engine.frame_cvars.host_speeds.value:
                engine.frame_state.time_before_ref = system.milliseconds()
            self.screen.update_screen()
            if engine.frame_cvars.host_speeds.value:
                engine.frame_state.time_after_ref = system.milliseconds()

            self.sound.update(cl.refdef.vieworg, cl.v_forward, cl.v_right, cl.v_up)

            # advance the local effects for the next frame
            self.dynamic_lights.run(cl.time, cls.render_frame_time)
            self.light_styles.run(cl.time)
            self.cinematic.run()
            self.screen.run_console()
            cls.frame_count += 1
            if engine.frame_cvars.log_stats.value:
                self._log_frame_time()

    def init(self) -> None:
        if engine.frame_cvars.dedicated.value:
            return  # no client
        # all archived variables will now be loaded
        self.console.init()
        self.sound.init()
        self.screen.init()
        vid.video.init(self)
        sdl2.backend.init(self)
        self.view.init()
        engine.net_message.init(protocol.MAX_MSGLEN)
        self.menus.stack.init()
        self.http_downloads.init()
        self.persistent.disable_screen = True  # don't draw yet
        self._init_local()
        engine.commands.execute()
        self.keys.read_history()

    def shutdown(self) -> None:
        if self.shut_down:
            printing.printf("recursive shutdown\n")
            return
        self.shut_down = True
        self.http_downloads.cleanup(True)
        self.write_configuration()
        self.keys.write_history()
        self.music.stop()
        self.sound.shutdown()
        sdl2.backend.shutdown()
        vid.video.shutdown()
        self.clear_entities()
        self.menus.stack.free()

    def is_vsync_active(self) -> bool:
        """Whether the renderer waits for the display (the frame's timing
        follows the display's rate then)."""
        return vid.is_vsync_active()

    def refresh_rate(self) -> float:
        """The display's refresh rate (only asked with vsync on)."""
        return vid.refresh_rate()


# The process's one client, as the window is the process's: the platform's
# frame loop and the engine's hooks reach it here
client = Client()


def _setenv() -> None:
    """setenv <name> [value ...]: sets an environment variable, or prints it."""
    argc = engine.commands.argc()
    if argc > 2:
        # as the C's putenv("name=v1 v2 "): each word with a space after it
        text = (engine.commands.arg(1) + "=" + "".join(
            engine.commands.arg(i) + " " for i in range(2, argc)))[:SETENV_SIZE]
        variable, _, value = text.partition("=")
        try:
            os.environ[variable] = value
        except (OSError, ValueError) as error:
            printing.printf("%s: putenv is failed: %s\n", "CL_Setenv_f", error)
    elif argc == 2:
        value = os.getenv(engine.commands.arg(1))
        if value:
            printing.printf("%s=%s\n", engine.commands.arg(1), value)
        else:
            printing.printf("%s undefined\n", engine.commands.arg(1))


# The models gender_auto knows: the others are "none"
MODEL_GENDERS = {"male": "male", "cyborg": "male", "female": "female", "crackhor": "female"}


def _userinfo() -> None:
    printing.printf("User info settings:\n")
    infostring.print_info(engine.cvars.user_info())
