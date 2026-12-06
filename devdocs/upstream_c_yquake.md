# Bugs to report to Yamagi Quake II (the C project)

Found while porting Yamagi Quake II to Python, and checked against the C at
upstream `master` `f9949c45` (2026-12-03). Both were found by reading the
code and have not been reproduced on a build yet. Each section below is meant
to be pasted into an issue, and its patch into a pull request.

Already reported and merged: #1401 to #1412 (`M_PushMenu`, `SV_SetMaster_f`,
`SV_FilterPacket`, the mod switch's file handles, `CMod_LoadAreaPortals` and
`CMod_LoadLeafs`).

---

## 1. `load` and `save` go on after "Bad savedir."

**Where:** `src/server/sv_save.c`, `SV_Loadgame_f` (line 431) and
`SV_Savegame_f` (line 508).

**What happens:** both commands (`load` and `save`) check the directory name for `..`, `/` and
`\`, print "Bad savedir.", and then go on to use the name:

```c
dir = Cmd_Argv(1);

if (strstr(dir, "..") || strstr(dir, "/") || strstr(dir, "\\"))
{
	Com_Printf("Bad savedir.\n");
}

/* make sure the server.ssv file exists */
Com_sprintf(name, sizeof(name), "%s/save/%s/server.ssv",
			FS_Gamedir(), Cmd_Argv(1));
```

So `save ../../foo` writes a save outside `<gamedir>/save/` (here
`<gamedir>/../foo`, beside the game directory), and `load ../../foo`
reads one from there.

**Expected:** the command stops after the message, as the check intends.

**Impact:** small. Only the local console, a config file or `rcon` can run
these commands, and a server can't make a client save (that needs a local
game running). But a mistyped name, or a script, writes outside the save
directory.

**How to reproduce (expected from the code):** start a single-player game
and type `save ../../test`. "Bad savedir." is printed, then "Saving
game...", and a `test` directory appears beside the game directory.

**Fix:**

```diff
--- a/src/server/sv_save.c
+++ b/src/server/sv_save.c
@@ SV_Loadgame_f
 	if (strstr(dir, "..") || strstr(dir, "/") || strstr(dir, "\\"))
 	{
 		Com_Printf("Bad savedir.\n");
+		return;
 	}
@@ SV_Savegame_f
 	if (strstr(dir, "..") || strstr(dir, "/") || strstr(dir, "\\"))
 	{
 		Com_Printf("Bad savedir.\n");
+		return;
 	}
```

---

## 2. A skipped MD2 is used for the next model's skins

**Where:** `src/client/cl_download.c`, `CL_RequestNextDownload`, the check
of the models' skins (line 202).

**What happens:** each model is loaded into `precache_model` once
(`if (!precache_model)`), and its skins are then checked. A file that isn't
an alias model is freed and `precache_model` cleared before going on to the
next model. A file with the right ident but the wrong version is not:

```c
if (LittleLong(*(unsigned *)precache_model) != IDALIASHEADER)
{
	/* not an alias model */
	FS_FreeFile(precache_model);
	precache_model = 0;
	precache_model_skin = 0;
	precache_check++;
	continue;
}

pheader = (dmdl_t *)precache_model;

if (LittleLong(pheader->version) != ALIAS_VERSION)
{
	precache_check++;
	precache_model_skin = 0;
	continue; /* couldn't load it */
}
```

On the next model `precache_model` is still set, so that model's file is
never loaded, and its skins are looked up in the rejected file instead:

- `num_skins` and `ofs_skins` come from a header that was just refused, so
  `CL_CheckOrDownloadFile((char *)precache_model + ofs_skins + ...)` can
  read past the end of the buffer;
- the next model's own skins are never checked (or downloaded);
- the rejected file is not freed until a later model finishes.

**Expected:** the wrong-version file is freed and skipped, as the
not-an-alias-model case is, and the next model is loaded and checked.

**Impact:** a model file with an `IDP2` ident and another version (a
damaged file, or one from a server's download) makes the client read memory
past the file while connecting, and miss the next model's skins.

**How to reproduce (expected from the code):** with `allow_download 1` and
`allow_download_models 1`, connect to a server whose map precaches two
models, the first of which is, on the client, an `IDP2` file with a version
other than 8. The second model's skins are read from the first file.

**Fix:**

```diff
--- a/src/client/cl_download.c
+++ b/src/client/cl_download.c
@@ CL_RequestNextDownload
 					if (LittleLong(pheader->version) != ALIAS_VERSION)
 					{
+						FS_FreeFile(precache_model);
+						precache_model = 0;
 						precache_check++;
 						precache_model_skin = 0;
 						continue; /* couldn't load it */
 					}
```

---

## 3. (Optional tidy-up) Frame tables that don't match their moves

Unchanged since id's 3.21 source; no effect on play. An `mmove_t` plays the
frames `firstframe` to `lastframe` of its table, so entries past that count
are never used:

| Move | Range | Frames in the range | Entries in the table |
|---|---|---|---|
| `berserk_move_walk` (`berserker.c`) | `FRAME_walkc1`..`FRAME_walkc11` | 11 | 12 |
| `brain_move_defense` (`brain.c`) | `FRAME_defens01`..`FRAME_defens08` | 8 | 9 |
| `gunner_move_fidget` (`gunner.c`) | `FRAME_stand31`..`FRAME_stand70` | 40 | 49 |
| `boss2_move_fidget` (`boss2.c`) | `FRAME_stand1` (21)..`FRAME_stand30` (0) | backwards | 30 |

- The first three have spare entries at the end. Either drop them, or, if a
  frame was meant to be played, check which against the model.
  `FRAME_stand70` is the gunner's last stand frame, so the gunner's nine
  extra entries can't be played.
- `boss2_move_fidget` runs backwards: the boss2 model numbers its stand
  frames from `stand30` (0) to `stand50` (20), then `stand1` (21) onward.
  `M_MoveFrame` would reset the frame to `firstframe` every time and hold
  the boss still. Nothing uses the move (no `boss2_fidget` sets it), so it
  could be removed, or given the intended range.
