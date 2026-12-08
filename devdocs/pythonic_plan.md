# Pythonic branch plan

The `pythonic` branch drops the rule that the port mirrors the C code. Its
structure, names and variables become ordinary, idiomatic Python. What the
player and other programs see stays the same. The branch keeps Yamagi's
features (mostly), but not Yamagi's approach.

The work is done step by step: the game stays runnable, and the tests pass,
after every step.

**Status (2026-12-05):** steps 0–9 are done, except the one item step 9 put
off: moving the engine packages under one `quake2` package (and
`python -m quake2`), which is now part of step 5 of
`devdocs/pythonic_plan2.md`, the plan for the layout. The Progress section
records what each step changed and how it was checked.

## Fixed: external interfaces

These must not change. Each one needs a test before the code behind it is
reworked.

| Interface | What has to keep working |
|---|---|
| Network | Protocol 34 with Yamagi's messages: play against Yamagi and other C clients and servers. HTTP downloads (`dlserver`, the `.filelist` quirks). |
| Game data | `baseq2` and mod directories, `pak*.pak` and `.pk3` files, every file format the game reads. |
| Map entities | Entity keys (`classname`, `target`, `spawnflags`, ...) and every spawnable class name. |
| Save games | Yamagi's save format. It stores struct layouts and callbacks by their C function names (`savegame/tables/`). These become explicit name tables, so Python names can change without breaking saves. |
| Demos | `.dm2` recording and playback. |
| Console | Cvar names, values and flags, console commands, key binds, `config.cfg`/`autoexec.cfg`, the command line (`+set`, `+map`, ...). |
| Output files | Screenshots (`scrnshot/`), `condump`, save and config paths. |
| User interface | Menus, HUD, console, and what each renderer draws. |

Free to change: module layout, names, data structures, internal APIs, the
renderer and game interfaces between modules, and anything else inside the
process.

## Style

- **PEP 8:** spaces, snake_case functions and variables, CapWords classes,
  `UPPER_CASE` constants. A formatter and linter (ruff) are set up in step 0.
- **PEP 20 (The Zen of Python):** the guide for choices the other rules don't
  settle: explicit, simple, flat and readable code, no silent errors, no
  guessing at Quake II's behaviour, one obvious way to do a job. Practicality
  beats purity: the fixed interfaces, a working game and the timedemo come
  first. `AGENTS.md` says how each applies here.
- **Python 3.12 or later:** type hints throughout, checked by pyright or mypy
  on the new code.
- **Data:** `@dataclass(slots=True)` and `Enum`/`IntEnum`/`IntFlag` for data;
  numpy arrays for geometry and pixels; plain classes for objects with
  behaviour.
- **No global state where it can be avoided:** state belongs to objects that
  are passed in or reached through one context object (see Architecture).
  Module-level constants are fine.
- **No C leftovers:** no C type comments, no pasted C, no `Q2PORT` markers in
  reworked code. A comment says why, not which C line this was.
- **Repetitive code:** fold it into tables, helpers or loops. Examples are the
  duplicated gl1/gl3 loaders, the frame tables of the monster files, and the
  hand-written `MSG_Read*`/`MSG_Write*` pairs.
- **Errors:** engine errors stay engine errors (`Com_Error` becomes
  exceptions with clear types, e.g. `DropError` and `FatalError`, caught at the
  frame loop as `abortframe` is today). The loading library raises its own
  exceptions and never prints.

`AGENTS.md` is rewritten for these rules in step 0. The C-port rules move to
a short historical note.

## Architecture

### `q2data`: the loading library (self-contained)

A package at the repository root. It reads Quake II data and returns plain
Python objects, and it can be used outside the engine (tools, notebooks,
viewers, converters).

- **Dependencies:** only numpy and Pillow. No pyglet, OpenGL, engine imports,
  cvars, console output or global state.
- **Input:** bytes, paths, or a `FileSystem` object; never the engine's
  filesystem directly.
- **Contents:**
  - `filesystem`: search paths, `.pak` and `.pk3` archives, and mod
    directories, as a `FileSystem` object with `open`, `read`, `exists` and
    `list`. It replaces the lookup half of `common/filesystem.py`.
  - `bsp`: one BSP loader giving every lump (planes, nodes, leafs, brushes,
    faces, texinfo, visibility, lighting, areas, models, entity string) as
    dataclasses with numpy arrays. It replaces the three loaders today: in
    `common/collision.py`, `gl1_model.py` and `gl3_model.py`.
  - `entities`: parsing the entity string.
  - `md2`, `sp2`: alias and sprite models.
  - `images`: PCX, WAL, TGA, PNG and JPG, palettes (`colormap.pcx`), and the
    quit-screen fix.
  - `sound`: WAV headers and samples, and OGG via the existing decoder.
  - `cinematic`: `.cin` files (the Huffman decoder from `cl_cin.py`).
  - `demo`: reading `.dm2` blocks.
- **Writers:** small builders for test fixtures (see Testing). They write
  BSP, MD2, PCX, WAL, PAK and WAV from Python objects.

The engine adds what only the engine needs on top of `q2data`: collision
trees, GPU buffers, texture caches, and sound buffers.

### The engine

The existing packages (`common`, `server`, `client`, `game`, `backends`) stay
where they are while they are reworked, so each step is a small diff. Step 9
left them at the repository root for now: moving them under one `quake2`
package waits until the game is to be installed.

- **Context objects instead of module globals:**
  - an `Engine`, holding the cvars, commands, console, `FileSystem`, timers,
    and the server and client;
  - `Server` and `Client` objects, holding today's `sv`/`svs` and
    `cl`/`cls`;
  - each `Renderer` as an object (see below).

  A few process-wide singletons can stay where they are truly global, such
  as the SDL/pyglet window system. Each such case is named in the code.
- **Renderers:**
  - a `Renderer` protocol replaces the `re`/`ri` function tables;
  - `gl1` and `gl3` are classes implementing it;
  - code both share moves to a common base: model and image management,
    lightmap building, sky, culling, and the 2D draw logic.
- **Game:**
  - The game talks to the server through a `GameImports`/`GameExports`
    pair of objects, not module globals.
  - The monster files become data: frame tables, and moves as dataclasses.
    Behaviour must stay identical; see Testing.
- **Messages:**
  - One table-driven description of entity and player-state deltas, used
    by both reading and writing. It replaces the hand-written pairs.
  - What goes over the wire stays byte for byte the same.

## Testing

There are three tiers. Only the first runs everywhere.

1. **Unit tests (`pytest`, in `tests/unit/`):**
   - **No proprietary data:** they never use `quake2data` or any id file.
     They make their own fixtures in code with the `q2data` writers: a
     tiny two-room BSP, a cube MD2, a 4×4 PCX/WAL, a PAK with a few files,
     and a short WAV.
   - **Round trips:** where a writer exists, test load → save → load.
   - **No window or GL:** renderer tests cover only the logic without GL,
     such as lightmap building and culling.
   - **Engine pieces too:** message reading and writing (encode/decode
     round trips, known byte strings for the protocol), netchan sequencing,
     cvars and commands, `pmove` and collision against the fixture BSP,
     save-game field tables.
   - **Setup:** pytest is a development dependency (`requirements-dev.txt`;
     run with `env/bin/python -m pytest`).
2. **Engine integration tests (`tests/run_all.py`, existing):**
   - **Data:** they use the real game data, and are skipped when
     `quake2data` is missing.
   - **Coverage:** they check whole-game behaviour (maps, monsters,
     save/load, demos, menus, renderer restart, a dedicated server).
3. **C reference harnesses (`tests/harness/`, existing):**
   - **The oracle:** collision and player movement are compared with
     Yamagi's C, line for line.
   - **When they run:** while collision and `pmove` are reworked. They
     also need the game data.

**Gates for each step:** unit tests pass; the integration tests and
harnesses pass when the data is available; `timedemo` is no slower. Each
interface in the table above gets an integration or unit test before the
code behind it changes, e.g. a protocol capture test, and loading a save
made before the step.

## Steps

Each step ends with the game running and the gates passing.

0. **Groundwork**
   - Rewrite `AGENTS.md` for this branch.
   - Add `pyproject.toml` (pytest and ruff settings) and `tests/unit/`.
   - Remove id leftovers, each file confirmed first: `ref_gl/`,
     `ref_soft/`, `qcommon/`, `linux/`, the DLLs and `quake2.exe`, and
     scratch files in the root.
   - Drop the unused `linux.cd_linux` imports.
1. **`q2data` formats**
   - Write the package (filesystem, BSP, entities, MD2, SP2, images,
     sound, cinematic, demo) with writers and unit tests.
   - The engine doesn't use it yet. Test it against the current loaders on
     the real data, where that's available, so both give the same results.
2. **Engine on `q2data`**, one consumer at a time:
   - the filesystem;
   - collision (`CM_LoadMap`);
   - gl3's models;
   - gl1's models;
   - images and skins;
   - sound files;
   - cinematics.

   After this step the three BSP loaders are one, and `common/header/files.py`
   is gone.
3. **Common core**
   - Cvars, commands, the command buffer, the console and the frame loop
     go into the `Engine` object.
   - Errors become exceptions.
   - Table-driven messages; netchan.
4. **Renderers**
   - The `Renderer` protocol, and the gl1 and gl3 classes with a shared
     base.
   - Vid and the window layer.
5. **Sound**
   - OpenAL and OGG as objects. Channels and the playsound lists become
     plain data.
6. **Server**
   - A `Server` object; connectionless commands as a dispatch table;
     entity snapshots.
7. **Client**
   - A `Client` object; parsing, prediction, effects, screen, menus,
     input and downloads.
8. **Game**
   - The `GameImports`/`GameExports` objects.
   - Player and weapons; then items, triggers and targets; then the
     monsters (data-driven); then save games (with the name tables).
9. **Final layout and packaging**
   - Settle the package layout and entry points (`python -m quake2`).
   - Make `q2data` installable on its own (done: `pip install .`).
   - Clean up the docs.

Steps 1–2 come first because they deliver the reusable loading library and
remove the most duplication. Steps 3–8 can overlap, but each step's changes
should land together.

## Progress

- [x] **0. Groundwork:**
    - `AGENTS.md` and `readme.md` are rewritten for this branch.
    - `pyproject.toml` has the pytest and ruff settings; ruff skips code
      not yet reworked.
    - pytest and ruff are in `requirements-dev.txt`, and `tests/unit/`
      exists.
    - `tests/run_all.py` runs pytest and skips the game tests without the
      game data; `tests/harness/run.sh` skips without it too.
    - The unused `linux.cd_linux` imports are gone.
    - **id leftovers deleted:**
      - tracked: `ref_soft/`, `linux/`, `qcommon/`, `null/`, `ctf/`,
        `test.py`, id's release notes and `joystick.txt`;
      - untracked: id's binaries, build output and scratch files.
    - `gl.md` is now `devdocs/gl3_notes.md`.
- [x] **1. `q2data` formats:**
  - **Modules:** `q2data/` has `pak` (PAK, and zip-based PK3/PK2/PKZ/ZIP),
    `filesystem` (Yamagi's search order and protected paks), `bsp` (every
    lump as numpy records, `Visibility` decompression, a writer),
    `entities`, `md2`, `sp2`, `images`, `wav`, `cinematic` and `demo`.
    - `images` reads every PCX variant Yamagi reads, plus WAL, M8, M32,
      and TGA/PNG/JPG/BMP through Pillow.
    - `cinematic` has the table-driven Huffman decoder, and an encoder for
      tests.
  - **Unit tests:** 71 tests in `tests/unit/`, run in under 2 seconds. The
    fixtures are built in code: `tests/unit/builders.py` makes a closed
    box-room BSP (tree, brushes, faces, visibility), a cube MD2, patterned
    images and sounds.
  - **Checked against the real data** (not in the repository tests):
    - every one of the 3,285 game files of each type loads;
    - every PCX gives the same pixels and palette as the engine's decoder;
    - every WAV header matches the engine's `GetWavinfo`;
    - every frame of `idlog.cin` and `end.cin` matches the engine's
      Huffman decoder.
- [x] **2. Engine on `q2data`:** every file format is now parsed by
  `q2data`, and id's `common/header/files.py` is deleted.
  - **What switched:**
    - **Cinematics:** `cl_cin.py` uses `HuffmanTables`; the
      hand-written tree code is gone.
    - **Sound:** `wave.py` is a small adapter over `q2data.wav`.
    - **Images:**
      - `files/pcx.py`, `wal.py` and `stb.py` use `q2data.images` (PCX,
        WAL, M8, M32, TGA/PNG/JPG);
      - the client's second PCX decoder (`cl_image.py`) is gone.
    - **Models:** `files/models.py` parses MD2 and SP2 with `q2data`. The
      engine's model containers (`dmdl_t`, `dsprite_t`, ...) now live
      there, without file parsing.
    - **Maps:** collision (`CM_LoadMap`) and both renderers'
      `Mod_LoadBrushModel` read the header and every lump through
      `q2data.bsp`. The renderers' loaders get their records from
      `files/models.lump_rows`, which keeps the C field names until the
      renderer step renames them. Visibility is a `q2data.bsp.Visibility`.
    - **Packs:** `common/filesystem.py` reads PAK and PK3 archives through
      `q2data.pak`. The engine's search path, handles and listings stay
      for step 3.
    - **Downloads:** `cl_download.py` reads MD2 headers with
      `q2data.md2.read_header`.
  - **Checked:**
    - **Screenshots:** gl1 and gl3 frames are pixel-identical to the code
      before step 2, on base1, base2 and bunk1. This used fixed frame
      times (`fixedtime`) and a frozen camera; the gl3 driver is a gl3
      copy of `tests/_refshot.py`.
    - **Collision:** the full collision state of all 39 maps is
      identical.
    - **Models:** every MD2 and SP2 loads to identical engine structures.
    - **Tests:** the harnesses and the test suite pass.
    - **Speed:** `timedemo` is unchanged (about 42 fps on both, under
      load), and loading the collision data for all maps is about 12%
      faster.
  - **Small behaviour changes:**
    - **PCX:** reads follow Yamagi, without id's 640×480 limit.
      True-colour PCX files are still refused where the renderers expect
      8-bit images.
    - **Damaged WAV:** if one can't be read, the sound isn't loaded,
      instead of half its header being used.
    - **Pack members:** opening one reads it whole into memory, so a
      read can't run past its end.
    - **PK3:** directory entries are no longer counted as files.
    - **Downloads:** a truncated MD2 is skipped when checking skins to
      download, instead of having names read from past its end.
- [x] **3. Common core:**
  - **Done, table-driven messages:** new PEP 8 modules
    `common/entity_delta.py`, `player_delta.py` and `usercmd_delta.py`.
    - **What they replace:** each has one table of fields (bits, wire
      encodings, scales) that drives the bit computation, sizing, writing
      and reading. They replace the hand-written pairs:
      - `DeltaEntityBits`, `MSG_DeltaEntity_Size`, `MSG_WriteDeltaEntity`
        / `CL_ParseEntityBits`, `CL_ParseDelta`;
      - `SV_WritePlayerstateToClient` / `CL_ParsePlayerstate` (now thin
        callers);
      - `MSG_WriteDeltaUsercmd` / `MSG_ReadDeltaUsercmd`.
    - **Checked against the old code** on random states (20,000 entity,
      5,000 player state and 5,000 user command cases, including
      truncated messages): identical update bits, sizes, bytes, decoded
      states and read positions.
    - **Unit tests:** 26 new ones; the screenshots stay pixel-identical,
      the demo plays, and a client plays on a dedicated server over UDP.
  - **Done, cvars:** `common/cvars.py` has `CvarRegistry`.
    - **Behaviour:** it holds every cvar with Yamagi's rules: renamed old
      names, info validation, write protection, latching, `game` as "" for
      the base game, and the `set`/`cvarlist`/`inc`/`dec`/`reset`/
      `resetall`/`toggle` commands, which take their arguments as a list.
    - **Dependencies:** it reaches the engine only through injected
      callbacks (print, server running, game changed). So 34 unit tests
      cover it without the engine.
    - **Old functions:** `common/cvar.py` is now a thin layer: the old
      `Cvar_*` functions call the engine's one registry
      (`cvar.registry`), until the ~500 call sites move to it.
    - **Checked:**
      - `config.cfg` written after start-up, a `set ... a` and an old
        name (`gl_mode`) is identical to the code before (239 lines);
      - the test suite passes.
    - **When comparing such runs:** the engine adds the directory of
      `main.py` to its search path. Run with the same `main.py`
      location, or the repository's untracked `baseq2/` (with its own
      `config.cfg`) changes the results.
  - **Done, commands:** `common/commands.py` has `CommandSystem`, following
    Yamagi's `cmdparser.c`.
    - **What it covers:** the command buffer, splitting at newlines and
      unquoted semicolons, tokenising with `$cvar` expansion, aliases
      (with the loop guard), dispatch (command, alias, cvar, else the
      server), `wait`, `exec`, `vstr`, `echo`, `cmdlist`, and completion.
    - **The old functions:** `common/cmdparser.py` is a thin layer like
      `cvar.py`. It also keeps the command-line handling (`+set`, `+map`)
      and map name completion.
    - **Taken from Yamagi:**
      - the 32 KB buffer (the port had 8 KB);
      - new aliases listed first;
      - whitespace in tokens is any character up to space.
    - **Fix:** script files are decoded as Latin-1, as the C treats them as
      bytes; the port raised an error on any non-ASCII byte.
    - **Checked:** 21 unit tests; `config.cfg` (with an alias run and a
      bind) is identical to the code before; the test suite passes.
  - **Done, the engine object:** `common/engine.py` has `Engine`.
    - **What it is:** it builds the cvars and the commands and wires them
      to each other, with an `EngineHooks` for the parts not yet reworked.
    - **For now:** `engine.engine` is the process's one engine, which
      `cvar.registry` and `cmdparser.commands` point at.
    - **Unit tests:** they make their own engines.
  - **Done, the network channel:** `common/net_channel.py` has
    `NetChannel`.
    - **What it is:** the C's `netchan_t` as a class. It holds the
      sequencing state, and its `build_packet` and `accept` are pure
      packet logic.
    - **What stays in `netchan.py`:** `Netchan_Setup`/`Transmit`/`Process`
      are thin layers that add the sending, the clock and the
      `showpackets`/`showdrop` output. The client and server state create
      a `NetChannel`, and `netchan_t` is gone from
      `common/header/common.py`.
    - **Checked against the old functions:** 300 runs of random traffic
      over a channel pair (reliable and unreliable data, overflowing
      payloads, lost, repeated and reordered packets) gave identical
      packets, read positions and channel state.
    - **Unit tests:** 8 new ones.
    - **Played against the C (Yamagi 8.30) build:** a Python client on
      `q2ded` (entered the game; `kill` came back as "Player killed
      himself."), and the C client on a Python dedicated server (entered
      the game).
  - **Done, errors:** `common/errors.py` has `DropError` (`ERR_DROP`) and
    `DisconnectError` (`ERR_DISCONNECT`), which carry the message.
    - `Com_Error` raises them after its clean-up, in place of the C's
      longjmp; the frame loop and the network safety nets catch them.
    - `abortframe` is gone. Fatal errors still end the process through
      `Sys_Error`, as in the C.
  - **Done, the file system's search order:**
    `q2data.filesystem.game_directory_archives` is the one place that
    knows the order of a game directory's archives (numbered paks first,
    then the others as the directory lists them).
    - Both `q2data`'s `FileSystem` and the engine's
      `FS_AddDirToSearchPath` use it. The engine's pack-type table comes
      from `q2data`'s `PACK_TYPES`.
    - **Checked:** on a scratch game directory with numbered and other
      PAK, PK3 and ZIP files (and a directory named `sub.pak`), the
      engine's search list and lookups are identical to the code before.
  - **Done, the frame timing:** `common/frame_timing.py`.
    - **What it has:** `target_rates` (the render and packet frame rates
      from vsync and the caps) and `FrameClock` (the four deltas, and
      each iteration's packet/render decision). The `Engine` owns the
      clock.
    - **Tests:** 14 unit tests.
    - **What `Qcommon_Frame` keeps:** the cvar clamping, the console
      input and the calls into the server and client.
  - **Checked for the whole step:**
    - **Speed:** `timedemo` is unchanged against the code before step 3
      (42.2–42.4 fps against 41.8–42.3, with the monitor on).
    - **Screenshots:** gl1 and gl3 are pixel-identical (one gl1 base2
      run differed once and not again in two repeats).
    - **Tests:** the test suite and the harnesses pass.
  - **Moved to later steps:**
    - **The console:** `cl_console`, the client's console, moves with the
      client (step 7).
    - **Callers taking the engine directly:** as each part becomes an
      object (renderers, sound, server, client, game, steps 4–8), its
      callers move from the old `Cvar_*`/`Cmd_*`/`Netchan_*` functions to
      the engine's subsystems. Until then those functions are thin
      layers over `engine.engine`.
    - **The rest of the engine file system** (handles, raw paths, links,
      listings) moves to `q2data.filesystem` with the client and server
      steps, which use it.
- [x] **4. Renderers:**
  - **Where sharing pays off:** gl1's and gl3's files were compared line by
    line. Only the model loaders were mostly alike (72%); the others share
    40% or less (warp 40%, light 35%, mesh 31%, image 28%, surf 26%, main
    14%).
  - **Done, the shared model cache:** `client/refresh/model_cache.py` has
    `ModelCache`.
    - **What it covers:** the model slots (slot 0 the world), MD2/SP2/BSP
      loading into the renderer's model structures, the brush lumps
      (faces, leafs, marksurfaces, submodels, surface extents),
      registration (`begin_registration`, `register`, `end_registration`),
      the cluster PVS and `modellist`.
    - **What each renderer supplies:** a `ModelHooks` with its model header
      module and its image, warp and lightmap functions.
    - **What's left in the renderers:** `gl1_model.py` and `gl3_model.py`
      went from about 700 lines each to a hooks object and the function
      names the renderers call. The registration counter is on the cache
      (`gl1_model.cache.registration_sequence`).
    - **Checked:**
      - gl1 and gl3 frames are pixel-identical on base1, base2 and bunk1;
      - a level change and `modellist` give the same output in both
        renderers;
      - the renderer tests (restart, menus, extensions off, save/load)
        pass;
      - 4 unit tests load the box-room fixture through the cache with
        stand-in hooks.
  - **Done, the renderer interface:** `client/refresh/renderer.py` has
    `Renderer`.
    - **What it is:** a typed, frozen dataclass of a renderer's entry
      points, with PEP 8 names (`init`, `render_frame`, `draw_pic_scaled`,
      ...). It replaces both `refexport_t` tables, id's and Yamagi's.
    - **How it's used:** each renderer's `GetRefAPI` returns one; `vid.py`
      and `glimp_sdl2.py` call its methods, and `vid.re` is `None` when no
      renderer is loaded.
    - **Removed:** the id-era entries the client no longer used
      (`RegisterPic`, `AppActivate`, `DrawChar`/`DrawPic` and the console's
      unscaled `DrawString`), gl3's `RI_Init(hinstance, wndproc)` shim, and
      the "renderer may lack this" checks.
    - **Checked:**
      - gl1 and gl3 are pixel-identical;
      - switching renderers at run time (gl1 → gl3 → gl1) works;
      - the renderer tests pass;
      - a unit test checks both renderers provide every entry point.
  - **Evaluated, not done:**
    - **The renderers' internals as classes:** the two renderers (about
      10,000 lines) keep their module-level state for now; the client only
      sees the `Renderer`.
    - **Sharing the sky clipping and light point code:** the two
      renderers' versions are the same algorithm (65–76% alike) but differ
      in float detail. gl3 sums with numpy, gl1 one vertex at a time in
      float32. Sharing one would change the other's output, for about 100
      lines saved.
- [x] **5. Sound:**
  - **Done, the sound backend:** `client/sound/backend.py` has
    `SoundBackend`.
    - **What it is:** a `Protocol` of a backend's entry points
      (upload/delete a sound, start/stop channels, a playsound's start
      time, raw samples, underwater/overwater, update, info, shutdown).
    - **What it replaces:** every OpenAL/SDL branch in `sound.py`, which is
      now a call on `backend` (None when the sound system isn't running).
      `pmove`'s underwater switch calls it too.
    - **Removed:** the `sdl.py` stub, which only ever failed to start, and
      `ogg.py`'s dead SDL branch. Without OpenAL there is still no sound,
      with the same message.
    - **Checked:** the music test (with audio), cinematics, `snd_restart`,
      `soundinfo`, `play`, and `s_openal 0`.
  - **Done, the music player:** `client/sound/music.py` has `MusicPlayer`.
    - **What it covers:** Yamagi's `ogg.c` as an object: the track lookup
      (`music/02.ogg`, GOG's `TrackXX.ogg`, the ReRelease's
      `trackXX.ogg`), the map's CD track, shuffle, pause with the game,
      save and recover over a sound restart, and the `ogg` command.
      `load_as_wav` decodes `.ogg` sounds.
    - **Layers kept:** `ogg.py` is a thin layer of the old `OGG_*`
      functions over one player. The music test reads the player's
      attributes.
  - **Fixed, a real bug found by the music test:** `pyglet.media.load`
    creates pyglet's OpenAL audio driver on first use, and that driver
    made its own OpenAL context current. The game's later OpenAL calls
    then went to a context without its sources and buffers, so music and
    sounds could stop.
    - **Fix:** `header/stb_vorbis.py` sets pyglet's silent audio driver;
      pyglet only decodes here.
    - **Effect:** the music test went from flaky (3 of 5 with the old
      code) to passing every time. Music now keeps playing across
      `snd_restart`.
  - **Done, OpenAL as an object:** `client/sound/openal.py` has
    `OpenALBackend` (1,400 lines down to 770).
    - **What it holds:** the sources (one per channel, and the stream's),
      the buffer count, the EFX filters and reverb effect, and the stream
      state, as attributes instead of module globals. `start()` opens
      OpenAL and returns None, with Yamagi's messages, when it can't.
    - **Tables:** the 113 reverb presets are one list of (name, preset);
      the automatic reverb's distance bands are a table.
    - **Users:** the music player reads `backend.active_buffers`; the music
      test reads `backend.stream_source`.
    - **Checked:** the music test, cinematics, the integration tests, and a
      run of base1 with automatic and fixed reverb, occlusion, doppler, an
      unknown preset, `snd_restart` and `soundinfo`.
  - **PyPI OpenAL binding:** require `openal-py>=0.1.0,<0.2`, using its
    bundled OpenAL Soft with system-library fallback. Sound effects use the
    `AudioEngine`/`Sound`/`Voice` facade, with a voice-creation hook for Quake's
    attenuation and EFX routes. Music and cinematics keep their queued PCM timing
    through public `Source`/`Buffer` objects. The `_core` adapters and
    `client/sound/qal.py` are removed; channels and caches retain voices/sounds.
    Exceptions replace error polling. Shutdown stops voices before closing
    effects, sounds, the context and device.
    Unit tests use generated PCM and the null driver to check streaming,
    underruns, filters, restart, device recovery and initialization failures.
    - **Checked:** unit tests, focused lint/type/static checks, the game tests,
      the C harnesses, and the music test (including `snd_restart`). The full
      static scan still fails on missing imports in the untracked
      `py-modern-opengl/` experiments. A 500-frame `demo1.dm2` timedemo sample
      with sound on the null driver gave 58.5 fps before and 60.0 fps after.
  - **Not done:** the channels and playsounds stay module lists in
    `sound.py` (already plain classes); they move with the client's
    context object in step 7.
- [x] **6. Server:**
  - **Done, connectionless packets as a dispatch table:**
    `server/sv_conless.py`.
    - **What it is:** the packet's arguments go in a `Request` (with
      `reply()`), and `COMMANDS` maps `ping`, `ack`, `status`, `info`,
      `getchallenge`, `connect` and `rcon` to their handlers.
    - **Pure parts:** the challenge table (`issue_challenge`,
      `check_challenge`), the `info` line and the rcon command are small
      functions, with 12 unit tests.
    - **Taken from Yamagi:**
      - the `info` reply right-aligns its fields, as the C's
        `%16s %8s %2i/%2i` (the port left-aligned them);
      - number arguments parse as `strtol` (a bad one is 0, not `None`);
      - the rcon command is cut at 1023 characters, the userinfo at the
        info string size.
    - **Checked:** a dedicated server answered every command over UDP
      (`%` in an rcon command included).
  - **Done, entity snapshots:** `server/sv_entities.py`.
    - **What it has:** `build_client_frame` (the visible entities, with
      `_sendable` and `_visible` as the tests), `write_frame_to_client`,
      and `write_packet_entities`, the delta merge of two lists of
      entity states, with 6 unit tests. `fat_pvs` ORs the clusters' PVS
      with numpy.
    - **Checked against the old code:** both ran on every client frame of
      base1, base2 and bunk1 (1,196 frames): identical entity lists, area
      bits and messages.
    - **Fixed, a crash:** `serverrecord` crashed the server on its first
      frame (`LittleLong` of an int). The recording now works. Playing it
      back still refuses it ("msglen > MAX_MSGLEN": its first chunk is
      5,774 bytes), as Yamagi does: server demos are for merging.
  - **Done, the server object:** `server/context.py` has `Server`.
    - **What it holds:** the level (`level`, the C's `sv`), the state
      across levels (`persistent`, `svs`), and the client being handled
      (`client` and its edict `player`, the C's `sv_client` and
      `sv_player`, now gone).
    - **For now:** `sv_init.server` is the process's one server;
      `sv_init.sv` and `sv_init.svs` are its `level` and `persistent`, for
      the 230 uses of the C names.
    - **Client slots:** each client knows its slot, so finding its edict
      no longer searches the client list.
    - **Checked:** a client on a dedicated server, with `status`,
      `dumpuser` and `kick` over rcon.
  - **Done, what the server sends:** `server/sv_send.py` in PEP 8
    (`client_printf`, `broadcast_printf`, `broadcast_command`,
    `multicast`, `start_sound`, `send_client_messages`,
    `send_prep_client_messages`).
    - **Tables:** the multicast kinds are one table of (reliable, mask).
    - **Checked against the old code:** both ran on every sound and
      multicast of base1 and base2 with every weapon firing (247 sounds,
      738 multicasts): identical buffers for every client, the multicast
      and the server demo.
    - **Also checked:** chat, a suicide, `kick` and the prints on a
      dedicated server with a client.
  - **Done, what clients send:** `server/sv_user.py` in PEP 8.
    - **What it has:** `execute_client_message` (user info, moves,
      string commands) with `_read_move` (the checksum and the replay of
      dropped moves), and `USER_COMMANDS`, a table of the sign-on, download
      and other client commands; each handler takes the client.
      `download_allowed` holds zoid's download rules.
    - **Checked:** the test suite (sign-on, save/load, a dedicated server),
      and a map downloaded over UDP from a dedicated server: identical to
      the server's, and the client entered the game on it.
  - **Done, the operator commands:** `server/sv_cmd.py` in PEP 8, with
    the commands as one table; `find_client` and `status_line` are pure.
    - **Fixed, two crashes:** `kick` and `dumpuser` crashed the server on
      a slot like `1abc` (`int()`; the C's strtol reads 1) and on an empty
      name (`s[0]`).
    - **Fixed, `setmaster`:** after a bad address the C parses the next
      ones into the wrong slot (`master_adr[i]`, not `[slot]`). It also
      crashed with any address (`NET_StringToAdr` called with two
      arguments; it takes one and returns the address).
    - **Fixed, bad host names:** a name like `bad..host` crashed the game
      (`UnicodeError` from Python's IDNA encoding, not caught in
      `NET_StringToSockaddr`); `connect`, `rcon_address` and `setmaster`
      reach it.
    - **Kept:** the server demo's multicast buffer stays 64 KB; the C's
      `MAX_MSGLEN` one overflows (a fatal error) on a busy frame.
    - **Checked:** each command on a dedicated server (with odd
      arguments), `status`/`dumpuser`/`kick`/console `say` with a client,
      and `gamemap` to `BASE2` and back (saved as `base2.sav`).
  - **Done, the server frame:** `server/sv_main.py` in PEP 8.
    - **What it has:** the engine's entry points (`SV_Init`, `SV_Frame`,
      `SV_Shutdown`, kept under their C names), and `drop_client`,
      `accept_client`, `userinfo_changed`, `status_string` and
      `optimizations`.
    - **The cvars:** the server's 21 cvars are a `ServerCvars` on the
      `Server` (`server.cvars`, made by `SV_Init`); `server.maxclients`
      is the slot count, and `server.masters` the master addresses. The
      module globals are gone, here and in their users (the client's
      download code and the collision code's entity files too).
    - `context.server` is the one server, so `sv_init` (where `server` is
      also a map name) can reach it.
    - **Checked:** the test suite (`walk_test` and `fire_test` time out
      now and then under the machine's load, and pass when run again).
  - **Done, entities in the world:** `server/sv_world.py` in PEP 8.
    - **What it has:** the area tree as `AreaNode`s, each with plain lists
      of its triggers and solids (the C's linked lists, kept in the same
      order); `link_edict`, `unlink_edict`, `find_area_edicts` (and the
      game's `area_edicts`), `trace` and `point_contents`.
    - **An entity's link:** `ent.area.prev` is the list it is in, which
      also keeps the game's "is it linked" test working.
    - **Fixed, a latent bug:** the test for not linking the world compared
      the entity with the whole edict list (never true). The world is never
      linked on the maps tried, so nothing changed.
    - **Checked against the old code:** both kept their own area trees
      side by side on base1 and base2 with every weapon firing (about
      80,000 traces, contents and area queries, and 21,000 links per
      map): no differences. The new code is a little faster (traces
      4.2 s against 4.6 s, contents 0.67 s against 0.79 s).
    - **Unit tests:** 5 new ones on the area tree.
  - **Done, the server's side of the game interface:** `server/sv_game.py`
    in PEP 8.
    - **What it has:** `init_game` and `shutdown_game`, and the functions
      behind the game's `gi` table (`unicast`, `cprintf`, `configstring`,
      `setmodel`, `in_pvs`/`in_phs`, ...). The table is built from one
      mapping of `gi` names; its field names stay as they are, as the
      game's interface, until step 8. The nine `gi.Write*` functions are
      one helper.
    - **The game's exports:** the C's `ge` is now `server.game`.
    - **Checked:** the test suite.
  - **Done, save games (the server's half):** `server/sv_save.py` in PEP 8.
    - **What it has:** `wipe_savegame`, `copy_savegame`, the level and
      server files (`write_level_file`, `read_level_file`,
      `write_server_file`, `read_server_file`), `save_comment`, the
      configstrings block (`configstrings_blob`, `parse_configstrings`),
      and the `save`/`load` commands.
    - **Fixed, the save comment's month:** it was one too high (November
      showed as 12): the port added 1 to Python's month, as the C does to
      its 0-based `tm_mon`.
    - **Changed on purpose:** a save name with `..`, `/` or `\` is refused.
      Yamagi only prints "Bad savedir." and goes on with it, so a name
      could reach outside the save directory.
    - **Fixed, copying a save:** a missing file is skipped, as the C's
      failed `fopen` (the port raised an error).
    - **Checked:** a save made by the code before loads with this code and
      the other way round; the two codes' saves of the same level are
      identical but for the comment's date; the test suite; 5 unit tests.
  - **Done, starting games and maps:** `server/sv_init.py` in PEP 8.
    - **What it has:** `start_map` (the `map` syntax: `+next`,
      `$spawnpoint`, the `*` unit flag, and a table of the cinematic, demo
      and picture extensions), `new_game` (the game mode, the client
      slots, the network, the game), `spawn_server`, `choose_gamemode`,
      the configstring index functions and the baselines.
    - **Checked:** the test suite, new games (the intro cinematic) twice
      in a row, and the save tests above.
    - **When tests time out:** `walk_test` and `fire_test` sometimes stop
      partway under the machine's load (about 14 here); the code before
      this step stops the same way, and both pass when run again.
  - **Every server module is now PEP 8.** Left for later steps: the
    other modules still reach the server's state as `sv_init.sv` and
    `sv_init.svs` (about 230 uses; the C names for `server.level` and
    `server.persistent`). Passing the `Server` in instead belongs with the
    game interface (step 8), which is how the game reaches the server.
- [x] **7. Client:**
  - Ogg decoding now uses SoundFile (libsndfile), keeping the decoder adapter
    and OpenAL streaming interface. Generated audio tests cover block reads,
    seeking, EOF, mono/stereo, invalid input and file ownership. The music
    smoke test generates its sample with SoundFile instead of FFmpeg.
  - The platform main loop now shuts the client and engine down in `finally`,
    including on interrupts and test exits. The music smoke test unwinds on
    the frame thread instead of forcing process termination with native audio
    resources still open. Tests cover shutdown order and queued music cleanup.
  - **Done, the connection to a server:** `client/cl_network.py` in PEP 8.
    - **What it has:** connecting (`check_for_resend`, the challenge and
      connect packets), `disconnect` and `drop`, `forward_to_server`,
      `ping_servers`, `read_packets`, and two tables: `CONNECTIONLESS`
      (client_connect, info, cmd, print, ping, challenge, echo) and the
      console `COMMANDS` (`cmd`, `connect`, `reconnect`, `rcon`,
      `packet`, ...), which `cl_main` adds.
    - **Fixed:** the connect packet, rcon and echo encoded their text as
      ASCII, so a name or password with a character like `é` raised an
      error; they are Latin-1 now, as the C's bytes (`yquake2` has this
      already). An out-of-band print turns a character outside Latin-1
      into `?` instead of raising.
    - **Checked:** a client named `José` joined a dedicated server, sent
      `rcon status` and `packet ... "info 34"`, and reconnected when the
      server changed map; the test suite; 2 unit tests.
  - **Done, reading the server's messages:** `client/cl_parse.py` in PEP 8.
    - **What it has:** `parse_server_message` with `SERVER_COMMANDS`, a
      table of the `svc_*` commands; `parse_frame` (the delta source,
      the player state and the entities), `parse_packet_entities` (with
      an `_OldEntities` walker for the frame the delta is from),
      `delta_entity`, `parse_server_data`, `parse_configstring`,
      `load_clientinfo` and `parse_start_sound`.
    - **Removed:** `S_RegisterSexedModel`, which nothing called (and
      which still used the renderer's old function table).
    - **Checked against the old code:** `demo1.dm2` played with
      `timedemo`, logging the client's state after every message (the
      frame, the player state, every entity's current and previous state,
      the configstrings, and every sound started): identical over all 697
      messages and 375 sounds, and the log repeats exactly between runs.
      Two clients with different models in a deathmatch saw each other.
  - **Done, movement prediction:** `client/cl_prediction.py` in PEP 8.
    - **What it has:** `predict_movement`, `check_prediction_error`, and
      pmove's `trace` and `point_contents` against the world and the
      frame's entities (`trace` is also the 3D crosshair's); the pure
      parts `entity_bbox` (the box packed in `solid`), `prediction_error`
      and `is_stair_step`.
    - **A trace is returned**, not copied into the caller's trace field
      by field (the C's `*tr = trace`).
    - **Checked against the old code:** both ran side by side on the same
      state every frame on base1 and base2, walking at random (about
      2,450 predicted frames, 790 error checks, and 19,700 each of traces
      and point contents, 4,750 of them hitting entities): no
      differences. `timedemo` is unchanged (about 38 fps on both); the
      test suite and harnesses pass; 4 unit tests.
  - **Done, particles and lights:** `client/cl_particles.py` and
    `client/cl_lights.py` in PEP 8 (the first part of the effects).
    - **Particles:** a `Particle` dataclass and `ParticleSystem`, the
      fixed pool (`particles`): `new()` takes a free particle or gives
      None, `full()`, `clear()`, and `add_to_view(time)`, which frees the
      faded ones. The four puffs (`particle_effect`, `particle_effect2`,
      `particle_effect3`, `generic_particle_effect`) are one helper with
      their differences as arguments.
    - **Lights:** `LightStyles` (`light_styles`: `set`, `run`,
      `add_to_view`, and `style_brightness` for a style's string) and
      `DynamicLights` (`dynamic_lights`: `alloc`, `run`, `add_to_view`)
      with `DynamicLight` dataclasses. Times are passed in, not read
      from `cl`.
    - **Callers:** `cl_effects`, `cl_tempentities`, `cl_entities`,
      `cl_main` and `cl_parse`; the 40 particle allocations in
      `cl_effects` use `particles.new()`. The header's `cparticle_t`,
      `cdlight_t` and the unused `CL_NewDlight` are gone.
    - **Until the `Client` object:** `particles`, `light_styles` and
      `dynamic_lights` are module instances, as `context.server` is.
    - **Checked against the old code:** `demo1.dm2` with `timedemo`,
      hashing every particle, light and light style handed to the view
      each frame (247,000 particles, 513 lights): identical on 685 of
      688 frames; the other 3, around one level event, differ between
      two runs of the old code too (they depend on the wall clock).
      `timedemo` is unchanged (about 35.5 fps on both); the test suite
      and harnesses pass; 8 unit tests.
  - **Done, temporary entities:** `client/cl_tempentities.py` in PEP 8.
    - **What it has:** `TempEntities` (`temp_entities`), with the
      explosions, beams, heat beams, lasers and sustains as dataclasses
      (`Explosion`, `Beam`, `Laser`, `Sustain`, and `ExplosionType`), and
      the sounds and models as tables by name (`SOUNDS`, `MODELS`), kept
      in the C's registration order.
    - **Parsing:** `parse` reads `svc_temp_entity` through
      `TEMP_ENTITIES`, a table of handlers by `TE_*` (the C's switch);
      the plain puffs are the `PUFFS` table; explosions share one
      helper.
    - **Pure parts:** `pitch_yaw`, `impact_angles` and `beam_segments`.
    - **Callers:** `cl_effects`, `cl_entities`, `cl_main`, `cl_parse`,
      `cl_view` and `vid`. The header's `cl_sustain_t` is gone.
    - **Checked against the old code:** `demo1.dm2` with `timedemo` and
      `fixedtime 16000` (so the client's clock doesn't follow the wall
      clock), feeding a quarter of every `TE_*` type each frame with
      seeded random contents, and hashing every particle, light, light
      style, entity and sound handed out each frame (2.86 million calls):
      identical on every frame, and repeatable. `timedemo` is unchanged
      (about 33 fps on both); the test suite and harnesses pass; 15 unit
      tests.
  - **Done, effects:** `client/cl_effects.py` in PEP 8. With particles,
    lights and temporary entities, the effects are all reworked.
    - **Muzzle flashes:** two tables, `PLAYER_FLASHES` (`MZ_*`, as
      `PlayerFlash`) and `MONSTER_FLASHES` (the 203 `MZ2_*` numbers, by
      name, as `MonsterFlash`), drive `add_muzzle_flash` and
      `add_monster_muzzle_flash` (the C's two 250-line switches).
    - **Particle effects:** snake_case functions; the shared shapes are
      helpers (`_explosion_burst`, `_shell`, `_plume`, `_orbit`); trails
      start with `_trail_start` and step with `_countdown`, which counts
      as the C's `while (len > 0) len -= step;` does, for an `int` or a
      float `len`. `normal_vectors` returns its two vectors.
    - **Removed:** `CL_QuadTrail`, `CL_SmokeTrail` and
      `CL_Tracker_Explode`, which nothing calls here or in Yamagi.
    - **Fixed, two port bugs** (also on the `yquake2` branch, in
      `devdocs/yquake2_fixes.md`):
      - the nuke blast used the teleport's colors, not its own
        (110–116);
      - six trails counted their steps with a float where the C's `len`
        is an `int`: about one in five blaster, flag, rocket, ionripper
        and trap trails had an extra particle, and the rail core had a
        third more particles and ran the whole length, where Yamagi's
        covers three quarters of it. `_countdown` matches a C build of
        the loop on 16,000 lengths and steps.
    - **Checked against the old code:** `demo1.dm2` as for the
      temporary entities, also sending every player and monster muzzle
      flash and calling every trail and entity effect each frame with
      seeded random arguments (2.5 million calls, 18 frames with the
      particle pool full): identical on every frame once the old nuke
      colors and float trail counts were put back in for the
      comparison; and repeatable. `timedemo` is unchanged (about 33 fps
      on both); the test suite and harnesses pass; 14 unit tests.
  - **Done, the inventory screen:** `client/cl_inventory.py` in PEP 8:
    `parse_inventory`, `draw_inventory`, and the pure parts
    `held_items`, `first_shown` and `high_bit`.
    - **Fixed, two port bugs** (also on the `yquake2` branch): the screen
      listed no items (the C's `for` condition had become an empty
      `range`), and the items not selected weren't drawn green (the
      high-bit string was thrown away). The coordinates are whole
      numbers after each step, as the C's `int x, y`.
    - **Checked:** a screenshot with `give all` and `inven` on base1
      shows the list as Quake II does (before: an empty box); 3 unit
      tests.
  - **Done, entities in the view:** `client/cl_entities.py` in PEP 8.
    - **What it has:** `add_entities` (the time clamp, then everything
      the frame shows), `calc_view_values` (the view's origin, angles,
      field of view and gun) and `add_packet_entities`, split into
      helpers for the origin, model and skin, angles, linked models and
      trails; tables for the powerup shells, the player's carried lights
      and the disguise models; and the pure parts `animation_frame`,
      `powerup_shells`, `rogue_shell_colors` and `adapt_fov`.
    - **Return values:** `entity_sound_velocity` and `view_velocity`
      return the velocity, where the C fills one in; the OpenAL backend
      uses them.
    - **Small change:** the teleport test compares the two origins as
      ints, as the C promotes its shorts; the port subtracted int16s,
      which could wrap for a jump across a whole map.
    - **Checked against the old code:** the effects run above, with the
      old `cl_entities.py` swapped into the same tree and the view's
      origin, angles, field of view and blend also hashed each frame:
      identical. `timedemo` is unchanged (about 33 fps); the test suite
      and harnesses pass; 13 unit tests.
  - **Done, the view:** `client/cl_view.py` in PEP 8.
    - **The scene:** `Scene` (`scene`) holds what the renderer draws
      this frame, its fixed-size entity, particle, light and light style
      lists and their counts, with `add_entity`, `add_particle`,
      `add_light`, `add_light_style`, `clear` and `sort_entities` (a key
      sort, the C's qsort by model then skin). The `V_Add*` functions
      and `r_*` globals are gone; the effects, lights, particles and
      entities add to `scene`.
    - **The view's state:** `View` (`view`) has the cvars (`ViewCvars`,
      made by `init`), the weapon model names (a list, for the C's array
      and count; empty until a level loads, as before) and the gun
      development tools (`gun_next`, `gun_prev`, `gun_model`).
    - **Functions:** `render_view`, `prep_refresh`, `calc_fov`, `init`,
      and the pure `sky_axis`; the console commands are one table.
    - **Callers:** `cl_screen` (the crosshair cvars, `render_view`),
      `menu` (`calc_fov`, the weapon models, the crosshair), `cl_parse`,
      `cl_main` and `cl_download`.
    - **Checked against the old code:** the effects run above, with the
      old `cl_view.py` (behind a small adapter) swapped into the same
      tree, now hashing everything handed to `R_RenderFrame` (the
      refdef with its sorted entities, particles, lights and light
      styles): identical on every frame. `timedemo` is unchanged (about
      34 fps on both over five runs each); the test suite and harnesses
      pass; 5 unit tests.
  - **Done, movement input:** `client/cl_input.py` in PEP 8.
    - **What it has:** `Button` (the C's `kbutton_t`, with `press`,
      `release` and `fraction`), `Controls` (`controls`: the buttons by
      name, the impulse, the centerview easing and `InputCvars`),
      `base_move`, `refresh_cmd`, `refresh_move`, `send_cmd` (the three
      command deltas are one loop) and `center_view`; the pure
      `to_short`, `clamp_pitch` and `center_progress`. The 30 `+`/`-`
      button commands come from one table, registered in the C's order.
    - **Fixed, a port bug** (also on the `yquake2` branch): the C's
      command moves and angles are `short`s, cut toward zero after each
      step; the port added floats and cut them once, when written. A
      key held for part of a frame could send a different move, and the
      client predicted with fractions the server never got. `base_move`
      and the mouse in `sdl2.IN_Move` now cut each step (`to_short`).
    - **Checked:** holding `+forward`, turning, strafing and running on
      base1 for 25 seconds, the client's prediction misses were 1 (2 and
      3 before); `timedemo` is unchanged (about 34 fps); the test suite
      and harnesses pass; 7 unit tests.
  - **Done, downloads:** `client/cl_download.py` in PEP 8.
    - **What it has:** `Precacher` (`precacher`), which holds where the
      checks for a level's files have got to (the C's `precache_*`
      globals, moved here from `cl_main`) and the HTTP-to-UDP fallback
      quirks; `request_next_download`, split into a function per stage
      (the configstrings: map, models and their skins, sounds, images,
      player files; then the sky and textures); `check_or_download`,
      `parse_download`, `download_command`, and the pure `refused` and
      `download_path`. The player files are one table.
    - **Fixed:** the `download` command encoded its request as ASCII,
      so a name with a character like `é` raised; it is Latin-1 now, as
      the precache's requests (`yquake2` has this already).
    - **Small change:** an MD2 with the wrong version is skipped and
      let go; the C (and the port) kept it, and read the next model's
      skins from it.
    - **New test:** `tests/download_test.py` (in `run_all.py`) runs a
      dedicated server from a game directory it builds (the unit tests'
      box room and a generated sound, never the game data), and the
      client downloads the map and sound over UDP, skips a sound the
      server lacks after asking twice, and enters the level. The code
      before this step gives the same requests and messages.
    - **Checked:** the test suite and harnesses pass; 10 unit tests.
  - **Done, cinematics:** `client/cl_cin.py` in PEP 8, with what was
    `client/cl_image.py` folded in (only the cinematics used it).
    - **What it has:** `Cinematic` (`cinematic`): `play` (a `.cin` from
      `video/`, or a still picture from `pics/`, trying the high color
      versions first), `run`, `draw`, `stop`, `finish` and
      `decompress`; its `abort_time` (the C's `abort_cinematic`) and
      `force43` cvar. `load_still` returns a `StillImage`; `letterbox`
      is the `cin_force43` placement.
    - **The client's `cl.cinematic*` fields stay** on `cl` until the
      `Client` object: the input and screen code read them.
    - **To do:** `client/cl_image.py` is unused now; delete it (with
      git).
    - **Checked against the old code:** `idlog.cin` (all 82 frames: each
      raw sound block, each distinct picture drawn and each palette) and
      `victory.pcx`: identical. The test suite and harnesses pass;
      `cin_play` decodes the 82 frames; 5 unit tests.
  - **Done, the screen:**
    `client/cl_screen.py` in PEP 8.
    - **What it has:** `Screen` (`screen`: the console's slide, the
      loading plaque, the view rectangle, the center print, the
      crosshair picture, the graph, the dirty rectangles and the frame
      counter) with `ScreenCvars`; `update_screen`, `execute_layout`
      (the layout language as `LAYOUT_COMMANDS`, a table of token
      handlers, for the C's 400-line chain), `center_print`,
      `begin_loading_plaque`, `end_loading_plaque`, `run_console`,
      `draw_crosshair`, `draw_field`, `draw_hud_string`, the scales
      (`hud_scale`, `console_scale`, `menu_scale`, `clamp_scale`,
      `default_scale`), the graph (`debug_graph`, `add_netgraph`) and
      the pure `calc_vrect`.
    - **Fixed:** the view rectangle is whole pixels below viewsize 100,
      as the C's ints (also on the `yquake2` branch); the software
      renderer's tile clearing copied, not aliased, its dirty rectangle
      (the port's aliasing reset the area to clear; the port has no
      software renderer, so nothing showed).
    - **Callers:** every module that used the `SCR_*` names and `scr_*`
      globals, and `tests/_refshot.py` and `tests/vidrestart_shot.py`.
    - **Checked against the old code:** the old `cl_screen.py` behind an
      adapter, hashing every 2D draw call, the view and the sounds each
      frame of `demo1.dm2` (timedemo, `fixedtime`): the 688 game frames
      are identical. The loading frames differ only in the console's
      clock (each run of either version differs there). The test suite
      and harnesses pass; 11 unit tests. `timedemo`, with the console
      below: 41.2 fps, the old code 41.5.
  - **Done, the console:** `client/cl_console.py` in PEP 8, with
    `client/header/console.py` folded in.
    - **What it has:** `Console` (`console`): the scrollback as a ring of
      lines, with `write` (word wrap, colour, `\r`), `resize`,
      `linefeed`, `clear`, `clear_notify`, and the pure `notify_lines`
      and `dump_lines`. `console_print` is what `Com_Printf` calls.
      The drawing (`draw_console`, `draw_notify`, `draw_string`,
      `draw_alt_string`, the pure `download_bar`) and the commands, as
      the `COMMANDS` table (`toggleconsole`, `togglechat`,
      `messagemode`, `messagemode2`, `clear`, `condump`).
    - **Kept from the C:** a word is counted again at each character, so
      a word longer than a line breaks a character early.
    - **Fixed:** condump ends a line at a character that is 0 without its
      colour, as the C's string does (the port wrote a `\0`; also on
      the `yquake2` branch).
    - **To do:** `client/header/console.py` is unused now; delete it
      (with git), with `client/cl_image.py`.
    - **Checked against the old code:** a run of base1 on a fake clock
      that pulls the console down, prints long, coloured and `\r`
      lines and `cvarlist`, scrolls back, types a short and a 300
      character line, rescales the console, shows notify lines and both
      chat prompts: every 2D draw call of the 440 frames, and the
      condump, are identical (but for the dump's file name and the
      random qport). The test suite and harnesses pass; 8 unit tests.
  - **Done, the keys:** `client/cl_keyboard.py` in PEP 8.
    - **What it has:** `Keys` (`keys`: the bindings, the keys down, the
      autorepeat counts and `any_down`, the intermission's
      BUTTON_ANY), `CommandLine` (`command_line`: the console's typed
      line and its ring of 32 lines of history, with the editing and
      `previous`/`next`/`submit`), `Chat` (`chat`: the chat line, its
      cursor and `team`). `key_event` and `char_event` from the input
      backend; `key_name`, `key_number` and `gamepad_key_name` (the
      pad's labels); `write_bindings`, `read_history`, `write_history`;
      the `bind`, `unbind`, `unbindall` and `bindlist` commands as
      `COMMANDS`.
    - **Tables:** the key names (`KEY_NAMES`, with the scancode keys
      generated), the gamepad buttons and their labels per pad, and the
      key sets (`CONSOLE_KEYS`, `MENU_KEYS`, `KEYPAD_KEYS`,
      `REPEATING_KEYS`, `UNBINDABLE_KEYS`) for the C's flag arrays; the
      console's editing keys are a dispatch table.
    - **Moved:** the console's `clear_typing` is `command_line.clear()`;
      `chat_bufferlen` is the chat text's length. `Key_Shutdown` (never
      called) is gone.
    - **Kept from the C:** up past the oldest history line gives an empty
      line, and down goes on round the ring; a bind's command is cut to
      1023 characters, as the C's buffer (the port didn't cut it).
    - **Fixed, a player drop:** an unknown console command (forwarded to
      the server) dropped the player with "SV_ReadClientMessage: unknown
      command char". `SZ_Print` (`common/szone.py`), writing over the
      previous string's 0, took a byte too few and grew `buf.data` past
      `cursize`; the stray 0 went out with the packet. It also encodes
      Latin-1 now, not ASCII. Also on the `yquake2` branch; 2 unit tests.
    - **Checked against the old code:** the key names both ways, the
      gamepad labels in each style and the key sets: identical. A run of
      base1 on a fake clock pressing keys at fixed frames (bound buttons,
      autorepeat, unbound keys, binds, the console's editing, completion,
      clipboard, history and scrollback, the chat, escape to the help
      computer and the menu): every frame's 2D drawing, the command text
      the keys added and the scrollback, and `config.cfg` and
      `console_history.txt`, are identical. The test suite and
      harnesses pass; 31 unit tests.
  - **Done, the client's main loop:** `client/cl_main.py` in PEP 8.
    - **What it has:** `run_frame` (the C's `CL_Frame`), `init`,
      `shutdown`, `clear_state`, `write_configuration`, `max_clients`,
      `fix_up_gender` (a table of the models' genders), `snd_restart`,
      `parse_status_message`, `write_demo_message`, `stop_recording`,
      `quit_game`; the cvars as `ClientCvars` (`cvars`, each field named
      for its cvar without the `cl_` prefix); `entities` (a list,
      grown to powers of 2 by `alloc_entity`; its length is the C's
      `cl_numentities`) and `parse_entities`.
    - **Tables:** the client's commands (`COMMANDS`, in the C's order,
      which `cmdlist` shows), the server commands added for completion
      (`SERVER_COMMANDS`) and the cheat cvars (`CHEAT_CVARS`).
    - **`cls` and `cl` stay** module instances until the `Client`
      object.
    - **Fixed:** `setenv <name> <value>` crashed the game
      (`os.putenv` with one argument); it sets the variable as the C's
      `putenv("name=v1 v2 ")` (also on the `yquake2` branch). Shutdown
      frees the menu's caches (`M_Free`), as the C, and reports a
      recursive shutdown on the console, not with `print`.
    - **Import order:** `client.input.sdl2` is imported first (marked
      `isort: skip`): the client's modules import each other in a cycle
      that only resolves that way.
    - **Checked against the old code:** `demo1.dm2` (timedemo,
      `fixedtime`), hashing the view, sounds and 2D drawing each frame:
      the 688 game frames are identical (in 2 of 3 runs of the new code;
      one run differed in a few frames with the same item counts, which
      nothing in the change explains). A run of base1 on a fake clock
      recording a demo, with `record` twice, `currentmap`, `userinfo`,
      `pause` on and off, `skins`, userinfo and HUD cvars, a timescale
      cheat, `stop` twice, `snd_restart`, `cmdlist`, writing the config
      and `disconnect`: the demo files, `config.cfg`, the console output
      and every frame's 2D drawing are identical (but for the demo's
      name). The test suite and harnesses pass; 12 unit tests.
      `timedemo`: 41.2 fps, as before (41.2).
  - **Done, the menu framework:** `client/menu/qmenu.py` in PEP 8, with
    `client/menu/header/qmenu.py` folded in.
    - **What it has:** `MenuFramework` and the items as dataclasses
      (`MenuItem`, with `Action`, `Bitmap`, `Field`, `ListItem` for
      lists and spin controls, `Separator`, `Slider`), and `Popup`;
      `ItemType`, `ItemFlags` and `KeyFilter` enums. `draw_menu` (the
      items' drawing as the `DRAW_ITEM` table), `add_item`,
      `adjust_cursor`, `center_menu`, `item_at_cursor`, `select_item`,
      `slide_item`, `slide_slider`, `slide_list`, `selected_name`;
      `init_field`, `field_key`, `reset_field_cursor`; the text drawing
      (`draw_string` and its dark and right to left forms,
      `draw_character`, `draw_text`, `draw_text_box`, `text_size`) and
      the popups (`start_popup`, `draw_popup`, `popup_active`,
      `close_popup`).
    - **Changed for the menus:** an item is its own `generic` (the
      menus' `x.generic.name` is `x.name`); a menu's `items` is a list,
      with `len(menu.items)` for `nitems` and `items.clear()` to build it
      again. The items compare by identity (`eq=False`): they and their
      menu point at each other. `menu.py` and `videomenu.py` are
      otherwise unchanged (their own step); their lists of names still
      end with a `None`, which `item_names` stops at.
    - **Fixed:** a list's names end at `None` only, as the C's NULL; the
      port also stopped at an empty name, so the joystick menu's preset
      control (`"", "custom", ""`) showed "(empty)" instead of "custom"
      and didn't slide (also on the `yquake2` branch).
    - **To do:** `client/menu/header/qmenu.py` is unused now; delete it
      (with git), with `client/header/console.py` and
      `client/cl_image.py`.
    - **Checked against the old code:** a run of base1 on a fake clock
      opening each of the 22 menus with a command, then moving through
      it, sliding both ways, typing in fields, paging, escaping, and the
      quit menu: every frame's 2D drawing, the command text and every
      cvar after (but the random qport) are identical. The test suite
      (with `menu_settings_test`) and harnesses pass; 13 unit tests.
  - **Done, the video menu:** `client/menu/videomenu.py` in PEP 8.
    - **What it has:** a `VideoMenu` class (the menu and its items, kept
      between openings as the C's statics are) with `build`,
      `apply_changes` and the items' callbacks; the module's one `video`
      menu, `init` (the renderers' `Vid_MenuInit`) and `open_menu` (the
      `menu_video` command). Tables: `RENDERERS`, `RENDERER_KINDS`
      (`RendererKind`), `MODES` and the lists' names, without the C's
      `NULL` ends. The items' positions come from their order.
    - **Fixed:** raising gl1's overbrights (the menu's slider, or
      `gl1_overbrightbits 1`) crashed the game: `gl1_buffer.py` passed
      the float cvar to `glTexEnvi` (also on the `yquake2` branch).
    - **Checked against the old code:** base1 on a fake clock, with gl1
      and gl3: opening the menu, sliding every item both ways, applying
      (the renderer restart), again, then "reset to default": every
      frame's 2D drawing, the command text and the cvars after are
      identical (but the random qport; one gl1 run drew the restart's
      loading frames differently, and a rerun matched). 10 unit tests.
  - **Done, the menus:** `client/menu/menu.py` (5,400 lines of the C's
    `menu.c`) split by what the menus are for, each module in PEP 8.
    - **`menu.py`**, the core: a `MenuStack` (`stack`: the open menus,
      the enter sound, the cursor's width, the demo loop flag the
      filesystem reads) and the shared `popup`; `push_menu`, `pop_menu`,
      `force_menu_off`, `active_menu`, `default_key`, `default_draw`,
      `menu_key` (the `MENU_KEYS` and `NUMPAD_MENU_KEYS` tables),
      `draw_banner`, `draw_cursor`, `is_game`; `init` (adds the modules'
      `COMMANDS`), `draw`, `keydown`, `free`.
    - **`main_menu.py`**: the main menu (`MAIN_ITEMS`), the multiplayer
      menu and the quit prompt.
    - **`controls.py`**: the options menu (`OptionsMenu`), one
      `BindingMenu` class for the keys, multiplayer keys, buttons and alt
      buttons menus (the tables `KEY_BINDINGS`, `CONTROLLER_BINDINGS`,
      ...; `keys_for_command`, `unbind_command`), and the joystick, sticks
      and gyro menus, laid out from lists of (gap, item).
    - **`game_menu.py`**: the game menu, `SaveMenu` for loading and saving
      (with `SaveSlots`, the pages of comments both share), the credits
      (`credit_lines`, the built in credits as tables) and `ModsMenu`.
    - **`multiplayer.py`**: `JoinServerMenu` (the servers found), the
      address book, `StartServerMenu` (`maps_in_list`,
      `add_maps_in_folder`, `START_SPOTS`), `DMOptionsMenu` (the flags as
      `FlagOption` tables) and the download options.
    - **`player_config.py`**: `PlayerConfigMenu` (`player_directories`,
      `model_skins`, the turning model) and the `playermodels` command.
    - **Fixed** (all also on the `yquake2` branch):
      - choosing a server in the join server menu crashed the game (the
        C's pointer subtraction for the entry's index);
      - the join server entries were blank on the first visit and the last
        search's afterwards, and never showed the address in the status
        bar: the C's entries point at the list's text;
      - the player setup menu's skins were in a scrambled order: the
        port's `Q_stricmp` (as the C's `Q_strncasecmp`) only tells equal
        from not, and Yamagi sorts with `strcasecmp`;
      - a rate not in the table showed as "T1/LAN" instead of "User
        defined" (the Python loop's last index, not the C's end);
      - opening the bottom menu of the stack again (`menu_main` over
        another menu, from a script) hung the game, in the C too: the pop
        loop now stops at an empty stack. The C's popping of the menu
        under the one found is kept.
    - **Kept, as the C:** the teamplay control is never set from dmflags;
      the gyro menu's status bar keeps its text unless calibration is
      needed; a credits file ending in a lone carriage return loses its
      last line; no menu is active with all eight open.
    - **To do:** `client/menu/header/qmenu.py` (unused since the menu
      framework step) is still to be deleted with git.
    - **Checked against the old code:** base1 on a fake clock (frames
      counted from when the client is in the game; the player's real
      keys and mouse shut out), opening all 22 menus and moving, sliding,
      typing and paging in each, then choosing each item of the main,
      multiplayer, options, keys, joystick, game, save, mods, credits,
      address book, start server (and begin), deathmatch flags, downloads
      and player setup menus: every frame's 2D drawing, the command text
      and the cvars after are identical, but for the fixes above (the
      join server entries, and the skins' order, which with the old sort
      put back is identical too). The video menu as before. The test
      suite (with `menu_settings_test`, which now opens the menus by
      their commands) and harnesses pass; 452 unit tests. `timedemo`:
      51 fps (41 in the last runs: the machine was busier then; not
      slower).
  - **Done, the input backend:** `client/input/sdl2.py` in PEP 8.
    - **What it has:** `InputBackend` (`backend`): the mouse's motion, mouse
      look, the last events' time (`frame_time`, the C's `sys_frame_time`,
      which the buttons read), and `init`, `update` (the window's events),
      `move` (the mouse's turning and moving), `shutdown`, and the joystick
      presets and gyro calibration the menus use. Its cvars are
      registered from the `CVARS` table, in the C's order (the config
      lists them in it), and read as `backend.cvar(name)`.
    - The C's key `switch` is the `KEYCODES` table, the scancode macro
      `SCANCODES`, the mouse buttons `MOUSE_BUTTONS`; `number_row_key`
      (AZERTY's number row), `numpad_is_on`, `get_clipboard_text`,
      `set_clipboard_text` (True on success) and `flush_queue` are plain
      functions.
    - **Kept, as the C:** an unknown mouse button ends the frame's event
      loop (the rest wait, and the grab and frame time aren't updated);
      with the exponential speedup, motion under the threshold isn't
      scaled at all; the joystick presets aren't applied without the
      controller init (no pads are ported).
    - **Checked:** the key tables against the old functions for every SDL
      value, and `move` against the old `IN_Move` on 20,000 random
      motions and settings: identical. 10 unit tests.
  - **Done, downloads over HTTP:** `client/curl/download.py` and
    `client/curl/qcurl.py` in PEP 8.
    - **What it has:** `HttpDownloads` (`http`): the queue (`QueuedFile`),
      the four `DownloadHandle`s, the server, the server to retry and the
      referer (all moved off `cls`, as only the downloads use them), the
      abort state (`Abort`) and the `Quirks` shared with the precacher;
      `init`, `cleanup`, `set_server`, `cancel`, `queue_file`, `pending`
      and `run`. The cvars are `HttpCvars`, made by `cl_main` in the same
      order. `escape_path` and `is_pak` are plain functions, the file
      types `PAK_TYPES` and `FILE_TYPES`. A file list is read into a
      growing buffer (the C's 256k buffer and its doubling are gone; the
      port had already made it grow).
    - **Kept, as the C:** the game directory's file list is asked for as
      `/<gamedir>.filelist`, without a slash before `.filelist` (r1q2
      and q2pro ask for `/<gamedir>/.filelist`); a file list's lines end
      at `\n` only, so a line ending `\r` has an illegal type.
    - **New tests:** `tests/unit/test_http_download.py` runs a local HTTP
      server and downloads through cURL: files, the generic and map file
      lists, a pak (added to the search path), a missing file (the UDP
      fallback flag), a broken server (everything stops, the server kept
      to retry), a soft cancel, and each rule for a file list's lines.
      18 tests.
    - **Checked against the old code:** a scenario script (a local
      server with a game directory, lists with good and bad lines, a
      pak, a 404, a broken server, a soft cancel, one and four
      connections) gives identical messages, requests, files and state.
    - **To do:** `client/curl/header/download.py` (unused now) is to be
      deleted with git.
  - **Done, the client's state types:** `client/header/client.py` in PEP 8.
    - **What it has:** `@dataclass(slots=True)` types `Frame`,
      `ClientEntity`, `ClientInfo`, `ClientState` (`cl`; `reset` wipes it
      for a new map, the view angles in place) and `ClientStatic` (`cls`);
      the enums `ConnectionState` (`ACTIVE`, ...), `KeyDest` (`GAME`,
      `CONSOLE`, `MESSAGE`, `MENU`) and `GamepadLabels`. The C's pasted
      declarations are gone.
    - **Renamed at every use** (a script; slots make a missed name an
      error): run-together and camelCase fields, e.g. `serverframe` to
      `server_frame`, `playerstate` to `player_state`, `attractloop` to
      `attract_loop`, `playernum` to `player_number`, `clientinfo` to
      `client_info`, `forcePacket` to `force_packet`, `nframetime` to
      `net_frame_time`, `demofile` to `demo_file`. `cls.downloadtype`
      (unused) is gone; `cl.image_precache` starts as `None`s (nothing
      reads it).
    - **New tests:** `tests/unit/test_client_state.py`.
  - **Done, the client object:** `client/context.py` has `Client`, as the
    server's `Server`.
    - **What it holds:** the level (`level`, the C's `cl`), the state
      across connections (`persistent`, `cls`), the cvars
      (`ClientCvars`, moved from `cl_main`), the entities and parse
      entities, the frame's power sound count, whether connecting paused
      the game, the cheat cvars and the stats log time; `alloc_entity`,
      `clear_entities` and `max_clients`.
    - **For now:** `cl_main.client` is the process's one client;
      `cl_main.cl` and `cl_main.cls` are its `level` and `persistent`,
      for their several hundred uses. The subsystems (the controls, the
      screen, the console, the keys, the menus, the input backend, the
      downloads) are still module instances of their own classes.
  - **Done, the key numbers:** `client/header/keyboard.py` is just the
    `K_*` constants (unchanged, checked one by one) and the command line
    sizes. The alt selector's state (`joy_altselector_pressed`) is the
    input backend's `joy_alt_selector`; the unused keypad table is gone.
  - **Done, the renderer's data:** `client/ref.py` in PEP 8, the one copy
    of the C's `ref.h` (`client/vid/header/ref.py` was a second, with the
    restart kinds): `Entity`, `DynamicLight`, `Particle`, `LightStyle`,
    `RefDef`, `RefImport` (slotted dataclasses) and `RestartKind`. Their
    fields keep the C's names until the renderers are converted. The
    refdef's time starts at 0.0 (the client's copy started as `None`;
    it's set before any frame is drawn). The renderer API version is
    `client.refresh.renderer.API_VERSION` (8); the stale 30 is gone.
    Checked with gl3 too (a timedemo), which the engine tests don't run.
  - **To do:** `client/vid/header/ref.py` and `client/x86.py` (id's
    assembly timers, never imported) are to be deleted with git.
  - **Left in the client** for their own steps: the renderers
    (`client/refresh/`, step 4: only their interface is done), vid and
    the window layer (`client/vid/`), and the sound front end
    (`client/sound/sound.py`, step 5).
- [x] **8. Game:**
  - **Done, the game interface:** `game/api.py` (new, PEP 8) has
    `GameImports` and `GameExports`, slotted dataclasses in place of
    `game_import_t` and `game_export_t` (gone from
    `game/header/game.py`), and `GAME_API_VERSION`.
    - The exports have PEP 8 names (`init`, `spawn_entities`,
      `write_game`, `client_think`, `run_frame`, `server_command`,
      `api_version`, ...), renamed at their 20 calls in the server.
    - The imports keep the C API's names (`gi.sound`, `gi.WriteByte`,
      ...) until the game's modules, which call them hundreds of times,
      are converted.
    - **New tests:** `tests/unit/test_game_api.py`: the server fills
      every import, and the game every entry point.
  - **The pattern for the game's modules**, while the game's state is
    still `g_main`'s globals: a converted module reads `g_main.game`,
    `g_main.level`, `g_main.gi` and the cvars there, and keeps its own
    state on an object (`trail.trail`). The edicts' and clients' fields
    keep their names (they are the save games' field names). A function
    named in the save games' function lists (`gamefunc_list`: think,
    touch, use, pain and die callbacks, ...) keeps its C name until the
    save games step gives those lists a table from the saved name to the
    function.
  - **Done, the player trail:** `game/player/trail.py` in PEP 8:
    `PlayerTrail` (`trail`), a ring of eight markers with `init`, `add`,
    `pick_first`, `pick_next` and `last_spot`. The unused
    `PlayerTrail_New` is gone. 4 unit tests.
  - **Done, the HUD:** `game/player/hud.py` in PEP 8:
    `move_client_to_intermission`, `begin_intermission`,
    `deathmatch_scoreboard_message`, `help_computer_message`,
    `inventory_message`, `set_stats`, `check_chase_stats` and
    `set_spectator_stats`; the powerup timers are the `POWERUP_TIMERS`
    table.
    - **Fixed** (also on the `yquake2` branch): the deathmatch scoreboard
      hung the game once a player had a higher score than one already
      sorted: the port's version of the C's shift loop never shortened
      the list. It is a stable sort now, highest first, ties in slot
      order, as the C's insertion.
    - **Checked against the old code:** `set_stats` on 5,000 random
      players, and the scoreboard (on the score orders the old loop
      finishes) and the help computer on 3,000 random games: identical
      stats, sounds and layouts. 4 unit tests.
  - **Done, the player's view:** `game/player/view.py` in PEP 8:
    `PlayerView` (`view`) holds the C's file globals (the view vectors,
    the speed and the bob) and has `end_server_frame` (the C's
    `ClientEndServerFrame`) and its parts: `calc_roll`,
    `damage_feedback`, `calc_view_offset`, `calc_gun_offset`,
    `calc_blend`, `falling_damage`, `world_effects`,
    `set_client_effects`, `set_client_event`, `set_client_sound` and
    `set_client_frame`. The blends and pain animations are tables
    (`CONTENTS_BLENDS`, `POWERUP_BLENDS`, `PAIN_ANIMATIONS`).
    - **Kept, as the C:** the bob step and the pain animation counter carry
      over from the last call whichever player it was for (in the air the
      bob keeps its step).
    - **Fixed** (both also on the `yquake2` branch):
      - a player's falling, drowning, lava and slime damage came from the
        first player (`g_edicts[1]`) instead of the world: in coop the
        other players' were friendly fire (none at all with
        `DF_NO_FRIENDLY_FIRE`), and a dying player faced player 1;
      - the player's model animation: the port played an animation out
        before a transition (crouching, running, jumping), and once one
        ended stayed on its last frame (an attack's, a pain's), frozen as
        other players see it. It follows the C's flow now.
    - **Checked against the old code:** a game on base1 on a fake clock
      (walking, turning, jumping, every weapon firing, the help computer,
      the inventory, the scores, dying) logs the player's whole state and
      the entities every game frame: identical, but for the model's frame
      and animation with the animation fix. `ClientEndServerFrame` on
      20,000 random players (damage, falls, water, lava, slime, powerups,
      spectators): identical, but for the world as the attacker in 2,329.
      10 unit tests.
    - **Test tools** (in the scratchpad, not the repository): the fake-clock
      game log compares two trees a frame at a time; it skips the buffer
      swaps, which the driver holds to one a second with the monitor off.
  - **Done, the player's weapons:** `game/player/weapon.py` in PEP 8.
    - **What it has:** `player_noise` (the noises monsters move to),
      `project_source` (where shots start, with Berserker's aimfix),
      `pickup_weapon`, `use_weapon`, `drop_weapon`, `change_weapon`,
      `no_ammo_weapon_change` (the `NO_AMMO_CHANGES` table),
      `think_weapon`, and `weapon_generic` (taking up, idling, firing,
      putting away) driven by a `WeaponFrames` per weapon; the weapons'
      thinks (`weapon_blaster`, ...) are made from those tables and their
      fire functions; the hand grenade has its own. The C's `is_quad` and
      `is_silenced` are `firing.quad` and `firing.silenced`.
    - **Kept, as the C:** each weapon's own order of the kick and the aim
      (with aimfix the rocket launcher's kick is from the view, the
      grenade launcher's and blaster's from the aimed shot), and the order
      the random numbers are drawn in.
    - **Checked against the old code:** the fake-clock game, now with a tour
      of every weapon (firing each, turning and looking up and down), with
      aimfix off and on: identical. 8 unit tests.
  - **Done, the players:** `game/player/client.py` in PEP 8: the spawn
    points (`select_spawn_point` and the deathmatch and coop choices),
    connecting (`client_connect`, `client_userinfo_changed`,
    `client_disconnect`), entering and respawning (`client_begin`,
    `put_client_in_server`, `respawn`, `spectator_respawn`), deaths
    (`player_die`, `client_obituary` from the `WORLD_DEATHS`, `SUICIDES`
    and `KILLS` tables, `look_at_killer`, `toss_client_weapon`), the body
    queue, and the movement (`client_think`, `client_begin_server_frame`).
    The C's statics (the player being moved, the death animation counter)
    are `players`.
    - **Kept their C names:** the spawn functions (`SP_info_player_start`,
      ...) and the callbacks the save games name (`player_pain`,
      `player_die`, `body_die`, `SP_FixCoopSpots`, `SP_CreateCoopSpots`,
      `SP_CreateUnnamedSpawn`): the tables find them by name.
    - **The game interface:** `client_connect` returns whether the client
      may join and its userinfo (the C changes the server's buffer); the
      server reads the reason from it.
    - **Fixed** (all also on the `yquake2` branch):
      - deathmatch spawned players at the spots nearest the others: the
        port's version of the C's `while (selection--)` stopped a spot
        early;
      - coop players lost their keys at death: the respawn state shared
        `pers` instead of copying it;
      - a coop player's weapon broke after a respawn: the `deepcopy` of the
        respawn state copied the items, which `ITEM_INDEX` then couldn't
        find;
      - a corpse moved with the respawned player (and renumbered it): the
        body shared the player's entity state;
      - a refused client wasn't told why (a password, the spectator limit):
        the reason went into a string the server never saw.
      `client_persistant_t.copy` copies the struct as the C does.
    - **Kept, as the C:** the coop spot search within 550 units restarts
      each pass (it never ends if the first coop spot is farther).
    - **Checked against the old code:** the fake-clock game with the weapon
      tour: identical (the fixes are all in coop or deathmatch). 12 unit
      tests, among them the deathmatch spot choice, which the old code
      fails.
  - **Done, the items:** `game/g_items.py` in PEP 8.
    - **The table:** `ITEMS`, a tuple of `Item`s (a slotted dataclass
      compared by identity, in place of `gitem_t`; `ArmorInfo` in place of
      `gitem_armor_t`, both gone from `game/header/local.py`), built by
      small helpers per kind (armor, weapons, ammo, powerups, keys). Its
      order is the inventories', the configstrings' and the save games'; a
      unit test pins it.
    - **The state:** `items` (`ItemList`): the game's copy of the table
      (`reset` at each game: coop takes away dropping the items that stay),
      the lookups by pickup name and class name (dictionaries, in place of
      the C's loops), the armor indexes found at worldspawn, and a dropped
      quad's time left. `ITEM_INDEX` is `items.index`; the C's
      `itemlist`/`itemlist_len` are `items[...]`/`len(items)`.
    - **Functions:** `find_item`, `find_item_by_classname`,
      `get_item_by_index`, `weapon_ammo_index`, `add_ammo`, `armor_index`,
      `power_armor_type`, `set_respawn`, `drop_item`, `precache_item`,
      `spawn_item` and `set_item_names`, and the items' pickups, uses and
      drops (`pickup_armor`, `use_quad`, `drop_ammo`, ...). The bandolier
      and pack are tables of limits; the health items' spawns a table.
    - **Kept their C names:** the callbacks the save games name
      (`Touch_Item`, `Use_Item`, `DoRespawn`, `MegaHealth_think`,
      `droptofloor`, `drop_temp_touch`, `drop_make_touchable`) and the
      spawn functions (`SP_item_health`, ...).
    - **Kept, as the C:** infinite ammo takes away exactly the `IT_AMMO`
      items (the hand grenades stay); the chaingun's precache string's
      stray backquote (that sound isn't precached); the precache parse
      (single spaces, a trailing one ends it).
    - **Checked against the old code:** the fake-clock game, now also
      logging every entity's solidity, bounds, thinks, targets and items:
      identical. 30,000 random pickups, uses, drops and spawns of every
      item in single player, coop and deathmatch with random dmflags and
      skills (inventories, limits, timers, sounds, respawns, the dropped
      entities): identical. Every item's precaches: identical. 18 unit
      tests.
  - **Done, the triggers and targets:** `game/g_trigger.py` and
    `game/g_target.py` in PEP 8. Nearly every function there is a spawn
    function or a callback the save games name, so they keep their C names;
    the rest are `init_trigger`, `multi_trigger`, `apply_help_message`,
    `target_laser_on` and `target_laser_off`. The spawnflags are named
    constants, the multiple's sounds and the lasers' colours tables, the
    temporary entities one helper. The push triggers' sound (the C's static)
    is `sounds.wind`, 0 until one spawns, as the C.
    - **Fixed** (both also on the `yquake2` branch):
      - without `DF_ALLOW_EXIT` a deathmatch exit kills whoever touches it
        unless it's the world; the port spared the first player instead,
        who could end the level for everyone;
      - a `trigger_gravity` without a gravity key crashed its spawn (the
        port compared the key with 0); it warns and goes, as the C.
    - **Kept, as the C:** the map fixes (mine3's secret message, fact1's
      secret exit, fact2's spawner), the help message's 510 characters,
      a target_help used while the level loads waiting for its think.
    - **Checked against the old code:** the fake-clock game on base1,
      security (47 lasers, hurt triggers, an earthquake) and ware1 (lasers,
      light ramps, a push, hurt triggers), logging every entity's state,
      thinks and targets: identical. 22 unit tests (the counters, keys and
      coop's power cubes, hurting, pushing, the exits, light ramps, help
      messages, speakers, lasers, earthquakes), among them the two fixes,
      which the old code fails.
  - **Done, the monsters as data:** every module in `game/monster/` in
    PEP 8.
    - **`game/monster/frames.py`** (new): `Frame` (the AI function, its
      distance, a think) and `Move` (the first and last model frames, the
      frames, the end), slotted dataclasses in place of `mframe_t` and
      `mmove_t` (gone from `game/header/local.py`); a `Move` compares by
      identity, as the save games find it by name. `frames(ai, *dists,
      count=, think={index: fn})` builds a run of frames: the 20 monsters'
      275 moves are one short table each instead of a list of `_mf` calls.
      `M_MoveFrame`, the save games and the engine tests read them.
    - **`game/monster/sounds.py`** (new): `Sounds` (a monster's sounds by
      name, looked up by its spawn in the C's order, 0 until then: the C's
      statics) and `Footsteps` (Yamagi's `g_monsterfootsteps`: looked up at
      the first step, again after a spawn; the soldiers look theirs up at
      the spawn).
    - **The monsters:** the 20 modules' functions keep their C names (the
      save games name the callbacks and the moves, the spawn table the
      spawn functions); their repeated code is folded (boss2's four
      rockets and two guns, the soldiers' flash tables, the insane's pain
      sounds); the flyers' shared next move (the C's static) is `flyers`.
      The frame-number tables (`*_h.py`, `misc/player.py`) stay as they
      are, with short docstrings.
    - **`game/monster/misc/move.py`:** the movement with PEP 8 names
      (`check_bottom`, `move_step`, `change_yaw`, `step_direction`,
      `new_chase_dir`, `close_enough`, `move_to_goal`, `walk_move`), none of
      them saved; the C's unused `c_yes`/`c_no` counters are gone. The
      vectors keep the port's types (lists, float32 arrays) where the
      rounding decides where a monster ends up.
    - **Fixed** (all also on the `yquake2` branch):
      - chasing monsters snap their old direction to 45 degrees, as the
        C's `(int)(ideal_yaw / 45) * 45`: the port didn't truncate, so a
        cornered monster turned back and gave up along its exact yaw;
      - Makron's thrown torso animates: the port's `++self.s.frame` is
        `+(+x)` in Python.
    - **Checked against the old code:** a new fake-clock monster log
      (every monster class spawned around a god-mode player on base1, left
      to fight, shot at, respawned, cycled through every one of its moves,
      hurt and killed, 820 frames, each monster's whole state every frame,
      a hash of every entity, and the configstrings): identical, but for
      the chase fix (checked identical without it). Every move's frames
      against the old tables: identical. 11 unit tests (the frames, the
      frame loop, the sounds and footsteps, turning, chasing, the torso,
      every move whole).
  - **Done, the AI and the monsters' common code:** `game/g_ai.py` and
    `game/g_monster.py` in PEP 8.
    - **The AI:** the moves' AI functions (`ai_stand`, `ai_walk`,
      `ai_charge`, `ai_run`, ...) and `M_CheckAttack` keep their names;
      `set_sight_client`, `hunt_target`, `found_target`, `find_target` (who
      is noticed is `_noticed`), `facing_ideal` and `enemy_is_dead` (the
      C's `hesDeadJim`) are renamed at their callers. The C's statics (what
      `ai_checkattack` found of the enemy) are `last_check`. `ai_run`'s
      pursuit is `_pursue` and its detour `_around_obstacle`.
    - **The common code:** the weapons share the muzzle flash; `fly_check`,
      `attack_finished`, `check_ground`, `categorize_position`,
      `world_effects` (drowning folded for walkers and swimmers),
      `set_effects`, `move_frame`, `monster_start` and `monster_start_go`;
      the three `*monster_start_go` share `_start_go`. The callbacks the save
      games name keep theirs (`monster_think`, `M_FliesOn`, ...).
    - **Checked against the old code:** the monster log and the base1 game
      log with every entity's state: identical. 10 unit tests
      (`tests/unit/test_monster_ai.py`: noticing by sight and sound,
      ambushes, good guys, the default checkattack by skill, forgetting a
      dead enemy, water levels, drowning, starting a monster).
  - **Done, the save games' name table:** `game/savegame/tables/names.py`
    (new) says where each of the 624 names the save games store is (the
    callbacks and the monster moves, by module); `RENAMED` maps a saved C
    name to a Python name, so a callback can now take a PEP 8 name and the
    save games keep the C one. `savegame.py` finds the names through it
    instead of scanning the game's modules for a matching attribute (which
    also missed a module not yet imported when the first save was made).
    - **Checked:** every name resolves to the same object as the old scan;
      the engine's save and load; a save made by the code before the monster
      and name-table changes loads, every monster with its callbacks and
      move. 3 unit tests (the table covers every saved name once, each finds
      a function or a move, a rename keeps the saved name).
  - **Done, the game's common modules:** `g_utils`, `g_combat`, `g_phys`,
    `g_weapon`, `g_spawn`, `g_main`, `g_cmds`, `g_svcmds`, `g_chase`,
    `g_turret`, `g_misc` and `savegame.py` in PEP 8.
    - **`g_utils`:** `find` (and `find_all`, a generator), `find_radius`,
      `pick_target`, `use_targets`, `spawn`, `spawn_optional`, `free_edict`,
      `touch_triggers`, `kill_box`; the vector helpers return their vectors
      (`project_source`, `vector_to_angles`, `vector_to_yaw`), and
      `set_movedir(ent)` takes the entity. The callers assign the result
      into their vectors where those are lists or entity fields, so the
      rounding is the same. `G_FreeEdict` and `Think_Delay` are saved
      callbacks: they're `free_edict` and `think_delay` through `RENAMED`,
      the first callbacks renamed that way. The C's unused `tv`,
      `G_TouchSolids` and `G_CopyString` are gone.
    - **`g_combat`:** `deal_damage` and `deal_radius_damage` (the C's
      `T_Damage` and `T_RadiusDamage`), `can_damage`, `killed`,
      `react_to_damage`, `spawn_damage`; armor, power armor, friendly fire
      and pain in their own helpers.
    - **`g_phys`:** `run_entity` and the physics by movetype
      (`physics_pusher`, `physics_toss`, `physics_step`, ...); the pushed
      entities are a `PushedStack` (the C's static array), `fly_move`'s
      plane loop a helper, `real_bounding_box` returns the bounds (numpy over
      the eight corners, in the C's order of additions). The arithmetic keeps
      the port's types.
    - **`g_weapon`:** the shots (`fire_lead`, `fire_rail`, ...) with the
      temporary entities, missiles and grenades folded into helpers; the
      saved touches and thinks keep their names.
    - **`g_spawn`:** the spawn table is `SPAWNS` (class name to module and
      function, looked up at the first spawn) in place of the import list
      and the scan; `call_spawn`, `parse_field`, `parse_edict`, `find_teams`,
      `spawn_entities`; the world's precaches and light styles are tables in
      the C's order (the configstrings' indexes follow it).
    - **`g_main`:** `get_game_api`, `run_frame`, `end_dm_level` (the map
      list in a helper), `check_dm_rules`, `check_need_pass`, `exit_level`;
      the game's state stays this module's, as the C's globals.
      `meansOfDeath` is `means_of_death`.
    - **`g_cmds`:** the commands are two tables (those allowed in the
      intermission, then the rest), the toggles, use and drop, the
      inventory and weapon cycling folded; `client_command`,
      `on_same_team`, `validate_selected_item`.
    - **`g_svcmds`:** the IP filters are an `IpFilterList`; the commands a
      table.
    - **`g_misc`:** the gibs and debris (`throw_gib`, `throw_head`,
      `throw_client_head`, `throw_debris`, `become_explosion1`/`2`), the
      props' still models and looping frames, the fly-bys, the clock and its
      string in helpers; the spawn functions and saved callbacks keep their
      names.
    - **`g_turret`:** the aim's limits, the driver's carry and the rockets in
      helpers; every function there is saved or a spawn function, and keeps
      its name.
    - **`savegame.py`:** the struct definitions a `StructDef` dataclass, the
      cvars a table in the C's order, the writes and reads of each field
      type, the header and the files (closed by `with` when an error drops
      out); `init_game`, `write_game`, `read_game`, `write_level`,
      `read_level`, `find_spawn_field`, `find_spawntemp_field`. A saved
      name's lookup is a dictionary per list (the first name of the list for
      an object, as the C's search).
    - **Fixed** (all also on the `yquake2` branch, in
      `devdocs/yquake2_fixes.md`):
      - the banned addresses (`sv addip`) are refused at the connect, as the
        C; the port never checked them;
      - `sv addip` with a part over 255 crashed (a `bytearray`); the parts
        wrap to a byte, as the C's;
      - armor's share is worked out in float, as the C (`ceil(0.3f * 50)`
        is 16, the port's double gave 15): jacket armor saved a point less
        for 18 of the damages up to 500, combat armor for 39;
      - the turrets' rockets did fractional damage: the C's damage and speed
        are ints;
      - single player indexed ten of the view-weapon models (the C indexes
        all eleven only in coop and deathmatch), so every later model had
        another index than Yamagi's.
    - **Kept, as the C:** skin teams compare the whole "model/skin"
      (`OnSameTeam` compares the buffer, not what `ClientTeam` returns);
      `invprev*` selects any item, whatever its flags; the BFG's explosion
      halves the damage to its owner, who it passes over (left out).
    - **Checked against the old code:** the fake-clock games on base1 (every
      entity's whole state), security and ware1, and the monster log, with
      the fixes left out: identical. The save files the new code writes,
      byte for byte the old code's; the old code's files read and written
      again by each, the same; a save made by the code before these changes
      loads, every monster with its callbacks and move. 112 unit tests (`test_chase`,
      `test_server_commands`, `test_game_utils`, `test_combat`,
      `test_physics`, `test_turret_and_rules`, `test_weapon_shots`,
      `test_spawning`, `test_player_commands`, `test_misc_entities`).
  - **Done, the movers:** `game/g_func.py` in PEP 8.
    - **The moves:** `move_calc` (constant speed: the whole frames, then
      the rest in one) and `angle_move_calc`, and the accelerated moves
      (`accel_move_think`, with the C's speed sums in `_calc_accelerated_move`
      and `_accelerate`); a team's master moves in its own frame, the others
      the next, as the C.
    - **The movers:** the plats, rotating brushes, buttons, sliding and
      rotating doors, moving water, trains and their elevators, timers,
      conveyors, secret doors and the kill box. What they repeated is folded:
      the start and end sounds of a team's master, crushing what's in the way
      (`_crush_debris`), the move's setup, a door's positions, sounds and
      message, its team (`_team`), the door trigger's bounds (numpy over the
      team). The spawnflags are named constants.
    - **Renamed saved callbacks** (through `RENAMED`, the save games keep the
      C names): `Move_Begin`/`Done`/`Final` (`move_begin`, ...),
      `AngleMove_*` (`angle_move_*`), `Think_AccelMove` (`accel_move_think`),
      `Think_CalcMoveSpeed` (`calc_move_speed`), `Think_SpawnDoorTrigger`
      (`spawn_door_trigger`), `Touch_DoorTrigger` (`door_trigger_touch`),
      `Touch_Plat_Center` (`plat_center_touch`), `Use_Plat` (`plat_use`).
      The rest there were PEP 8 already.
    - **Yamagi's:** the two guards against a zero speed and distance in
      `_accelerate` (the port lacked them; they don't change a move).
  - **Done, the headers and the field tables:** `game/header/game.py`,
    `game/header/local.py` and the save games' tables in PEP 8. With them the
    whole `game` package is.
    - **`game.py`:** `Edict`, `GameClient` and `Link` (the C's `edict_t`,
      `gclient_s` and `link_t`), ordinary classes with typed fields;
      `clear()` sets one back to a fresh one in place (the C's memset; the
      edicts and client slots are reused), in place of the callers' copies
      of a new one's `__dict__`. `Solid` is an `IntEnum`, with the
      `SOLID_*` ints.
    - **`local.py`:** the state structures are slotted dataclasses
      compared by identity, as the C's structs: `MoveInfo`, `MonsterInfo`,
      `ClientPersistent`, `ClientRespawn`, `GameLocals`, `LevelLocals`,
      `SpawnTemp`; `reset(state)` clears the level's and the spawn
      temporaries in place. `TakeDamage`, `WeaponState`, `Ammo`, `MoveType`
      and `FieldType` are `IntEnum`s (`DAMAGE_*` and `MOVETYPE_*` stay ints);
      the flags stay plain ints, as an `IntFlag`'s `~` would keep only its
      own bits. The protocol bytes are `SVC_*`; `ITEM_INDEX` is
      `item_index`; the C's `FOFS`, `STOFS`, `LLOFS` and `CLOFS` are gone.
    - **The rest of the saved callbacks:** PEP 8 names through `RENAMED`
      (`Touch_Item` is `touch_item`, `M_CheckAttack` `check_attack`,
      `Use_Target_Speaker` `use_target_speaker`, `BossExplode`
      `boss_explode`, the medic's `medic_move_attackBlaster`
      `medic_move_attack_blaster`, `SP_CreateCoopSpots` (a think, not a
      spawn) `create_coop_spots`, ...: 31 more, 45 in all). The monsters'
      27 unsaved helpers in the C's case are renamed too (`TankRocket` is
      `tank_rocket`, `MakronToss` `makron_toss`, the C's misspelt
      `GaldiatorMelee` `gladiator_melee_hit`, ...), their repeated frame
      thinks folded (`dict.fromkeys(range(19), tank_machine_gun)`).
    - **The game imports** (`GameImports`): the C-cased ones have PEP 8
      names now that the game is converted (`write_byte`, `write_short`,
      `write_position`, `in_pvs`, `in_phs`, `set_area_portal_state`,
      `areas_connected`, `box_edicts`, `pmove`, `free_tags`,
      `add_command_string`, `debug_graph`, ...); `server/sv_game.py` fills
      them.
    - **The tables:** `tables/fields.py` (the entity's, level's, client's and
      spawn temporaries' fields, `Field(name, type, path=, flags=,
      save_ver=)`, a path only where it isn't the name) and `tables/functions.py` (each callback
      field's names, and the moves'), in the C's order, in place of the six
      `*fields.py` and `game*_list.py`. `savegame.py` and `g_spawn` use
      them, the C's struct layouts stay as they were (`layout.py`).
    - **Checked against the old code:** the fake-clock games on base1 (every
      entity's whole state), security and ware1, the monster log, and a new
      mover log (every plat, door, button, train, timer, rotating brush
      and secret door fired four times on ware1, base2, city3, lab and
      train, each one's move every frame): identical, but for the renamed
      callbacks' names. The save files: byte for byte the old code's, the
      old files' round trip the same, and a save made by the old code loads.
      39 unit tests (`test_movers`: the moves, plats, rotating brushes,
      buttons, doors and their teams and triggers, water, trains,
      elevators, timers, conveyors, secret doors, the kill box;
      `test_game_state`: clearing in place, identity, the tables, every
      header name the game uses; `test_savegame`: a level and a game written
      and read back, with their callbacks, moves, pointers and items, and an
      old version refused).
  - **Left for later:** the spawn functions keep their C names (`SP_*`, by
    class name in `g_spawn.SPAWNS`); the game imports' lowercase C names
    (`linkentity`, `soundindex`, `setmodel`, ...) stay as they are.
- [x] **The modules steps 3–7 left in the C's style:** each converted
  whole, its callers with it. Every package is PEP 8 and linted now:
  `pyproject.toml` excludes only the scripts, the old-style test scripts
  (`tests/*.py`, the harnesses) and the reference trees.
  - **Done, the server's header:** `server/header/server.py`: `Level`,
    `Persistent`, `Client`, `ClientFrame`, `Challenge`; `ServerState`,
    `ClientState` and `Redirect` are `IntEnum`s (their comparisons lose
    their `.value`); `edict_num`, `client_edict`, `client_number_edict`,
    `edict_number`; `command_msec`, `suppressed_count` (the C's misspelt
    `surpressCount`). With it the whole `server` package is PEP 8 and
    linted.
  - **Done, common's small modules:**
    - **`rand`:** the KISS generator's state is a `Kiss` (the process's one
      is `rand.kiss`); `randk`, `frandk`, `crandk`, `randk_seed` stay as
      functions.
    - **`zone`:** a `Zone` of tagged `Block`s (`zone.memory`): `malloc`,
      `free`, `free_tags`, `print_stats` (z_stats); Python owns the memory,
      the zone keeps the bookkeeping.
    - **`sizebuf`** (new, in place of `szone` and `sizebuf_t`): the
      `SizeBuffer` with `init`, `clear`, `get_space`, `write` and
      `append_text` (the C's SZ_Print), at its 26 users.
    - **`crc`:** the CCITT table computed; `crc_block` and
      `sequence_crc_byte` (the move commands' check byte).
    - **`md4`:** `md4` and `block_checksum` (the map's checksum); the 48
      steps stay written out, generated from RFC 1320's tables, as fast as
      before.
    - **`glob`:** the C's matcher kept (not fnmatch: they differ on the
      corner cases), as `glob_match` with the sets in a helper.
    - **`argproc`:** a `CommandLine` (`argproc.command_line`: `load`,
      `count`, `get`, `clear`), and `info_print`.
    - **`netchan`:** `init`, `out_of_band`, `out_of_band_print`, `setup`,
      `transmit`, `process`; `net_from` and `net_message` stay the
      process's.
    - **`common/shared/flash.py`:** `MONSTER_FLASH_OFFSET`, a table of
      tuples.
    - **`common/header/common.py`:** `SvcOp`, `ClcOp`, `NetAddressType`
      and `NetSource` are `IntEnum`s (their 75 `.value`s dropped),
      `NetAddress`; `file_exists`.
  - **Checked:** each against the module it replaced: the KISS numbers,
    the CRCs and check bytes, MD4 over random data and the RFC's vectors,
    the glob matcher over 300,000 random patterns, the info strings over
    every short string; the fake-clock games and the save files against the
    last commit. 38 unit tests (`test_rand`, `test_zone`, `test_crc`,
    `test_md4`, `test_glob`, `test_command_line`).
  - **Done, the player movement:** `common/pmove.py` in PEP 8: `pmove(pm)`
    and `get_player_speed()`; the C's `pm` and `pml` are one `_Move`, kept
    between moves as the C's static (the speedometer and the underwater
    sound read the last move); `airaccelerate` is the process's, as the
    C's global; the currents a table. The steps and their arithmetic are
    the C's. **Checked:** the C harness (14,290 lines match), the
    fake-clock games on base1 and security against the last commit; 7 unit
    tests (`test_pmove`: standing, walking to full speed, a held jump,
    ducking, a spectator, the teleport pause, the air acceleration).
  - **Done, the collision model:** `common/collision.py` in PEP 8: a
    `CollisionModel` holds the map's tables (the C's static arrays, sized
    and kept as the C's) and the trace being done; `collision.world` is the
    process's, which the server and a local client share. `load_map`,
    `inline_model`, `box_trace`, `transformed_box_trace`, `point_contents`,
    `box_leafnums` (which returns the leafs and the top node instead of
    filling a list), `cluster_pvs`/`cluster_phs`, the areas and portals; the
    nodes, leafs, brushes and areas are slotted dataclasses; the loaders
    share their limit checks. `_clip_box_to_brush` writes its dot products
    out over the components, the same products in the same order, without
    the calls: 4,000 traces take 0.95 s where they took 1.15. **Checked:**
    the C harnesses (4,001 and 14,290 lines match), 8,000 traces, leaf
    lists and contents on base1 against the old module (identical), the
    fake-clock games on base1 and security against the last commit
    (identical), timedemo (the same); 8 unit tests (`test_collision`, on a
    floor map built in code).
  - **Done, the messages:** the C's `MSG_*` reads and writes
    (`common/movemsg.py`, gone) are `SizeBuffer` methods (`write_byte`,
    `write_short`, `write_pos`, `write_dir`, `read_byte`, `read_string`,
    `read_pos`, ...) at their 280 calls; the delta tables use the unbound
    methods; `sizebuf.VERTEX_NORMALS` is the C's `bytedirs` (read relative
    to the module, not the working directory), `config_string_size` the C's
    `MSG_ConfigString_Size`. `read_long` stays unsigned, as the port's
    `MSG_ReadLong` (`read_slong` is signed). **Checked:** the fake-clock
    games on base1 and security against the last commit (identical), the
    demo (timedemo the same); 4 more unit tests in `test_sizebuf`.
  - **The environment:** Python 3.12 is gone from the system, so `env/`
    (made with it) doesn't run; `venv/` (Python 3.14, the runtime packages)
    has pytest, ruff and pyflakes added, and the scripts run with
    `PY=venv/bin/python`. GCC 15 refused the movement harness's
    `H_PointContents (vec3_t p)` for Yamagi's `const vec3_t`
    `pointcontents`: fixed in `tests/harness/pmharness.c`.
  - **Done, the printing and errors:** `common/clientserver.py` in PEP 8:
    `printf`, `dprintf`, `mdprintf`, `vprintf`, `error`, `quit_game`,
    `server_state`/`set_server_state`, `begin_redirect`/`end_redirect`, at
    their 780 calls (the format strings stay the C's printf ones, so the
    messages are the C's). The console, the log file and a remote command's
    reply are a `ConsoleOutput` (`clientserver.output`, the process's one,
    as the C's); the C's unused string lists are gone. **Checked:** the
    fake-clock game on base1 against the last commit, its state and its
    whole `qconsole.log` (identical), the engine suite, timedemo (the
    same).
  - **Done, the main loop:** `common/frame.py` in PEP 8: `init`,
    `main_loop`, `run_frame`, `exec_configs`, `check_for_help`,
    `build_string`, `shutdown`; the loop's cvars are a `FrameCvars`
    (`frame.cvars`: `dedicated`, `developer`, `timedemo` for the C's
    `cl_timedemo`, ...; None until `init`, as the C's), the rest of its state
    a `FrameState` (`frame.state`: `curtime`, `is_portable`,
    `user_given_game`, the host_speeds times, the stats file); the help text
    is one string. The banner and the help go to stdout, as the C's printf
    (the console isn't there yet). **Checked:** the fake-clock game on
    base1 and its console log against the last commit (identical), the
    engine suite, timedemo (the same as the last commit's, run in turn).
  - **Done, the file system:** `common/filesystem.py` in PEP 8: an
    `EngineFileSystem` (`filesystem.fs`, the process's: the raw paths, the
    search path, the handles, the links, the cvars) with `open_file`,
    `read`, `read_chunks`, `load_file`, `list_files`, `list_mods`,
    `next_path`, `build_game_search_path`, the console's `path`, `link` and
    `dir`; the module's `gamedir()`, `load_file`, `open_file`, `read`,
    `close_file`, `create_path`, `list_files`, `open_regular` (shared.c's
    `Q_fopen`) for the many callers. The listings are lists (the C's
    `strlist_t` there is gone), the packs, handles and paths slotted
    dataclasses; the handle numbers stay the C's `fileHandle_t`. Kept, as
    Yamagi: handle 0 is taken as 1, and changing the mod closes the handle
    before each of its open files (the C passes the index). **Checked:** the
    fake-clock game on base1 and its console log (the packs added, the
    files found) against the last commit (identical), the engine suite
    (downloads, saves, the cinematics); 7 unit tests
    (`test_engine_filesystem`: the search order, names, case, reading in
    parts, the listings, the mods, links).
  - **Done, `backends/generic/misc.py`:** `binary_dir()` (cached), the C's
    `Sys_GetBinaryDir`; the empty `Sys_SetupFPU` is gone.
  - **Done, the leftovers nothing used:** `client/x86.py` (id's timer
    asm), `client/cl_image.py` (cl_cin has its own copy),
    `client/header/console.py`, `client/vid/header/` (`ref.py` became
    `client/ref.py`; `vid.py`'s `vrect_t` is `cl_screen.Rect`),
    `client/menu/header/qmenu.py`, `client/curl/header/`. `main.py` and
    `ref_dispatch.py` are PEP 8; the gyro header is `client/input/gyro.py`
    (the menu's ranges, `GyroSpace` and `LocalRoll`).
  - **Done, the renderers' file loaders** (`client/refresh/files/`, used by
    both renderers and the model cache):
    - **`images.py`** (Yamagi's stb.c and wal.c, `stb.py` and `wal.py`
      gone): `load_image` (with retexturing), `load_rgba`, `find_pic`,
      `sky_image`, `wall_texture`, `palette_to_rgba`, `flood_fill_skin`,
      `scale2x`/`scale3x`, `smooth_color_image`, `resize`.
    - **`pcx.py`:** `load_pcx` returns a `PcxImage`, `pcx_size`,
      `load_palette` returns the palette (the renderers assign it into
      their `d_8to24table`), `with_extension`.
    - **`models.py`:** `load_md2` (an `AliasModel` of `AliasFrame`s),
      `load_sp2` (a `Sprite` of `SpriteFrame`s, `num_frames`),
      `reload_skins`, and the brush lumps as returned lists (`load_planes`,
      `load_texinfo`, `load_nodes`, ...); `point_in_leaf`. The leaf
      numbering for the software renderer is gone (its result was dropped).
    - **`surf.py`:** `texture_animation`, `area_visible`, `mark_lights`,
      `cull_box`, `set_frustum`. **`pvs.py`:** `decompress_vis`,
      `radius_from_bounds`.
    - **Found:** the port's `BOX_ON_PLANE_SIDE` gave 0/1/3 for an axial
      plane where the C gives 1/2/3; unreachable, as the frustum's planes
      are never axial. `model_cache._print` called itself, so `modellist`
      recursed until Python stopped it: fixed, with a test.
    - **Checked:** the pixel functions against the old ones on 2,700
      random images, every MD2 and SP2 of pak0 and the vis, planes and
      texinfo of four maps against the old loaders; gl1 and gl3 frames of
      a scripted base1 game on a fake clock (41 each, pixel-identical to
      the last commit); 20 unit tests (`test_renderer_files`) and a
      `modellist` test.
  - **Done, the sound system:** `client/sound/` is PEP 8 throughout.
    - **`sound.py`:** a `SoundSystem` (`sound.system`, the process's, as
      there is one audio device) with the cvars (`SoundCvars`), the
      channels, the playsounds, the known sounds, the listener and the
      backend: `register`, `begin_registration`/`end_registration`,
      `load_sound`, `start_sound`, `start_local_sound`, `stop_all_sounds`,
      `pick_channel`, `issue`, `build_sound_list` (returns the list),
      `entity_sound_origin` (returns the origin), `raw_samples`, `update`,
      `activate`, `init`, `shutdown`; `started` replaces `sound_started`
      (SDL never started). The samples' statistics are functions
      (`sound_volume`, `sound_statistics`, `is_short_silence`).
    - **`sfx.py`** (in place of `header/local.py`): `Sfx`, `SfxCache`,
      `PlaySound`, `Channel`, `WavInfo`.
    - **`reverb_presets.py`** (in place of `header/qal.py`): the 113
      `ReverbPreset`s, checked equal to the old ones.
    - **`vorbis.py`** (in place of `header/stb_vorbis.py`): a
      `VorbisStream` that raises `VorbisError` (stb_vorbis's error number
      stays in the music's messages).
    - **`music.py`:** the player is `music.player` and `MusicStatus` is an
      `IntEnum`; `ogg.py`, a layer of the C's `OGG_*` names, is gone, and
      `header/vorbis.py` with it. `wave.read_wav_info`.
    - **Checked:** the statistics against the old code on 2,000 random
      sounds and the 500 of pak0; a scripted base1 game with sound on
      (OpenAL's null driver) against the last commit: the time, every
      queued sound, every sound known, the `s_show` "Issue" lines and the
      console log the same (the channels end in real time, so aren't
      compared); 10 unit tests (`test_sound_system`), and the OpenAL and
      Vorbis tests updated.
  - **Done, the platform layer:** `backends/unix/system.py` in PEP 8: the
    clock (`microseconds`, `milliseconds`, `sleep`), the terminal
    (`console_input`, `console_output`), `error` and `quit_game`, the
    directories and files (`home_dir`, `make_dir`, `find_files` in place of
    the FindFirst/Next/Close state, `rename` returning whether it did,
    `remove`, `remove_dir`, `realpath` returning the path or None), the
    game (`get_game_api`, `unload_game`) and `main`; its state is a
    `Platform` (`system.platform`: the config directory, nostdout, stdin,
    the clock's start). The unused library loading, `Sys_Init`,
    `Sys_CpuPause` and the second binary dir are gone. **Changed on
    purpose:** `main.py` exits with `main`'s status, so a bad `-datadir` or
    `-cfgdir` exits 1, as Yamagi's (it was 0). **Checked:** the fake-clock
    game and its console log against the last commit (identical); 8 unit
    tests (`test_platform`).
  - **Done, the network:** `backends/unix/network.py` in PEP 8: a `Network`
    (`network.net`, the process's, as its sockets bind the game's ports)
    with `get_packet` (returns the sender, or None), `send_packet`,
    `config`, `is_local`, `sleep`, `shutdown`; the loopbacks are deques;
    the address helpers are functions (`address_to_string`,
    `host_to_string`, `string_to_address`, `same_address`, `same_host`,
    `to_socket_address`, `from_socket_address`). The errno global is gone
    (the exception's is used); the unused IPX sockets too. **Checked:** 13
    address forms give the same addresses, strings, socket addresses and
    messages as before; the download test (a dedicated server over UDP);
    10 unit tests (`test_network`, with real UDP on the local host).
  - **Done, the video layer:** `client/vid/vid.py` in PEP 8: a `Video`
    (`vid.video`: the cvars as a `VideoCvars`, the loaded `renderer`, the
    restart a renderer asked for; `init`, `shutdown`, `check_changes` with
    the fallback order as a table, `request_restart`) and a `Display`
    (`vid.display`, the C's `viddef`); the client's calls on the renderer
    are PEP 8 functions (`draw_char_scaled`, `pic_size`, `register_model`,
    `end_frame`, ...) at their 230 calls; `MODES` (`VideoMode`s),
    `mode_size`, `write_screenshot`, `renderer_cvar` for the code that may
    run before video starts. **Found:** `cl_cin` registered a cvar named
    `vid.vid_renderer` (an earlier rename gone wrong) when it ran before
    video started; it uses `renderer_cvar` now. **Checked:** gl1 and gl3
    frames of the scripted game (41 each) pixel-identical to the last
    commit, the fake-clock game and its console log, the sound-on game,
    the engine suite, the cinematic and timedemo (45.2 fps against 45.0,
    both with the buffer swap stubbed: the monitor was off, and the driver
    then allows one swap a second).
  - **Done, the window layer:** `backends/sdl.py` (an SDL 2 API over pyglet)
    and `client/vid/glimp_sdl2.py` are gone.
    - **`backends/windowing.py`:** the `WindowSystem` (`windowing.system`,
      the process's: pyglet has one display connection and one event loop)
      with the displays and their modes (`DisplayMode`), `create_window`,
      the cursor and relative mouse, the event queue (`poll`, a generator;
      the events are dataclasses: `KeyEvent`, `TextEvent`,
      `MouseMotionEvent`, `MouseButtonEvent`, `MouseWheelEvent`,
      `WindowEvent`, `QuitEvent`) and the clipboard; a `Window` (its
      fullscreen mode, display mode, icon, swap, drawable size, swap
      interval, X11 gamma ramp); the GL attributes are a `GLAttributes`;
      failures raise `WindowError` (SDL's return codes are gone).
    - **`backends/keys.py`:** `Scancode`, `Keycode`, `KeyMod` and
      `MouseButton`, SDL's values (generated from the old module and
      checked equal), which the input code maps to Quake II's keys.
    - **`client/vid/window.py`:** the `GameWindow` (`window.game_window`):
      `init`, `init_graphics` (the MSAA and 640x480 fallbacks), the
      exclusive fullscreen mode checks and `vid_rate`, `shutdown_graphics`,
      `grab_input`, `get_refresh_rate`, `desktop_mode`. The unused display
      index list, `glw_state` and the port's extra `Vid_NewWindow` call
      (which set the size the C had just set) are gone.
    - **`client/refresh/gl_context.py`:** what gl1 and gl3 share: the
      window attributes, a `GLContext` (vsync, drawable size, swap, MSAA and
      stencil checks). `gl1_sdl.py` and `gl3_sdl.py` are PEP 8
      (`prepare_for_window`, `init_context`, `set_vsync`, `end_frame`,
      `update_gamma`, `get_proc_address`, `swap_window`). The C's
      fallbacks for attributes SDL refused are gone: pyglet takes any.
    - **The icon** is `q2icon64.PIXELS` (hex bytes).
    - **Checked:** the fake-clock game and its console log (identical, the
      video start's messages included), gl1 and gl3 frames (41 each,
      pixel-identical), timedemo with the real swap (42.6 fps against
      42.8), the engine suite (`cin_play`, `vidrestart_shot`,
      `menu_settings_test`); 12 unit tests (`test_window`: keys, events,
      modes, gamma, the GL config, the fallbacks with a fake window
      system). Fullscreen, gamma and focus still want a look by eye.
  - **Done, the renderers' model structures:** `ref_shared.py` in PEP 8:
    `ImageType` and `ModelType` (`ImageType.PIC`, `ModelType.BRUSH`, ...),
    and the brush model's slotted dataclasses, one set for both renderers:
    `Model` (with `reset`), `Surface`, `Node`, `Leaf`, `TexInfo`,
    `Vertex`, `Edge`. Their fields are PEP 8 at every use (`num_leafs`,
    `first_node`, `vis_frame`, `texture_mins`, `lightmap_texture`,
    `mark_surfaces`, `extra_data`, ...; the leaf's `firstmarksurface`, a
    slice, is `mark_surfaces`). The renderers' headers keep only what
    differs: gl1's `Poly` (rows of floats, `VERTEX_SIZE`), gl3's `Poly`
    and its vertex records (`BRUSH_VERTEX`, `ALIAS_VERTEX`). The model
    cache makes `Model`s and `Surface`s itself (its `header` and
    `new_model` hooks are gone). The unused `r_newrefdef` and `vid` of
    `ref_shared` are gone. **Checked:** gl1 and gl3 frames on base1 and
    base3 (41 each, pixel-identical), the engine suite, timedemo.
  - **Done, the block allocator:** the four copies of Quake II's
    AllocBlock (gl1's and gl3's scraps and lightmaps) are one
    `BlockAllocator` (`client/refresh/block_alloc.py`); a column's slice
    `max` replaces the C's inner loop, the same placements (checked against
    the C's loop on 200,000 random blocks). `gl1_scrap.py` is PEP 8: a
    `Scraps` (`gl1_scrap.scraps`: `alloc`, `take_upload`, `clear`).
    **Checked:** gl1 and gl3 frames (identical); 3 unit tests
    (`test_block_alloc`).
  - **Done, small renderer modules:**
    - **gl1's `qgl.py`** (with `header/qgl.py`, gone): the extension
      constants, and the extension functions as an `Extensions`
      (`qgl.extensions.active_texture`, ..., `reset`).
    - **gl3's `header/hmm.py`:** `matrix`, `multiply`, `orthographic`,
      `perspective`, `translate`, `rotate`, `normalize`, `vec3`, `vec4`,
      `to_radians`; HandmadeMath's sin and cos are `math`'s.
    - **`gl1_misc.py` and `gl3_misc.py`:** `init_particle_texture`,
      `screenshot`, `set_default_state` (gl1's `print_strings`); gl3's
      textures are `gl3_misc.notexture` and `particle_texture`. What they
      shared is in `ref_shared` (`no_texture_pixels`, `particle_pixels`, as
      the C fills them: the tables transposed) and `gl_context`
      (`read_screenshot`).
    - **Checked:** gl1 and gl3 frames; 2 unit tests
      (`test_renderer_textures`, against the C's fill loops).
  - **Done, the lightmaps:** `gl1_lightmap.py` and `gl3_lightmap.py` in
    PEP 8 (`init_block`, `upload_block`, `create_surface_lightmap`,
    `build_polygon_from_surface`, `begin_building_lightmaps`,
    `end_building_lightmaps`; gl1's `alloc_block` returns the place or
    None, and its lightmap buffers' `alloc_lightmap_buffer`,
    `free_lightmap_buffers`). The polygon's corners, which both computed
    the same way, are `files.surf.polygon_vertices` (the C's float32
    arithmetic, in its order). **Checked:** gl1 and gl3 frames, and gl1's
    with `gl1_multitexture 0` (the dynamic lightmap), identical.
  - **Done, gl1's draw buffer:** `gl1_buffer.py` in PEP 8: a `DrawBuffer`
    (`gl1_buffer.buffer`: `add_vertex`, `add_tex_coord`,
    `add_multi_tex_coord`, `add_color`, `update`, `apply`, `add_2d_quad`,
    `set_indices`, `set_triangle_indices`, `reset`; the arrays are
    `vertices`, `tex_coords`, `colors`, `indices` with their `*_end`
    positions, and `lightmap_copy`) and a `BufferType` `IntEnum`. The
    per-vertex methods write element by element (faster than numpy slices
    of tuples). **Checked:** gl1 frames, also with `gl1_multitexture 0`
    (identical); unit tests. **Not yet checked:** timedemo (the run was
    stopped); it is a hot path, so run it before building on this.
  - **Done, the lighting:** what gl1 and gl3 did alike is
    `client/refresh/light.py`: `mark_surface_lights` (gl1 clears a
    surface's bits only if it faces the light, gl3 every surface of the
    node, as their C) and a `PointLighting` (`trace`, `light_point`, which
    returns the colour; `color`, `spot`, `plane` are the C's pointcolor,
    lightspot and lightplane). `gl1_light.py` and `gl3_light.py` are PEP 8
    on it (`push_dlights`, `light_point`, `build_lightmap`; gl1's
    `render_dlights`, `set_cache_state`, `blocklights`, `minlight`; each
    has `lighting` and `dlight_frame_count`). **Checked:** gl1 and gl3
    frames, gl1's with `gl1_multitexture 0` and with `gl1_flashblend 1`
    (identical); 3 unit tests (`test_light`). Timedemo not run (left to
    the user, with gl1_buffer's).
  - **Done, the 2D drawing:** `gl1_draw.py` and `gl3_draw.py` in PEP 8
    (`init_local`, `draw_char_scaled`, `find_pic`, `pic_size`,
    `draw_stretch_pic`, `draw_pic_scaled`, `draw_pic_scaled_col`,
    `draw_tile_clear`, `draw_fill`, `draw_fade_screen`,
    `draw_stretch_raw`; gl3's `flush_batch`, `draw_flash`,
    `draw_frame_buffer_object`, `end_frame`, its palette as
    `gl3_draw.palette` and its counters as a `DrawStats`,
    `gl3_draw.stats`). The characters' texture coordinates are
    `ref_shared.char_tex_coords`; gl1's 256x256 squeeze of a cinematic
    (without non-power-of-two textures) is numpy, checked against the C's
    loop. **Found on the way:** the lighting's step had sliced
    `refdef.dlights`, which the menus' model view leaves None:
    `light.dynamic_lights` guards it (the engine suite's
    `menu_settings_test` caught it), and three of gl1_warp's annotations
    still named `msurface_t` (`check_static`). **Checked:** gl1 and gl3
    frames, the engine suite (`cin_play`, `menu_settings_test`), the
    harnesses; 3 more unit tests.
  - **Done, the warps and sky:** what gl1 and gl3 did alike is
    `client/refresh/warp.py`: `surface_polygon`, `subdivide_polygon`
    (returns the pieces, as positions and st with the centre first and the
    first corner again last) and a `SkyBox` (`set`, `clear`,
    `add_polygon`, which clips to the faces, `face_visible`, `show_all`,
    `nothing_visible`). The sky box's corners stay each renderer's: gl1's C
    works them out in doubles, gl3's in floats. gl3 now sums a sky
    polygon's corners one by one, as the C and gl1, not with numpy's sum.
    `gl1_warp.py` and `gl3_warp.py` are PEP 8 (`subdivide_surface`,
    `emit_water_polys`, `add_sky_surface`, `clear_sky_box`,
    `draw_sky_box`, `set_sky`; gl1's `turbsin`, `load_turbsin`).
    **Checked:** gl1 and gl3 frames on base1, base3 and space (its sky
    rotates), identical; 3 unit tests (`test_warp`).
  - **Timedemo, for `gl1_buffer`, the lighting, the 2D drawing and the
    warps:** gl1 57.2 fps against 57.1 for the commit before them, gl3
    (with `r_vsync 0`, else it is held at 60) 104.4 against 103.5, the
    trees' runs taken in turn. The buffer compares its types as plain ints.
  - **Done, the alias models:** what gl1 and gl3 did alike is
    `client/refresh/mesh.py`: `cull_alias_model` (returns whether it is
    culled and the box), `shade_light` (shells, full light, the light
    point and the weapon's `r_lightlevel`, minlight, glow, gl1's overbright,
    IR goggles), `shade_dots`, `shade_vector`, `select_skin`,
    `check_frames`, `frame_lerp`, `lerp_vertices` and the normals' dot table.
    `gl1_mesh.py` and `gl3_mesh.py` are PEP 8 (`draw_alias_model`; gl3's
    `draw_alias_shadows`, `reset_shadow_alias_models`,
    `shutdown_meshes`); the light, dots and shadow vector are passed, not
    module globals. Their fans and strips stay each renderer's (their C
    orders the strips' triangles differently). **Checked:** gl1 and gl3
    frames, also with `gl_shadows 1` and `gl_lefthand 1`, identical;
    timedemo (`r_vsync 0`, the trees in turn) gl1 78.1 against 78.0 fps,
    gl3 106.9 against 106.5; 5 unit tests (`test_mesh`).
  - **Done, the world and brush models:** `gl1_surf.py` and `gl3_surf.py`
    in PEP 8 (`draw_world`, `draw_brush_model`, `draw_alpha_surfaces`,
    `mark_leaves`; gl3's `surf_init`, `surf_shutdown`). What they did
    alike is in `files/surf.py`: `brush_model_bounds`, `view_in_model`,
    `faces_view` (the back-face test), `plane_side`, `mark_leaves` (the PVS,
    with two clusters ORed). gl1's lightmap state is a `LightmapState`, its
    changed areas `_Rect`s (`join`). **Checked:** gl1 frames on base1 and
    base3, with and without multitexturing, identical; gl3's on base1
    identical and on base3 each frame one of the runs' (the driver's
    variants); the engine suite; timedemo gl1 76.8 against 76.5 fps, gl3
    105.4 against 102.9.
  - **Done, the images:** what gl1 and gl3 did alike is
    `client/refresh/image_cache.py`: an `ImageCache` (the slots, `find`,
    `free_slot`, `free_unused`, `has_free_space`, `shutdown`), the texture
    modes' table, `unfiltered` (r_2D_unfiltered and the lerp lists),
    `whiten_crosshair`, `is_npot`. `gl1_image.py` and `gl3_image.py` are PEP
    8 (`bind`, `texture_mode`, `load_pic`, `find_image`, `register_skin`,
    `free_unused_images`, `image_has_free_space`, `image_list_command`,
    `shutdown_images`; gl1's `tex_env`, `mbind`, `select_texture`,
    `enable_multitexture`, `reset_texture_state`, `upload_32`,
    `init_images`, its `Image` and `palette`/`gamma_table`; gl3's
    `bind_lightmap`, `scrap_init`, `scrap_upload`). gl1's uploads return an
    `Upload` (alpha, the uploaded size, paletted), not module globals.
    **Checked:** gl1 and gl3 frames, gl1's also with multitexturing off,
    `r_scale8bittextures 1`, `r_2D_unfiltered 1`, and without
    non-power-of-two textures (forced: the resizing and hand-made
    mipmaps), identical; timedemo gl1 78.2 against 78.1 fps, gl3 106.2
    against 105.7; 5 unit tests (`test_image_cache`; gl1's mipmaps
    against the C's loop).
  - **Done, gl3's shaders:** `gl3_shaders.py` in PEP 8 (`init_shaders`,
    `recreate_shaders`, `shutdown_shaders`, `update_ubo_common`,
    `update_ubo_2d`, `update_ubo_3d`, `update_ubo_lights`); the GLSL sources
    are UPPER_CASE constants, unchanged (checked equal; `pyproject.toml` lets
    their long lines be), the uniform block checks one `_bind_block`, the
    seventeen programs a table. **Changed on purpose:** the uniform buffers
    are made at their size in bytes (the port gave their count of floats;
    each update made them whole anyway). **Checked:** gl3 frames,
    identical, no warnings.
  - **Done, gl3's main module and its header:** `gl3_main.py` and
    `gl3/header/local.py` in PEP 8.
    - **The header:** `Config`, `ShaderInfo`, `Shaders` (the seventeen
      programs by name, in the order they are made), `State` (what is bound,
      the post-processing framebuffer, the vertex arrays, the uniform
      buffers; `use_program`, `bind_vao`, `bind_vbo`, `bind_ebo`,
      `select_tmu` and `forget_bindings` are its methods, so the modules no
      longer import `gl3_main` on each call), `DrawCommand` (it holds its
      `ShaderInfo`, not an index into the state), `Image`, `LightmapState`,
      `Attribute` (an `IntEnum`), and the uniform buffers' indices.
    - **`DrawFlag` is a class of plain ints, not an `IntFlag`:** the
      flags are tested for each draw command, and `IntFlag`'s operators are
      about thirty times slower (0.6 against 0.02 µs).
    - **The main module:** its state is `config`, `state`, `cvars` (a
      `Gl3Cvars`, fields named after the cvars, made from a table), `view`
      (a `View`: the world model, the refdef, the view's vectors, frustum,
      PVS clusters and frame counts), `vid` and the 3D `batch` (a `Batch`:
      `add`, `draw`, `set_model_matrix`). Functions: `init`, `shutdown`,
      `set_mode`, `begin_frame`, `render_frame`, `render_view`,
      `draw_entities`, `draw_beam`, `draw_sprite_model`, `draw_null_model`,
      `draw_particles`, `perspective`, `entity_matrix`, `set_palette`.
    - **The entry point** is `get_ref_api` in both renderers (and at its
      caller in `client/vid/vid.py`).
    - **Checked:**
      - gl3 frames identical on base1, base3 and space, with `r_shadows 1`
        and `hand 1`, and with every view as if under water (the
        post-processing framebuffer);
      - `gl_strings`, `imagelist`, `modellist`, `r_speeds`, the shader and
        filter cvars, `vid_restart` and `screenshot` run cleanly;
      - gl1 frames identical;
      - timedemo (`r_vsync 0`, the trees in turn) gl3 63.8 against 60.4
        fps;
      - 6 unit tests (`test_gl3_batch`: the fans' and strips' triangles,
        joining draws, the copies, the entity matrix).
  - **Done, gl1's main module:** `gl1_main.py` in PEP 8, laid out as
    gl3's.
    - **Its state:** `config` (a `Config`: the GL strings and what is
      used: `npot_textures`, `paletted_texture`, `point_parameters`,
      `multitexture`, `tile_rendering`, ...), `state` (a `State`:
      `current_textures`, `current_tmu`, `table_16_to_8`, the stereo eye,
      ...), `cvars` (a `Gl1Cvars` from a table), `view` (a `View`, with
      the world's matrix and gl1_ztrick's frame), `vid`, `raw_palette`.
      Both are made again by `init`, as the C's are zero when the renderer
      is loaded again.
    - **Stereo:** `StereoMode` and `SpecialBuffer` are `IntEnum`s;
      `special_buffer`, `_anaglyph_colors`, `_interleave_stencil`, and
      `_begin_stereo_eye`/`_end_stereo_eye` around `render_view`.
      `begin_frame` calls `set_gl_2d` (the C repeated it inline, with a
      FIXME).
    - **The rest:** `_probe_extensions` (the extensions' report as before,
      line for line), `_draw_arrays` (the client-side arrays each draw
      enabled and disabled), `draw_sprite_model`, `draw_null_model`,
      `draw_beam`, `draw_particles` and `draw_particle_triangles`,
      `poly_blend`, `set_perspective`, `clear`, `set_palette`.
    - **Moved:** the missing-texture and particle images are
      `gl1_misc.notexture` and `gl1_misc.particle_texture`, as in gl3.
    - **Kept from the C:** the anaglyph letters' switch falls through,
      so a letter's colour bits are its count from the end of "BGCRMY",
      not what the C's comments say ("r" is green and blue, "c" red). The
      eyes are taken the other way round too (the first letter is the
      right eye's), so the default "rc" still gives a red left eye and a
      cyan right one. It's what players see; the unit tests record it.
    - **Checked:**
      - gl1 frames identical on base1 and base3; with multitexturing and
        point parameters off; with `r_shadows 1`, `gl1_stencilshadow 1`,
        `hand 1` and `gl1_ztrick 1`; under water (`gl1_waterwarp`); in
        the stereo modes 2, 3, 5 and 6 (each changing the picture);
      - the start-up's console output identical;
      - the console commands, the filter and particle cvars, a stereo
        change restarting the video, and `screenshot` run cleanly;
      - timedemo (`r_vsync 0`, the trees in turn) 45.0–45.6 fps against
        44.7–45.2;
      - 19 unit tests (`test_gl1_main`).
  - **Found, not a code problem:** the frame comparisons have two
    variants a run, from either tree, with the same texture uploads and
    the same scenes (both logged): the driver's. The entity sort by
    address (`cl_view.sort_entities`, as the C's by pointer) was suspected
    and isn't the cause; it stays.
  - **Done, `common`'s `shared` and its header:** `common/shared/shared.py`
    is gone, split by what it holds; `common/header/shared.py` in PEP 8.
    - **`common.mathlib`** (the vectors and angles, with the header's
      vector macros): `vector_copy`, `vector_add`, `vector_subtract`,
      `vector_ma`, `vector_scale`, `dot_product`, `cross_product`,
      `vector_length`, `vector_normalize`, `vector_normalize_to`,
      `vectors_equal`, `angle_vectors`, `vector_to_angles` (the C's
      AngleVectors2), `rotate_point_around_vector`, `perpendicular_vector`,
      `lerp_angle`, `angle_mod`, `angle_to_short`, `short_to_angle`,
      `to_short` (`cl_input`'s copy of it is gone), `box_on_plane_side`,
      `closest_point_on_bounds`, `clamp`, `larger` (the C's Q_max: the
      second when equal), `next_pow2`, `next_pow2_above`, `ORIGIN`.
      - **Kept from the C:** they still write into an output vector the
        caller passes (numpy's `out=`): the outputs are the entities'
        float32 arrays, often an input too, and the C's float32 rounding
        (prediction, demos, the harnesses) depends on their type. The
        arithmetic is the C's, element by element.
    - **`common.stringlib`:** `parse_token` (COM_Parse), `caseless_equal`
      (Q_stricmp and Q_strcasecmp as a bool: its 50 callers' `== 0`, `!= 0`
      and `not` rewritten), `parse_int`/`parse_float` (atoi and atof),
      `find_caseless`, `delete`, `insert`, `is_digits`, `find_first_of`,
      `find_last_of`, `word_count`, `strip_extension`, `split_extension`,
      `file_extension`.
    - **`common.infostring`:** `value_for_key`, `set_value_for_key`,
      `remove_key`, `is_valid`, `is_valid_pair`, with the C's limits.
    - **The header:** the structs are slotted dataclasses (`eq=False`:
      compared by identity, as before): `Cvar`, `Plane`, `InlineModel`,
      `CollisionSurface`, `MapSurface`, `Trace`, `PmoveState`, `UserCmd`,
      `Pmove`, `EntityState` (its copy is `copy_from`), `PlayerState`.
      Their fields keep the C's names: the save games find them by name.
      `Multicast`, `PmType`, `TempEvent` and `EntityEvent` are `IntEnum`s
      without their members' prefixes (`TempEvent.GUNSHOT`); their
      `.value`s and the game's aliases of them (`MULTICAST_PVS`,
      `TE_SPARKS`, ...) are gone; `statusbar_space`. The constants are the
      C's, checked value for value; the assembler offsets, `VIDREF_*`,
      `M_PI`, the C types and the unused string list are gone.
    - **Elsewhere:** the byte order helpers became `struct` and
      `socket.htons` at their callers; Swap_Init's report is
      `clientserver.print_byte_order`.
    - **Fixed:** `setmaster` with a port of 0 set the master's port from
      `BigShort` of an int (a `TypeError`): it is the default port, in
      network order, as the C's (a unit test, `test_server_console`).
    - **Checked:**
      - the fake-clock game log on base1 identical (the enums printed as
        numbers); gl1 and gl3 frames identical on base1;
      - the engine suite and the harnesses (cmharness 4001 lines,
        pmharness 14290 lines) match;
      - timedemo (`r_vsync 0`, the trees in turn, eight pairs) gl1
        72.8–79.0 fps against 75.0–78.6 (means 76.4 and 76.7, within the
        runs' noise), gl3 110–113 against 109–112;
      - 18 unit tests (`test_shared`: every helper, the float32 results
        bit for bit), which replace `tests/unit_shared.py`.
- [ ] **9. Final layout and packaging**
  - [x] **`q2data` installable on its own:** the root `pyproject.toml`
    has the packaging metadata (`[project]`, setuptools, version 0.1.0,
    Python 3.12 and later, GPL-2.0-or-later with `gnu.txt`), and it
    packages `q2data` alone, with a `py.typed` marker. `pip install .`
    from a checkout installs it; it depends on numpy and Pillow only.
    - **Checked:** the wheel holds only `q2data`; installed into a new
      virtualenv outside the repository, its 71 tests (`test_bsp`,
      `test_entities`, `test_filesystem`, `test_images`, `test_pak`,
      `test_models`, `test_sound_cinematic_demo`, with `builders.py`) pass
      against the installed copy.
  - [ ] **Package layout and entry points** (`python -m quake2`): put off
    for now (decided 2026-12-05). The engine packages stay at the root and
    run with `python main.py` from a checkout. Moving them under one
    `quake2` package matters only once the game is to be installed (generic
    top-level names like `common` and `game` would clash in
    `site-packages`); when that happens, it is a step on its own, an import
    rewrite and nothing else, checked with the game-log, frame and
    timedemo comparisons.
  - [x] **Docs cleaned up:**
    - **`readme.md`:** says the rework is done, lists `q2data/`, and
      describes `backends/` as it is now (the window and input events over
      pyglet, the key codes; there is no `sdl.py`).
    - **`AGENTS.md`:** the history section says all of the engine is
      reworked, and names the two traces of the C port kept on purpose: the
      Yamagi file names, and the `common_h`-style aliases of the header
      modules (whose names clash with the packages).
    - **`devdocs/gl3_notes.md`:** rewritten from the bring-up journal into
      notes on the renderer as it is: the PyOpenGL pitfalls, the matrices,
      the state cache, 2D batching (with Yamagi's flush quirk, kept), the
      defaults and uploads that show in the pixels, the post-processing
      framebuffer, the shaders, and checking by readback. Dropped: the
      pygame buffer probes (the window is pyglet's), gl3's reliance on gl1
      state (gone), the open si2D bug (it was the offsets of 1.1), and
      scripts that no longer exist. Every name in it was checked against the
      code.
    - **`game/savegame/layout.py`:** the last `Q2PORT` comment in the
      engine is gone. `Q2PORT_NOMOUSE` and `Q2PORT_NOFOCUS` stay: they are
      environment variables the tests set.

## Following Yamagi

- **What we take from upstream:** Yamagi's features and bug fixes, by
  hand: read the C change, then write the Python way.
- **What is no longer needed:** the function-level tracking scripts
  (`scripts/yq_*.py`) and `devdocs/yquake2_plan.md`. They stay as history.
- **Upstream's version:** the `yquake2/` checkout (pinned at `4e2ad5e7`)
  stays as the reference for behaviour.
- **Bugs this branch finds that the `yquake2` branch shares:** listed in
  `devdocs/yquake2_fixes.md`, to apply there.

## Risks

- **Gameplay drift:** reworking the game and monster code can change
  behaviour in small ways. The checks against it are `monster_all`,
  `state_trace`, the harnesses, and comparing traces before and after each
  game step.
- **Save compatibility:** saves store C struct layouts and function names.
  The name tables have to be complete before game names change. Test with
  saves made on the current code.
- **Performance:** objects and attribute access can be slower than module
  globals in hot loops. Measure with `timedemo` and fix the hot spots
  (numpy, local variables) rather than keeping globals.
- **Size:** about 133,000 lines; game 48k, client 59k, common 16k, server
  7k. Steps 7 and 8 are the largest. They may need splitting further when
  reached.
