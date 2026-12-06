"""The server's state (Yamagi's server/header/server.h): the level being played
(``Level``, the C's server_t), what lasts across levels (``Persistent``,
server_static_t), a client slot (``Client``) and its frames, and the
challenges. ``quake2.server.main.Server`` holds one of each.

The level and the persistent state are reused, so ``clear`` sets each back to
a fresh one in place, as the C's memset.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from q2data import bsp as q2bsp
from quake2.engine import net_channel, protocol
from quake2.engine.messages import SizeBuffer
from quake2.shared.collision import InlineModel
from quake2.shared.game_api import PlayerState
from quake2.shared.limits import MAX_CONFIGSTRINGS, MAX_MODELS

MAX_MASTERS = 8
LATENCY_COUNTS = 16
RATE_MESSAGES = 10

# large, so that a denial of service can't cycle them all out before real
# players connect
MAX_CHALLENGES = 1024

# Yamagi raised MAX_TOKEN_CHARS from 128 to 1024 (for long cvars such as
# gl_nolerp_list); what the save games store stays 128, so older saves load
MAX_SAVE_TOKEN_CHARS = 128

SV_OUTPUTBUF_LENGTH = protocol.MAX_MSGLEN - 16

# the game modes, for the load-time optimizations' cvar
GAMEMODE_SP = 1
GAMEMODE_COOP = 2
GAMEMODE_DM = 3

# the load-time optimizations (sv_optimize_*_loadtime), bits
OPTIMIZE_MSGUTIL = 1
OPTIMIZE_SENDRATE = 2
OPTIMIZE_RECONNECT = 4
OPTIMIZE_HUDSEND = 8
OPTIMIZE_CSBASE = 16
OPTIMIZE_MASK_ALL = 31


def edict_num(n: int) -> Any:
    """The game's entity n."""
    from quake2.server import main as server_main  # here: this header is loaded first

    return server_main.server.game.edicts[n]


def client_edict(client: "Client") -> Any:
    """A client's player entity: the one after the world, by slot."""
    return edict_num(1 + client.slot)


def client_number_edict(number: int) -> Any:
    """The player entity of client number (from 0)."""
    return edict_num(number + 1)


def edict_number(ent: Any) -> int:
    from quake2.server import main as server_main  # here: this header is loaded first

    return server_main.server.game.edicts.index(ent)


class ServerState(IntEnum):
    """Com_SetServerState's value, the client's ss_game check."""

    DEAD = 0  # no map loaded
    LOADING = 1  # spawning the level's entities
    GAME = 2  # running
    CINEMATIC = 3
    DEMO = 4
    PIC = 5


class ClientState(IntEnum):
    FREE = 0  # can be reused for a new connection
    ZOMBIE = 1  # disconnected, but not reused for a couple of seconds
    CONNECTED = 2  # given a slot, but not in the game yet
    SPAWNED = 3  # in the game


class Redirect(IntEnum):
    """Where the console's output goes while a remote command runs."""

    NONE = 0
    CLIENT = 1
    PACKET = 2


class Level:
    """The level being played (the C's sv)."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.state = ServerState.DEAD  # the precache commands only work while loading
        self.attractloop = False  # cinematics and demos for the local system only
        self.loadgame = False  # client begins reuse the entities
        self.time = 0  # always framenum * 100 msec
        self.framenum = 0
        self.name = ""  # the map's or the cinematic's
        self.models = [InlineModel() for _ in range(MAX_MODELS)]
        self.configstrings_overflow: list[str] = []
        self.configstrings = [""] * MAX_CONFIGSTRINGS
        self.baselines: list[Any] = []  # grown by the baseline for each entity
        self.numbaselines = 0
        # gathers a message for a set of clients, until multicast sends it
        self.multicast = SizeBuffer()
        # the demo
        self.demofile: Any = 0
        self.timedemo = False  # no time sync


@dataclass(slots=True, eq=False)
class ClientFrame:
    """What a client was sent in one frame, to delta the next from."""

    areabytes: int = 0
    areabits: bytearray = field(
        default_factory=lambda: bytearray(q2bsp.MAX_MAP_AREAS // 8))  # the areas it sees
    ps: Any = field(default_factory=PlayerState)
    num_entities: int = 0
    first_entity: int = 0  # into the ring of packet entities
    senttime: int = 0  # for the ping


class Client:
    """A client slot."""

    def __init__(self, slot: int = 0) -> None:
        self.slot = slot  # its index in the clients; its entity is slot + 1
        self.state = ClientState.FREE
        self.userinfo = ""  # name, ...
        self.lastframe = -1  # for the delta compression
        self.lastcmd: Any = None  # to fill in big drops
        # the msec its commands may use each second; when they use up more,
        # it's cheating on the time
        self.command_msec = 0
        self.frame_latency = [0] * LATENCY_COUNTS
        self.ping = 0
        self.message_size = [0] * RATE_MESSAGES  # to drop packets over the rate
        self.rate = 5000
        self.suppressed_count = 0  # messages dropped for the rate
        self.name = ""  # from the userinfo, the high bits masked
        # the sounds, prints, temporary entities...; harmless when it
        # overflows
        self.datagram = SizeBuffer()
        self.frames = [ClientFrame() for _ in range(protocol.UPDATE_BACKUP)]
        self.download: Any = None  # the file being downloaded
        self.downloadsize = 0  # its size (EOF can't be used, in paks)
        self.downloadcount = 0  # sent so far
        self.lastmessage = 0  # framenum of its last packet
        self.lastconnect = 0
        self.challenge = 0  # random, its own
        self.netchan = net_channel.NetChannel()
        # caches for multicast, each frame
        self.cached_origin = [0.0, 0.0, 0.0]
        self.cached_leafnum = 0
        self.cached_area = 0
        self.cached_cluster = 0
        self.cached_framenum = 0


@dataclass(slots=True, eq=False)
class Challenge:
    adr: Any = field(default_factory=protocol.NetAddress)
    challenge: int = 0
    time: int = 0


class Persistent:
    """What lasts across levels (the C's svs)."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.initialized = False  # sv_init has completed
        self.realtime = 0  # always increasing, no clamping
        self.mapcmd = ""  # *intro.cin+base1, ...
        self.spawncount = 0  # each server start: to check late spawns
        self.clients: list[Client] = []  # maxclients of them
        self.num_client_entities = 0  # maxclients * UPDATE_BACKUP * MAX_PACKET_ENTITIES
        self.next_client_entities = 0  # the next client entity to use
        self.client_entities: list[Any] = []
        self.last_heartbeat = 0
        self.challenges = [Challenge() for _ in range(MAX_CHALLENGES)]  # against spoofed IPs
        # the server's demo
        self.demofile: Any = None
        self.demo_multicast = SizeBuffer()
        self.gamemode = 0
