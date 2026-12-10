# Quake II in Python

A Quake II engine written in Python, with the features of
[Yamagi Quake II](https://github.com/yquake2/yquake2). It plays the original
game and talks to C Quake II clients and servers over the network.

This is the engine only. The maps, textures, models and sounds are
proprietary: you need the data from a copy of the game you own
(`baseq2/pak0.pak` and so on). It is not included.

The code started as a line-by-line port of id Software's C source (3.21), then
moved to Yamagi Quake II's source. Most of it was ported with the help of
ChatGPT, Claude and qwen.

## This branch: a Pythonic rewrite

The `pythonic` branch drops the rule that the Python mirrors the C. The code
has been reworked, step by step, into ordinary Python:

- **Style:** PEP 8 names and layout, type hints, dataclasses and numpy.
- **State:** objects instead of module-level global state.
- **Repetition:** repetitive code folded into tables and helpers.
- **Loading library:** a self-contained package, `q2data`, for reading
  Quake II data (PAK/PK3, maps, models, images, sounds). It can be used
  without the engine. `pip install .` from a checkout installs it (and only
  it, with numpy and Pillow); the game itself runs from the checkout.

What the player sees stays the same:
- the network protocol;
- the game data and map formats;
- save games and demos;
- console commands, cvars and config files.

The game kept running after every step. The plan, and what each step
changed and how it was checked, are in
[devdocs/pythonic_plan.md](devdocs/pythonic_plan.md). The second plan,
[devdocs/pythonic_plan2.md](devdocs/pythonic_plan2.md), reorganizes the layout:
the engine is one `quake2` package with modules named for what they hold;
large files are still to be split, and much of the state is still in module
globals.

## Other branches

The earlier stages of the port live on as their own branches. Both keep the
structure of the C they were ported from, so they can be read side by side
with it.

| Branch | Ported from | Use it to |
|---|---|---|
| [`original`](https://github.com/TimSC/python-quake2/tree/original) | id Software's Quake II 3.21 C source | see the first port, which follows id's C line by line (file names, function names, globals and layout) |
| [`yquake2`](https://github.com/TimSC/python-quake2/tree/yquake2) | Yamagi Quake II's C source | compare the Python with Yamagi's C: each C file has a Python file at the same path, with the same functions in the same order |

On `yquake2`, a change made only in the Python (a fix, or something C does
differently) is marked with a `Q2PORT` comment. Bugs found on this branch
that `yquake2` shares are listed in
[devdocs/yquake2_fixes.md](devdocs/yquake2_fixes.md).

## Features

- Single player and deathmatch on the original maps, with all monsters,
  weapons, items and bosses.
- Two OpenGL renderers: OpenGL 1 (`gl1`, the default) and OpenGL 3.2 core
  (`gl3`).
- A Vulkan path tracer (`vkpt`), after Quake II RTX's, using Q2RTX's
  remastered textures, models and sky. It is still being ported, and needs a
  GPU with hardware ray tracing (see [Vulkan path tracer](#vulkan-path-tracer)).
- Sound through OpenAL, with music from OGG files.
- Cinematics, demos and `timedemo`.
- Save games in Yamagi's format.
- Network play against C Quake II servers and clients (protocol 34), over
  IPv4 and IPv6, with LAN server search and HTTP downloads.
- A dedicated server that takes commands from the terminal.
- Screenshots in TGA, BMP, PNG and JPG.

Not included:
- the software renderer;
- gamepad and gyro input;
- the C software sound mixer;
- the mission packs and Capture the Flag;
- platforms other than Linux.

## Requirements

- Python 3.12 or later.
- The packages in `requirements.txt`: pyglet, PyOpenGL, numpy, Pillow,
  pycurl, openal-py and SoundFile.
- Sound uses the PyPI `openal-py` wheel, which bundles OpenAL Soft.
  The backend uses `AudioEngine`, `Sound` and `Voice` for sound effects,
  with public source and effect objects for streaming and spatial audio.
  It can fall back to the system's OpenAL library (`libopenal.so.1`, e.g.
  the `libopenal1` package). Set `OPENAL_PY_LIBRARY` to select a library
  explicitly; `al_driver` remains for config compatibility.
- OGG music and sound decoding uses SoundFile (libsndfile). Its platform
  wheels bundle libsndfile; source installations need a system libsndfile.
  Tracks must be audio-only Ogg Vorbis; Ogg files containing Theora video
  alongside the audio are not supported by libsndfile.
- The Quake II game data.
- For the Vulkan path tracer only: the `vulkan` package in
  `requirements-rtx.txt`, and Quake II RTX's media pack (see
  [Vulkan path tracer](#vulkan-path-tracer)).

## Setup

```
python3 -m venv env
env/bin/pip install -r requirements.txt
```

For development (tests), install `requirements-dev.txt` instead.

## Running

Point `-datadir` at the folder that contains `baseq2`:

```
env/bin/python main.py -datadir /path/to/quake2data/Data
```

Commands after `+` run at startup, as in the original game. For example, to
start a map at a chosen skill (0 to 3):

```
env/bin/python main.py -datadir /path/to/quake2data/Data +skill 1 +map base1
```

To measure performance on a demo:

```
env/bin/python main.py -datadir /path/to/quake2data/Data +demomap demo1.dm2 +timedemo 1
```

### Renderer

The `vid_renderer` cvar picks the renderer: `gl1` (the default), `gl3` or
`vkpt` (the Vulkan path tracer, below). Change it in the video menu, or on the
command line with `+set vid_renderer gl3`. The `Q2_RENDERER` environment
variable overrides the cvar.

### Vulkan path tracer

The `vkpt` renderer traces the scene with Vulkan ray queries, based on the
renderer of [Quake II RTX](https://github.com/NVIDIA/Q2RTX) (Q2RTX) by NVIDIA. It is a
work in progress: what has been ported, and how it compares with Q2RTX, is in
[devdocs/rtx_plan.md](devdocs/rtx_plan.md). It needs:

- **A GPU and driver with hardware ray tracing:** Vulkan 1.2 with the
  `VK_KHR_acceleration_structure`, `VK_KHR_deferred_host_operations` and
  `VK_KHR_ray_query` extensions (for example an NVIDIA RTX card, or an AMD
  RDNA 2 or later card with Mesa's RADV).
- **A Win32 window on Windows, or an X11 session on Linux** (XWayland
  works too). The renderer uses the corresponding Vulkan window surface.
- **The Python Vulkan binding:**

  ```
  env/bin/pip install -r requirements-rtx.txt
  ```

- **Q2RTX's media pack, `q2rtx_media.pkz`:** the remastered textures, the
  models, the sky and the materials. It is not in this repository. Download
  the Linux release from the
  [Q2RTX releases page](https://github.com/NVIDIA/Q2RTX/releases) (e.g.
  `q2rtx-1.8.1-linux.tar.gz`, about 1 GB; the Windows installer holds the same
  file) and take the pack out of it:

  ```
  tar -xzf q2rtx-1.8.1-linux.tar.gz q2rtx/baseq2/q2rtx_media.pkz
  mv q2rtx/baseq2/q2rtx_media.pkz /path/to/q2rtx_media.pkz
  ```

- **Optionally, Q2RTX's blue noise, `blue_noise.pkz`:** the random numbers
  Q2RTX's path tracer samples with, which make its noise finer and easier to
  denoise. It is in the same release; put it in your game data's `baseq2`
  directory, where the engine mounts it with the other archives:

  ```
  tar -xzf q2rtx-1.8.1-linux.tar.gz q2rtx/baseq2/blue_noise.pkz
  mv q2rtx/baseq2/blue_noise.pkz /path/to/quake2data/Data/baseq2/
  ```

  The renderer reads its images (`blue_noise/256_256/LDR_RGBA_*.png`) by
  name at the first map. Without them it prints "No blue noise
  (blue_noise.pkz): hashing random numbers" and uses hashed random numbers
  instead. The OpenGL renderers never read it, so it can stay in `baseq2`.

  The other files in the release are not needed: the port compiles its own
  shaders (so not `shaders.pkz`), and the release's `pak0.pak` is the
  shareware demo's. The game data still comes from your own copy of Quake
  II. The media pack is under NVIDIA's licence (`license.txt` in the
  release): don't commit it, or the blue noise, to this repository.

Check that the GPU has what the renderer needs, without starting the game:

```
env/bin/python -m quake2.client.renderer.vulkan.probe
```

Then start the game with `vid_renderer vkpt`, and `rtx_media` set to the
pack's path:

```
env/bin/python main.py -datadir /path/to/quake2data/Data \
    +set vid_renderer vkpt +set rtx_media /path/to/q2rtx_media.pkz +map base1
```

On Windows, run these commands from the repo root in PowerShell with a
Python 3.12 or later virtual environment. A cold world shader compile can
take several minutes on some drivers. The timeout settings give the local
client and server time to finish loading.

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-rtx.txt
.\venv\Scripts\python.exe main.py -datadir C:\Dev\quake2data\Data `
    +set vid_renderer vkpt +set rtx_media C:\Dev\quake2data\q2rtx_media.pkz `
    +set timeout 600 +set cl_timeout 600 +map base1
```

Both cvars are saved in the config, so later runs need only
`env/bin/python main.py -datadir /path/to/quake2data/Data`. Without
`rtx_media` the renderer traces the stock textures. The video menu has the
renderer under "[Vulkan Path Tracer]", and its settings under "path tracer
settings". After changing `rtx_media` in the console, run `vid_restart`.

The renderer loads the pack itself, so keep `q2rtx_media.pkz` out of
`baseq2`: there the engine would mount it for the OpenGL renderers too, whose
skins don't fit Q2RTX's models.

The compiled shaders (`quake2/client/renderer/vulkan/shaders/*.spv`) are in the
repository, so playing needs no shader compiler. To change a shader, install
libshaderc (Debian and Ubuntu: `libshaderc1`) and compile it with
`env/bin/python scripts/compile_shaders.py NAME.comp` (or `--all`).

### Dedicated server

```
env/bin/python main.py -datadir /path/to/quake2data/Data +set dedicated 1 +map base1
```

Type server commands such as `status`, `serverinfo` or `map base2` into the
terminal.

### Terminal commands in the windowed game

The windowed game ignores the terminal, as the original does. Set
`Q2STDIN=1` to have it read commands from the terminal as well. Commands can
also be piped in, which is useful for scripted tests:

```
Q2STDIN=1 env/bin/python main.py -datadir /path/to/quake2data/Data +map base1
```

### Keeping the mouse and focus

A windowed game grabs the mouse (`in_grab 2` with `windowed_mouse 1`), which
is wrong for scripted runs and tests. Set `Q2PORT_NOMOUSE=1` to leave the
mouse alone and keep the pointer visible, and `Q2PORT_NOFOCUS=1` so a new
window does not take the keyboard and focus. The test runner (`tests/run_all.py`)
sets both.

### OpenGL error checking

PyOpenGL checks for an OpenGL error after every call by default. That costs
speed. Set `PYOPENGL_ERROR_CHECKING=0` to turn it off.

## Tests

- **Unit tests:** they don't need the game data. They build their own small
  map, model, image and archive files.

  ```
  env/bin/python -m pytest
  ```

  This runs the engine's tests (`tests/unit`) and `q2data`'s
  (`tests/q2data`). `scripts/test_q2data_wheel.sh` runs `q2data`'s against
  its installed wheel.

- **Engine tests:** these need the game data. They play maps, fight
  monsters, save and load, and run a dedicated server. They also compare
  collision and player movement with Yamagi's C code:

  ```
  tests/run_all.py
  tests/harness/run.sh
  ```

## Source layout

| Folder | Contents |
|---|---|
| `main.py` | starts the game (as does `python -m quake2`) |
| `quake2/engine/` | engine core: console, cvars, commands, file system, collision, player movement, messages, network channel |
| `quake2/server/` | the server: hosting games, entity updates, client connections |
| `quake2/game/` | game logic: player, weapons, items, physics, triggers, save games |
| `quake2/game/monsters/` | the monsters, their frame numbers (`*_frames.py`), and their AI and movement |
| `quake2/client/` | the client: input, prediction, effects, screen, menus, sound, downloads |
| `quake2/client/renderer/` | the renderers (`gl1`, `gl3`, and the Vulkan path tracer in `vulkan`) and their shared loaders (`files`) |
| `quake2/platform/` | the platform layer: the system, networking, the window and input events (with pyglet, in place of SDL 2), and the key codes |
| `q2data/` | the loading library: archives, maps, models, images, sounds, cinematics and demos |
| `tests/` | unit tests, engine tests, and the C comparison harnesses |
| `scripts/` | tools used while porting |
| `devdocs/` | plans and notes |

`AGENTS.md` has the coding conventions.

## License

The code is licensed under the GNU General Public License (see `gnu.txt`).
You should read the whole license, but in short: you can do anything you want
with the code, including sell your own version, but if you distribute
binaries you must make the full source code freely available.

The Quake II data files are still copyrighted and licensed under their
original terms. You cannot redistribute data from the original game, but you
can build a standalone game on this code if you make a true total conversion.
