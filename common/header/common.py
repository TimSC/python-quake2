"""The engine's shared definitions (Yamagi's common/header/common.h): the
version, the protocol (34, as Yamagi: its message ops, and the update bits of
the player state, the move commands, the sounds and the entities), the
network addresses, the error codes and the command buffer's modes.

The protocol's numbers go over the network and into demos: they stay the
C's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import platform
import time
from enum import IntEnum

YQ2VERSION = "8.71pre"
BASEDIRNAME = "baseq2"
APPNAME = "Python Quake II"  # forked from Yamagi's, so its own name

# Yamagi's build system sets these; here Python finds them
YQ2OSTYPE = platform.system()
BUILD_DATE = time.strftime("%b %d %Y")
YQ2ARCH = {"x86_64": "x86_64", "AMD64": "x86_64", "aarch64": "arm64", "arm64": "arm64",
           "i386": "x86", "i686": "x86"}.get(platform.machine(), platform.machine())

CFGDIRNAME_SHORT = "yq2"
CFGDIRNAME = "." + CFGDIRNAME_SHORT

PROTOCOL_VERSION = 34

PORT_MASTER = 27900
PORT_CLIENT = 27901
PORT_SERVER = 27910
PORT_ANY = -1

UPDATE_BACKUP = 16  # the frames kept to delta from: a power of two
UPDATE_MASK = UPDATE_BACKUP - 1

MAX_MSGLEN = 1400  # a message's size at most
PACKET_HEADER = 10  # two ints and a short


class SvcOp(IntEnum):
    """The server's messages to the client (cl_parse's names mirror these)."""

    BAD = 0
    # the game knows these
    MUZZLEFLASH = 1
    MUZZLEFLASH2 = 2
    TEMP_ENTITY = 3
    LAYOUT = 4
    INVENTORY = 5
    # the rest are the client's and the server's
    NOP = 6
    DISCONNECT = 7
    RECONNECT = 8
    SOUND = 9
    PRINT = 10  # [byte] level, [string]
    STUFFTEXT = 11  # [string] for the client's command buffer, \n terminated
    SERVERDATA = 12  # [long] protocol, ...
    CONFIGSTRING = 13  # [short] index, [string]
    SPAWNBASELINE = 14
    CENTERPRINT = 15  # [string] for the middle of the screen
    DOWNLOAD = 16  # [short] size, [size bytes]
    PLAYERINFO = 17
    PACKETENTITIES = 18
    DELTAPACKETENTITIES = 19
    FRAME = 20


class ClcOp(IntEnum):
    """The client's messages to the server."""

    BAD = 0
    NOP = 1
    MOVE = 2  # [usercmd_t]
    USERINFO = 3  # [userinfo string]
    STRINGCMD = 4  # [string] a command


# the player state's update bits
PS_M_TYPE = 1 << 0
PS_M_ORIGIN = 1 << 1
PS_M_VELOCITY = 1 << 2
PS_M_TIME = 1 << 3
PS_M_FLAGS = 1 << 4
PS_M_GRAVITY = 1 << 5
PS_M_DELTA_ANGLES = 1 << 6
PS_VIEWOFFSET = 1 << 7
PS_VIEWANGLES = 1 << 8
PS_KICKANGLES = 1 << 9
PS_BLEND = 1 << 10
PS_FOV = 1 << 11
PS_WEAPONINDEX = 1 << 12
PS_WEAPONFRAME = 1 << 13
PS_RDFLAGS = 1 << 14

# a move command's update bits
CM_ANGLE1 = 1 << 0
CM_ANGLE2 = 1 << 1
CM_ANGLE3 = 1 << 2
CM_FORWARD = 1 << 3
CM_SIDE = 1 << 4
CM_UP = 1 << 5
CM_BUTTONS = 1 << 6
CM_IMPULSE = 1 << 7

# a sound's
SND_VOLUME = 1 << 0  # a byte
SND_ATTENUATION = 1 << 1  # a byte
SND_POS = 1 << 2  # three coordinates
SND_ENT = 1 << 3  # a short: 0-2 the channel, 3-12 the entity
SND_OFFSET = 1 << 4  # a byte, msec from the frame's start

DEFAULT_SOUND_PACKET_VOLUME = 1.0
DEFAULT_SOUND_PACKET_ATTENUATION = 1.0

# an entity's update bits: the first byte...
U_ORIGIN1 = 1 << 0
U_ORIGIN2 = 1 << 1
U_ANGLE2 = 1 << 2
U_ANGLE3 = 1 << 3
U_FRAME8 = 1 << 4  # the frame is a byte
U_EVENT = 1 << 5
U_REMOVE = 1 << 6  # remove the entity, don't add it
U_MOREBITS1 = 1 << 7  # another byte of bits
# ... the second
U_NUMBER16 = 1 << 8  # else the number is a byte
U_ORIGIN3 = 1 << 9
U_ANGLE1 = 1 << 10
U_MODEL = 1 << 11
U_RENDERFX8 = 1 << 12  # fullbright, ...
U_EFFECTS8 = 1 << 14  # autorotate, trails, ...
U_MOREBITS2 = 1 << 15
# ... the third
U_SKIN8 = 1 << 16
U_FRAME16 = 1 << 17  # the frame is a short
U_RENDERFX16 = 1 << 18  # with RENDERFX8, 32 bits
U_EFFECTS16 = 1 << 19  # with EFFECTS8, 32 bits
U_MODEL2 = 1 << 20  # weapons, flags, ...
U_MODEL3 = 1 << 21
U_MODEL4 = 1 << 22
U_MOREBITS3 = 1 << 23
# ... the fourth
U_OLDORIGIN = 1 << 24
U_SKIN16 = 1 << 25
U_SOUND = 1 << 26
U_SOLID = 1 << 27


class NetAddressType(IntEnum):
    LOOPBACK = 0
    BROADCAST = 1
    IP = 2
    IPX = 3
    BROADCAST_IPX = 4
    IP6 = 5
    MULTICAST6 = 6


class NetSource(IntEnum):
    """Whose socket: the client's or the server's."""

    CLIENT = 0
    SERVER = 1


class NetAddress:
    def __init__(self) -> None:
        self.type = NetAddressType.LOOPBACK
        self.ip = bytes(16)  # an IPv4 address is the first 4
        self.scope_id = 0
        self.ipx = bytes(10)
        self.port = 0  # in network byte order, as the C's

    def copy(self) -> "NetAddress":
        """A copy, as the C's struct assignment."""
        out = NetAddress()
        out.type = self.type
        out.ip = self.ip
        out.scope_id = self.scope_id
        out.ipx = self.ipx
        out.port = self.port
        return out


SFF_INPACK = 0x20  # a found file is in a pack

# the error codes
ERR_FATAL = 0  # the whole game exits
ERR_DROP = 1  # printed, and the game dropped to the console
ERR_QUIT = 2  # not an error: a normal exit

# where the command buffer runs a command
EXEC_NOW = 0  # now, before returning
EXEC_INSERT = 1  # next, before what's queued
EXEC_APPEND = 2  # after what's queued

PRINT_ALL = 0
PRINT_DEVELOPER = 1  # only with "developer 1"

NUMVERTEXNORMALS = 162


def file_exists(path: str) -> bool:
    from common import filesystem  # here: the filesystem imports this header

    return filesystem.FS_LoadFile2(path, 0)[0] >= 0
