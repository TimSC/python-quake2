"""What the game shares with the engine (Yamagi's src/common/shared/ and
header/shared.h), a module for each topic:

- ``limits``: the limits and the config strings' indexes;
- ``contents``: the brushes' contents, the surfaces' flags, the masks;
- ``collision``: planes, surfaces, inline models and traces;
- ``movement``: the player's movement state, user commands and Pmove;
- ``effects``: entity effects, render flags, muzzle flashes, temp entities
  and entity events;
- ``game_api``: the print levels, multicasts, cvars, sound channels, stats,
  dmflags, and the entity and player states;
- ``vectors``, ``text``, ``infostring``, ``rand`` and ``monster_flashes``.

The game uses this package and its API (``gi``), and nothing else of the
engine. These modules import nothing of the engine, client or server, but
for ``infostring``'s messages: as Yamagi's shared.c calls Com_Printf, which
the program that links it provides, they go to the engine's console.
"""
