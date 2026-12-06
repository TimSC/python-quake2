"""Spawning a level's entities (Yamagi's g_spawn.c): parsing the map's
entity string into entities, by the spawn functions of their class names
(the items' first), skill and deathmatch filtering, teams, and the world's
own spawn with its configstrings and precaches.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import importlib
import math
import re
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from q2data import FormatError
from q2data import entities as q2entities
from q2data.entities import Entity
from quake2.game import edict, items, utils
from quake2.game.edict import FL_TEAMSLAVE, MOVETYPE_PUSH, Edict
from quake2.game.player import client as p_client
from quake2.game.player import death
from quake2.game.player import trail as p_trail
from quake2.game.savegame import savegame
from quake2.game.savegame.tables.fields import FieldType
from quake2.game.state import SKILL_EASY, SKILL_HARD, SKILL_HARDPLUS, SKILL_MEDIUM, reset
from quake2.shared.limits import (
    CS_CDTRACK,
    CS_LIGHTS,
    CS_MAXCLIENTS,
    CS_NAME,
    CS_SKY,
    CS_SKYAXIS,
    CS_SKYROTATE,
    CS_STATUSBAR,
)
from quake2.shared.text import caseless_equal, parse_float, parse_int

if TYPE_CHECKING:
    from quake2.game.main import Game

# edict.spawnflags: where the entity is left out
SPAWNFLAG_NOT_EASY = 0x00000100
SPAWNFLAG_NOT_MEDIUM = 0x00000200
SPAWNFLAG_NOT_HARD = 0x00000400
SPAWNFLAG_NOT_DEATHMATCH = 0x00000800
SPAWNFLAG_NOT_COOP = 0x00001000

# each class name's spawn function, by the module that has it (looked up at
# the first spawn, when every module is loaded; modules in quake2.game);
# func_group is an info_null, the tank commander a tank
SPAWNS: dict[str, tuple[str, str]] = {
    "item_health": ("items", "spawn_item_health"),
    "item_health_small": ("items", "spawn_item_health_small"),
    "item_health_large": ("items", "spawn_item_health_large"),
    "item_health_mega": ("items", "spawn_item_health_mega"),
    "info_player_start": ("player.spawn_points", "spawn_info_player_start"),
    "info_player_deathmatch": ("player.spawn_points", "spawn_info_player_deathmatch"),
    "info_player_coop": ("player.spawn_points", "spawn_info_player_coop"),
    "info_player_intermission": ("player.spawn_points", "spawn_info_player_intermission"),
    "func_plat": ("entities.func", "spawn_func_plat"),
    "func_button": ("entities.func", "spawn_func_button"),
    "func_door": ("entities.doors", "spawn_func_door"),
    "func_door_secret": ("entities.doors", "spawn_func_door_secret"),
    "func_door_rotating": ("entities.doors", "spawn_func_door_rotating"),
    "func_rotating": ("entities.func", "spawn_func_rotating"),
    "func_train": ("entities.trains", "spawn_func_train"),
    "func_water": ("entities.doors", "spawn_func_water"),
    "func_conveyor": ("entities.func", "spawn_func_conveyor"),
    "func_areaportal": ("entities.misc", "spawn_func_areaportal"),
    "func_clock": ("entities.clock", "spawn_func_clock"),
    "func_wall": ("entities.misc", "spawn_func_wall"),
    "func_object": ("entities.misc", "spawn_func_object"),
    "func_timer": ("entities.func", "spawn_func_timer"),
    "func_explosive": ("entities.misc", "spawn_func_explosive"),
    "func_killbox": ("entities.func", "spawn_func_killbox"),
    "trigger_always": ("entities.trigger", "spawn_trigger_always"),
    "trigger_once": ("entities.trigger", "spawn_trigger_once"),
    "trigger_multiple": ("entities.trigger", "spawn_trigger_multiple"),
    "trigger_relay": ("entities.trigger", "spawn_trigger_relay"),
    "trigger_push": ("entities.trigger", "spawn_trigger_push"),
    "trigger_hurt": ("entities.trigger", "spawn_trigger_hurt"),
    "trigger_key": ("entities.trigger", "spawn_trigger_key"),
    "trigger_counter": ("entities.trigger", "spawn_trigger_counter"),
    "trigger_elevator": ("entities.trains", "spawn_trigger_elevator"),
    "trigger_gravity": ("entities.trigger", "spawn_trigger_gravity"),
    "trigger_monsterjump": ("entities.trigger", "spawn_trigger_monsterjump"),
    "target_temp_entity": ("entities.target", "spawn_target_temp_entity"),
    "target_speaker": ("entities.target", "spawn_target_speaker"),
    "target_explosion": ("entities.target", "spawn_target_explosion"),
    "target_changelevel": ("entities.target", "spawn_target_changelevel"),
    "target_secret": ("entities.target", "spawn_target_secret"),
    "target_goal": ("entities.target", "spawn_target_goal"),
    "target_splash": ("entities.target", "spawn_target_splash"),
    "target_spawner": ("entities.target", "spawn_target_spawner"),
    "target_blaster": ("entities.target", "spawn_target_blaster"),
    "target_crosslevel_trigger": ("entities.target", "spawn_target_crosslevel_trigger"),
    "target_crosslevel_target": ("entities.target", "spawn_target_crosslevel_target"),
    "target_laser": ("entities.target", "spawn_target_laser"),
    "target_help": ("entities.target", "spawn_target_help"),
    "target_lightramp": ("entities.target", "spawn_target_lightramp"),
    "target_earthquake": ("entities.target", "spawn_target_earthquake"),
    "target_character": ("entities.clock", "spawn_target_character"),
    "target_string": ("entities.clock", "spawn_target_string"),
    "worldspawn": ("spawn", "spawn_worldspawn"),
    "viewthing": ("entities.misc", "spawn_viewthing"),
    "light": ("entities.misc", "spawn_light"),
    "light_mine1": ("entities.props", "spawn_light_mine1"),
    "light_mine2": ("entities.props", "spawn_light_mine2"),
    "info_null": ("entities.misc", "spawn_info_null"),
    "func_group": ("entities.misc", "spawn_info_null"),
    "info_notnull": ("entities.misc", "spawn_info_notnull"),
    "path_corner": ("entities.misc", "spawn_path_corner"),
    "point_combat": ("entities.misc", "spawn_point_combat"),
    "misc_explobox": ("entities.props", "spawn_misc_explobox"),
    "misc_banner": ("entities.props", "spawn_misc_banner"),
    "misc_satellite_dish": ("entities.props", "spawn_misc_satellite_dish"),
    "misc_gib_arm": ("entities.props", "spawn_misc_gib_arm"),
    "misc_gib_leg": ("entities.props", "spawn_misc_gib_leg"),
    "misc_gib_head": ("entities.props", "spawn_misc_gib_head"),
    "misc_insane": ("monsters.insane", "spawn_misc_insane"),
    "misc_deadsoldier": ("entities.props", "spawn_misc_deadsoldier"),
    "misc_viper": ("entities.props", "spawn_misc_viper"),
    "misc_viper_bomb": ("entities.props", "spawn_misc_viper_bomb"),
    "misc_bigviper": ("entities.props", "spawn_misc_bigviper"),
    "misc_strogg_ship": ("entities.props", "spawn_misc_strogg_ship"),
    "misc_teleporter": ("entities.misc", "spawn_misc_teleporter"),
    "misc_teleporter_dest": ("entities.misc", "spawn_misc_teleporter_dest"),
    "misc_blackhole": ("entities.props", "spawn_misc_blackhole"),
    "misc_eastertank": ("entities.props", "spawn_misc_eastertank"),
    "misc_easterchick": ("entities.props", "spawn_misc_easterchick"),
    "misc_easterchick2": ("entities.props", "spawn_misc_easterchick2"),
    "monster_berserk": ("monsters.berserker", "spawn_monster_berserk"),
    "monster_gladiator": ("monsters.gladiator", "spawn_monster_gladiator"),
    "monster_gunner": ("monsters.gunner", "spawn_monster_gunner"),
    "monster_infantry": ("monsters.infantry", "spawn_monster_infantry"),
    "monster_soldier_light": ("monsters.soldier", "spawn_monster_soldier_light"),
    "monster_soldier": ("monsters.soldier", "spawn_monster_soldier"),
    "monster_soldier_ss": ("monsters.soldier", "spawn_monster_soldier_ss"),
    "monster_tank": ("monsters.tank", "spawn_monster_tank"),
    "monster_tank_commander": ("monsters.tank", "spawn_monster_tank"),
    "monster_medic": ("monsters.medic", "spawn_monster_medic"),
    "monster_flipper": ("monsters.flipper", "spawn_monster_flipper"),
    "monster_chick": ("monsters.chick", "spawn_monster_chick"),
    "monster_parasite": ("monsters.parasite", "spawn_monster_parasite"),
    "monster_flyer": ("monsters.flyer", "spawn_monster_flyer"),
    "monster_brain": ("monsters.brain", "spawn_monster_brain"),
    "monster_floater": ("monsters.floater", "spawn_monster_floater"),
    "monster_hover": ("monsters.hover", "spawn_monster_hover"),
    "monster_mutant": ("monsters.mutant", "spawn_monster_mutant"),
    "monster_supertank": ("monsters.supertank", "spawn_monster_supertank"),
    "monster_boss2": ("monsters.boss2", "spawn_monster_boss2"),
    "monster_boss3_stand": ("monsters.boss3", "spawn_monster_boss3_stand"),
    "monster_jorg": ("monsters.boss31", "spawn_monster_jorg"),
    "monster_commander_body": ("entities.props", "spawn_monster_commander_body"),
    "turret_breach": ("entities.turret", "spawn_turret_breach"),
    "turret_base": ("entities.turret", "spawn_turret_base"),
    "turret_driver": ("entities.turret", "spawn_turret_driver"),
}
_spawn_functions: dict[str, Callable[["Game", Edict], None]] = {}

NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
SKILL_FLAGS = ((SKILL_EASY, SPAWNFLAG_NOT_EASY),
               (SKILL_MEDIUM, SPAWNFLAG_NOT_MEDIUM),
               (SKILL_HARD, SPAWNFLAG_NOT_HARD),
               (SKILL_HARDPLUS, SPAWNFLAG_NOT_HARD))
NOT_FLAGS = (SPAWNFLAG_NOT_EASY | SPAWNFLAG_NOT_MEDIUM | SPAWNFLAG_NOT_HARD
             | SPAWNFLAG_NOT_COOP | SPAWNFLAG_NOT_DEATHMATCH)


def _spawn_function(classname: str) -> Callable[["Game", Edict], None] | None:
    if not _spawn_functions:
        for name, (module, function) in SPAWNS.items():
            module_object = importlib.import_module(f"quake2.game.{module}")
            _spawn_functions[name] = getattr(module_object, function)
    return _spawn_functions.get(classname)


def call_spawn(game: "Game", ent: Edict) -> None:
    """Spawn an entity as its class: an item, or by its spawn function."""
    if not ent:
        return

    if not ent.classname:
        game.gi.dprintf("%s: NULL classname\n", "ED_CallSpawn")
        utils.free_edict(game, ent)
        return
    for item in game.items:
        if item.classname and item.classname == ent.classname:
            items.spawn_item(game, ent, item)
            return
    spawn = _spawn_function(ent.classname)
    if spawn is not None:
        spawn(game, ent)
        return
    game.gi.dprintf("%s doesn't have a spawn function\n", ent.classname)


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


def parse_field(game: "Game", key: str, value: str, ent: Edict) -> None:
    """A key of the map's entity: a spawn temporary (game.spawn_temp) or
    a field of the entity, by its type."""
    if not ent or value is None or key is None:
        return
    field = savegame.find_spawntemp_field(key)
    if field:
        target = game.spawn_temp
    else:
        field = savegame.find_spawn_field(key)
        if not field:
            game.gi.dprintf("'%s' is not a field. Value is '%s'\n", key, value)
            return
        target = ent
    # the field's path in the struct (the C's offset): "s.origin", ...
    path = field.path.split(".") if field.path else []
    for part in path[:-1]:
        target = getattr(target, part)
    name = path[-1] if path else None
    kind = FieldType
    if field.type == kind.LSTRING:
        setattr(target, name, new_string(value))
    elif field.type == kind.VECTOR:
        vector = getattr(target, name)
        # as sscanf "%f %f %f"
        numbers = NUMBER.findall(value)
        for k in range(min(3, len(numbers))):
            vector[k] = float(numbers[k])
        if len(numbers) < 3:
            vector[:] = 0
            game.gi.dprintf("%s: entity %d: incomplete '%s' field\n", "ED_ParseField",
                            ent.s.number, field.name)
    elif field.type == kind.INT:
        setattr(target, name, parse_int(value))
    elif field.type == kind.FLOAT:
        setattr(target, name, float(parse_float(value)))
    elif field.type == kind.ANGLEHACK:
        # "angle": a yaw
        vector = getattr(target, name)
        vector[0] = 0
        vector[1] = parse_float(value)
        vector[2] = 0


def load_fields(game: "Game", entity: Entity, ent: Edict) -> None:
    """Sets an edict's fields (and the spawn temporaries) from an entity's
    keys. An empty entity is cleared."""
    reset(game.spawn_temp)
    for key, value in entity.pairs:
        # keys starting with an underscore are the editors' comments
        if not key.startswith("_"):
            parse_field(game, key, value, ent)
    if not entity.pairs:
        ent.clear()


def _team_members(ent: Edict) -> bool:
    return bool(ent.inuse and ent.team and not ent.flags & FL_TEAMSLAVE)


def find_teams(game: "Game") -> None:
    """Chain the entities of each team (a door's halves, a train's parts)
    to their first, the team master."""
    edicts = game.edicts
    count = game.exports.num_edicts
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
                other.flags |= FL_TEAMSLAVE
    game.gi.dprintf("%i teams with %i entities.\n", teams, members)


def _inhibited(game: "Game", ent: Edict) -> bool:
    # left out of deathmatch, or of this skill
    if game.deathmatch.value:
        return bool(ent.spawnflags & SPAWNFLAG_NOT_DEATHMATCH)
    skill = game.skill.value
    return any(skill == level and ent.spawnflags & flag for level, flag in SKILL_FLAGS)


def _entities(game: "Game", text: str) -> Iterator[Entity]:
    """The map's entities, one at a time (each spawns before a later one's
    error), with Quake II's error messages."""
    try:
        yield from q2entities.iter_entities(text)
    except FormatError as err:
        where = "ED_LoadFromFile" if str(err).startswith("found") else "ED_ParseEntity"
        game.gi.error("%s: %s", where, str(err))


def spawn_entities(game: "Game", mapname: str, entities: str, spawnpoint: str) -> None:
    """A new level: the game's entities from the map's entity string."""
    if mapname is None or entities is None or spawnpoint is None:
        return

    gi = game.gi
    level = game.level
    # the skill is a whole number, 0 to 3
    skill_level = min(max(math.floor(game.skill.value), 0), 3)
    if game.skill.value != skill_level:
        gi.cvar_forceset("skill", f"{skill_level:f}")
    p_client.save_client_data(game)

    reset(level)
    for i in range(game.persistent.maxentities):
        game.edicts[i].clear()
    level.mapname = mapname
    game.persistent.spawnpoint = spawnpoint
    for i in range(game.persistent.maxclients):
        game.edicts[i + 1].client = game.persistent.clients[i]

    ent = None
    inhibited = 0
    for entity in _entities(game, entities):
        # the first is the world
        ent = utils.spawn(game) if ent else game.edicts[0]
        load_fields(game, entity, ent)
        # Yamagi's map fix: command's trigger_once *27 isn't left out on hard
        if (caseless_equal(level.mapname, "command")
                and caseless_equal(ent.classname, "trigger_once")
                and caseless_equal(ent.model, "*27")):
            ent.spawnflags &= ~SPAWNFLAG_NOT_HARD
        if ent is not game.edicts[0]:
            if _inhibited(game, ent):
                utils.free_edict(game, ent)
                inhibited += 1
                continue
            ent.spawnflags &= ~NOT_FLAGS
        call_spawn(game, ent)

    # the last entity may have left spawn temporaries
    game.spawn_temp.__init__()
    gi.dprintf("%i entities inhibited.\n", inhibited)
    find_teams(game)
    p_trail.trail.init(game)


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


def spawn_worldspawn(game: "Game", self: Edict) -> None:
    """The world: the level's name, sky, music, gravity and status bar, and
    the precaches every level has.

    Its keys: "sky" (the environment map), "skyaxis" and "skyrotate" (in
    degrees a second), "sounds" (the music track), "gravity" (800 by
    default) and "message" (the level's name)."""
    if not self:
        return

    gi = game.gi
    st = game.spawn_temp
    level = game.level
    self.movetype = MOVETYPE_PUSH
    self.solid = edict.SOLID_BSP
    self.inuse = True  # the world isn't spawned
    self.s.modelindex = 1  # the world's model is always the first
    # the dead players' bodies in multiplayer
    death.init_body_queue(game)
    items.set_item_names(game)
    if st.nextmap:
        level.nextmap = st.nextmap

    if self.message and self.message[0]:
        gi.configstring(CS_NAME, self.message)
        level.level_name = self.message
    else:
        level.level_name = level.mapname
    gi.configstring(CS_SKY, st.sky if st.sky and st.sky[0] else "unit1_")
    gi.configstring(CS_SKYROTATE, f"{st.skyrotate:f}")
    axis = st.skyaxis
    gi.configstring(CS_SKYAXIS, f"{axis[0]:f} {axis[1]:f} {axis[2]:f}")
    gi.configstring(CS_CDTRACK, st.music if st.music else f"{int(self.sounds)}")
    gi.configstring(CS_MAXCLIENTS, f"{int(game.maxclients.value)}")
    gi.configstring(CS_STATUSBAR,
                    dm_statusbar if game.deathmatch.value else single_statusbar)

    for image in HELP_IMAGES:
        index = gi.imageindex(image)
        if image == "i_health":
            level.pic_health = index
    gi.cvar_set("sv_gravity", str(st.gravity) if st.gravity else "800")
    game.snd_fry = gi.soundindex("player/fry.wav")  # in lava or slime
    items.precache_item(game, items.find_item(game, "Blaster"))
    for sound in PLAYER_SOUNDS:
        gi.soundindex(sound)
    # as the C, only in coop and deathmatch (the port indexed all but the
    # blaster in single player too)
    if game.coop.value or game.deathmatch.value:
        for model in VIEW_WEAPONS:
            gi.modelindex(model)
    for sound in WORLD_SOUNDS:
        gi.soundindex(sound)
    game.sm_meat_index = gi.modelindex("models/objects/gibs/sm_meat/tris.md2")
    for model in GIBS:
        gi.modelindex(model)
    for style, pattern in LIGHT_STYLES.items():
        gi.configstring(CS_LIGHTS + style, pattern)
