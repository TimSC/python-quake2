"""Starting games and maps (Yamagi's sv_init.c).

``start_map`` handles the ``map`` syntax (``[*]<map>$<spawnpoint>+<next>``,
and cinematics, demos and pictures); ``new_game`` sets the server up for a
new game (the game mode, the client slots, the network and the game);
``spawn_server`` loads a level and spawns its entities. The index
functions give the game the configstring slot of a model, sound or image.

``server`` is the one server (see ``context``); ``sv`` and ``svs`` are its
level and persistent state under the C's names, which the other server
modules use.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from typing import TYPE_CHECKING

from quake2.engine import filesystem, printing, protocol
from quake2.engine.protocol import ERR_DROP
from quake2.platform import network
from quake2.server.state import (
    GAMEMODE_COOP,
    GAMEMODE_DM,
    GAMEMODE_SP,
    OPTIMIZE_RECONNECT,
    ClientState,
    ServerState,
)
from quake2.shared import rand, text, vectors
from quake2.shared.game_api import CVAR_LATCH, CVAR_NOSET, CVAR_SERVERINFO, EntityState, Multicast
from quake2.shared.limits import (
    CS_AIRACCEL,
    CS_IMAGES,
    CS_MAPCHECKSUM,
    CS_MODELS,
    CS_NAME,
    CS_SOUNDS,
    MAX_CLIENTS,
    MAX_IMAGES,
    MAX_MODELS,
    MAX_QPATH,
    MAX_SOUNDS,
)
from quake2.shared.movement import UserCmd

if TYPE_CHECKING:
    from quake2.server.main import Server

SS = ServerState
CS = ClientState

ALLOC_ENTITIES_MIN = 32  # the baselines start with at least this many entities
MAX_SV_ENTNUM = 32767  # SHRT_MAX
SERVERINFO_LATCH = CVAR_SERVERINFO | CVAR_LATCH
ID_MASTER = f"192.246.40.37:{protocol.PORT_MASTER}"  # heartbeats always go here


# the server states of the non-map "levels", by extension
_MEDIA_STATES = {
    ".cin": SS.CINEMATIC,
    ".dm2": SS.DEMO,
    ".pcx": SS.PIC, ".tga": SS.PIC, ".jpg": SS.PIC, ".png": SS.PIC,
}


class MapLoader:
    """Starting games and maps: the map syntax, a new game's set-up, a level's spawning, and the
    configstring indexes the game asks for."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server

    def alloc_baseline(self, entnum: int) -> EntityState | None:
        """An entity's baseline, growing the list in powers of two as the C does."""
        if entnum < 0 or entnum > MAX_SV_ENTNUM:
            return None
        if entnum >= self.server.level.numbaselines:
            if self.server.level.numbaselines or entnum >= ALLOC_ENTITIES_MIN:
                size = vectors.next_pow2_above(entnum)
            else:
                size = ALLOC_ENTITIES_MIN
            while len(self.server.level.baselines) < size:
                self.server.level.baselines.append(EntityState())
            self.server.level.numbaselines = size
        return self.server.level.baselines[entnum]

    def _overflowed(self, name: str, message: str, *args) -> None:
        """Notes a resource that didn't fit in the configstrings (printed once, after loading)."""
        if name not in self.server.level.configstrings_overflow:
            if self.server.level.state != SS.LOADING:
                printing.printf(message, *args)
            self.server.level.configstrings_overflow.append(name)

    def find_index(self, name: str, start: int, count: int, create: bool) -> int:
        """The configstring slot (from 1) of a resource, given one if create is set; 0 for none."""
        if not name:
            return 0

        i = 1
        while i < count and self.server.level.configstrings[start + i]:
            if self.server.level.configstrings[start + i] == name:
                return i
            i += 1

        if not create:
            return 0
        if i == count:
            self._overflowed(name, "Failed to load %s: configstrings overflowed\n", name)
            return 0
        if len(name) >= MAX_QPATH:
            self.server.level.configstrings[start + i] = ""
            self._overflowed(name, "Failed to load %s: configstring too long: %d > %d\n",
                             name, len(name), MAX_QPATH - 1)
            return 0

        self.server.level.configstrings[start + i] = name
        if self.server.level.state != SS.LOADING:
            # tell everyone
            self.server.level.multicast.write_char(protocol.SvcOp.CONFIGSTRING)
            self.server.level.multicast.write_config_string(start + i, name)
            self.server.send.multicast(vectors.ORIGIN, Multicast.ALL_R)
        return i

    def model_index(self, name: str) -> int:
        return self.find_index(name, CS_MODELS, MAX_MODELS, True)

    def sound_index(self, name: str) -> int:
        return self.find_index(name, CS_SOUNDS, MAX_SOUNDS, True)

    def image_index(self, name: str) -> int:
        return self.find_index(name, CS_IMAGES, MAX_IMAGES, True)

    def create_baseline(self) -> None:
        """The entities' states now, as the baselines their updates are compressed against."""
        for entnum in range(1, self.server.game.num_edicts):
            ent = self.server.edict(entnum)
            if not ent.inuse:
                continue
            if not ent.s.modelindex and not ent.s.sound and not ent.s.effects:
                continue
            ent.s.number = entnum
            vectors.vector_copy(ent.s.origin, ent.s.old_origin)
            if self.alloc_baseline(entnum) is not None:
                self.server.level.baselines[entnum] = copy.deepcopy(ent.s)

    def check_for_savegame(self, isautosave: bool) -> None:
        """Loads the level's state from the current save, if the level was visited."""
        if self.server.cvars.noreload.value or self.engine.cvars.value("deathmatch"):
            return

        name = f"{self.engine.filesystem.gamedir}/save/current/{self.server.level.name}.sav"
        f = filesystem.open_regular(name, "rb")
        if f is None:
            return  # no save
        f.close()

        self.server.world.clear_world()
        self.server.saves.read_level_file()  # the configstrings and area portals

        if not self.server.level.loadgame or isautosave:
            # back in a level after being in another: run it for ten seconds
            previous = self.server.level.state
            self.server.level.state = SS.LOADING
            for _ in range(100):
                self.server.game.run_frame()
            self.server.level.state = previous

    def _set_state(self, state: ServerState) -> None:
        self.server.level.state = state
        self.engine.frame_state.server_state = state.value

    def spawn_server(self, name: str, spawnpoint: str, serverstate: ServerState,
                     attractloop: bool, loadgame: bool, isautosave: bool) -> None:
        """Changes the server to a new level, taking the connected clients along."""
        if attractloop:
            self.engine.cvars.set("paused", "0")

        printing.printf("------- server initialization ------\n")
        printing.dprintf("SpawnServer: %s\n", name)

        if self.server.level.demofile:
            self.engine.filesystem.close_file(self.server.level.demofile)

        self.server.persistent.spawncount += 1  # any partly connected client restarts
        self._set_state(SS.DEAD)

        # wipe the level
        self.server.clear_baselines()
        self.server.level.clear()
        self.server.persistent.realtime = 0
        self.server.level.loadgame = loadgame
        self.server.level.attractloop = attractloop

        # for levels that don't set a message
        self.server.level.configstrings[CS_NAME] = name
        if self.engine.cvars.value("deathmatch"):
            airaccelerate = self.server.cvars.airaccelerate.value
            self.server.level.configstrings[CS_AIRACCEL] = f"{airaccelerate:g}"
            self.engine.movement.airaccelerate = airaccelerate
        else:
            self.server.level.configstrings[CS_AIRACCEL] = "0"
            self.engine.movement.airaccelerate = 0

        self.server.level.multicast.init(protocol.MAX_MSGLEN)
        self.server.level.name = name

        # the first slots are the clients'; they have to reconnect
        for cl in self.server.persistent.clients[:self.server.maxclients]:
            if cl.state > CS.CONNECTED:
                cl.state = CS.CONNECTED
            cl.lastframe = -1

        self.server.level.time = 1000

        if serverstate != SS.GAME:
            # no real map
            self.server.level.models[1], checksum = self.engine.collision.load_map("", False)
        else:
            mappath = f"maps/{name}.bsp"[:MAX_QPATH - 1]
            self.server.level.configstrings[CS_MODELS + 1] = mappath
            self.server.level.models[1], checksum = self.engine.collision.load_map(mappath, False)
        self.server.level.configstrings[CS_MAPCHECKSUM] = str(int(checksum))

        self.server.world.clear_world()
        for i in range(1, self.engine.collision.numcmodels):
            self.server.level.configstrings[CS_MODELS + 1 + i] = f"*{i}"
            self.server.level.models[i + 1] = self.engine.collision.inline_model(f"*{i}")

        # spawn the entities, and run two frames to let everything settle
        self._set_state(SS.LOADING)
        self.server.game.spawn_entities(self.server.level.name,
                                        self.engine.collision.entity_string, spawnpoint)
        self.server.game.run_frame()
        self.server.game.run_frame()

        if checksum != text.parse_int(self.server.level.configstrings[CS_MAPCHECKSUM]):
            printing.error(ERR_DROP, "Game DLL corrupted server configstrings")

        self._set_state(serverstate)  # every precache is done
        self.create_baseline()
        self.check_for_savegame(isautosave)

        self.engine.cvars.full_set("mapname", self.server.level.name,
                                   CVAR_SERVERINFO | CVAR_NOSET)
        printing.printf("------------------------------------\n\n")

    def _maxclients_for(self, gamemode: int) -> str | None:
        """The maxclients a game mode needs, or None to keep it."""
        maxclients = self.server.cvars.maxclients.value
        if gamemode == GAMEMODE_DM:
            if maxclients <= 1:
                return "8"
            if maxclients > MAX_CLIENTS:
                return str(MAX_CLIENTS)
            return None
        if gamemode == GAMEMODE_COOP:
            return "4" if maxclients <= 1 or maxclients > 4 else None
        return "1"  # single player

    def new_game(self) -> None:
        """A brand new game: the game mode, the client slots, the network and the game."""
        if self.server.persistent.initialized:
            self.server.shutdown("Server restarted\n", True)  # the clients reconnect
        else:
            self.engine.client.connection.drop()  # the local client is down
            self.engine.client.screen.begin_loading_plaque()

        self.engine.cvars.apply_latched()  # maxclients and the like
        self.server.persistent.initialized = True

        gamemode = self.choose_gamemode()
        maxclients = self._maxclients_for(gamemode)
        if maxclients is not None:
            self.engine.cvars.full_set("maxclients", maxclients, SERVERINFO_LATCH)

        persistent = self.server.persistent
        persistent.gamemode = gamemode
        persistent.spawncount = rand.randk()
        self.server.make_clients(self.server.maxclients)
        persistent.num_client_entities = int(
            self.server.cvars.maxclients.value * protocol.UPDATE_BACKUP * 64)
        persistent.client_entities = [EntityState()
                                      for _ in range(persistent.num_client_entities)]

        # a dedicated single player server still listens
        listen = gamemode == GAMEMODE_SP if self.engine.frame_cvars.dedicated.value else False
        self.engine.network.config(listen or self.server.cvars.maxclients.value > 1)

        self.server.persistent.last_heartbeat = -99999  # a heartbeat at once
        adr = network.string_to_address(ID_MASTER)
        if adr is not None:
            self.server.masters[0] = adr

        self.server.game_interface.init_game()

        for i in range(self.server.maxclients):
            self.server.edict(i + 1).s.number = i + 1
            self.server.persistent.clients[i].lastcmd = UserCmd()

    def start_map(self, attractloop: bool, levelstring: str, loadgame: bool,
                  isautosave: bool = False) -> None:
        """Goes to a map: ``[*]<map>$<spawnpoint>+<next>``.

        The map can also be a cinematic (.cin), a demo (.dm2) or a picture;
        ``+<next>`` is what comes after it (``map tram.cin+jail_e3``), and a
        leading '*' starts a new unit.
        """
        self.server.level.loadgame = loadgame
        self.server.level.attractloop = attractloop

        if self.server.level.state == SS.DEAD and not self.server.level.loadgame:
            self.new_game()  # the game is just starting

        level = levelstring
        if "+" in level:
            level, following = level.split("+", 1)
            self.engine.cvars.set("nextserver", f'gamemap "{following}"')
        else:
            # the next demo, if a list of demos is playing
            self.engine.cvars.set("nextserver", self.engine.cvars.string("nextdemo"))
            self.engine.cvars.set("nextdemo", "")

        # the end game screen in coop
        if self.engine.cvars.value("coop") and text.caseless_equal(level, "victory.pcx"):
            self.engine.cvars.set("nextserver", 'gamemap "*base1"')

        level, _, spawnpoint = level.partition("$")
        if level[:1] == "*":
            level = level[1:]  # the end-of-unit flag

        state = _MEDIA_STATES.get(level[-4:]) if len(level) > 4 else None

        self.engine.client.screen.begin_loading_plaque()  # for the local client
        self.server.send.broadcast_command("changing\n")
        if state is not None:
            self.spawn_server(level, spawnpoint, state, attractloop, loadgame, isautosave)
        else:
            # sending here can mean a long reconnect delay
            if not self.server.optimizations() & OPTIMIZE_RECONNECT:
                self.server.send.send_client_messages()
                self.server.send.send_prep_client_messages()
            self.spawn_server(level, spawnpoint, SS.GAME, attractloop, loadgame, isautosave)
            self.engine.commands.copy_to_defer()

        self.server.send.broadcast_command("reconnect\n")

    def choose_gamemode(self) -> int:
        """The game mode from deathmatch, coop and singleplayer; the others are cleared.

        Deathmatch wins over coop, coop over single player; a dedicated server
        without any is deathmatch.
        """
        ignored = []

        def clear(name: str, flags: int) -> None:
            self.engine.cvars.full_set(name, "0", flags)
            ignored.append(name)

        if self.engine.cvars.value("deathmatch"):
            if self.engine.cvars.value("coop"):
                clear("coop", SERVERINFO_LATCH)
            if self.engine.cvars.value("singleplayer"):
                clear("singleplayer", 0)
            choice, gamemode = "deathmatch", GAMEMODE_DM
        elif self.engine.cvars.value("coop"):
            if self.engine.cvars.value("singleplayer"):
                clear("singleplayer", 0)
            choice, gamemode = "coop", GAMEMODE_COOP
        elif (self.engine.frame_cvars.dedicated.value
              and not self.engine.cvars.value("singleplayer")):
            self.engine.cvars.full_set("deathmatch", "1", SERVERINFO_LATCH)
            choice, gamemode = "deathmatch", GAMEMODE_DM
        else:
            self.engine.cvars.full_set("singleplayer", "1", SERVERINFO_LATCH)
            choice, gamemode = "singleplayer", GAMEMODE_SP

        if ignored:
            printing.printf("Gamemode ambiguity: Chose: %s, ignored: %s\n",
                                    choice, "".join(name + " " for name in ignored))
        return gamemode
