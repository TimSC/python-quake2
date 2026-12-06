"""What the game shares with the engine (Yamagi's src/common/shared/ and
header/shared.h): the limits, flags and structs of the game's API, vector
maths, text, info strings, the random numbers and the monsters' muzzle
flash offsets.

The game uses this package and its API (``gi``), and nothing else of the
engine. These modules import nothing of the engine, client or server, but
for ``infostring``'s messages: as Yamagi's shared.c calls Com_Printf, which
the program that links it provides, they go to the engine's console.
"""
