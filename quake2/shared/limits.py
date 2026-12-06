"""The limits shared by the engine and the game, and the config strings'
indexes (Yamagi's shared.h): they go over the network and into the save
games, so they are the C's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""


MAX_STRING_CHARS = 2048  # a command line's length (the tokenizer's)
MAX_STRING_TOKENS = 80  # a command line's tokens
MAX_TOKEN_CHARS = 1024  # a token's length
MAX_QPATH = 64  # a game path's length
MAX_OSPATH = 4096  # a file system path's length

# The latched cvars' length in the save games (server.ssv): the C saved
# MAX_OSPATH bytes, 128 on Linux before Yamagi raised it.
LATCH_CVAR_SAVELENGTH = 128

# a level's limits
MAX_CLIENTS = 256
MAX_EDICTS = 1024  # the protocol's
MAX_LIGHTSTYLES = 256
MAX_MODELS = 256  # sent as bytes
MAX_SOUNDS = 256  # sent as bytes
MAX_IMAGES = 256
MAX_ITEMS = 256
MAX_GENERAL = MAX_CLIENTS * 2  # the general config strings

# The config strings: what the server tells every client, each at most
# MAX_QPATH characters.
CS_NAME = 0
CS_CDTRACK = 1
CS_SKY = 2
CS_SKYAXIS = 3  # "%f %f %f"
CS_SKYROTATE = 4
CS_STATUSBAR = 5  # the status bar's layout program
CS_STATUSBAR_END = 29
CS_AIRACCEL = 29  # the air's acceleration
CS_MAXCLIENTS = 30
CS_MAPCHECKSUM = 31  # to catch changed maps
CS_MODELS = 32
CS_SOUNDS = CS_MODELS + MAX_MODELS
CS_IMAGES = CS_SOUNDS + MAX_SOUNDS
CS_LIGHTS = CS_IMAGES + MAX_IMAGES
CS_ITEMS = CS_LIGHTS + MAX_LIGHTSTYLES
CS_PLAYERSKINS = CS_ITEMS + MAX_ITEMS
CS_GENERAL = CS_PLAYERSKINS + MAX_CLIENTS
MAX_CONFIGSTRINGS = CS_GENERAL + MAX_GENERAL


def statusbar_space(index: int) -> int:
    """The room the status bar's layout has from config string index on:
    it may run on into the following ones, up to CS_STATUSBAR_END."""
    return (CS_STATUSBAR_END - index) * MAX_QPATH
