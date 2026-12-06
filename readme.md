# Quake II in Python

A port of the id Software Quake II engine (version 3.21) from C to Python. It
follows the original source closely: each `.c` file maps to a `.py` file with
the same path, and functions keep their names, order and global variables, so
the port can be compared with the C line by line. The renderer is the OpenGL
one (`ref_gl`), and the platform layer uses pyglet for the window and input,
with openal-py for sound.

This is the Quake2 game engine without the maps, textures and models which are 
proprietary. If you purchase the official game, it includes the
quake2data asset folder and the game can be played normally using that. 
Alternatively, you can try running independently created maps but they mostly 
rely on the base games textures.

About 5% of the code was ported by hand; the rest was ported with the
help of ChatGPT, Claude and qwen.

## This branch: yquake, based on Yamagi Quake II

The `yquake2` branch moves the port from id's original source to
[Yamagi Quake II](https://github.com/yquake2/yquake2). Yamagi is a maintained
C version of Quake II that has fixed many bugs in id's code over more than
fifteen years, and changed some gameplay along the way.

On this branch the reference the port follows becomes Yamagi's source, kept
in `yquake2/`:

- **Layout:** the Python files move to Yamagi's layout, file for file. For
  example `qcommon/cmodel.c` became `src/common/collision.c` in Yamagi, and
  `game/m_soldier.c` became `src/game/monster/soldier/soldier.c`.
- **Behaviour:** Yamagi's bug fixes and its gameplay changes are both taken.
- **Network:** the port follows Yamagi's protocol. It is still Quake II
  protocol 34, so the port can still play with Yamagi and other C servers and
  clients.

The work is done one area of functionality at a time: shared code, collision
and movement, networking, the server, the game logic (player, weapons and
items, doors and triggers, monsters, save games), the client, and the
renderer. Each area is tested before moving on. New Yamagi features, such as
music from OGG files in place of CD audio or the OpenGL 3 renderer, can follow
later.

Until the move is finished, parts of the port still follow id's 3.21 source
in `quake2-original/`, which is kept unmodified as a reference. The plan and
progress are in [devdocs/yquake2_plan.md](devdocs/yquake2_plan.md).

## Other branches

| Branch | What it is | Use it to |
|---|---|---|
| [`original`](https://github.com/TimSC/python-quake2/tree/original) | the first port, of id Software's Quake II 3.21 C source | see the port as it followed id's C line by line (file names, function names, globals and layout) |
| [`pythonic`](https://github.com/TimSC/python-quake2/tree/pythonic) | a rewrite of this branch into ordinary Python: PEP 8, type hints, objects instead of globals, and `q2data`, a separate library for reading Quake II data | read or build on the engine as Python, without the C structure |

The `pythonic` branch keeps the behaviour of this one (the network protocol,
game data, save games, demos, and console commands).

## Status

- The single player game runs: maps load, monsters fight, items, doors, lifts
  and triggers work.
- All of the game's monsters are ported, including the bosses.
- The client can connect to a C Quake II server (tested against Yamagi Quake II
  8.30).
- A Python dedicated server runs and takes console commands from the terminal.
- Demos play back, and `timedemo` reports frame rates.
- Expect bugs: the port is still being tested level by level.

Not ported, or out of scope for now:

- the software renderer (`ref_soft`), the Capture the Flag mod (`ctf`), and
  platforms other than Linux (`win32`, `irix`, `solaris`)
- the C software sound mixer (OpenAL does the playback) and CD audio

## Requirements

- Python 3 (developed and tested with 3.12)
- The packages in `requirements.txt`: pyglet, PyOpenGL, numpy, Pillow,
  pycurl, openal-py and SoundFile.
- Sound uses the PyPI `openal-py` wheel (0.1.x), which bundles OpenAL Soft.
  Sound effects use its `AudioEngine`, `Sound` and `Voice` API; streaming
  and effects use public source and EFX objects. The binding can fall back
  to system OpenAL (`libopenal.so.1` on Linux). `OPENAL_PY_LIBRARY` selects
  a library explicitly; the `al_driver` cvar remains for config compatibility.
- OGG music and sound decoding uses SoundFile (libsndfile). Its platform
  wheels bundle libsndfile; source installations need a system libsndfile.
  Tracks must be audio-only Ogg Vorbis; Ogg files containing Theora video
  alongside the audio are not supported by libsndfile.
- The Quake II game data (`baseq2/pak0.pak` and so on), from a copy of the
  game you own. It is not included.

## Setup

```
pip3 install -r requirements.txt
```

## Running

Point `-datadir` at the folder that contains `baseq2`:

```
python3 main.py -datadir /path/to/quake2data/Data
```

`-datadir` replaces `+set basedir`, which still works but is deprecated (as
in Yamagi Quake II). Commands after `+` run at startup, as in the original game. For example, to
start a map at a chosen skill (0 to 3):

```
python3 main.py -datadir /path/to/quake2data/Data +skill 1 +map base1
```

To measure performance on a demo:

```
python3 main.py -datadir /path/to/quake2data/Data +demomap demo1.dm2 +timedemo 1
```

PyOpenGL checks for an OpenGL error (`glGetError`) after every OpenGL call by
default. That is useful for catching rendering bugs but costs performance. Set
`PYOPENGL_ERROR_CHECKING=0` to turn it off; it is on by default, and setting it
to `1`/`true` leaves it on.

### Dedicated server

```
python3 main.py -datadir /path/to/quake2data/Data +set dedicated 1 +map base1
```

Type server commands such as `status`, `serverinfo` or `map base2` into the
terminal.

### Terminal commands in the windowed game

The windowed game ignores the terminal, as the original does. Set
`Q2STDIN=1` to have it read commands from the terminal as well. Commands can
also be piped in, which is useful for scripted tests:

```
Q2STDIN=1 python3 main.py -datadir /path/to/quake2data/Data +map base1
```

## Source layout

| Folder | Contents |
|---|---|
| `client/` | client: input, prediction, effects, menus, console, sound |
| `server/` | server: game hosting, networking, entity updates |
| `game/` | game logic: monsters, weapons, items, physics, triggers |
| `qcommon/` | shared code: collision, player movement, file system, network channel |
| `ref_gl/` | OpenGL renderer |
| `linux/` | platform layer, using pygame for video, input and sound |
| `quake2-original/` | id Software's Quake II 3.21 C source, which the port originally followed |
| `yquake2/` | a checkout of Yamagi Quake II, the reference on this branch (not tracked in this repository) |

## Porting conventions

- Keep the 1:1 file mapping and the original function names and order.
- Favour closeness to the C over idiomatic Python, so the two can be compared.
- C code that is not yet ported stays in triple-quoted blocks next to the
  Python. Code that is disabled in the C (`#if 0`) stays disabled.
- Changes that only exist in the port are marked with `Q2PORT` comments.
- On this branch the file mapping moves from id's source to Yamagi's: each
  ported file follows a file under `yquake2/src/`.

`AGENTS.md` has the full set of conventions.

## License

The code is licensed under the GNU General Public License (see `gnu.txt`).
You should read the whole license, but in short: you can do anything you want
with the code, including sell your own version, but if you distribute
binaries you must make the full source code freely available.

The Quake II data files are still copyrighted and licensed under their
original terms. You cannot redistribute data from the original game, but you
can build a standalone game on this code if you make a true total conversion.
