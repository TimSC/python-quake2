# Pythonic branch plan, part 2: the layout

`devdocs/pythonic_plan.md` reworked the code inside every file into PEP 8 and
idiomatic Python. The layout around it is still the C's: file names and
folders follow Yamagi's source files, C-named compatibility layers remain,
and much of the state lives in module-level singletons. This plan reorganizes
the project so that its structure is Pythonic too: merging, splitting and
renaming modules, functions, classes and variables.

The rules of the first plan still hold (see `AGENTS.md`, and the Fixed
interfaces table in `devdocs/pythonic_plan.md`):

1. **External interfaces stay the same:** the protocol, game data and map
   formats, entity keys and class names, save games, demos, console commands
   and cvars, the command line, the files the game writes, and what the player
   sees and hears.
2. **The game keeps working after every step,** and the timedemo doesn't get
   slower.

## What is still C-shaped

Measured on 2026-12-05.

### Dead C files

42 tracked C files outside the reference checkouts are leftovers of id's 3.21
source, and nothing reads them:

- `client/`: `adivtab.h`, `asm_i386.h`, `block16.h`, `block8.h`,
  `cdaudio.h`, `console.h`, `input.h`, `keys.h`, `qmenu.h`, `screen.h`,
  `sound.h`, `vid.h`;
- `client/refresh/gl1/`: `anorms.h`, `gl_local.h`, `qgl.h`;
- `game/`: `g_local.h`, `game.def`, `game.dsp`, and the 22 `m_*.h` files;
- `server/server.h`.

These are exceptions and stay until they are replaced:

- `client/refresh/gl1/warpsin.h`, which `gl1_warp.py` parses at startup;
- `client/refresh/gl1/anormtab.h`, which `client/refresh/mesh.py` parses;
- `client/anorms.json`, which `common/sizebuf.py` reads from the client's
  folder.

`tests/harness/stubs.h` belongs to the C harnesses and stays.

### C-named compatibility layers

- **`common/cvar.py`:** `Cvar_Get`, `Cvar_Set` and the rest are a thin layer
  over `common.cvars.CvarRegistry`. There are 264 calls in 39 files.
- **`common/cmdparser.py`:** `Cmd_*` (135 calls in 21 files) and `Cbuf_*`
  (61 calls in 18 files) are a thin layer over
  `common.commands.CommandSystem`.
- **`client/ref.py`:** `RefImport`'s fields are the C's names (`Sys_Error`,
  `Cmd_AddCommand`, ...).
- **`common/engine.py`:** it still describes itself as reached "through
  `common.engine.engine` until their callers are given the engine".
- **Lint exemptions:** these layers account for most of the 183
  `noqa: N8xx` comments. Most of the rest are the `SP_*` spawn functions
  and gl1/gl3's `Mod_*`.

### Names and folders from the C

- **Module prefixes:** modules still carry their C file's prefix where the
  package already gives the context: `server/sv_*.py`, `client/cl_*.py`,
  `game/g_*.py`, `client/refresh/gl1/gl1_*.py` and
  `client/refresh/gl3/gl3_*.py`.
- **`header/` packages:**
  - `common/header/common.py` and `shared.py`;
  - `server/header/server.py`;
  - `client/header/client.py` and `keyboard.py`;
  - `game/header/game.py` and `local.py`;
  - the renderers' `header/`.

  Because these share their names with packages, about 115 imports alias
  them (`common_h`, `client_h`, `game_h`, `server_h`).
- **Monsters:** each has a folder with two modules, such as
  `game/monster/soldier/soldier.py` and `soldier_h.py` (its frame numbers).
  `boss3/` holds three monsters.
- **Misplaced modules:**
  - the player's animation frames are in `game/monster/misc/player.py`;
  - monster movement is in `game/monster/misc/move.py`;
  - `common/shared/` holds only `flash.py` and `rand.py`;
  - `backends/generic/misc.py` is 15 lines.

### Splits that follow C files rather than ideas

**Pairs and trios that are one thing:**

- `common/net_channel.py` and `common/netchan.py` (the channel, and its
  sending side);
- `common/cvar.py` and `common/cvars.py`;
- `common/cmdparser.py` and `common/commands.py`;
- `common/frame.py`, `common/frame_timing.py` and `common/engine.py` (the
  engine and its loop);
- `common/argproc.py` and the command line handling in `frame.py`;
- `client/sound/wave.py` and `q2data.wav` (see `q2data` below).

**gl1 and gl3 duplicates:** lines in common with their counterpart, by
`difflib`:

| Module | Lines | In common |
|---|---|---|
| `gl1_model` / `gl3_model` | 73 / 75 | 46 |
| `gl1_lightmap` / `gl3_lightmap` | 152 / 106 | 51 |
| `gl1_image` / `gl3_image` | 579 / 329 | 152 |
| `gl1_surf` / `gl3_surf` | 631 / 349 | 120 |
| `gl1_warp` / `gl3_warp` | 117 / 117 | 44 |

`gl1_sdl` and `gl3_sdl` are thin layers over `refresh/gl_context.py`.

**Files that hold several things:**

| File | Lines | Holds |
|---|---|---|
| `game/g_misc.py` | 1429 | gibs and debris, the `misc_*` and some `func_*` entities, `path_corner`, `point_combat`, `viewthing`, ... |
| `game/g_func.py` | 1335 | every mover: plats, doors, buttons, trains, rotating, water, timers, killbox, ... |
| `client/refresh/gl3/gl3_main.py` | 1291 | cvars, init and shutdown, frame setup, the post-processing framebuffer, entity drawing |
| `client/refresh/gl1/gl1_main.py` | 1281 | the same for gl1 |
| `client/cl_effects.py` | 1218 | muzzle flashes, entity effects, particle effects |
| `game/player/client.py` | 1128 | |
| `common/header/shared.py` | 887 | constants, enums and the shared dataclasses |

### Module-level singletons

About 30 engine objects are module globals, reached by importing the module:

- **the client:** `cl_main.client`, `cl_view.view` and `scene`,
  `cl_screen.screen`, `cl_console.console`, `cl_lights.light_styles` and
  `dynamic_lights`, `cl_tempentities.temp_entities`;
- **sound:** `client.sound.sound.system`;
- **the renderers:**
  - `gl1_main.ri`, `vid`, `config`, `state` and `view`;
  - `gl1_surf.gl_lms`, `gl1_image.images`, `gl1_warp.sky`;
  - gl3's equivalents;
- **the game:** `g_main.gi`, `glob`, `game`, `level` and `st`;
  `g_ai.last_check`;
- **the window:** `backends.windowing.system`;
- **the engine:** `common.engine.engine`.

`AGENTS.md` says state belongs to objects that are passed in. The window
system is the one true process-wide singleton.

The monsters' `Move` and `Sounds` objects are module-level data, not state,
and stay.

### `q2data`

The library works, and it is installable, but it grew one format at a time:

- **The engine doesn't use all of it.** The engine still does some of
  `q2data`'s work itself, so a file format is read in two places:
  - **Entity strings:** `game/g_spawn.py` parses them with
    `common.stringlib.parse_token`, while `q2data.entities` has its own
    tokenizer (`tokens`) and `parse_entities`, which only the tests use. The
    two tokenizers differ: `parse_token` stops at a NUL and empties a token
    longer than the C's buffer, and `tokens` doesn't.
  - **Demos:** `client/cl_main.py` writes the blocks with its own
    `struct.pack`, and `server/sv_send.py` reads them with its own reads,
    while `q2data.demo` (`iter_demo_blocks`, `write_demo`) is used only by
    the tests.
  - **Cinematics:** `client/cl_cin.py` reads the header and the frame
    commands itself (`_read_long`, its own `struct.unpack`), and uses only
    `q2data.cinematic`'s Huffman tables, not its `CinematicReader`. It also
    checks the PCX identifier by hand before calling `q2data.images`.
  - **Sounds:** `client/sound/wave.py` is a C-style module (its docstring
    is still the C banner) around `q2data.wav`.
- **Inconsistent names for the same job:**
  - **Loading from bytes:** `load_pcx`, `load_wal`, `load_md2`, `load_sp2`
    and `load_bsp`, but also `read_wav_info`, `iter_demo_blocks`,
    `parse_entities`, and the `CinematicReader` class.
  - **Headers:** `bsp.read_header` and `md2.read_header` share a name in
    different modules; `images.read_pcx_header` doesn't follow it.
  - **Sizes:** `wal_size`, `mip_texture_size(data, kind)` and `image_size`.
  - **Main classes:** some are named for the format (`Bsp`, `Md2`, `Wal`)
    and some for the content (`Sprite`, `Image`, `MipTexture`, `WavInfo`).
- **C names in the records:**
  - `md2.TRIANGLE`'s `index_xyz` and `index_st`, `TRI_VERTEX`'s `v`, and
    `ST_VERT`'s `s` and `t`;
  - `Md2.num_xyz`;
  - `Bsp.pop`, and `leafs` beside `leaf_faces`.
- **Modules that hold several formats:**
  - `images.py` (414 lines) holds PCX, WAL, Heretic II's M8 and M32, the
    palette, and Pillow's formats;
  - `pak.py` holds the `Archive` protocol and the zip archives (`.pk3`) as
    well as `.pak`.
- **No public API at the top:**
  - `q2data/__init__.py` exports only `FormatError`, and no module declares
    `__all__`;
  - `binary.py` is an internal helper, but it is public and the engine's
    `collision.py` imports it;
  - there is no `__version__`.
- **Inputs:** `AGENTS.md` says `q2data` takes "bytes, paths, or a `q2data`
  `FileSystem`", but every loader takes only bytes.
- **Checking and formatting:**
  - `ruff format --check` would reformat 10 of its 13 files;
  - the package ships `py.typed`, but nothing runs a type checker on it.
- **Its tests:**
  - they sit among the engine's in `tests/unit/` (`test_bsp`,
    `test_entities`, `test_filesystem`, `test_images`, `test_pak`,
    `test_models`, `test_sound_cinematic_demo`);
  - they share `tests/unit/builders.py` with the engine's tests;
  - nothing runs them against an installed copy.

## What constrains the renaming

- **Save games** store callbacks and monster moves by name, through the
  tables in `game/savegame/tables/` (`functions.py`, and `names.py`, which
  says where each name's function is). A Python function may be renamed or
  moved if its table entry is updated. The stored names (`soldier_die`,
  `soldier_move_stand1`) don't change. Save games also read struct fields
  by name (`game/savegame/layout.py`), so those fields keep their C names
  unless the layout gets a mapping from stored name to attribute.
- **Spawn functions** are found from the entity's class name. `SP_*` can
  become ordinary names, with an explicit class-name → function table.
- **Fixed names:** console commands, cvars and entity class names don't
  change, wherever the code that registers them moves.
- **The C reference:** every reworked module's docstring names the Yamagi
  file it comes from. That docstring, rather than the file name, is how code
  is matched with the C from now on. The `yquake2` branch keeps the
  file-for-file layout for side-by-side reading.

## Steps

Cheapest and most valuable first. Each step lands whole, with every caller
updated in the same change.

1. **Delete the dead C files**
   - Remove the 42 files listed under Dead C files.
   - Turn `warpsin.h` and `anormtab.h` into Python tables beside the code
     that uses them, and move `anorms.json`'s table into `common` (next to
     `sizebuf`), as a Python table.
   - Check: the unit tests; the gl1 and gl3 frames identical (the warp and
     model shading use the tables).
2. **Remove the compatibility layers**
   - Callers use the engine's `CvarRegistry` and `CommandSystem` directly;
     delete `common/cvar.py` and `common/cmdparser.py`.
   - Give `RefImport` ordinary names, and gl1/gl3's `Mod_*` too.
   - Replace `SP_*` with ordinary names and a class-name table.
   - Remove the `noqa: N8xx` comments that no longer apply.
   - Check: the unit tests; the fake-clock game log identical; console
     commands, `cvarlist` and `exec` of a config unchanged.
3. **Merge what belongs together**
   - **To merge:**
     - `argproc.info_print` into `infostring`, with the other info string
       functions;
     - `backends/generic/misc.py` (`binary_dir`) into
       `backends/unix/system.py`, and `backends/generic/` goes;
     - `common/shared/` (`flash.py`, `rand.py`) into `common/`, and the
       package goes.
   - **Looked at, and left apart (2026-12-05):**
     - **`net_channel` and `netchan`:** `net_channel` is the channel itself,
       with no engine imports, and unit tested on its own. `netchan` is the
       engine's side: the socket, the cvars (`showpackets`, `showdrop`,
       `qport`), the console output and the frame time. Merging would give
       the pure module the engine's imports, and an import cycle through
       `frame`. Better names come in step 5.
     - **`frame`, `frame_timing` and `engine`:** the same layering.
       `engine.py` is imported by almost every module, and `frame.py`
       imports the client and the server. Moving the loop into `Engine`
       needs the subsystems passed in, which is step 7's work.
       `frame_timing` stays a pure, tested helper.
     - **`gl1_model` and `gl3_model`, and the other gl1 and gl3 pairs:**
       left for when the renderers became classes (step 7); done since, in
       `client/renderer/common/` (see step 8).
     - **The monsters' frame numbers (`soldier_h.py`, ...):** 4839 lines of
       generated constants, 250 to 500 per monster. Pasted into the monster
       modules, they would bury the code. They stay separate tables, and step 5
       names them for what they are.
   - Check: as for 2.
4. **`q2data`: one library, used everywhere**
   - **One way to do each job:** the engine reads every format through
     `q2data`.
     - Entity strings: `g_spawn` uses `q2data.entities`. First make it one
       tokenizer, with `parse_token`'s C behaviour (the NUL, the token
       length limit) and unit tests for both.
     - Demos: `cl_main`, `sv_send` and `sv_init` use `q2data.demo`, as a
       reader over an open file, block by block, and a writer.
     - Cinematics: `cl_cin` uses `CinematicReader` (made able to read from
       an open file as the frames are needed).
     - Sounds: `client/sound/wave.py` goes; its callers use `q2data.wav`.
     - Pictures: the PCX check moves into `q2data.images`.
   - **One naming scheme:**
     - `load_<format>(data) -> <Format>` reads bytes;
     - `write_<format>(<Format>) -> bytes` writes them;
     - `read_<format>_header(data)` reads a header;
     - `<format>_size(data)` gives a size without decoding;
     - a reader class streams (`DemoReader`, `CinematicReader`).
     So `read_wav_info` becomes `load_wav` (returning `Wav`, with its
     samples), and `iter_demo_blocks` a `DemoReader`. Each module's main
     class is named for its format (`Bsp`, `Md2`, `Sp2`, `Wal`, `Pcx`,
     `Wav`), with a docstring saying what it holds.
   - **Field names that say what they are:**
     - `md2`'s `index_xyz` and `index_st` become `vertex_indices` and
       `texcoord_indices`, and `v` becomes `position`;
     - `num_xyz` becomes `num_vertices`;
     - `Bsp.pop` gets a name and a comment;
     - `leafs` becomes `leaves`, with `leaf_faces` and `leaf_brushes`
       unchanged.
     The on-disk layouts (the dtypes' types, order and sizes) don't change.
   - **Modules split by format:**
     - `images.py` becomes `image.py` (the `Image` they all return),
       `pcx.py` (with `colormap.pcx`'s palette), `wal.py`, `miptex.py` (M8
       and M32), and `pictures.py` (TGA, PNG and JPG through Pillow);
     - `pak.py` becomes `archives.py` (the `Archive` protocol, `.pak` and
       zip archives);
     - `binary.py` becomes the private `_binary.py`, and `collision.py`
       stops importing it.
   - **A public API:**
     - each module declares `__all__`;
     - `q2data/__init__.py` re-exports the main classes, the loaders and the
       writers, so `from q2data import load_bsp, FileSystem` works;
     - add `__version__`, matching `pyproject.toml`.
   - **Inputs:** keep the loaders bytes-only, and give `FileSystem` the
     convenience instead, e.g. `fs.load(name, load_md2)`. Correct the
     "bytes, paths, or a FileSystem" line in `AGENTS.md` to match.
   - **Quality:**
     - `ruff format` the package;
     - run mypy (strict) or pyright on it, and add the checker to
       `requirements-dev.txt`;
     - move its tests to `tests/q2data/`, with their own fixture builders
       built only on `q2data`'s writers;
     - add a script that builds the wheel, installs it in a new virtualenv
       and runs those tests there (as was done by hand for step 9 of the
       first plan).
   - **Version:** bump `q2data`'s version (renamed functions break its
     users); the engine is its only user so far.
   - Check: the `q2data` tests against the installed wheel; the unit tests;
     the fake-clock game log identical (entity spawning); demos recorded
     before the step play the same, and a new recording matches the old byte
     for byte; cinematics play (`tests/cin_play.py`); the gl1 and gl3 frames
     identical; the timedemo (the demo reader and the model loaders are on
     its path).
   - This step is independent of the others: it can be done at any time,
     and it is small enough to do early.
5. **Rename and move: the package layout**
   - Drop the prefixes (`sv_`, `cl_`, `g_`, `gl1_`, `gl3_`) and flatten the
     `header/` packages into modules named for what they hold (`state.py`,
     `protocol.py`, `constants.py`, ...), so the `*_h` aliases go.
   - Move the engine under one `quake2` package, with `python -m quake2` and
     an entry point. This is the step 9 item the first plan put off. Doing
     it here means every import is rewritten once, not twice. `main.py`
     stays as a thin launcher.
   - Update the save-game name tables (`names.py`) for every moved function.
   - Check: everything above, plus loading saves made before the step, and
     demos recorded before it.
   - **Target layout** (a sketch; settle the names while doing it):

     ```
     quake2/
       engine/            (common/) engine.py: the Engine and its loop
         console/         commands.py, cvars.py, printing.py (clientserver)
         protocol/        constants.py (header/common), messages.py (sizebuf),
                          entity_delta.py, player_delta.py, usercmd_delta.py
         net/             channel.py, addresses
         collision.py, player_movement.py (pmove), filesystem.py,
         vectors.py (mathlib), text.py (stringlib), infostring.py,
         random.py, crc.py, md4.py
       server/            commands.py, connectionless.py, entities.py, game.py,
                          send.py, world.py, save.py, state.py (header/server)
       client/            effects.py, prediction.py, parse.py, screen.py, view.py,
                          state.py (header/client), menu/, sound/, input/, vid/
         renderer/        (refresh/) the shared models, images, light, warp
           gl1/  gl3/     draw.py, images.py, surfaces.py, ...
       game/
         entities/        movers, doors, trains, gibs and debris, misc,
                          targets.py, triggers.py, turret.py
         monsters/        soldier.py, ... (frames inside), movement.py, ai.py
         player/          client.py, weapon.py, view.py, hud.py, frames.py
         savegame/
       platform/          (backends/) system.py, network.py, windowing.py, keys.py
     q2data/              unchanged
     ```
6. **Split the large files**
   - `g_misc` and `g_func` by entity family.
   - `gl1_main` and `gl3_main` by responsibility.
   - `cl_effects`: muzzle flashes, entity effects and particles.
   - `header/shared.py`: constants, enums and dataclasses.
   - `game/player/client.py` where it divides cleanly.
   - Check: as for 2 and 3.
7. **Objects instead of singletons**
   - Each renderer becomes a class (`GL1Renderer`, `GL3Renderer`) that owns
     its state, cache and sky; the client holds the one in use.
   - The client's screen, view, console, lights, temp entities and sound
     system hang off the `Client` object and are passed in. The game's
     `game`, `level`, `gi` and spawn temporaries hang off one game object.
   - The `Engine` is passed to the subsystems instead of imported.
   - The window system stays a process-wide singleton, with a comment
     saying why.
   - This is the largest step, and the one with real design work. Do it
     one subsystem at a time, renderers first; the earlier steps are mostly
     mechanical.
   - Check: everything, with timedemo pairs for each renderer (attribute
     lookups through an object instead of a module global must not make
     the frame slower).

## Checks for every step

- `env/bin/python -m pytest tests/unit`.
- `tests/run_all.sh` and `tests/harness/run.sh`, with the game data.
- The fake-clock game log on base1 compared with the tree before the step.
- gl1 and gl3 frames compared with the tree before the step.
- `timedemo` (`+demomap demo1.dm2 +timedemo 1`, `r_vsync 0`), in pairs,
  for anything in a frame path.
- `ruff check .`.

Renames are done with token-based scripts, not text search and replace, so
that strings (cvar names, command names, save-game names) are never touched
by accident.

## Risks

- **Save games:** a moved or renamed callback that misses its table entry
  breaks loading only for saves that use it. Load saves made before each
  step, on several maps, mid-fight.
- **Hidden name lookups:** `getattr` and string-keyed tables (save games,
  spawn functions, the menus, the console commands) don't show up as
  imports. Search for them before each rename.
- **Speed:** moving hot-path state from module globals to objects, and
  merging renderer modules, can slow the frame. Measure each step.
- **Churn:** steps 3, 5 and 6 touch most files. Each lands whole, and nothing
  else rides along in the same change.

## Progress

- [x] **1. Delete the dead C files:** done.
  - 42 files deleted: the id 3.21 headers in `client/`, `client/refresh/gl1/`
    and `game/` (with all 24 `m_*.h`), `game.def`, `game.dsp` and
    `server/server.h`.
  - The three tables read at startup are Python modules now:
    - `client/refresh/gl1/warp_sine.py` (`WARP_SINE`, was `warpsin.h`);
    - `client/refresh/normal_dots.py` (`NORMAL_DOTS`, was `anormtab.h`);
    - `common/vertex_normals.py` (`VERTEX_NORMALS`, was
      `client/anorms.json`).

    The numbers are written exactly as they were in the files, so the
    values are identical: checked against the old parsers, bit for bit.
  - **Checked:**
    - the unit tests;
    - the fake-clock game log on base1 identical;
    - gl1 and gl3 frames identical on base1 (41 of 41 each).
- [x] **2. Remove the compatibility layers:** done.
  - **`common/cvar.py` and `common/cmdparser.py` are gone.** Their callers
    use `engine.cvars` (`CvarRegistry`) and `engine.commands`
    (`CommandSystem`), as `engine.cvars.get(...)` and
    `engine.commands.add_text(...)`.
    - The calls were rewritten by a token-based script, so strings and
      comments were untouched.
    - Tests patch the registries' methods (`monkeypatch.setattr(engine.cvars,
      "get", ...)`) or swap in a registry (`monkeypatch.setattr(engine,
      "cvars", registry)`).
  - **What the shims did themselves moved:**
    - the cvars' console commands: `Engine.register_cvar_commands`;
    - the command line's `+set` and `+` commands: `frame.add_early_commands`
      and `frame.add_late_commands`;
    - map name completion: `cl_keyboard`;
    - `CvarRegistry.user_info()` and `server_info()`;
    - `Cvar_ForceSet`: `engine.cvars.set(name, value, force=True)`.
  - **`RefImport`** has snake_case fields (`error`, `add_command`,
    `cvar_get`, `load_file`, `mode_info`, ...), and the two unused ones
    (`Com_VPrintf`, `FS_Gamedir`) are gone.
  - **Other renames:**
    - the `SP_<classname>` spawn functions are `spawn_<classname>`; the
      `SPAWNS` table maps class names to them as before;
    - gl1's and gl3's `Mod_*`, `RI_*` and `GL3_*` model functions are
      `init_models`, `cluster_pvs`, `model_list_command`,
      `free_all_models`, `begin_registration`, `register_model` and
      `end_registration`;
    - the server's `SV_Init`, `SV_Frame`, `SV_Shutdown`,
      `SV_ConnectionlessPacket`, `SV_Nextserver` and
      `SV_InitOperatorCommands` are `init`, `run_frame`, `shutdown`,
      `connectionless_packet`, `next_server` and `init_operator_commands`.
    - The save games' `SP_CreateCoopSpots`-style names were left: they are
      stored names, already mapped in `names.py`.
  - **Lint exemptions:** the `noqa` comments ruff reported unused (RUF100)
    are gone: 151 of them. The one `noqa: N8xx` left in the engine is a save
    game field (`savedFlags`).
  - **Unchanged:** the console messages that name C functions
    (`"Cbuf_AddText: overflow"`, ...). They are output, which stays the
    same.
  - **Checked:**
    - the unit tests (952), the engine suite (only `static`'s known 14), the
      harnesses (cmharness 4001 lines and pmharness 14290 lines match);
    - the fake-clock game log and the console log on base1 identical;
    - gl1 and gl3 frames identical (41 of 41 each).
- [x] **3. Merge what belongs together:** done, with the merges the step
  lists. The pairs it leaves apart, and why, are under step 3.
  - `common/shared/` is gone:
    - `rand.py` is `common/rand.py`;
    - `flash.py` is `common/monster_flashes.py`, and the monsters import
      `MONSTER_FLASH_OFFSET` from it by name.
  - `backends/generic/` is gone: `binary_dir` is in `common/filesystem.py`,
    the module that uses it for the search path. `cl_keyboard` calls it
    there.
  - `argproc.info_print` is `infostring.print_info`.
  - **Checked:**
    - the unit tests, the engine suite (only `static`'s known 14), the
      harnesses;
    - the fake-clock game log and the console log on base1 identical;
    - gl1 frames identical (41 of 41). The first gl3 run differed in every
      frame by 200 to 600 pixels: the driver's second variant, noted in the
      first plan. A second run was identical (41 of 41).
- [x] **4. `q2data`: one library, used everywhere:** done.
  - **The engine reads through `q2data`:**
    - demos: `q2data.demo`'s `read_block(read)` and `write_block` /
      `write_end` (functions over an open file, not a `DemoReader` class);
    - cinematics: `cl_cin` plays from a `CinematicReader` reading the open
      file as frames are needed. Quake II's errors are kept: a bad frame size
      drops to the console; the file ending mid-frame is fatal (`FS_Read`);
    - entity strings: one tokenizer, `q2data.entities.next_token` (Quake II's
      COM_Parse, with the NUL and the token length limit);
      `stringlib.parse_token` calls it, and `g_spawn` spawns from
      `iter_entities`, one entity at a time, with the old messages;
    - sounds: `client/sound/wave.py` is gone (`q2data.wav`);
    - pictures: `q2data.pcx.is_pcx`.
  - **Modules:** `images.py` is split into `image.py`, `pcx.py` (with the
    palette), `wal.py`, `miptex.py` and `pictures.py`; `pak.py` is
    `archives.py`; `binary.py` is `_binary.py`. There is no `Pcx` class:
    `load_pcx` returns an `Image`.
  - **Names:** `md2`'s fields (`vertex_indices`, `texcoord_indices`,
    `position`, `num_vertices`), `Sp2`/`Sp2Frame`, `WavHeader`/`load_wav`.
  - **API:** `__all__` in every module; `q2data/__init__.py` re-exports the
    main classes, loaders and writers; `__version__` and `pyproject.toml`
    are 0.2.0; `FileSystem.load(name, loader)`.
  - **Quality:** `ruff format`; mypy (strict, configured in
    `pyproject.toml`, in `requirements-dev.txt`) passes; the tests are in
    `tests/q2data/` with `builders.py`; `scripts/test_q2data_wheel.sh`
    passes (76 tests against the installed wheel).
  - **Checked:**
    - the unit tests (960), ruff, mypy, and the wheel's tests;
    - the engine suite (only `static`'s known 14; `check_static` learned
      `def f[T]`), the harnesses;
    - the fake-clock game log and console log on base1 identical;
    - a demo recorded on the fake clock identical to the old tree's, byte
      for byte (40221 bytes);
    - `cin_play` (82 frames);
    - gl1 and gl3 frames identical (41 of 41 each);
    - the timedemo: 78.6 fps against 78.3 before.
  - **Later, ready for PyPI:**
    - `q2data/README.md` is the package's description; `pyproject.toml`
      reads it, takes the version from `q2data.__version__` (one place),
      and has classifiers and the source URL. The wheel and the sdist hold
      only `q2data`, its README, `py.typed` and the licence.
    - Every archive (`PakArchive` too) and the `FileSystem` can be closed,
      and used in `with`; the engine closes any archive, not only zips.
    - `write_m8` and `write_m32`, so the tests build those textures as
      they do the other formats.
    - `format_entities` refuses a key or value the parser can't read back
      (a `"`, a NUL, too long) instead of writing a broken string.
    - `Bsp.texture_names` uses the module's `texture_names` (one way);
      `from __future__ import annotations` is gone (`Self` for the
      classmethods).
    - The tests cover 98% of `q2data`'s branches (92% before): the 2- and
      4-bit and 32-bit PCX, `load_wav`, the archives' sizes, closing and
      damaged members, and the loaders' error checks (105 tests).
    - **Checked:** the unit tests (996), ruff, mypy, the wheel's tests,
      the engine suite (only `static`'s 14).
    - **Then simplified:** one header check each for M8/M32 and WAL (the
      loaders and the `*_size` functions shared copies), one way to open a
      picture with Pillow, one zip lookup (`ZipArchive.info`), one pack
      directory reader for files and bytes, the PCX loader reading its
      palette with `load_palette`, and the MD2 skins read as records. The
      error messages are unchanged: the engine prints them.
- [x] **5. Rename and move: the package layout:** done, in two checked
  parts.
  - **(a) One package:** `backends`, `client`, `common`, `game` and `server`
    moved under `quake2/`. `python -m quake2` starts the game; `main.py` is
    the thin launcher. `binary_dir()` (where `-portable` files go) is the
    directory holding the package, so it is the same however the game is
    started.
  - **(b) Names:**
    - `quake2/engine/` (was `common/`), `quake2/platform/` (was
      `backends/` and `backends/unix/`), `quake2/client/renderer/` (was
      `client/refresh/`), `quake2/game/monsters/` (was `game/monster/<name>/`,
      one module per monster plus `<name>_frames.py`);
    - the `cl_`, `sv_`, `g_`, `gl1_` and `gl3_` prefixes are gone
      (`client/main.py`, `server/send.py`, `game/items.py`,
      `renderer/gl3/draw.py`, ...);
    - the `header/` packages are gone: `engine/protocol.py` and
      `engine/shared.py`, `client/state.py`, `client/key_numbers.py`,
      `server/state.py`, `game/edict.py` and `game/local.py`,
      `renderer/gl1/polygons.py`, `renderer/gl3/vertices.py`, `state.py`
      and `hmm.py`;
    - and: `argproc` → `command_line`, `clientserver` → `printing`,
      `mathlib` → `vectors`, `pmove` → `player_movement`, `sizebuf` →
      `messages`, `stringlib` → `text`, `cl_input` → `move_commands`,
      `ref` → `scene`, `ref_dispatch` → `dispatch`, `ref_shared` →
      `renderer/shared`, `refresh/renderer` → `renderer/interface`,
      `sv_game` → `game_imports`, `g_ai` → `monsters/ai`, `g_monster` →
      `monsters/common`, `monster/frames` → `monsters/animation`,
      `monster/misc/move` → `monsters/movement`, `monster/misc/player` →
      `player/frames`, and the `float` monster → `floater` (its class is
      `monster_floater`; `float` shadowed the builtin).
  - **How:** a token- and ast-based script rewrote every import, the names
    the modules are used by, and module-path strings (the `SPAWNS` and
    `names.SAVED` tables now name modules relative to `quake2.game`). A
    module imported by its old C-style name took its new name unless that
    name was already used in the file; then the old name stays as an alias
    (about 70 imports: `text as stringlib`, `shared as ref_shared`,
    `state as client_h`, ...). They go when those files are reworked.
  - **Left from the sketch:** the deeper sub-packages (`engine/console/`,
    `engine/protocol/`, `engine/net/`, `game/entities/`) were not made: each
    would hold two or three modules. Step 6's splits may justify them. There
    is no installed entry point: `pyproject.toml` packages `q2data` only, and
    the engine is not installable yet.
  - **Found on the way:** loading a save made while quad damage or
    invulnerability was running crashed (`remaining & 4` on a float); the
    C's `int` truncation is kept now, with a unit test. The `yquake2`
    branch has it too (`devdocs/yquake2_fixes.md`).
  - `tests/check_static.py` skips `__main__.py`, and `__main__.py` has a
    `__name__` guard: importing it started a full game, with sound.
  - **Checked (each part):** the unit tests (965), ruff, the engine suite
    (only `static`'s known 14), the harnesses; the fake-clock game log and
    console log on base1 identical; a demo recorded on the fake clock
    identical byte for byte; gl1 and gl3 frames identical (41 of 41 each);
    the timedemo as fast (64 fps against 62, the machine busy); a save made
    by the tree before (b), loaded by both trees: the next 190 game frames
    identical.
- [x] **6. Split the large files:** done.
  - **The splits:**
    - `game/func.py`: the machinery to `movers.py`, doors (with water and
      secret doors) to `doors.py`, trains to `trains.py`; `func.py` keeps
      plats, rotating brushes, buttons, timers, conveyors and the killbox.
    - `game/misc.py`: gibs, debris and explosions to `gibs.py`, the clock
      to `clock.py`, the decorations to `props.py`.
    - `client/effects.py`: `muzzle_flashes.py` and `entity_effects.py`.
    - `renderer/gl1/main.py`: `entities.py` (models, sprites, beams,
      particles), `stereo.py`, `startup.py` (modes, extensions, init and
      shut down). The state stays in `main.py`; the new modules use it as
      `main.state`, `main.cvars` (step 7 replaces these with an object).
    - `renderer/gl3/main.py`: `batching.py` (the draw command batches),
      `entities.py`, `startup.py`, as gl1's.
    - `game/player/client.py`: `spawn_points.py` (the spot entities, the
      coop fixes, choosing a spot) and `death.py` (obituaries, the dropped
      weapon, the death animations, the body queue). The save tables and
      `SPAWNS` name the new modules; the saved names are unchanged.
    - `engine/shared.py`: the monsters' muzzle flash numbers (`MZ2_*`,
      210 lines) went to `engine/monster_flashes.py`, beside their offsets.
  - **Not split, and why:** the rest of `engine/shared.py` (about 670
    lines). It is the protocol's and the game API's namespace, used about
    1900 times as `shared.X` in 170 files; splitting it into "constants,
    enums and dataclasses" would group names by their Python kind, not by
    what they are, and the topics in it (contents and surface flags, the
    movement's types, entity effects, config strings) are each small. It
    can be split by topic when a step needs it.
  - **How:** a scope-aware script moves line ranges and qualifies the
    names that cross (`gibs.throw_debris`, `main.state`), leaving locals
    alone. Modules that import `main` use module imports, not
    from-imports, so the import order still works; `misc` imports `trains`
    in a function, as `trains` imports it through `movers`.
  - **Found on the way:** the script qualified `GIB_HEALTH` in
    `player_die` as `client.GIB_HEALTH`, where `client` is a local (the
    player's client). The engine suite's monster run caught it; there are
    unit tests for `player_die` now, and a check that no qualified name is
    shadowed by a local found no other case. `GIB_HEALTH`, `GIB_MODEL` and
    the death animation counter belong to `death.py` now.
  - **Checked:** the unit tests (967), ruff; every module imported first
    in its own process (only the 9 that already failed: they need the
    platform layer first); the engine suite (only `static`'s known 14), the
    harnesses; the fake-clock game log and console log on base1 identical;
    a fake-clock demo identical byte for byte; gl1 and gl3 frames identical
    (41 of 41), and gl1's stereo modes 2, 3 and 6; a save made by the tree
    before step 6, loaded by both trees: identical; the timedemo as fast
    (gl1 44.8 to 45.7 fps against 45.2 to 45.7; gl3 65.3 to 65.6 against
    64.5 to 65.2).
- [x] **7. Objects instead of singletons:** done.
  - **Done, the renderers:** `Gl1Renderer` and `Gl3Renderer` (in each
    renderer's `main.py`) own all the renderer's state: the client's
    imports, the video size, config, state, cvars and view, the GL context,
    the textures, the scrap, the lightmaps, the lights, the sky, the model
    cache, the draw buffers and batches. `get_ref_api` makes a new one each
    time the renderer is loaded, as Yamagi loads the library afresh, so
    gl3's shutdown no longer has to forget its bindings by hand.
    - The renderer's functions take it as their first argument, `r`; the
      draw buffer (gl1) and the batch (gl3) keep a reference to theirs.
      The client still holds only the `interface.Renderer` table, whose
      entries are bound to the renderer with `functools.partial`.
    - There is no module-level state left in either renderer but two
      scratch buffers (the models' lerped vertices) and gl3's full-light
      styles (always the same values).
    - **How:** a script found the functions that use the state or call one
      that does, gave them `r`, passed it at their call sites, and wrapped
      the ones used as callbacks in `functools.partial`. gl3's shaders
      reached `main` through a function and were done by hand.
    - **Checked:** the unit tests (967), ruff; every module imported first
      (the same 9); the engine suite (only `static`'s 14), the harnesses;
      the fake-clock game and console logs, a demo byte for byte, and a
      save from before step 7: identical; gl1 and gl3 frames identical
      (41 of 41), and gl1's stereo modes 2, 3 and 6; the timedemo as fast
      (gl1 44.9 to 45.2 fps against 45.0 to 45.4; gl3 65.3 to 65.7 against
      65.4 to 66.0).
    - **Note:** the engine suite ran gl1 only; a gl3 failure in shader
      set-up showed only in the gl3 frame comparison. The suite now runs
      `particle_test` on gl3 (the blaster's particles must be drawn), and
      its pyflakes check covers `quake2/` (it still named the old
      directories, so it had checked only `tests/`).
  - **Done, the client's parts on the client object:** the console, the
    screen, the view and the scene, the light styles, the dynamic lights,
    the temporary entities and the sound system are attributes of the
    `Client` (`main.client.console`, `.screen`, `.view`, `.scene`,
    `.light_styles`, `.dynamic_lights`, `.temp_entities`, `.sound`), and
    so are the particles, the cinematic, the keys, the console's input line,
    the chat line, the controls, the precacher, the HTTP downloads and the
    music player (`.particles`, `.cinematic`, `.keys`, `.command_line`,
    `.chat`, `.controls`, `.precacher`, `.http_downloads`, `.music`): no
    longer module globals of their own modules.
    - The menus (about 30: the stack, the popup, each menu and its
      entries) are on one `Menus` object (`quake2/client/menu/menus.py`),
      the client's `.menus`. The console command tables look a menu up
      when the command runs (`lambda: main.client.menus.options.open()`),
      not when the module loads.
    - Each is a `functools.cached_property`, made when first used: their
      modules import the client's `main`, which makes the client as it
      loads, so they can't be made with it.
    - Inside a part's own module, a function that uses it binds it first
      (`screen = main.client.screen`), and keeps its body as it was.
    - This is the first half: the client is one object holding its state.
      The second is passing the client in, instead of importing `main`.
    - **Checked:** the unit tests (967), ruff; the engine suite (only
      `static`'s 14), the harnesses; the game and console logs, the demo and
      a save from before: identical; gl1 and gl3 frames identical (41 of
      41). The timedemo was measured, but the machine's load changed during
      the runs.
    - The window's module is imported as a module now, not
      `from ... import game_window`: that from-import was what broke most
      modules imported first. Eight still fail when imported first, each a
      table made at import time that names another module's function
      (`download.download_command`, `network.COMMANDS`, `qmenu.ItemType`,
      `particles.particle_effect`, `weapon.use_weapon`); the game imports
      the platform layer first and is not affected.
  - **Done, the engine's parts on the engine object:** the collision
    model, the network message, the zone, the file system, the main loop's
    cvars and state, the command line, the console output, the random
    numbers, the network and the platform layer's state are attributes of
    the `Engine` (`engine.collision`, `.net_message`, `.memory`,
    `.filesystem`, `.frame_cvars`, `.frame_state`, `.command_line`,
    `.output`, `.random`, `.network`, `.platform`), no longer
    `collision.world`, `netchan.net_message`, `zone.memory`,
    `filesystem.fs`, `frame.cvars`, `frame.state`,
    `command_line.command_line`, `printing.output`, `rand.kiss`,
    `network.net` and `system.platform`.
    - As the client's, each is a `functools.cached_property`: their modules
      import the engine's module.
    - The window system (`windowing.system`) stays a process-wide
      singleton, as SDL's is.
    - **Checked:** the unit tests (967), ruff, mypy; every module imported
      first (the same 8); the engine suite (only `static`'s 14), the
      harnesses; the game and console logs, the demo and a save from
      before: identical; gl1 and gl3 frames identical (41 of 41).
  - **Done, the game's state on a game object:** `quake2/game/main.py`'s
    globals are one `Game`, `main.game`: the server's imports (`.gi`), the
    exports (`.exports`, was `glob`), the entities (`.edicts`, was
    `g_edicts`), the whole game's state (`.persistent`, the C's `game`), the
    level (`.level`), the spawn temporaries (`.spawn_temp`, was `st`), the
    cvars (by their names), `sm_meat_index`, `snd_fry`, `means_of_death`,
    and ai's `last_check` and the gibs' per-frame counts
    (`.gibs_this_frame`, `.debris_this_frame`). `EnemyCheck` moved to
    `local.py` with the other state classes.
    - The save games are unchanged: they store the fields of the entities,
      the clients, `game` and `level`, not the names they're reached by.
    - The files the split in step 6 made had one blank line between their
      functions; they have two now (ruff's E30x rules, in preview).
    - **Checked:** the unit tests (967), ruff, mypy; every module imported
      first (the same 8); the engine suite (only `static`'s 14), the
      harnesses; the game and console logs, the demo and a save from
      before: identical; gl1 and gl3 frames identical (41 of 41).
  - **How the state is passed in** (decided after the objects were made):
    - **The client and the engine:** their parts are classes that keep a
      reference to their owner, given when the owner makes them
      (`Screen(client)`, `EngineFileSystem(engine)`), and reach the state
      through it (`self.client.level`, `self.engine.cvars`). The modules
      that are still loose functions become classes the same way; pure
      functions and constants stay at module level. Hot paths bind a local
      first (`cl = self.client.level`).
    - **The renderers:** their functions, which take `r` first, become
      methods of `Gl1Renderer` and `Gl3Renderer`.
    - **The game:** an explicit argument. The callbacks (`think`, `touch`,
      the move tables' AI functions, the items' `pickup`, ...) take the game
      first, and every call passes it. The save games store the callbacks'
      names, not their arguments, so they don't change; the names must
      stay. Methods would not suit the game: the move tables are built at
      import, before any game exists, and a save's names would have to be
      bound to the game again when loaded.
  - **Done, the part classes given their owner:**
    - The client's: the light styles and dynamic lights, the temporary
      entities, the particles, the cinematic, the sound system, the HTTP
      downloads, and the menus (`Menus(client)`, which gives each menu the
      client: the binding, options, mods, save and load, join and start
      server, address book and player menus). Temp entities' helpers that
      used the client (the gun position, the beam offset, its sounds)
      became its methods. `lights.py` and `sound/sound.py` no longer import
      the client's `main`.
    - The engine's: the collision model, the file system, the console
      output and the network take the engine.
    - Tests build them with a fake owner where they used to patch `main`.
  - **Done, the game given explicitly:** the game's functions that use its
    state, every callback, and every function that calls one of them take
    `game: "Game"` first (1043 of the game's functions). That covers the
    entity callbacks (`ent.think(game, ent)`), the move tables' AI and
    think functions and end functions, the items' `pickup`, `use` and
    `drop`, the command tables, the spawn functions (found by class name in
    `spawn.SPAWNS`) and the IP filter commands (found by `getattr`).
    - `main.game` is now only the process's game, made for the server:
      `get_game_api` binds each export to it with `functools.partial`, so
      the server's calls don't change. Nothing else in the game imports
      `main`.
    - A local that was called `game` (the C's `game`, the whole game's
      state) is now `persistent`, as the attribute is.
    - The save games are unchanged: they store the callbacks' names, and
      the names are the same.
    - The player's movement trace (`pm.trace`, called by the engine's
      movement code) is a closure over the game and the player, in place of
      the module's `Players.moving`.
    - The `Callable` hints of the callbacks (the move tables', the items',
      the command tables', the spawn table's) include the game.
    - The engine tests that call the game's functions directly
      (`fire_test`, `walk_test`, `particle_test`, `monster_all`,
      `save_load`) pass it the game.
    - **Checked:** the unit tests (967), ruff, mypy, and a mypy pass over
      the game for call arities; the engine suite (only `static`'s 14), the
      harnesses; the game and console logs, the demo and a save from
      before: identical; gl1 and gl3 frames identical (41 of 41).
  - **Done, the client's modules of functions into parts:** the functions
    that reach the client (and those that call them) moved into a class the
    client makes, as methods that reach it through `self.client`; the
    helpers that need no client stay functions.
    - New parts: `client.effects` (`Effects`), `client.entity_effects`
      (`EntityEffects`, which also keeps the fly and BFG particles' turning
      speeds, a module array before), `client.inventory` (`Inventory`),
      `client.prediction` (`Prediction`), `client.muzzle_flashes`
      (`MuzzleFlashes`), `client.connection` (`Connection`, network.py)
      and `client.frame_entities` (`FrameEntities`, entities.py). The
      particle effects moved into `ParticleSystem`.
    - Tables: the temporary entities' puffs hold `ParticleSystem`'s
      methods, called on the client's; the connectionless packets'
      handlers are the connection's bound methods. The console commands'
      table still reaches the connection through `main.client` until the
      client's own functions are methods.
    - Tests that replaced `main.cl` replace the client's `level` too.
    - **Checked:** the unit tests (967), ruff, mypy; the engine suite
      (only `static`'s 14), the harnesses; the game and console logs, the
      demo and a save from before: identical; gl1 and gl3 frames identical
      (41 of 41).
    - Then the parts that existed but didn't keep the client: the
      console, the screen, the view, the keys, the command line and chat,
      the controls and the precacher take it (a `client` field first, in
      the dataclasses), and their modules' functions that reach the client
      became their methods (13 of the console's 16 functions, 47 of the
      screen's 58, 14 of the view's 16, 23 of the keyboard's 29, 13 of the
      controls' 16, 12 of the precacher's 15). `sizeup` and `sizedown` call
      a method in place of a function each made by a factory.
    - Tests replace a part's method on the client's part, or on its class
      for the slotted dataclasses.
    - **Checked:** as above, all identical.
    - Then the parser (`client.parser`, `ServerMessageParser`, whose
      server-command table is its own, of bound methods), the cinematic
      (its static methods that used the client are methods), and the
      menus: the menu stack's functions are `MenuStack` methods, the
      widgets' drawing and keys `client.menus.widgets` (`MenuWidgets`),
      and the main, game and controller menus' functions
      `client.menus.main_menus`, `game_menus` and `controller_menus`; the
      video menu takes the client; the download options menu is a class.
      "Push a menu with the default draw and key", written out in three
      modules, is `MenuStack.push_with_defaults`. `VideoMenu.open_menu`
      and the download options' opener are `open`, as the other menus'.
    - Continuation lines the renames moved off their brackets are
      realigned.
    - **Checked:** as above, all identical; every module's annotations
      bind under Python 3.12 (no deferred evaluation there).
    - Then the client's own functions: `Client` moved from `context.py`
      (which keeps `ClientCvars`) to `main.py`, and 21 of `main.py`'s 23
      functions are its methods (`main.client.run_frame`, `.init`,
      `.shutdown`, ...). The `main.cl` and `main.cls` aliases are gone:
      everything uses `client.level` and `client.persistent`.
    - The parts' console commands are built in their `init`s from bound
      methods (the console's, the screen's, the view's, the keys', the
      client's own, with the connection's handlers, now public); the
      menus' commands are one table in `MenuStack.init`, in the old order
      (`cmdlist` lists them so), each opening its menu when first used.
    - The other tables a part dispatches through hold its bound methods
      (the screen's layout commands, the widgets' drawers, the connection's
      packets, the parser's commands) or take it (the console's editing
      keys); the main and multiplayer menus' items say which menu they
      open, given the menus.
    - **Checked:** as above, all identical.
    - Then the sound backends and the window system. The OpenAL backend
      is started for the sound system (`OpenALBackend.start(sound)`) and
      reaches the client through it; the music player takes the client
      and imports the engine's modules directly, in place of a lazy
      importer (the modules that used `MusicStatus` import the music
      module, so either may be imported first). The video and the input
      backend stay the process's, as the window is, and are given the
      client when it starts them (`video.init(client)`,
      `backend.init(client)`); `flush_queue` is the backend's.
    - No module of the client reaches `main.client` now, but `main.py`,
      which makes it.
    - **Checked:** as above, all identical.
  - **Done, the server's modules of functions into parts:** as the
    client's. `Server` moved from `context.py` (which keeps `ServerCvars`)
    to `server/main.py`, whose functions are its methods
    (`main.server.run_frame`, `.init`, `.shutdown`, `.drop_client`, ...);
    the process's one server is `main.server`. The `init.sv`, `init.svs`
    and `init.server` aliases are gone.
    - The parts, made when first used: `server.world` (`World`, which also
      keeps the area tree, a module global before), `.frames`
      (`ClientFrames`, entities.py), `.send` (`Sender`), `.connectionless`
      (`Connectionless`), `.saves` (`SaveGames`), `.operator_commands`
      (`OperatorCommands`), `.parser` (`ClientMessageParser`, user.py),
      `.game_interface` (`GameInterface`, game_imports.py) and `.maps`
      (`MapLoader`, init.py). Helpers that need no server stay functions.
    - The connectionless packets' and the clients' string commands'
      tables are built by their parts, of bound methods, in the old order.
    - The engine's and the client's few reaches into the server (the
      entity file cvar, the download cvars, the edict lookups) import the
      server's `main` where they did `context`, locally where they did.
    - Only `game.player.weapon` still fails to be imported first (of the
      8 before).
    - Tests that patched `init.server` give the part a fake server.
    - **Checked:** as above, all identical.
  - **Done, the engine's modules of functions into parts:**
    - The engine reaches the client and the server through itself
      (`engine.client`, `engine.server`, made when first used as its
      other parts): the frame, the printing's errors, the file system's
      game change, the movement code, the collision model's entity file
      and the platform layer's shutdown no longer import the client's or
      the server's `main`.
    - The frame's functions are `engine.loop` (`MainLoop`: `init`,
      `main_loop`, `run_frame`, `exec_configs`, ...); the network
      channel's are `engine.netchan` (`Netchan`), which also keeps where
      the last packet came from (`net_from`) and its cvars; the movement
      code's state (the C's `pml` and `pm_airaccelerate`) is
      `engine.movement` (`PlayerMovement`: `run`, `player_speed`,
      `airaccelerate`). The game moves the player with `gi.pmove`, as
      Yamagi's does, not the engine's module.
    - The printing's module state moved: the server state to the frame
      state, the error being handled (the recursion guard) to the console
      output. `printing.printf`, `dprintf` and `error` stay functions of
      the process's engine: they are called from some 700 places, as the
      C's `Com_Printf`.
    - The keys keep the `cfg_unbindall` cvar (`keys.unbindall`), a module
      global before. libcurl's initialised flag stays the module's: it is
      the process's.
    - The static check skips names in annotations: they are evaluated
      when the module is imported (which it checks), or never.
    - **Checked:** as above, all identical.
  - **Done, the renderers' functions into methods:** the functions that
    took the renderer as `r` (139 of gl1's, 138 of gl3's) are its methods.
    Each module keeps its topic and adds them as a mixin (`Images`,
    `Surfaces`, `Drawing`, `Shaders`, ...), which `Gl1Renderer` and
    `Gl3Renderer` inherit; `main.py`'s are the renderer class's own.
    `functools.partial(f, r)` in the client's entry points is now `r.f`.
    - The modules' shared definitions left `main.py`, which the mixins can't
      import (its class is made of them): gl1's stereo modes, config, GL
      state and constants are in the new `gl1/state.py`; gl3's version,
      beam segments, `vector` and `reset_clear_color` in `gl3/state.py`,
      and the batch's maximum in `batching.py`. Every renderer module can
      be imported first again.
    - Tests patch a method on its mixin (`sdl.Window.end_frame`,
      `entities.EntityDrawing.draw_particles`).
    - Three of gl3's GLSL sources had lines wrapped inside the string by
      an earlier tidying, one of them breaking the particle shader's
      compile; they are as Yamagi's again, and the tidying no longer
      touches strings. No other string literal differs from before in
      whitespace (checked over every changed file).
    - **Checked:** as above, all identical; the timedemo, alternating the
      trees: gl1 77.4 to 77.8 fps against 77.7 to 78.2, gl3 111.8 to
      112.0 against 112.1 to 112.9 (half a percent, at the edge of the
      noise).
  - **Done, the game's last module state on the game:** the item list
    (`game.items`, an `ItemList`), the operator's IP filters
    (`game.ip_filters`) and the push triggers' wind sound
    (`game.wind_sound`) were the game modules' globals; they are the
    `Game`'s now, as the rest of its state. The item helpers that read the
    list (`find_item`, `find_item_by_classname`, `get_item_by_index`,
    `armor_index`, `power_armor_type`, `weapon_ammo_index`, `add_ammo`,
    `local.item_index`, the inventory selection, `init_client_persistant`,
    `no_ammo_weapon_change`) take the game first, as the game's other
    functions do.
    - **Checked:** as above, all identical (the timedemo plays a demo,
      which doesn't run the game).
  - **Left:** nothing of step 7's list. Process-wide objects that remain,
    each with a comment saying why: the engine, the client and the server
    (`engine`, `client.main.client`, `server.main.server`, reached through
    the engine by its modules), the window system and the video and input
    backends, the game made for the server (`game.main.game`), libcurl's
    initialisation, and module-level scratch buffers and static tables.
- [ ] **8. Layers: what may import what:** in progress.
  - **Done, the server and the engine without the client:**
    - The server reached the client by importing it (dropping the local
      client, the loading plaque, the debug graph), so importing the
      server loaded 24 client modules and pyglet. It goes through
      `engine.client` now, as the engine's modules do; the client reaches
      the server through `engine.server` (its shutdown, the download
      cvars).
    - The frame asks the client about vsync (`client.is_vsync_active()`,
      `client.refresh_rate()`), not the video module.
    - The server loads the game itself (`game.main.get_game_api`); the
      platform layer no longer imports the game.
  - **Done, `quake2/shared/`:** the modules the game shares with the engine,
    as Yamagi's `src/common/shared/`: `shared`, `vectors`, `text`,
    `infostring`, `rand` and `monster_flashes` moved out of `engine/`.
    They import nothing else of the program; `infostring`'s refusals are
    printed by the engine's console from inside the function, as Yamagi's
    shared.c calls the `Com_Printf` of the program it is linked into.
    - The random generator is `rand.generator()`, made when first used;
      `engine.random` is the same one, so the sequences are unchanged.
  - **Tests:** `tests/unit/test_layers.py` checks both rules: `quake2.shared`
    imports only itself, the server and the engine don't import the
    client, and importing the server loads no client module or pyglet.
  - **Checked:** the unit tests (1000), ruff, mypy; every module imported
    first (the same one fails); the engine suite (only `static`'s 14), the
    harnesses (`rand` against the C too); the game and console logs, a demo
    byte for byte, gl1 and gl3 frames (41 of 41) and a save from the old
    tree: identical; the timedemo 76.2 to 77.5 fps.
  - **Done, the game uses only its API and `quake2.shared`:**
    - The passwords and the spectator limit are read from the game's own
      cvars (`game.password`, `game.spectator_password`,
      `game.maxspectators`, from `gi.cvar`), not `engine.cvars`.
    - The build's system, architecture and date are in
      `quake2/shared/build.py` (Yamagi's build system gives them to the
      engine and the game alike), not `engine/protocol.py`.
    - `test_layers.py` checks it: the game imports only `quake2.game` and
      `quake2.shared`, anywhere in its code.
  - **Done, `shared.py` split by topic:** `limits` (the limits and the
    config strings' indexes), `contents` (contents, surface flags, masks),
    `collision` (planes, surfaces, inline models, traces), `movement`
    (`PmoveState`, `UserCmd`, `Pmove` and their flags), `effects` (entity
    effects, render flags, muzzle flashes, temp entities, entity events) and
    `game_api` (print levels, multicasts, cvars, sound channels, stats,
    dmflags, the entity and player states). Its users import the names from
    them (`from quake2.shared.contents import MASK_SHOT`).
    - Names it repeated went: `PITCH`, `YAW`, `ROLL` (in `vectors`), the
      info strings' limits (in `infostring`), and the engine's error and
      print levels and the directory listing's flags (in `engine/protocol.py`,
      Yamagi's common.h, where the engine and the client use them).
    - `vectors.zero_vector()` makes a new float32 zero vector (the structs'
      defaults, and the movement code's, which had its own copy).
  - **Checked:** the unit tests (1001), ruff, mypy; every module imported
    first; the engine suite (only `static`'s 14), the harnesses; the logs,
    the demo, the frames and the save: identical; the timedemo 77.2 to 78.1
    fps.
  - **Done, the game's own random numbers (a change on purpose):** Yamagi's
    game library links its own copy of rand.c, so the game's generator is
    fresh each time the library is loaded, and GetGameAPI seeds it
    (`g_main.c`); the engine seeds its own (`frame.c`). The port's game drew
    from the engine's, reseeding it from wherever the engine had got to.
    - `Game.random` is the game's generator; `get_game_api` makes a fresh,
      seeded one each time. `local.random(game)`, `local.crandom(game)` and
      `game.random.randk()` draw from it (the helpers that use it,
      `_spread_end`, `random_avelocity`, `velocity_for_damage` and
      `mutant_check_jump`, take the game). `rand.generator()` is the
      engine's alone.
    - `test_game_api.py` checks that each load starts with the C's first
      seeded numbers, whatever the engine has drawn.
    - **Checked:** the unit tests (1002), ruff, mypy; the engine suite (only
      `static`'s 14), the harnesses; the timedemo 77.0 to 78.2 fps. The game
      log, the demo, the frames and the save now differ from the old tree's,
      from the first frame: the `func_timer`s' random waits. With the game
      pointed back at the engine's generator for a check, all of them were
      identical again, so the generator is the only difference.
  - **Done, imports inside functions (112 to 26):** the "267" counted before
    took in the `if TYPE_CHECKING` blocks; 112 were real.
    - Each was moved to the top of its module, one at a time, and kept there
      where every module still imported first; the rest below went with
      the changes that removed their cycles.
    - The item table is in `game/item_table.py`: it names the weapons'
      functions, and the weapons use the item functions, so `items.py` and
      `player/weapon.py` imported each other. `ItemList` takes the table
      (`ItemList(item_table.ITEMS)`, made by the game); the save game checks
      `game.items.table`. Every module now imports first, the weapons too.
    - `protocol.file_exists` is `filesystem.file_exists`.
    - The server's `edict_num`, `edict_number`, `client_edict` and
      `client_number_edict` in `server/state.py` reached the server through
      a global; they are `Server.edict(n)`, `Server.edict_index(ent)` and
      `Server.client_edict(client)`.
    - `model_cache.py` imports the model loaders and `printing` at the top,
      in place of its lazy importer.
    - **The 26 kept, each with its reason in a comment:**
      - `engine/engine.py` (18): the subsystems the engine makes when first
        used, and its hooks. Their modules import the `engine` instance, so
        these go with it, once the subsystems are given the engine.
      - `printing` in `messages.py` (2) and `shared/infostring.py` (the
        layers rule);
      - pyglet's X11 bindings in `platform/windowing.py` (3), only on X11;
      - the renderer in `client/renderer/dispatch.py` (2), only the chosen
        one, for its OpenGL bindings.
    - **Checked:** the unit tests (1002), ruff, mypy; every module imported
      first, with no failures; the engine suite (only `static`'s 14), the
      harnesses; against the tree before (with the game's own generator):
      the game and console logs, a demo byte for byte, gl1 and gl3 frames
      (41 of 41) and a save, all identical; the timedemo 71.6 to 74.8 fps,
      the same as the tree before when run alternately with it.
  - **Done, the C header aliases:** `state as client_h`, `state as
    server_h`, `protocol as common_h`, `frames as player_h`, `vertices as
    model_h`, `text as stringlib` and `vectors as mathlib` are gone. Each
    clashed with a local name (`state`, `text`, ...), so the files import the
    names they use (`from quake2.client.state import ConnectionState`); the
    keyboard's line editor imports `insert` and `delete` as `insert_chars`
    and `delete_chars`, beside its own `insert` and `delete` methods.
  - **Done, `game/local.py` split by topic** (it was Yamagi's local.h, all
    of the game's constants and state structures):
    - `edict.py`: the entity's and the client's flags (`FL_*`), move types,
      `takedamage` and `deadflag` values, handedness, animation priorities,
      view kick times, `MoveInfo`, `ClientPersistent` and `ClientRespawn`;
    - `monsters/info.py`: `MonsterInfo`, its AI flags and attack states, the
      ranges, `EnemyCheck` and the player noises the monsters hear;
    - `damage.py`: `deal_damage`'s flags, the means of death, the gib types
      and limits, the bullets' and pellets' spreads;
    - `item_flags.py`: the item flags and spawnflags, ammo, armor and power
      armor types, weapon models and the weapon state;
    - `state.py`: `GameLocals`, `LevelLocals`, `SpawnTemp`, `reset`, and the
      game-wide constants (frame time, skill levels, memory tags, the
      cross-level triggers);
    - `random_numbers.py`: `random(game)` and `crandom(game)`;
    - and into the modules that use them: the protocol bytes to `api.py`,
      the field types to `savegame/tables/fields.py`, the spawnflags to
      `spawn.py`, `VEC_UP` to `utils.py`. `item_index(game, item)` is
      `game.items.index(item)`.
    - The users import the names (`from quake2.game.edict import FL_FLY`).
      `test_game_state.py` checks that every `module.name` the game uses
      exists, for every game module imported as a module.
  - **Done, the map entities in `game/entities/`:** `clock`, `doors`, `func`,
    `misc`, `movers`, `props`, `target`, `trains`, `trigger` and `turret`.
    `game/weapon.py`, the shots of players and monsters alike, is
    `game/shots.py` (`game/player/weapon.py` is the player's weapon). The
    spawn table and the save games' function table name the modules as
    `entities.doors` and `shots`; the save files store only the C function
    names, so they are unchanged.
  - **Fixed on the way:** the import mover had put some imports after an
    `if TYPE_CHECKING:` block (seven files); they are back with the others.
  - **Checked (the aliases, `local.py` and the moves):** the unit tests
    (1002), ruff, mypy; every module imported first; the engine suite (only
    `static`'s 14), the harnesses; against the tree before: the game and
    console logs, the demo byte for byte, gl1 and gl3 frames (41 of 41), a
    save made and loaded, and a save from the old tree loaded: identical;
    the timedemo 72.3 to 74.9 fps, as the tree before.
  - **Done, no module engine instance:** the program makes the `Engine`
    (`main.py` and `python -m quake2` call `system.main(Engine())`) and the
    tests make theirs; no module imports one.
    - The engine makes its client and server (`Client(self)`,
      `Server(self)`); they and their parts keep it (`self.engine =
      server.engine`, `self.client.engine`). The module functions that used
      it are methods now, or take what they need (`cvars`, the file system).
    - The file system's module functions (`filesystem.load_file`, ...) are
      gone: callers use `engine.filesystem`, or take it as `fs`. The
      renderers' image loaders take `load_file`, as Yamagi's
      `ri.FS_LoadFile`.
    - `printing` keeps its module functions (723 calls, as a logging module):
      they print to the `ConsoleOutput` that `system.main` installs, a
      process-wide singleton on purpose (one terminal, one log). `error`
      and `quit_game` reach the server and client through that output's
      engine. `server_state()` is `engine.frame_state.server_state`.
    - The platform's state (the clock's start, stdin, the config directory)
      is `system.platform`, per process on purpose; `system.error` and
      `quit_game` take the engine, `console_input` whether it's dedicated.
    - `engine.py` imports its subsystems at the top; only the client and the
      server are imported when first made, so importing the engine loads
      neither.
    - The unit tests share `tests/unit/shared_engine.engine` (`conftest.py`
      installs its printing); the scripted tests make an `Engine` and pass
      it to `system.main`; the C harnesses make one too.
    - **Checked:** the unit tests (1002), ruff, mypy; every module imported
      first; the engine suite (only `static`'s 14; `dedicated` and
      `download_test` caught two misses, the input's shutdown when it never
      started and the network's sleep reading the platform's stdin); the
      harnesses; against the tree before: the game and console logs, the
      demo byte for byte, gl1 and gl3 frames (41 of 41), a save made and
      loaded, and a save from the old tree loaded: identical; the timedemo
      70.7 to 73.4 fps, as the tree before.
  - **Done, the game's entities typed:** 1,354 parameters typed `Any` are
    `Edict` (1,249) or `Edict | None` (105); `plane` and `surf` are `Plane`
    and `CollisionSurface`, `client` is `GameClient`. The functions that
    return entities say so (`spawn() -> Edict`, `find() -> Edict | None`),
    as do the level's sight and sound entities, the trail's markers,
    `Game.edicts` and the game's `Callable[["Game", Edict], None]` tables.
    The `Any` annotations in the game went from 1,178 to 200 (the vectors,
    mostly: numpy arrays where the vector helpers say `Sequence`).
    - **`| None` where a caller can pass None:** a literal None (`touch`
      with no plane, `use` with no activator, radius damage with nothing to
      ignore), or a parameter that may be None passed on, or a function that
      tests the value as part of its work. Yamagi's defensive `if (!self)
      return;` checks (kept) don't count: no caller passes None there.
    - A parameter used unchecked (`attacker.client` in `deal_damage`) takes
      an `Edict`, as the C needs. A caller passing one that may be None is
      then a mypy error at that call. Such an error can be a guard mypy
      doesn't follow: `target_splash` gives radius damage its activator,
      typed `Edict | None`, but returns first when there is none.
    - The entity callbacks on `Edict` stay `Callable[..., Any]`: one `use`
      takes None for `other` (`func_rotating` starting itself) and the rest
      don't, so a precise type needs the callbacks' signatures settled first.
    - mypy on the game (not part of the checks yet) finds no attribute an
      entity lacks; the new errors are `Edict | None` fields used without a
      test (`self.enemy.health`), as the C does.
    - Without the annotations and imports, the game's code is unchanged
      (compared module by module), but for `Game.edicts` starting as `[]`.
    - **Checked:** the unit tests (1002), ruff, mypy; every module imported
      first; the engine suite (only `static`'s 14), the harnesses; against
      the tree before: the game and console logs, the demo byte for byte,
      gl1 frames (41 of 41), gl3 frames each equal to that frame in an
      earlier run (gl3 varies run to run on this machine, either tree), a
      save made and loaded, and a save from the old tree loaded: identical;
      the timedemo 77.5 to 78.0 fps.
  - **Done, gl1's and gl3's shared code in `client/renderer/common/`:** the
    methods both renderers had (identical, or differing in a line or a C
    name) are mixins both renderer classes inherit:
    - `startup.py`: setting the video mode (`set_mode`, `_try_mode`);
    - `models.py`: registering the models, and making the model cache
      (`gl1/model.py` is gone; gl3's adds its lightmap reset);
    - `images.py`: the texture filters (`texture_mode`), the skins, freeing
      unused images, `find_pic` and `pic_size`;
    - `world.py`: `mark_leaves` and the BSP walk (`_recursive_world_node`);
    - `frame.py`: the cvars and commands, `setup_frame`, `light_point`,
      `set_light_level`, the filter cvars' check in `begin_frame`, the
      screenshot, the vsync, and `VideoSize`;
    - `api.py`: `get_ref_api`'s entry points.
    - Where they differ, the renderer overrides a hook (`_set_blend`,
      `_chain_surface`, `_after_init_graphics`, `_before_texture_filters`,
      `_after_texture_filters`) or sets a class attribute: its cvar table
      (`CVARS`) and the C's names in messages (`SET_MODE_NAME`,
      `SETUP_FRAME_NAME`, `BAD_FILTER_SUFFIX`), so the console output is
      unchanged.
    - Left in each renderer, as they really differ: the draw pipelines
      (`render_view`, `draw_world`, `draw_entities`), loading and uploading
      pics, binding, the lightmaps, and `find_image` (Yamagi's gl1 tests
      `r_validation > 0`, gl3 any non-zero value).
    - gl1 and gl3 went from 8,919 lines to 8,152, with 542 in `common/`.
    - **Checked:** the unit tests (1002), ruff, pyflakes as before; every
      renderer module imported first; the engine suite (only `static`'s
      14); gl1 and gl3 frames against the tree before (41 of 41 each); the
      timedemo, alternating the trees: gl1 77.2 to 77.5 fps against 77.1
      to 78.0, gl3 111.7 to 112.2 against 111.7 to 112.1.
