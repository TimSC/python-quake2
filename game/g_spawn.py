"""Spawning a level's entities (Yamagi's g_spawn.c): parsing the map's
entity string into entities, by the spawn functions of their class names
(the items' first), skill and deathmatch filtering, teams, and the world's
own spawn with its configstrings and precaches.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import importlib
import math
import re
from collections.abc import Callable
from typing import Any

from common.header import shared
from common.shared import shared as shared_c
from game import g_main, g_utils
from game.header import game as game_h
from game.header import local
from game.savegame import savegame

# each class name's spawn function, by the module that has it (looked up at
# the first spawn, when every module is loaded); func_group is an info_null,
# the tank commander a tank
SPAWNS: dict[str, tuple[str, str]] = {
    "item_health": ("game.g_items", "SP_item_health"),
    "item_health_small": ("game.g_items", "SP_item_health_small"),
    "item_health_large": ("game.g_items", "SP_item_health_large"),
    "item_health_mega": ("game.g_items", "SP_item_health_mega"),
    "info_player_start": ("game.player.client", "SP_info_player_start"),
    "info_player_deathmatch": ("game.player.client", "SP_info_player_deathmatch"),
    "info_player_coop": ("game.player.client", "SP_info_player_coop"),
    "info_player_intermission": ("game.player.client", "SP_info_player_intermission"),
    "func_plat": ("game.g_func", "SP_func_plat"),
    "func_button": ("game.g_func", "SP_func_button"),
    "func_door": ("game.g_func", "SP_func_door"),
    "func_door_secret": ("game.g_func", "SP_func_door_secret"),
    "func_door_rotating": ("game.g_func", "SP_func_door_rotating"),
    "func_rotating": ("game.g_func", "SP_func_rotating"),
    "func_train": ("game.g_func", "SP_func_train"),
    "func_water": ("game.g_func", "SP_func_water"),
    "func_conveyor": ("game.g_func", "SP_func_conveyor"),
    "func_areaportal": ("game.g_misc", "SP_func_areaportal"),
    "func_clock": ("game.g_misc", "SP_func_clock"),
    "func_wall": ("game.g_misc", "SP_func_wall"),
    "func_object": ("game.g_misc", "SP_func_object"),
    "func_timer": ("game.g_func", "SP_func_timer"),
    "func_explosive": ("game.g_misc", "SP_func_explosive"),
    "func_killbox": ("game.g_func", "SP_func_killbox"),
    "trigger_always": ("game.g_trigger", "SP_trigger_always"),
    "trigger_once": ("game.g_trigger", "SP_trigger_once"),
    "trigger_multiple": ("game.g_trigger", "SP_trigger_multiple"),
    "trigger_relay": ("game.g_trigger", "SP_trigger_relay"),
    "trigger_push": ("game.g_trigger", "SP_trigger_push"),
    "trigger_hurt": ("game.g_trigger", "SP_trigger_hurt"),
    "trigger_key": ("game.g_trigger", "SP_trigger_key"),
    "trigger_counter": ("game.g_trigger", "SP_trigger_counter"),
    "trigger_elevator": ("game.g_func", "SP_trigger_elevator"),
    "trigger_gravity": ("game.g_trigger", "SP_trigger_gravity"),
    "trigger_monsterjump": ("game.g_trigger", "SP_trigger_monsterjump"),
    "target_temp_entity": ("game.g_target", "SP_target_temp_entity"),
    "target_speaker": ("game.g_target", "SP_target_speaker"),
    "target_explosion": ("game.g_target", "SP_target_explosion"),
    "target_changelevel": ("game.g_target", "SP_target_changelevel"),
    "target_secret": ("game.g_target", "SP_target_secret"),
    "target_goal": ("game.g_target", "SP_target_goal"),
    "target_splash": ("game.g_target", "SP_target_splash"),
    "target_spawner": ("game.g_target", "SP_target_spawner"),
    "target_blaster": ("game.g_target", "SP_target_blaster"),
    "target_crosslevel_trigger": ("game.g_target", "SP_target_crosslevel_trigger"),
    "target_crosslevel_target": ("game.g_target", "SP_target_crosslevel_target"),
    "target_laser": ("game.g_target", "SP_target_laser"),
    "target_help": ("game.g_target", "SP_target_help"),
    "target_lightramp": ("game.g_target", "SP_target_lightramp"),
    "target_earthquake": ("game.g_target", "SP_target_earthquake"),
    "target_character": ("game.g_misc", "SP_target_character"),
    "target_string": ("game.g_misc", "SP_target_string"),
    "worldspawn": ("game.g_spawn", "SP_worldspawn"),
    "viewthing": ("game.g_misc", "SP_viewthing"),
    "light": ("game.g_misc", "SP_light"),
    "light_mine1": ("game.g_misc", "SP_light_mine1"),
    "light_mine2": ("game.g_misc", "SP_light_mine2"),
    "info_null": ("game.g_misc", "SP_info_null"),
    "func_group": ("game.g_misc", "SP_info_null"),
    "info_notnull": ("game.g_misc", "SP_info_notnull"),
    "path_corner": ("game.g_misc", "SP_path_corner"),
    "point_combat": ("game.g_misc", "SP_point_combat"),
    "misc_explobox": ("game.g_misc", "SP_misc_explobox"),
    "misc_banner": ("game.g_misc", "SP_misc_banner"),
    "misc_satellite_dish": ("game.g_misc", "SP_misc_satellite_dish"),
    "misc_gib_arm": ("game.g_misc", "SP_misc_gib_arm"),
    "misc_gib_leg": ("game.g_misc", "SP_misc_gib_leg"),
    "misc_gib_head": ("game.g_misc", "SP_misc_gib_head"),
    "misc_insane": ("game.monster.insane.insane", "SP_misc_insane"),
    "misc_deadsoldier": ("game.g_misc", "SP_misc_deadsoldier"),
    "misc_viper": ("game.g_misc", "SP_misc_viper"),
    "misc_viper_bomb": ("game.g_misc", "SP_misc_viper_bomb"),
    "misc_bigviper": ("game.g_misc", "SP_misc_bigviper"),
    "misc_strogg_ship": ("game.g_misc", "SP_misc_strogg_ship"),
    "misc_teleporter": ("game.g_misc", "SP_misc_teleporter"),
    "misc_teleporter_dest": ("game.g_misc", "SP_misc_teleporter_dest"),
    "misc_blackhole": ("game.g_misc", "SP_misc_blackhole"),
    "misc_eastertank": ("game.g_misc", "SP_misc_eastertank"),
    "misc_easterchick": ("game.g_misc", "SP_misc_easterchick"),
    "misc_easterchick2": ("game.g_misc", "SP_misc_easterchick2"),
    "monster_berserk": ("game.monster.berserker.berserker", "SP_monster_berserk"),
    "monster_gladiator": ("game.monster.gladiator.gladiator", "SP_monster_gladiator"),
    "monster_gunner": ("game.monster.gunner.gunner", "SP_monster_gunner"),
    "monster_infantry": ("game.monster.infantry.infantry", "SP_monster_infantry"),
    "monster_soldier_light": ("game.monster.soldier.soldier", "SP_monster_soldier_light"),
    "monster_soldier": ("game.monster.soldier.soldier", "SP_monster_soldier"),
    "monster_soldier_ss": ("game.monster.soldier.soldier", "SP_monster_soldier_ss"),
    "monster_tank": ("game.monster.tank.tank", "SP_monster_tank"),
    "monster_tank_commander": ("game.monster.tank.tank", "SP_monster_tank"),
    "monster_medic": ("game.monster.medic.medic", "SP_monster_medic"),
    "monster_flipper": ("game.monster.flipper.flipper", "SP_monster_flipper"),
    "monster_chick": ("game.monster.chick.chick", "SP_monster_chick"),
    "monster_parasite": ("game.monster.parasite.parasite", "SP_monster_parasite"),
    "monster_flyer": ("game.monster.flyer.flyer", "SP_monster_flyer"),
    "monster_brain": ("game.monster.brain.brain", "SP_monster_brain"),
    "monster_floater": ("game.monster.float.float", "SP_monster_floater"),
    "monster_hover": ("game.monster.hover.hover", "SP_monster_hover"),
    "monster_mutant": ("game.monster.mutant.mutant", "SP_monster_mutant"),
    "monster_supertank": ("game.monster.supertank.supertank", "SP_monster_supertank"),
    "monster_boss2": ("game.monster.boss2.boss2", "SP_monster_boss2"),
    "monster_boss3_stand": ("game.monster.boss3.boss3", "SP_monster_boss3_stand"),
    "monster_jorg": ("game.monster.boss3.boss31", "SP_monster_jorg"),
    "monster_commander_body": ("game.g_misc", "SP_monster_commander_body"),
    "turret_breach": ("game.g_turret", "SP_turret_breach"),
    "turret_base": ("game.g_turret", "SP_turret_base"),
    "turret_driver": ("game.g_turret", "SP_turret_driver"),
}
_spawn_functions: dict[str, Callable[[Any], None]] = {}

NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
SKILL_FLAGS = ((local.SKILL_EASY, local.SPAWNFLAG_NOT_EASY),
               (local.SKILL_MEDIUM, local.SPAWNFLAG_NOT_MEDIUM),
               (local.SKILL_HARD, local.SPAWNFLAG_NOT_HARD),
               (local.SKILL_HARDPLUS, local.SPAWNFLAG_NOT_HARD))
NOT_FLAGS = (local.SPAWNFLAG_NOT_EASY | local.SPAWNFLAG_NOT_MEDIUM | local.SPAWNFLAG_NOT_HARD
             | local.SPAWNFLAG_NOT_COOP | local.SPAWNFLAG_NOT_DEATHMATCH)


def _spawn_function(classname: str) -> Callable[[Any], None] | None:
    if not _spawn_functions:
        for name, (module, function) in SPAWNS.items():
            _spawn_functions[name] = getattr(importlib.import_module(module), function)
    return _spawn_functions.get(classname)


def call_spawn(ent: Any) -> None:
    """Spawn an entity as its class: an item, or by its spawn function."""
    if not ent:
        return
    from game import g_items  # g_items imports this module

    if not ent.classname:
        g_main.gi.dprintf("%s: NULL classname\n", "ED_CallSpawn")
        g_utils.free_edict(ent)
        return
    for item in g_items.items:
        if item.classname and item.classname == ent.classname:
            g_items.spawn_item(ent, item)
            return
    spawn = _spawn_function(ent.classname)
    if spawn is not None:
        spawn(ent)
        return
    g_main.gi.dprintf("%s doesn't have a spawn function\n", ent.classname)


def new_string(text: str | None) -> str | None:
    """A map's string value: a backslash and n is a new line; a backslash
    before anything else is a backslash (what follows is dropped)."""
    if text is None:
        return None
    out = []
    i = 0
    while i < len(text):
        if text[i] == "\\" and i < len(text) - 1:
            i += 1
            out.append("\n" if text[i] == "n" else "\\")
        else:
            out.append(text[i])
        i += 1
    return "".join(out)


def parse_field(key: str, value: str, ent: Any) -> None:
    """A key of the map's entity: a spawn temporary (g_main.st) or a field
    of the entity, by its type."""
    if not ent or value is None or key is None:
        return
    field = savegame.find_spawntemp_field(key)
    if field:
        target = g_main.st
    else:
        field = savegame.find_spawn_field(key)
        if not field:
            g_main.gi.dprintf("'%s' is not a field. Value is '%s'\n", key, value)
            return
        target = ent
    # the field's path in the struct (the C's offset): "s.origin", ...
    path = field.ofs.split(".") if field.ofs else []
    for part in path[:-1]:
        target = getattr(target, part)
    name = path[-1] if path else None
    kind = local.fieldtype_t
    if field.type == kind.F_LSTRING:
        setattr(target, name, new_string(value))
    elif field.type == kind.F_VECTOR:
        vector = getattr(target, name)
        # as sscanf "%f %f %f"
        numbers = NUMBER.findall(value)
        for k in range(min(3, len(numbers))):
            vector[k] = float(numbers[k])
        if len(numbers) < 3:
            vector[:] = 0
            g_main.gi.dprintf("%s: entity %d: incomplete '%s' field\n", "ED_ParseField",
                              ent.s.number, field.name)
    elif field.type == kind.F_INT:
        setattr(target, name, shared_c.atoi(value))
    elif field.type == kind.F_FLOAT:
        setattr(target, name, float(shared_c.atof(value)))
    elif field.type == kind.F_ANGLEHACK:
        # "angle": a yaw
        vector = getattr(target, name)
        vector[0] = 0
        vector[1] = shared_c.atof(value)
        vector[2] = 0


def parse_edict(data: str, ent: Any, cursor: int) -> int:
    """One entity's keys, from the opening brace to the closing one; the
    cursor after it. An empty entity is cleared."""
    if not ent:
        return None
    gi = g_main.gi
    init = False
    g_main.st.__dict__.update(local.spawn_temp_t().__dict__)
    while True:
        keyname, cursor = shared_c.COM_Parse(data, cursor)
        if keyname == "}":
            break
        if cursor is None:
            gi.error("ED_ParseEntity: EOF without closing brace")
        value, cursor = shared_c.COM_Parse(data, cursor)
        if cursor is None:
            gi.error("ED_ParseEntity: EOF without closing brace")
        if value == "}":
            gi.error("ED_ParseEntity: closing brace without data")
        init = True
        # keys starting with an underscore are the editors' comments
        if keyname[0] == "_":
            continue
        parse_field(keyname, value, ent)
    if not init:
        ent.__dict__.update(game_h.edict_t().__dict__)
    return cursor


def _team_members(ent: Any) -> bool:
    return bool(ent.inuse and ent.team and not ent.flags & local.FL_TEAMSLAVE)


def find_teams() -> None:
    """Chain the entities of each team (a door's halves, a train's parts)
    to their first, the team master."""
    edicts = g_main.g_edicts
    count = g_main.glob.num_edicts
    teams = 0
    members = 0
    for i in range(1, count):
        master = edicts[i]
        if not _team_members(master):
            continue
        chain = master
        master.teammaster = master
        teams += 1
        members += 1
        for j in range(i + 1, count):
            other = edicts[j]
            if _team_members(other) and master.team == other.team:
                members += 1
                chain.teamchain = other
                other.teammaster = master
                chain = other
                other.flags |= local.FL_TEAMSLAVE
    g_main.gi.dprintf("%i teams with %i entities.\n", teams, members)


def _inhibited(ent: Any) -> bool:
    # left out of deathmatch, or of this skill
    if g_main.deathmatch.value:
        return bool(ent.spawnflags & local.SPAWNFLAG_NOT_DEATHMATCH)
    skill = g_main.skill.value
    return any(skill == level and ent.spawnflags & flag for level, flag in SKILL_FLAGS)


def spawn_entities(mapname: str, entities: str, spawnpoint: str) -> None:
    """A new level: the game's entities from the map's entity string."""
    if mapname is None or entities is None or spawnpoint is None:
        return
    from game.player import client as p_client
    from game.player import trail as p_trail

    gi = g_main.gi
    level = g_main.level
    # the skill is a whole number, 0 to 3
    skill_level = min(max(math.floor(g_main.skill.value), 0), 3)
    if g_main.skill.value != skill_level:
        gi.cvar_forceset("skill", f"{skill_level:f}")
    p_client.save_client_data()

    level.__dict__.update(local.level_locals_t().__dict__)
    for i in range(g_main.game.maxentities):
        g_main.g_edicts[i].__dict__.update(game_h.edict_t().__dict__)
    level.mapname = mapname
    g_main.game.spawnpoint = spawnpoint
    for i in range(g_main.game.maxclients):
        g_main.g_edicts[i + 1].client = g_main.game.clients[i]

    ent = None
    inhibited = 0
    cursor = 0
    while True:
        token, cursor = shared_c.COM_Parse(entities, cursor)
        if cursor is None:
            break
        if token[0] != "{":
            gi.error("ED_LoadFromFile: found %s when expecting {", token)
        # the first is the world
        ent = g_utils.spawn() if ent else g_main.g_edicts[0]
        cursor = parse_edict(entities, ent, cursor)
        # Yamagi's map fix: command's trigger_once *27 isn't left out on hard
        if (shared_c.Q_stricmp(level.mapname, "command") == 0
                and shared_c.Q_stricmp(ent.classname, "trigger_once") == 0
                and shared_c.Q_stricmp(ent.model, "*27") == 0):
            ent.spawnflags &= ~local.SPAWNFLAG_NOT_HARD
        if ent is not g_main.g_edicts[0]:
            if _inhibited(ent):
                g_utils.free_edict(ent)
                inhibited += 1
                continue
            ent.spawnflags &= ~NOT_FLAGS
        call_spawn(ent)

    # the last entity may have left spawn temporaries
    g_main.st.__init__()
    gi.dprintf("%i entities inhibited.\n", inhibited)
    find_teams()
    p_trail.trail.init()


# The status bar programs the clients draw (configstring CS_STATUSBAR): the
# exact strings of the C
_STATUSBAR_TOP = (
    "yb\t-24 "
    "xv\t0 "
    "hnum "
    "xv\t50 "
    "pic 0 "
    "if 2 "
    "\txv\t100 "
    "\tanum "
    "\txv\t150 "
    "\tpic 2 "
    "endif "
    "if 4 "
    "\txv\t200 "
    "\trnum "
    "\txv\t250 "
    "\tpic 4 "
    "endif "
    "if 6 "
    "\txv\t296 "
    "\tpic 6 "
    "endif "
    "yb\t-50 "
    "if 7 "
    "\txv\t0 "
    "\tpic 7 "
    "\txv\t26 "
    "\tyb\t-42 "
    "\tstat_string 8 "
    "\tyb\t-50 "
    "endif "
    "if 9 "
)
_STATUSBAR_HELP = (
    "\tnum\t2\t10 "
    "\txv\t296 "
    "\tpic\t9 "
    "endif "
    "if 11 "
    "\txv\t148 "
    "\tpic\t11 "
    "endif "
)
single_statusbar = _STATUSBAR_TOP + "\txv\t262 " + _STATUSBAR_HELP
dm_statusbar = (
    _STATUSBAR_TOP + "\txv\t246 " + _STATUSBAR_HELP
    + "xr\t-50 "
    "yt 2 "
    "num 3 14 "
    "if 17 "
    "  xv 0 "
    "  yb -58 "
    '  string2 "SPECTATOR MODE" '
    "endif "
    "if 16 "
    "  xv 0 "
    "  yb -68 "
    '  string "Chasing" '
    "  xv 64 "
    "  stat_string 16 "
    "endif "
)

# the precaches, in the C's order (the configstrings' indexes follow it)
HELP_IMAGES = ("i_help", "i_health", "help", "field_3")
PLAYER_SOUNDS = (
    "player/lava1.wav", "player/lava2.wav", "misc/pc_up.wav", "misc/talk1.wav",
    "misc/udeath.wav",
    "items/respawn1.wav",  # gibs
    # sexed: the player model's own
    "*death1.wav", "*death2.wav", "*death3.wav", "*death4.wav", "*fall1.wav", "*fall2.wav",
    "*gurp1.wav", "*gurp2.wav", "*jump1.wav", "*pain25_1.wav", "*pain25_2.wav",
    "*pain50_1.wav", "*pain50_2.wav", "*pain75_1.wav", "*pain75_2.wav", "*pain100_1.wav",
    "*pain100_2.wav",
)
# the view weapons, only in multiplayer; the order is the VWep indexes'
VIEW_WEAPONS = (
    "#w_blaster.md2", "#w_shotgun.md2", "#w_sshotgun.md2", "#w_machinegun.md2",
    "#w_chaingun.md2", "#a_grenades.md2", "#w_glauncher.md2", "#w_rlauncher.md2",
    "#w_hyperblaster.md2", "#w_railgun.md2", "#w_bfg.md2",
)
WORLD_SOUNDS = (
    "player/gasp1.wav",  # gasping for air
    "player/gasp2.wav",  # the head out of the water, not gasping
    "player/watr_in.wav", "player/watr_out.wav", "player/watr_un.wav",
    "player/u_breath1.wav", "player/u_breath2.wav",
    "items/pkup.wav", "world/land.wav", "misc/h2ohit1.wav", "items/damage.wav",
    "items/protect.wav", "items/protect4.wav", "weapons/noammo.wav", "infantry/inflies1.wav",
)
GIBS = (
    "models/objects/gibs/arm/tris.md2", "models/objects/gibs/bone/tris.md2",
    "models/objects/gibs/bone2/tris.md2", "models/objects/gibs/chest/tris.md2",
    "models/objects/gibs/skull/tris.md2", "models/objects/gibs/head2/tris.md2",
)
# the light styles: 'a' is dark, 'm' normal, 'z' twice as bright; 32 to 62 are
# the map's switchable lights
LIGHT_STYLES = {
    0: "m",  # normal
    1: "mmnmmommommnonmmonqnmmo",  # flicker
    2: "abcdefghijklmnopqrstuvwxyzyxwvutsrqponmlkjihgfedcba",  # slow strong pulse
    3: "mmmmmaaaaammmmmaaaaaabcdefgabcdefg",  # candle
    4: "mamamamamama",  # fast strobe
    5: "jklmnopqrstuvwxyzyxwvutsrqponmlkj",  # gentle pulse
    6: "nmonqnmomnmomomno",  # flicker (2)
    7: "mmmaaaabcdefgmmmmaaaammmaamm",  # candle (2)
    8: "mmmaaammmaaammmabcdefaaaammmmabcdefmmmaaaa",  # candle (3)
    9: "aaaaaaaazzzzzzzz",  # slow strobe
    10: "mmamammmmammamamaaamammma",  # fluorescent flicker
    11: "abcdefghijklmnopqrrqponmlkjihgfedcba",  # slow pulse, not to black
    63: "a",  # testing
}


def SP_worldspawn(self: Any) -> None:  # noqa: N802
    """The world: the level's name, sky, music, gravity and status bar, and
    the precaches every level has.

    Its keys: "sky" (the environment map), "skyaxis" and "skyrotate" (in
    degrees a second), "sounds" (the music track), "gravity" (800 by
    default) and "message" (the level's name)."""
    if not self:
        return
    from game import g_items  # g_items imports this module
    from game.player import client as p_client

    gi = g_main.gi
    st = g_main.st
    level = g_main.level
    self.movetype = local.MOVETYPE_PUSH
    self.solid = game_h.SOLID_BSP
    self.inuse = True  # the world isn't spawned
    self.s.modelindex = 1  # the world's model is always the first
    # the dead players' bodies in multiplayer
    p_client.init_body_queue()
    g_items.set_item_names()
    if st.nextmap:
        level.nextmap = st.nextmap

    if self.message and self.message[0]:
        gi.configstring(shared.CS_NAME, self.message)
        level.level_name = self.message
    else:
        level.level_name = level.mapname
    gi.configstring(shared.CS_SKY, st.sky if st.sky and st.sky[0] else "unit1_")
    gi.configstring(shared.CS_SKYROTATE, f"{st.skyrotate:f}")
    axis = st.skyaxis
    gi.configstring(shared.CS_SKYAXIS, f"{axis[0]:f} {axis[1]:f} {axis[2]:f}")
    gi.configstring(shared.CS_CDTRACK, st.music if st.music else f"{int(self.sounds)}")
    gi.configstring(shared.CS_MAXCLIENTS, f"{int(g_main.maxclients.value)}")
    gi.configstring(shared.CS_STATUSBAR,
                    dm_statusbar if g_main.deathmatch.value else single_statusbar)

    for image in HELP_IMAGES:
        index = gi.imageindex(image)
        if image == "i_health":
            level.pic_health = index
    gi.cvar_set("sv_gravity", str(st.gravity) if st.gravity else "800")
    g_main.snd_fry = gi.soundindex("player/fry.wav")  # in lava or slime
    g_items.precache_item(g_items.find_item("Blaster"))
    for sound in PLAYER_SOUNDS:
        gi.soundindex(sound)
    # as the C, only in coop and deathmatch (the port indexed all but the
    # blaster in single player too)
    if g_main.coop.value or g_main.deathmatch.value:
        for model in VIEW_WEAPONS:
            gi.modelindex(model)
    for sound in WORLD_SOUNDS:
        gi.soundindex(sound)
    g_main.sm_meat_index = gi.modelindex("models/objects/gibs/sm_meat/tris.md2")
    for model in GIBS:
        gi.modelindex(model)
    for style, pattern in LIGHT_STYLES.items():
        gi.configstring(shared.CS_LIGHTS + style, pattern)
