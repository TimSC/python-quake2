"""The server's side of the game interface (Yamagi's sv_game.c).

``init_game`` builds the table of server functions the game calls (its
``gi``: prints, configstrings, the multicast writers, linking and traces,
sounds, cvars and commands), loads the game with it, and keeps the game's
exports as ``server.game``. The table's field names are the game's
interface and keep their C names.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

from quake2.engine import printing, protocol
from quake2.engine.messages import SizeBuffer
from quake2.engine.protocol import ERR_FATAL
from quake2.game import api
from quake2.game import main as game_main
from quake2.platform import system
from quake2.server import send, state, world
from quake2.shared import vectors
from quake2.shared.game_api import Multicast
from quake2.shared.limits import (
    CS_STATUSBAR,
    CS_STATUSBAR_END,
    MAX_CONFIGSTRINGS,
    MAX_QPATH,
    statusbar_space,
)

if TYPE_CHECKING:
    from quake2.server.context import Server

USHRT_MAX = 65535


def _format(fmt: str, args: tuple) -> str:
    return (fmt % args) if args else fmt


def dprintf(fmt: str, *args) -> None:
    """A debug print to the server console (gi.dprintf)."""
    printing.printf(_format(fmt, args))


def error(fmt: str, *args) -> None:
    """Ends the game with a game error (gi.error)."""
    printing.error(protocol.ERR_DROP, "Game Error: %s", _format(fmt, args))


class GameInterface:
    """The server's side of the game interface: the functions the game is given (gi), and loading
    and shutting down the game."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server

    def _client_number(self, ent) -> int | None:
        """The client slot + 1 of a player's edict, or None for other edicts."""
        n = self.server.edict_index(ent)
        return n if 1 <= n <= self.server.maxclients else None

    def unicast(self, ent, reliable: bool) -> None:
        """Sends the multicast buffer to one client (gi.unicast)."""
        if not ent:
            return
        n = self._client_number(ent)
        if n is None:
            return
        client = self.server.persistent.clients[n - 1]
        multicast = self.server.level.multicast
        (client.netchan.message if reliable else client.datagram).write(
                       bytes(multicast.data[:multicast.cursize]))
        multicast.clear()

    def cprintf(self, ent, level: int, fmt: str, *args) -> None:
        """A print to one client, or the console for no edict (gi.cprintf)."""
        n = None
        if ent:
            n = self._client_number(ent)
            if n is None:
                printing.error(protocol.ERR_DROP, "cprintf to a non-client")
        msg = _format(fmt, args)
        if ent:
            send.client_printf(self.server.persistent.clients[n - 1], level, msg)
        else:
            printing.printf(msg)

    def centerprintf(self, ent, fmt: str, *args) -> None:
        """A centre-screen print to one client (gi.centerprintf)."""
        if self._client_number(ent) is None:
            return
        self.server.level.multicast.write_byte(protocol.SvcOp.CENTERPRINT)
        self.server.level.multicast.write_string(_format(fmt, args))
        self.unicast(ent, True)

    def setmodel(self, ent, name: str) -> None:
        """Sets an entity's model; a brush model ("*n") also sets its size and links it."""
        if not name:
            printing.error(protocol.ERR_DROP, "PF_setmodel: NULL")

        ent.s.modelindex = self.server.maps.model_index(name)
        if name[0] == "*":
            model = self.engine.collision.inline_model(name)
            vectors.vector_copy(model.mins, ent.mins)
            vectors.vector_copy(model.maxs, ent.maxs)
            self.server.world.link_edict(ent)

    def configstring(self, index: int, val: str) -> None:
        """Sets a configstring, and sends it to everyone outside of loading."""
        if index < 0 or index >= MAX_CONFIGSTRINGS:
            printing.printf("%s: bad index %i\n", "PF_Configstring", index)
            return
        val = val or ""

        # the statusbar program covers several configstrings
        if CS_STATUSBAR <= index < CS_STATUSBAR_END:
            space = statusbar_space(index)
            if len(val) >= space:
                printing.printf("%s: statusbar code too big: %d > %d\n",
                                        "PF_Configstring", len(val), space - 1)
                return
        elif len(val) >= MAX_QPATH:
            printing.printf("%s; value too big: %d > %d\n",
                                    "PF_Configstring", len(val), MAX_QPATH - 1)
            return

        self.server.level.configstrings[index] = val

        if self.server.level.state != state.ServerState.LOADING:
            multicast = self.server.level.multicast
            multicast.clear()
            multicast.write_char(protocol.SvcOp.CONFIGSTRING)
            multicast.write_config_string(index, val)
            self.server.send.multicast(vectors.ORIGIN, Multicast.ALL_R)

    def _multicast_writer(self, write):
        """A gi.Write* function: writes its value into the multicast buffer."""
        return lambda value: write(self.server.level.multicast, value)

    def start_sound(self, entity, channel: int, sound_num: int, volume: float, attenuation: float,
                    timeofs: float) -> None:
        """A sound from an entity (gi.sound)."""
        if entity:
            self.server.send.start_sound(None, entity, channel, sound_num, volume, attenuation,
                                         timeofs)

    def shutdown_game(self) -> None:
        """Shuts the game down (the server stops, or changes game directory)."""
        game = self.server.game
        if game is None:
            return
        game.shutdown()
        system.unload_game()
        self.server.game = None

    def _game_imports(self) -> api.GameImports:
        gi = api.GameImports()
        for name, function in {
            "multicast": self.server.send.multicast,
            "unicast": self.unicast,
            "bprintf": self.server.send.broadcast_printf,
            "dprintf": dprintf,
            "cprintf": self.cprintf,
            "centerprintf": self.centerprintf,
            "error": error,
            "linkentity": self.server.world.link_edict,
            "unlinkentity": world.unlink_edict,
            "box_edicts": self.server.world.area_edicts,
            "trace": self.server.world.trace,
            "pointcontents": self.server.world.point_contents,
            "setmodel": self.setmodel,
            "in_pvs": self.in_pvs,
            "in_phs": self.in_phs,
            "pmove": self.engine.movement.run,
            "modelindex": self.server.maps.model_index,
            "soundindex": self.server.maps.sound_index,
            "imageindex": self.server.maps.image_index,
            "configstring": self.configstring,
            "sound": self.start_sound,
            "positioned_sound": self.server.send.start_sound,
            "write_char": self._multicast_writer(SizeBuffer.write_char),
            "write_byte": self._multicast_writer(SizeBuffer.write_byte),
            "write_short": self._multicast_writer(SizeBuffer.write_short),
            "write_long": self._multicast_writer(SizeBuffer.write_long),
            "write_float": self._multicast_writer(SizeBuffer.write_float),
            "write_string": self._multicast_writer(SizeBuffer.write_string),
            "write_position": self._multicast_writer(SizeBuffer.write_pos),
            "write_dir": self._multicast_writer(SizeBuffer.write_dir),
            "write_angle": self._multicast_writer(SizeBuffer.write_angle),
            "tag_malloc": self.tag_malloc,
            "tag_free": self.engine.memory.free,
            "free_tags": self.free_tags,
            "cvar": self.engine.cvars.get,
            "cvar_set": self.engine.cvars.set,
            "cvar_forceset": lambda name, value: self.engine.cvars.set(name, value, force=True),
            "argc": self.engine.commands.argc,
            "argv": self.engine.commands.arg,
            "args": lambda: self.engine.commands.args,
            "add_command_string": self.engine.commands.add_text,
            "debug_graph": lambda value, color: self.engine.client.screen.debug_graph(value,
                                                                                       color),
            "set_area_portal_state": self.engine.collision.set_area_portal_state,
            "areas_connected": self.engine.collision.areas_connected,
        }.items():
            setattr(gi, name, function)
        return gi

    def init_game(self) -> None:
        """Loads the game for a new map (unloading the one before)."""
        if self.server.game is not None:
            self.shutdown_game()

        printing.printf("-------- game initialization -------\n")

        # Yamagi loads the game library from the search path; here the game
        # is a package
        game = self.server.game = game_main.get_game_api(self._game_imports())
        if game.api_version != api.GAME_API_VERSION:
            printing.error(protocol.ERR_DROP, "game is version %d, not %d",
                                   game.api_version, api.GAME_API_VERSION)
        game.init()

        printing.printf("------------------------------------\n\n")

    def _in_set(self, p1, p2, cluster_set) -> bool:
        """Whether p2 is in p1's PVS or PHS, and a door doesn't close it off."""
        leafnum = self.engine.collision.point_leafnum(p1)
        area1 = self.engine.collision.leaf_area(leafnum)
        mask = cluster_set(self.engine.collision.leaf_cluster(leafnum))

        leafnum = self.engine.collision.point_leafnum(p2)
        cluster = self.engine.collision.leaf_cluster(leafnum)
        area2 = self.engine.collision.leaf_area(leafnum)
        if cluster < 0 or not (mask[cluster >> 3] & (1 << (cluster & 7))):
            return False
        return bool(self.engine.collision.areas_connected(area1, area2))

    def in_pvs(self, p1, p2) -> bool:
        """Whether p2 may be visible from p1 (gi.in_pvs)."""
        return self._in_set(p1, p2, self.engine.collision.cluster_pvs)

    def in_phs(self, p1, p2) -> bool:
        """Whether p2 may be heard from p1: at most one bounce away (gi.in_phs)."""
        return self._in_set(p1, p2, self.engine.collision.cluster_phs)

    def tag_malloc(self, size: int, tag: int):
        if size < 0:
            printing.error(ERR_FATAL, "%s: size < 0: %i\n", "GI_TagMalloc", size)
            return None
        if tag > USHRT_MAX or tag < 0:
            printing.printf("%s: tag outside [0, 65535]: %i\n", "GI_TagMalloc", tag)
            tag = 0
        return self.engine.memory.malloc(size, tag)

    def free_tags(self, tag: int) -> None:
        if tag > USHRT_MAX or tag <= 0:
            printing.printf("%s: tag outside [1, 65535]: %i\n", "GI_FreeTags", tag)
            return
        self.engine.memory.free_tags(tag)
