"""Reading the server's messages (Yamagi's cl_parse.c).

``parse_server_message`` reads one message from the server: a list of
commands (``svc_*``), each handled by the parser's ``commands``. The frame
command carries the player state and the entities, delta compressed
against an earlier frame (``parse_frame``); configstrings set the level's
resources; and there are prints, sounds, effects, downloads and stuffed
console commands.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

from quake2.client.input import sdl2
from quake2.client.state import (
    MAX_CL_ENTNUM,
    MAX_CLIENTWEAPONMODELS,
    MAX_PARSE_ENTITIES,
    ClientEntity,
    ConnectionState,
)
from quake2.client.vid import vid
from quake2.engine import entity_delta, player_delta, printing
from quake2.engine.messages import SizeBuffer
from quake2.engine.protocol import (
    DEFAULT_SOUND_PACKET_ATTENUATION,
    DEFAULT_SOUND_PACKET_VOLUME,
    ERR_DISCONNECT,
    ERR_DROP,
    PROTOCOL_VERSION,
    SND_ATTENUATION,
    SND_ENT,
    SND_OFFSET,
    SND_POS,
    SND_VOLUME,
    U_REMOVE,
    UPDATE_MASK,
    SvcOp,
)
from quake2.shared import vectors
from quake2.shared.effects import EF_TELEPORTER, EntityEvent
from quake2.shared.game_api import PRINT_CHAT, EntityState
from quake2.shared.limits import (
    CS_CDTRACK,
    CS_IMAGES,
    CS_LIGHTS,
    CS_MODELS,
    CS_PLAYERSKINS,
    CS_SOUNDS,
    CS_STATUSBAR,
    CS_STATUSBAR_END,
    MAX_CLIENTS,
    MAX_CONFIGSTRINGS,
    MAX_LIGHTSTYLES,
    MAX_MODELS,
    MAX_QPATH,
    MAX_SOUNDS,
    statusbar_space,
)
from quake2.shared.movement import PMF_NO_PREDICTION, PmType
from quake2.shared.text import caseless_equal

if TYPE_CHECKING:
    from quake2.client.main import Client

SVC = SvcOp
CA = ConnectionState
NO_ENTITY = 99999  # past the last entity number
PARSE_MASK = MAX_PARSE_ENTITIES - 1
LAYOUT_SIZE = 1024

# the command names cl_shownet prints
SVC_NAMES = ["svc_bad", "svc_muzzleflash", "svc_muzzlflash2", "svc_temp_entity", "svc_layout",
             "svc_inventory", "svc_nop", "svc_disconnect", "svc_reconnect", "svc_sound",
             "svc_print", "svc_stufftext", "svc_serverdata", "svc_configstring",
             "svc_spawnbaseline", "svc_centerprint", "svc_download", "svc_playerinfo",
             "svc_packetentities", "svc_deltapacketentities", "svc_frame"]


def _no_lerp(state: EntityState, current: EntityState) -> bool:
    """Changes that mean the entity jumps instead of moving smoothly."""
    if (state.modelindex != current.modelindex or state.modelindex2 != current.modelindex2
            or state.modelindex3 != current.modelindex3
            or state.modelindex4 != current.modelindex4):
        return True
    if state.event in (EntityEvent.PLAYER_TELEPORT, EntityEvent.OTHER_TELEPORT):
        return True
    return any(abs(int(state.origin[i] - current.origin[i])) > 512 for i in range(3))


class _OldEntities:
    """Walks the entities of the frame a delta is from."""

    def __init__(self, frame, parse_entities: list) -> None:
        self.frame = frame
        self.parse_entities = parse_entities  # the client's, the frames' entities
        self.index = -1
        self.state = None
        self.number = NO_ENTITY
        if frame is not None:
            self.next()

    def next(self) -> None:
        self.index += 1
        if self.index >= self.frame.num_entities:
            self.number = NO_ENTITY
            return
        self.state = self.parse_entities[(self.frame.parse_entities + self.index) & PARSE_MASK]
        self.number = self.state.number


def _register_default_clientinfo(ci) -> None:
    ci.model = vid.register_model("players/male/tris.md2")
    ci.weapon_models[:] = [None] * MAX_CLIENTWEAPONMODELS
    ci.weapon_models[0] = vid.register_model("players/male/weapon.md2")
    ci.skin = vid.register_skin("players/male/grunt.pcx")
    ci.icon_name = "/players/male/grunt_i.pcx"
    ci.icon = vid.find_pic(ci.icon_name)


def _in_range(i: int, start: int, count: int) -> bool:
    return start <= i < start + count


# --- the commands of a server message --------------------------------------

def _disconnect() -> None:
    printing.error(ERR_DISCONNECT, "Server disconnected\n")


def _out_of_place() -> None:
    printing.error(ERR_DROP, "Out of place frame data")


class ServerMessageParser:
    """Reads the server's messages into the client."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        # each server command's handler
        self.commands: dict[int, Callable[[], None]] = {
            SVC.NOP: lambda: None,
            SVC.DISCONNECT: _disconnect,
            SVC.RECONNECT: self._reconnect,
            SVC.PRINT: self._print,
            SVC.CENTERPRINT: self._centerprint,
            SVC.STUFFTEXT: self._stufftext,
            SVC.SERVERDATA: self._serverdata,
            SVC.CONFIGSTRING: self.parse_configstring,
            SVC.SOUND: self.parse_start_sound,
            SVC.SPAWNBASELINE: self.parse_baseline,
            SVC.TEMP_ENTITY: lambda: self.client.temp_entities.parse(),
            SVC.MUZZLEFLASH: lambda: self.client.muzzle_flashes.add_muzzle_flash(),
            SVC.MUZZLEFLASH2: lambda: self.client.muzzle_flashes.add_monster_muzzle_flash(),
            SVC.DOWNLOAD: lambda: self.client.precacher.parse_download(),
            SVC.FRAME: self.parse_frame,
            SVC.INVENTORY: lambda: self.client.inventory.parse_inventory(),
            SVC.LAYOUT: self._layout,
            # the frame command reads these
            SVC.PLAYERINFO: _out_of_place,
            SVC.PACKETENTITIES: _out_of_place,
            SVC.DELTAPACKETENTITIES: _out_of_place,
        }

    def _shownet(self, text: str) -> None:
        if self.client.cvars.shownet.value >= 2:
            printing.printf(f"{self._msg().readcount - 1:3d}:{text}\n")

    def _show_net_command(self, cmd: int) -> None:
        if cmd < 0:
            printing.error(ERR_DROP, "%3i: unexpected message end",
                                   self._msg().readcount - 1)
            return
        if self.client.cvars.shownet.value >= 2:
            if cmd >= len(SVC_NAMES):
                printing.printf("%3i:BAD CMD %i\n", self._msg().readcount - 1, cmd)
                return
            self._shownet(SVC_NAMES[cmd])

    def register_sounds(self) -> None:
        """Registers the level's sounds (configstrings CS_SOUNDS on)."""
        self.client.sound.begin_registration()
        self.client.temp_entities.register_sounds()
        cl = self.client.level
        for i in range(1, MAX_SOUNDS):
            name = cl.configstrings[CS_SOUNDS + i]
            if not name:
                break
            cl.sound_precache[i] = self.client.sound.register(name)
            sdl2.backend.update()  # keep the window responsive while loading
        self.client.sound.end_registration()

    def delta_entity(self, frame, newnum: int, old, bits: int) -> None:
        """Reads an entity's delta from old and adds the result to frame."""
        cl = self.client.level
        ent = self.client.alloc_entity(newnum) or ClientEntity()

        state = self.client.parse_entities[cl.parse_entities & PARSE_MASK]
        cl.parse_entities += 1
        frame.num_entities += 1
        entity_delta.read_delta(old, state, newnum, bits, self._msg())

        if _no_lerp(state, ent.current):
            ent.server_frame = -99

        if ent.server_frame != cl.frame.server_frame - 1:
            # not in the last frame: start it fresh
            ent.trail_count = 1024  # for the diminishing rocket and grenade trails
            ent.prev = EntityState()
            ent.prev.copy_from(state)  # so the lerp doesn't hurt anything
            ent.server_frame_created = cl.frame.server_frame
            self.client.last_entity_id += 1
            ent.id = self.client.last_entity_id
            teleported = state.event == EntityEvent.OTHER_TELEPORT
            start = state.origin if teleported else state.old_origin
            vectors.vector_copy(start, ent.prev.origin)
            vectors.vector_copy(start, ent.lerp_origin)
        else:
            ent.prev = ent.current

        ent.server_frame = cl.frame.server_frame
        ent.current = EntityState()
        ent.current.copy_from(state)

    def _shownet3(self, text: str) -> None:
        if self.client.cvars.shownet.value == 3:
            printing.printf(text)

    def parse_packet_entities(self, oldframe, newframe) -> None:
        """Reads the entities of a frame, as changes to the frame it is from.

        Entities of the old frame the message doesn't name stay unchanged; the
        others are removed, changed, or new (from their baselines).
        """
        newframe.parse_entities = self.client.level.parse_entities
        newframe.num_entities = 0
        old = _OldEntities(oldframe, self.client.parse_entities)

        while True:
            newnum, bits = entity_delta.read_bits(self._msg())
            if newnum > MAX_CL_ENTNUM:
                printing.error(ERR_DROP, "%s: bad entity %d > %d\n",
                                       "CL_ParsePacketEntities", newnum, MAX_CL_ENTNUM)
                return
            if self._msg().readcount > self._msg().cursize:
                printing.error(ERR_DROP, "%s: end of message",
                                       "CL_ParsePacketEntities")
                return
            if newnum == 0:
                break

            while old.number < newnum:
                self._shownet3(f"   unchanged: {old.number}\n")
                self.delta_entity(newframe, old.number, old.state, 0)
                old.next()

            if bits & U_REMOVE:
                # in the old frame, gone from this one
                self._shownet3(f"   remove: {newnum}\n")
                if old.number != newnum:
                    printing.printf("U_REMOVE: oldnum != newnum: %d %d\n",
                                            old.number, newnum)
                old.next()
                continue

            if old.number == newnum:
                self._shownet3(f"   delta: {newnum}\n")
                self.delta_entity(newframe, newnum, old.state, bits)
                old.next()
                continue

            # old.number > newnum: a new entity, from its baseline
            self._shownet3(f"   baseline: {newnum}\n")
            ent = self.client.alloc_entity(newnum)
            self.delta_entity(newframe, newnum, ent.baseline if ent else None, bits)

        # the rest of the old frame's entities, unchanged
        while old.number != NO_ENTITY:
            self._shownet3(f"   unchanged: {old.number}\n")
            self.delta_entity(newframe, old.number, old.state, 0)
            old.next()

    def parse_playerstate(self, oldframe, newframe) -> None:
        """Reads the player state, as changes to the old frame's."""
        if oldframe:
            newframe.player_state = copy.deepcopy(oldframe.player_state)
        else:
            newframe.player_state.clear()
        state = newframe.player_state
        player_delta.read_delta(self._msg(), state)
        if self.client.level.attract_loop:
            state.pmove.pm_type = PmType.FREEZE  # a demo plays

    def _fire_entity_events(self, frame) -> None:
        for i in range(frame.num_entities):
            state = self.client.parse_entities[(frame.parse_entities + i) & PARSE_MASK]
            if state.event:
                self.client.effects.entity_event(state)
            if state.effects & EF_TELEPORTER:
                self.client.effects.teleporter_particles(state)

    def _delta_source(self, frame):
        """The frame this one is a delta from, or None; sets frame.valid."""
        cl = self.client.level
        if frame.delta_frame <= 0:
            frame.valid = True  # not delta compressed
            self.client.persistent.demo_waiting = False  # a demo can start recording now
            return None

        old = cl.frames[frame.delta_frame & UPDATE_MASK]
        if not old.valid:
            printing.printf("Delta from invalid frame (not supposed to happen!).\n")
        # a delta from a frame we no longer have is read but not used; the
        # client then asks for a full frame
        if old.server_frame != frame.delta_frame:
            printing.printf("Delta frame too old.\n")
        elif cl.parse_entities - old.parse_entities > MAX_PARSE_ENTITIES - 128:
            printing.printf("Delta parse_entities too old.\n")
        else:
            frame.valid = True
        return old

    def _expect(self, cmd: int, what: int, name: str) -> bool:
        self._show_net_command(cmd)
        if cmd != what:
            printing.error(ERR_DROP, "%s: 0x%X not %s", "CL_ParseFrame", cmd, name)
            return False
        return True

    def _enter_game(self) -> None:
        """The first valid frame: the connection is complete."""
        cl = self.client.level
        cls = self.client.persistent
        cls.state = CA.ACTIVE
        cl.force_refdef = True
        for i in range(3):
            cl.predicted_origin[i] = cl.frame.player_state.pmove.origin[i] * 0.125
        vectors.vector_copy(cl.frame.player_state.viewangles, cl.predicted_angles)
        if cls.disable_server_count != cl.server_count and cl.refresh_prepped:
            self.client.screen.end_loading_plaque()
        cl.sound_prepped = True

        if self.client.paused_at_load:
            if self.client.cvars.loadpaused.value == 1:
                self.engine.cvars.set("paused", "0")
            self.client.paused_at_load = False

    def parse_frame(self) -> None:
        """A server frame: the area bits, the player state and the entities."""
        cl = self.client.level
        msg = self._msg()
        frame = cl.frame
        frame.clear()
        frame.server_frame = msg.read_slong()
        frame.delta_frame = msg.read_slong()
        frame.server_time = frame.server_frame * 100

        if self.client.persistent.server_protocol != 26:  # protocol 26 demos have no count
            cl.suppress_count = msg.read_byte()
        self._shownet3(f"   frame:{frame.server_frame}  delta:{frame.delta_frame}\n")

        old = self._delta_source(frame)

        # the client's time stays within the last 100 ms before the frame
        cl.time = min(max(cl.time, frame.server_time - 100), frame.server_time)

        length = msg.read_byte()
        frame.area_bits = msg.read_data(length)

        if not self._expect(msg.read_byte(), SVC.PLAYERINFO, "playerinfo"):
            return
        self.parse_playerstate(old, frame)

        if not self._expect(msg.read_byte(), SVC.PACKETENTITIES, "packetentities"):
            return
        self.parse_packet_entities(old, frame)

        # kept for later deltas
        cl.frames[frame.server_frame & UPDATE_MASK] = copy.copy(frame)

        if not frame.valid:
            return
        if self.client.persistent.state != CA.ACTIVE:
            self._enter_game()
        self._fire_entity_events(frame)
        if self.client.cvars.predict.value and not (frame.player_state.pmove.pm_flags
                                             & PMF_NO_PREDICTION):
            self.client.prediction.check_prediction_error()

    def parse_server_data(self) -> None:
        """The first message of a level: protocol, game directory, player number, level name."""
        msg = self._msg()
        cl = self.client.level
        cls = self.client.persistent

        sdl2.backend.flush_queue()  # clear the key states
        printing.dprintf("Serverdata packet received.\n")

        self.client.clear_state()
        cls.state = CA.CONNECTED

        protocol = msg.read_long()
        cls.server_protocol = protocol
        # a local server (playing a demo) may give an older protocol
        if not self.engine.frame_state.server_state and protocol != PROTOCOL_VERSION:
            printing.error(ERR_DROP, "Server returned version %i, not %i",
                                   protocol, PROTOCOL_VERSION)
            return

        cl.server_count = msg.read_long()
        cl.attract_loop = msg.read_byte()

        gamedir = msg.read_string()
        cl.gamedir = gamedir[:MAX_QPATH - 1]
        current = self.engine.filesystem.game.string
        if (gamedir and (not current or current != gamedir)) or (not gamedir and current == ""):
            self.engine.cvars.set("game", gamedir)

        cl.player_number = msg.read_short()
        levelname = msg.read_string()

        if cl.player_number == -1:
            self.client.cinematic.play(levelname)  # a cinematic or a picture, not a level
        else:
            # two prints, so the level name can have its colour
            printing.printf("\n\n\35" + "\36" * 35 + "\37\n\n")
            printing.printf("%c%s\n", 2, levelname)
            cl.refresh_prepped = False  # prepare the refresh at the next chance

    def parse_baseline(self) -> None:
        newnum, bits = entity_delta.read_bits(self._msg())
        ent = self.client.alloc_entity(newnum)
        entity_delta.read_delta(None, ent.baseline if ent else None, newnum, bits, self._msg())

    def load_clientinfo(self, ci, text: str) -> None:
        """Loads a player's model, skin, weapons and icon from "name\\model/skin"."""
        text = text[:MAX_QPATH - 1]
        ci.cinfo = text

        name, sep, skin_text = text.partition("\\")
        ci.name = name
        if not sep:
            skin_text = text  # no '\': the whole string is both

        if self.client.cvars.noskins.value or not skin_text:
            _register_default_clientinfo(ci)
        else:
            # the model name ends at the first '/' (or '\'); none leaves it empty
            cut = skin_text.find("/")
            if cut == -1:
                cut = skin_text.find("\\")
            if cut == -1:
                cut = 0
            model_name = skin_text[:cut]
            skin_name = skin_text[len(model_name) + 1:][:MAX_QPATH - 1]

            ci.model = vid.register_model(f"players/{model_name}/tris.md2")
            if not ci.model:
                model_name = "male"
                ci.model = vid.register_model("players/male/tris.md2")

            ci.skin = vid.register_skin(f"players/{model_name}/{skin_name}.pcx")
            if not ci.skin and not caseless_equal(model_name, "male"):
                # the male model may have the skin (CTF's skins)
                model_name = "male"
                ci.model = vid.register_model("players/male/tris.md2")
                ci.skin = vid.register_skin(f"players/male/{skin_name}.pcx")
            if not ci.skin:
                ci.skin = vid.register_skin(f"players/{model_name}/grunt.pcx")

            for i, weapon in enumerate(self.client.view.weapon_models):
                ci.weapon_models[i] = vid.register_model(f"players/{model_name}/{weapon}")
                if not ci.weapon_models[i] and model_name == "cyborg":
                    ci.weapon_models[i] = vid.register_model(f"players/male/{weapon}")
                if not self.client.cvars.vwep.value:
                    break  # only the first without view weapons

            ci.icon_name = f"/players/{model_name}/{skin_name}_i.pcx"
            ci.icon = vid.find_pic(ci.icon_name)

        # valid only with every part
        if not ci.skin or not ci.icon or not ci.model or not ci.weapon_models[0]:
            ci.skin = ci.icon = ci.model = None
            ci.weapon_models[0] = None

    def parse_clientinfo(self, player: int) -> None:
        """Loads a player's skin, icon and model from their configstring."""
        cl = self.client.level
        self.load_clientinfo(cl.client_info[player],
                             cl.configstrings[player + CS_PLAYERSKINS])

    def parse_configstring(self) -> None:
        cl = self.client.level
        index = (self._msg()).read_short()
        text = (self._msg()).read_string()

        if index < 0 or index >= MAX_CONFIGSTRINGS:
            printing.printf("%s: bad index: %i\n", "CL_ParseConfigString", index)
            return

        changed = text != cl.configstrings[index]

        # the statusbar program runs over several configstrings; here it is
        # all in its first one
        if _in_range(index, CS_STATUSBAR, CS_STATUSBAR_END - CS_STATUSBAR):
            space = statusbar_space(index)
            if len(text) >= space:
                printing.printf("%s: %i: statusbar code too long: %i > %i\n",
                                        "CL_ParseConfigString", index, len(text), space - 1)
                return
        elif len(text) >= MAX_QPATH:
            printing.printf("%s: %i: string too long: %i > %i\n",
                                    "CL_ParseConfigString", index, len(text), MAX_QPATH - 1)
            return
        cl.configstrings[index] = text

        if _in_range(index, CS_LIGHTS, MAX_LIGHTSTYLES):
            self.client.light_styles.set(index - CS_LIGHTS, text)
        elif index == CS_CDTRACK:
            if cl.refresh_prepped:
                self.client.music.play_track(text, True, True)
        elif _in_range(index, CS_MODELS, MAX_MODELS):
            if cl.refresh_prepped:
                n = index - CS_MODELS
                cl.model_draw[n] = vid.register_model(text)
                cl.model_clip[n] = (self.engine.collision.inline_model(text)
                                    if text[:1] == "*" else None)
        # the C uses MAX_MODELS for the sounds' and images' ranges too
        elif _in_range(index, CS_SOUNDS, MAX_MODELS):
            if cl.refresh_prepped:
                cl.sound_precache[index - CS_SOUNDS] = self.client.sound.register(text)
        elif _in_range(index, CS_IMAGES, MAX_MODELS):
            if cl.refresh_prepped:
                cl.image_precache[index - CS_IMAGES] = vid.find_pic(text)
        elif _in_range(index, CS_PLAYERSKINS, MAX_CLIENTS):
            if cl.refresh_prepped and changed:
                self.parse_clientinfo(index - CS_PLAYERSKINS)

    def parse_start_sound(self) -> None:
        """A sound: its flags, then the optional volume, attenuation, offset, entity and place."""
        msg = self._msg()
        flags = msg.read_byte()
        sound_num = msg.read_byte()
        if sound_num < 0:
            printing.error(ERR_DROP, "%s: unexpected message end",
                                   "CL_ParseStartSoundPacket")

        volume = (msg.read_byte() / 255.0 if flags & SND_VOLUME
                  else DEFAULT_SOUND_PACKET_VOLUME)
        attenuation = (msg.read_byte() / 64.0 if flags & SND_ATTENUATION
                       else DEFAULT_SOUND_PACKET_ATTENUATION)
        offset = msg.read_byte() / 1000.0 if flags & SND_OFFSET else 0

        entnum = channel = 0
        if flags & SND_ENT:
            # the entity and its channel
            channel = msg.read_short()
            entnum = channel >> 3
            if entnum < 0:
                printing.printf("%s: incorrect channel %d\n", "CL_ParseStartSoundPacket",
                                        channel)
                return
            channel &= 7

        pos = None  # at the entity
        if flags & SND_POS:
            pos = np.zeros((3,), dtype=np.float32)
            msg.read_pos(pos)

        if sound_num >= MAX_SOUNDS:
            printing.printf("%s: incorrect sound id %d > MAX_SOUNDS\n",
                                    "CL_ParseStartSoundPacket", sound_num)
            return
        sfx = self.client.level.sound_precache[sound_num]
        if sfx:
            self.client.sound.start_sound(pos, entnum, channel, sfx, volume, attenuation, offset)

    def _reconnect(self) -> None:
        cls = self.client.persistent
        printing.printf("Server disconnected, reconnecting\n")
        if cls.download:
            cls.download.close()
            cls.download = None
        cls.state = CA.CONNECTING
        cls.connect_time = -99999  # check_for_resend() fires at once

    def _print(self) -> None:
        level = (self._msg()).read_byte()
        if level < 0:
            self._shownet("END OF MESSAGE")
            return
        if level == PRINT_CHAT:
            self.client.sound.start_local_sound("misc/talk.wav")
            self.client.console.ormask = 128  # chat in the other colour
        printing.printf("%s", (self._msg()).read_string())
        self.client.console.ormask = 0

    def _centerprint(self) -> None:
        self.client.screen.center_print((self._msg()).read_string())

    def _serverdata(self) -> None:
        self.engine.commands.execute()  # the stuffed commands first
        self.parse_server_data()

    def _layout(self) -> None:
        self.client.level.layout = (self._msg()).read_string()[:LAYOUT_SIZE - 1]

    def parse_server_message(self) -> None:
        """Reads the message from the server in net_message."""
        msg = self._msg()
        if self.client.cvars.shownet.value == 1:
            printing.printf("%i ", msg.cursize)
        elif self.client.cvars.shownet.value >= 2:
            printing.printf("------------------\n")

        while True:
            if msg.readcount > msg.cursize:
                printing.error(ERR_DROP, "%s: Bad server message",
                                       "CL_ParseServerMessage")
                return

            cmd = msg.read_byte()
            if cmd == -1:
                self._shownet("END OF MESSAGE")
                break

            self._show_net_command(cmd)
            handler = self.commands.get(cmd)
            if handler is None:
                printing.error(ERR_DROP, "%s: Illegible server message\n",
                                       "CL_ParseServerMessage")
                return
            handler()

        self.client.screen.add_netgraph()

        # a demo message can be saved only after its frame is parsed
        if self.client.persistent.demo_recording and not self.client.persistent.demo_waiting:
            self.client.write_demo_message()

    def _msg(self) -> SizeBuffer:
        return self.engine.net_message

    def _stufftext(self) -> None:
        text = (self._msg()).read_string()
        printing.dprintf("stufftext: %s\n", text)
        self.engine.commands.add_text(text)
