# Fixes to apply to the yquake2 branch

Bugs found while reworking the `pythonic` branch (see
`devdocs/pythonic_plan.md`) that the `yquake2` branch still has. Each was
checked against the `yquake2` branch; all were still there on 2026-11-14.

Applied there, they are `Q2PORT` fixes or follow Yamagi's C. Tick an item
when it is applied, and add new ones as they are found.

All the items below were applied on the `yquake2` branch on 2026-11-14
(commit ba68fc8, "Issues found during pythonic work 2").

- [x] **`serverrecord` crashes the server** (`server/sv_entities.py`,
  `SV_RecordDemoMessage`): `shared_c.LittleLong(buf.cursize)` unpacks
  bytes, so an int raises `TypeError` on the first recorded frame. Write
  the length with `struct.pack("<i", buf.cursize)`. (Playing the demo
  back is then refused with "msglen > MAX_MSGLEN", as in Yamagi.)
- [x] **The `info` reply is aligned wrongly** (`server/sv_conless.py`,
  `SVC_Info`): `"{:16s} {:8s} {}/{}"` left-aligns the fields; the C's
  `"%16s %8s %2i/%2i"` right-aligns them and pads the counts to 2. The C
  also cuts the reply at 63 characters (`char string[64]`).
- [x] **Number arguments of connectionless packets** (`SVC_Info`,
  `SVC_DirectConnect`): a value that isn't a number becomes `None`,
  where the C's `strtol` gives 0 or the leading digits (`"12abc"` is 12).
  In `SVC_DirectConnect` one bad value also makes both qport and
  challenge `None`. `shared_c.atoi` parses as the C does.
- [x] **`kick` and `dumpuser` crash the server** (`server/sv_cmd.py`,
  `SV_SetPlayer`): `idnum = int(s)` raises on a slot like `1abc` (the C's
  strtol reads 1), and `s[0]` raises on an empty name (`kick ""`). Use
  `shared_c.atoi` and `s[:1]`.
- [x] **`setmaster` after a bad address** (`SV_SetMaster_f`): the C (and
  the port) parse each address into `master_adr[i]` but use
  `master_adr[slot]`, so after a bad one the addresses go in the wrong
  slots. A bug in Yamagi too: fix it only as a `Q2PORT` change.
- [x] **Lengths the C caps** (`SVC_DirectConnect`, `SVC_RemoteCommand`):
  the userinfo is not cut at `MAX_INFO_STRING - 1` before the `ip` key is
  added (`Q_strlcpy`), and the rcon command is not cut at 1023
  characters (`char remaining[1024]`).

Found while applying them, on both branches, and fixed on both:

- [x] **`setmaster` crashes with any address** (`SV_SetMaster_f`): it
  called `NET_StringToAdr(s, adr)`, but the port's `NET_StringToAdr` takes
  the string and returns the address (or None).
- [x] **A bad host name can crash the game**
  (`backends/unix/network.py`, `NET_StringToSockaddr`): for a name like
  `bad..host` Python's `getaddrinfo` raises `UnicodeError` (its IDNA
  encoding), which wasn't caught. `connect`, `rcon_address` and
  `setmaster` all reach it. It now prints the error and refuses the
  address, as the C's failing `getaddrinfo` does.

Found later (applied on the `yquake2` branch on 2026-11-29, but for the two
marked otherwise; `devdocs/yquake2_fixes_transfer.md` has the notes from
applying them):

- [x] **The world-link test never matches** (`server/sv_world.py`,
  `SV_LinkEdict`): `if ent is sv_game.ge.edicts` compares an edict with
  the edict list; the C's `ent == ge->edicts` means edict 0, the world.
  Latent: the world is never linked on the maps tried. Use
  `ge.edicts[0]`.
- [x] **The save comment's month is one too high** (`server/sv_save.py`,
  `SV_WriteServerFile`): `newtime.tm_mon + 1` copies the C, whose
  `tm_mon` counts from 0; Python's `time.struct_time` counts from 1, so
  the load menu shows November as 12. Drop the `+ 1`.
- [x] **Copying a save crashes on a missing file** (`CopyFile`):
  `open(src, "rb")` raises where the C's `fopen` returns NULL and the copy
  is skipped.
- [x] **The nuke blast has the teleport's colors** (`client/cl_effects.py`,
  `CL_Nukeblast`): it reads the module's `colortable` (the teleport and
  widow colors) where the C's has its own `static int colortable[4] =
  {110, 112, 114, 116}`; `nukeblast_colortable` is defined but unused. Use
  it.
- [x] **Some trails count their steps in floats** (`client/cl_effects.py`):
  the C's `int len` is cut to a whole number, and `len -= dec` cuts it
  again every step. The port keeps a float in `CL_BlasterTrail`,
  `CL_FlagTrail`, `CL_RocketTrail`, `CL_IonripperTrail` and
  `CL_TrapParticles` (so about one trail in five gets an extra
  particle), and in the second loop of `CL_RailTrail`, where
  `len -= 0.75` takes away 1 a step in the C: the port's rail core has a
  third more particles and runs the whole length, where Yamagi's covers
  three quarters of it. Truncate `len` to an int after each step there.
- [x] **The inventory screen lists no items** (`client/cl_inventory.py`,
  `CL_DrawInventory`): `for i in range(top, num and i < top +
  DISPLAY_ITEMS)` turns the C's `i < num && i < top + DISPLAY_ITEMS`
  into a stop of `False` (with `i` left from the loop before), so the
  range is empty. Use `range(top, min(num, top + DISPLAY_ITEMS))`. Also,
  `SetStringHighBit(string)` returns the changed string, which is thrown
  away: assign it, so the items not selected are drawn green.
- [x] **The movement command keeps fractions** (`client/cl_input.py`,
  `CL_BaseMove`, and `client/input/sdl2.py`, `IN_Move`): the C's
  `usercmd_t` moves and angles are `short`s, so each
  `cmd->sidemove += speed * fraction` is cut toward zero as it goes, and
  `VectorCopy(cl.viewangles, cmd->angles)` cuts the angles. The port
  adds floats, which `MSG_WriteShort` cuts only once at the end: a key
  held for part of a frame can send a different move (67.4 - 30.6 = 36.8,
  doubled 73, where the C has 67 - 30.6 = 36, doubled 72), and the
  client predicts with the fractions the server never gets. Cut to a
  short after each step.
- [x] **The view rectangle is fractional below viewsize 100**
  (`client/cl_screen.py`, `SCR_CalcVrect`): the C's `vrect_t` fields and
  `size` are `int`s (`viddef.width * size / 100` is integer division);
  the port's `/` gives floats, so at viewsize 90 on 1366x768 the view
  is 1229.4 pixels wide at x 68.3, not 1229 at 68. Use `int(...)` and
  `//`.
- [x] **condump writes a NUL for a coloured space-like character**
  (`client/cl_console.py`, `Con_Dump_f`): the C masks each character
  with `& 0x7f` in a loop that stops at the first 0, so a coloured
  `\x80` ends the line there (the C string stops at it). The port masks
  every character, writing a `\0` and the rest of the line. Cut the line
  at the first character that masks to 0.
- [x] **An unknown console command drops the player** (`common/szone.py`,
  `SZ_Print`): appending over the previous string's 0 took `length-2`
  bytes and assigned a slice one byte short, which grows `buf.data` past
  `cursize`. A forwarded command (`xecho hello`: the name, `" "`, then
  the arguments) left a stray 0 that went out with the packet, and the
  server dropped the client ("SV_ReadClientMessage: unknown command
  char"). Take `length-1` bytes and write `data + b"\0"` from one byte
  before them, as the C's `memcpy(SZ_GetSpace(buf, len - 1) - 1, data,
  len)`.
- [x] **`setenv <name> <value>` crashes the game** (`client/cl_main.py`,
  `CL_Setenv_f`): `os.putenv(buffer)` takes two arguments, so it raises
  `TypeError`. Split the C's `name=v1 v2 ` buffer (each word with a space
  after it, cut at 999 characters) at the first `=`, and set
  `os.environ[name] = value`.
- [x] **A menu list stops at an empty name** (`client/menu/qmenu.py`,
  `NumItemNames`, `SpinControl_DoSlide`, `GetSelectedItem`,
  `MenuList_Draw`): the C's lists end at a NULL pointer, and an empty
  string `""` is a name; the port's `while items[i]` and `not
  s.itemnames[0]` stop at `""` too. The joystick menu's preset control
  (`custom_names = ["", "custom", "", None]`, shown when the settings
  match no preset) shows "(empty)" and doesn't slide, where the C shows
  "custom". Test for `is None`.
- [x] **Raising gl1's overbrights crashes the game**
  (`client/refresh/gl1/gl1_buffer.py`, `R_ApplyGLBuffer`): it passes
  `gl1_overbrightbits.value`, a float, to `glTexEnvi`, which raises
  `TypeError` as soon as the cvar is non-zero (the video menu's
  "overbrights" slider, or `gl1_overbrightbits 1`). The C converts it to
  an int; pass `int(...)`, as `gl1_surf.py` already does.
- [x] **Choosing a server in the join server menu crashes the game**
  (`client/menu/menu.py`, `JoinServerFunc`): `int(self -
  s_joinserver_server_actions)` is the C's pointer subtraction, which raises
  `TypeError` in Python. Keep each entry's index (in `localdata[0]`).
- [x] **The join server menu shows stale or blank servers**
  (`JoinServer_MenuInit`, `M_AddToServerList`): the C's entries point at
  `local_server_names[i]` and `local_server_netadr_strings[i]`, so they
  show "<no server>" after a search and each server's address in the
  status bar. The port copies the strings when the menu is built, before
  `SearchLocalGames` resets them: the first visit shows blank entries,
  later ones the last search's names, and the status bar never shows the
  address. Set the entries' names and status bars when the list changes.
- [x] **The player setup menu lists the skins in a scrambled order**
  (`client/menu/menu.py`, `PlayerModelList`): it sorts them with
  `cmp_to_key(Q_sort_stricmp)`, and the port's `Q_stricmp` (as the C's
  `Q_strncasecmp`) returns -1 for any two different strings, which orders
  nothing (male: grunt, howitzer, nightops, major, ...). Yamagi's
  `Q_stricmp` is `strcasecmp` on Linux: sort by the name with its ASCII
  letters lowered.
- [x] **The player setup menu shows a rate it doesn't know as "T1/LAN"**
  (`CurrentRateIndex`): the C returns the loop's end, 5 ("User defined"),
  when no `rate_tbl` entry matches; the Python loop leaves `i` at 4. The
  default rate (8000) shows as T1/LAN.
- [x] **Opening the bottom menu again hangs the game** (`client/menu/menu.py`,
  `M_PushMenu`): with the menu found at index 0 of the stack (`menu_main`
  while another menu is open over the main menu, from a script, stuffed
  text or stdin), `while alreadyPresent and i <= m_menudepth: M_PopMenu()`
  pops everything and then loops for ever, as `M_PopMenu` at depth 0 only
  calls `M_ForceMenuOff`. Yamagi's C has the same loop. Stop when the
  stack is empty.
- [x] **The deathmatch scoreboard hangs the game** (`game/player/hud.py`,
  `DeathmatchScoreboardMessage`): the port's version of the C's shift loop
  (`for (k = total; k > j; k--) sorted[k] = sorted[k-1];`) inserts and pops
  without ever shortening the list, so `while len(sorted_idx) > j` never
  ends once a player has a higher score than one already sorted (two
  players, the second with more frags). Insert the player at `j`.
- [x] **A player's falling, drowning, lava and slime damage comes from
  player 1** (`game/player/view.py`, `P_FallingDamage` and
  `P_WorldEffects`): the port passes `g_edicts[1]`, the first player, as
  the inflictor and attacker, where the C passes `world` (`&g_edicts[0]`).
  In coop (or team deathmatch) that is a teammate's damage: with
  `DF_NO_FRIENDLY_FIRE` the other players can't drown, burn or take falling
  damage, without it the damage is friendly fire; and a dying player's view
  turns to face player 1. Pass `g_edicts[0]`.
- [x] **The player's model stops animating** (`game/player/view.py`,
  `G_SetClientFrame`): the C jumps to `newanim` on a transition (crouching,
  starting or stopping running, leaving the ground) and falls through to it
  when an animation ends. The port only sets a `newanim` flag, so it first
  plays the running animation out, and once it ends sets the flag to False:
  the model then stays on the last frame (an attack's or pain's) with its
  priority, frozen as other players see it. Follow the C's flow.
- [x] **Deathmatch spawns at the spot nearest a player** (`game/player/client.py`,
  `SelectRandomDeathmatchSpawnPoint`): the C's `do { ... } while (selection--)`
  tests the value before the decrement; the port's `selection -= 1; if
  selection <= 0: break` stops one spot early, so it never picks the last
  spot and can pick the two nearest the players, which the C skips. Test,
  then decrement.
- [x] **Coop players lose their keys at death** (`InitClientResp`): the port
  assigns `client.pers` to `resp.coop_respawn` where the C copies the
  struct, so the keys `player_die` keeps there are cleared with the
  inventory. Copy it (the inventory list, the items shared).
- [x] **A coop player's weapon breaks after a respawn** (`PutClientInServer`):
  `copy.deepcopy(resp.coop_respawn)` copies the items too, so `pers.weapon`
  isn't in `itemlist` any more and `ITEM_INDEX` raises (weapnext, use,
  drop). Copy the struct as the C does, the items shared.
- [x] **A corpse moves with the respawned player** (`CopyToBodyQue`):
  `body.s = ent.s` shares the player's entity state where the C copies it,
  and `body.s.number = ...` then renumbers the player too. Copy it
  (`body.s.copy(ent.s)`).
- [x] **A refused client isn't told why** (`ClientConnect`): the reason is
  added with `userinfo += "\\rejmsg\\..."` to the game's own string, which
  the server never sees (the C changes the server's buffer); the client gets
  only "Connection refused.". Return the userinfo with the answer.
- [x] **Player 1 can exit a deathmatch level** (`game/g_target.py`,
  `use_target_changelevel`): without `DF_ALLOW_EXIT` the C kills whoever
  touches the exit unless it's the world (`other != world`); the port
  compares with `g_edicts[1]`, so the first player exits the level for
  everyone. Compare with `g_edicts[0]`.
- [x] **A trigger_gravity without a gravity key crashes the spawn**
  (`game/g_trigger.py`, `SP_trigger_gravity`): the C tests the key for
  NULL; the port compares it with 0, so a missing key gets past and
  `atoi(None)` raises. Test for `None` (warn and remove it, as the C).
- [x] **Chasing monsters don't snap to 45 degrees** (`game/monster/misc/move.py`,
  `SV_NewChaseDir`): the C truncates, `anglemod((int)(actor->ideal_yaw / 45) *
  45)`; the port dropped the `(int)`, so the old direction, the way back and
  the ideal yaw a monster falls back to are its exact yaw instead of the
  nearest 45 degrees below. Monsters chasing round obstacles take different
  ways. Truncate as the C.
- [x] **Makron's torso doesn't animate** (`game/monster/boss3/boss32.py`,
  `makron_torso_think`): `if ++self.s.frame >= FRAME_death320` is `+(+x)` in
  Python, so the frame never advances. Increment, then compare.
- [x] **Banned addresses aren't refused** (`game/player/client.py`,
  `ClientConnect`): the C checks the userinfo's `ip` against the `sv addip`
  list (`SV_FilterPacket`) and refuses with "Banned."; the port's
  `_SV_FilterPacket` always returns False. Check the list.
- [x] **`sv addip` with a part over 255 crashes** (`game/g_svcmds.py`,
  `StringToFilter`): the parts go into a `bytearray`, which raises for 256
  and up; the C's bytes wrap. Keep each part `& 0xFF` (in `SV_FilterPacket`
  too, once it's used).
- [x] **Armor saves a point less than Yamagi's** (`game/g_combat.py`,
  `CheckArmor`): the C multiplies the float protection by the int damage in
  float (`ceil(0.3f * 50)` is 16); the port multiplies in double (`0.3 * 50`
  is 15). For jacket armor that's 18 damages in 1-500, for combat armor 39.
  Multiply in float32.
- [x] **The turrets' rockets do fractional damage** (`game/g_turret.py`,
  `turret_breach_fire`): the C's `damage` and `speed` are ints
  (`100 + random() * 50` truncated); the port passes the float on, so a
  rocket can leave a fractional health. Truncate both.
- [x] **Single player indexes the view-weapon models** (`game/g_spawn.py`,
  `SP_worldspawn`): the C indexes the eleven `#w_*.md2` models only in coop
  and deathmatch (one block); the port's `if` holds only the blaster, so in
  single player the other ten take model configstrings, and every model
  after them has another index than Yamagi's (the demos differ). Indent the
  ten under the `if`.
- [x] **The accelerated moves lack Yamagi's zero guards** (`game/g_func.py`,
  `plat_Accelerate`): Yamagi returns when `move_speed` is 0 and when the
  move's `distance` is 0, before dividing by them; the port divides. The
  sums keep them away from 0 in the maps, so nothing changes in play, but a
  0 raises in Python where the C gets inf. Add the two guards.
- [x] **`setmaster` with an address without a port raises** (`server/sv_cmd.py`,
  `SV_SetMaster_f`): the port is set with `BigShort(PORT_MASTER)`, but the
  port's `BigShort` unpacks bytes, so an int raises `TypeError`. The C wants
  the default master port in network order: `socket.htons(PORT_MASTER)`.
  Applied on the `yquake2` branch on 2026-12-06 (commit 9c87681).
- [x] **Loading a save during quad damage or invulnerability crashes**
  (`game/player/view.py`, `G_SetClientEffects`): a loaded save gives the
  client's `quad_framenum` and `invincible_framenum` as floats (the C's
  `gclient_t` has them as floats), and `remaining & 4` raises `TypeError`
  on the first frame. The C's `remaining` is an `int`: write
  `remaining = int(ent.client.quad_framenum - g_main.level.framenum)` (and
  the same for `invincible_framenum`), as `SV_CalcBlend` already does.
  Found 2026-12-05 by loading a save made with the quad running. (The
  `yquake2` branch already has the `int(...)`.)

Found from 2026-12-06 (each checked against the `yquake2` branch that day):

All the items below were applied on the `yquake2` branch on 2026-12-06
(commit 9c87681, "Add fixes discovered in pythonic branch 2").

- [x] **The game shares the engine's random generator** (`game/g_main.py`,
  `GetGameAPI`; `common/shared/rand.py`): Yamagi's game library links its
  own copy of `rand.c`, so the game has its own generator, seeded by
  `GetGameAPI` each time the library loads, and the engine seeds its own
  in `frame.c`. The port has one module-level generator for both:
  `GetGameAPI`'s `randk_seed()` resets the engine's sequence, and the
  game's numbers then depend on how many the engine has drawn. Give the
  game its own generator state (a `Kiss`-style object, or a second module
  state), seeded in `GetGameAPI`, and have `random()`, `crandom()` and the
  game's `randk()` calls draw from it. This changes the game's random
  sequence from the port's (the `func_timer` waits, from the first frame),
  to Yamagi's. On `pythonic`: `Game.random`, checked by
  `tests/unit/test_game_api.py`. On `yquake2`: `game/game_rand.py`, which
  loads `common/shared/rand.py` a second time, reset by `GetGameAPI`.
- [x] **A save name with `..` reaches outside the save directory**
  (`server/sv_save.py`, `SV_Savegame_f` and `SV_Loadgame_f`): both print
  "Bad savedir." for a name with `..`, `/` or `\`, and then go on with it,
  as Yamagi's C does. Return after the message (a `Q2PORT` change: the C
  has the same hole).
- [x] **A downloaded MD2 of the wrong version is kept** (`client/cl_download.py`,
  `CL_RequestNextDownload`, the model skins): the version check skips the
  model but leaves it in `precache_model`, so the next model's skins are
  read from it. Free it and set `precache_model` to None before going on
  (a `Q2PORT` change: the C does the same).
- [x] **`BOX_ON_PLANE_SIDE` gives the wrong values for an axial plane**
  (`client/refresh/files/surf.py`): it returns `SIDE_FRONT` and `SIDE_BACK`
  (0 and 1), where the C macro returns the bits 1 and 2 (3 for both).
  Latent: the frustum's planes, its only users, are never axial. Return 1,
  2 and 3.
- [x] **gl3's uniform buffers are made too small** (`client/refresh/gl3/gl3_shaders.py`,
  `_gen_ubo`): `glBufferData(..., len(data), ...)` gives the count of
  floats, not the size in bytes; each update then makes the buffer whole,
  so nothing shows. Use `data.nbytes`.
