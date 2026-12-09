"""The game's entry points and state (Yamagi's g_main.c): the exports the
server calls, the frame that runs every entity, and the deathmatch rules.

The game's state is a ``Game``: the server's game is ``game``, given to the
exports (``get_game_api``), and each of the game's functions is given it.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
from typing import Any

from quake2.game import (
    api,
    commands,
    edict,
    item_table,
    items,
    physics,
    server_commands,
    spawn,
    utils,
)
from quake2.game.edict import FL_FLY, FL_SWIM, Edict
from quake2.game.monsters import ai, common
from quake2.game.monsters.info import EnemyCheck
from quake2.game.player import client as p_client
from quake2.game.player import hud as p_hud
from quake2.game.player import view as p_view
from quake2.game.savegame import savegame
from quake2.game.state import FRAMETIME, TAG_GAME, TAG_LEVEL, GameLocals, LevelLocals, SpawnTemp
from quake2.shared import rand, vectors
from quake2.shared.game_api import DF_SAME_LEVEL, PRINT_HIGH
from quake2.shared.text import caseless_equal


class Game:
    """The game's state, as the C's globals: the server's imports (``gi``),
    the exports, the entities, the whole game's state and the level's, the
    spawn temporaries and the cvars (looked up in ``savegame.init_game``)."""

    def __init__(self) -> None:
        self.gi = api.GameImports()
        self.exports = api.GameExports()
        self.edicts: list[Edict] = []
        # kept across levels, and in the save games' game file
        self.persistent = GameLocals()
        self.level = LevelLocals()
        self.spawn_temp = SpawnTemp()
        self.sm_meat_index = 0
        self.snd_fry = 0
        self.means_of_death = 0  # the last damage's means, for the obituary
        self.last_check = EnemyCheck()
        # Yamagi's limits on the gibs and debris thrown in one frame
        self.gibs_this_frame = 0
        self.debris_this_frame = 0
        # the game's copy of the item table, the operator's IP filters and the
        # push triggers' sound (the C's statics)
        self.items = items.ItemList(item_table.ITEMS)
        self.ip_filters = server_commands.IpFilterList()
        self.wind_sound = 0
        # the cvars
        self.deathmatch: Any = None
        self.coop: Any = None
        self.coop_pickup_weapons: Any = None
        self.coop_elevator_delay: Any = None
        self.dmflags: Any = None
        self.skill: Any = None
        self.fraglimit: Any = None
        self.timelimit: Any = None
        self.password: Any = None
        self.spectator_password: Any = None
        self.needpass: Any = None
        self.maxclients: Any = None
        self.maxspectators: Any = None
        self.maxentities: Any = None
        self.g_select_empty: Any = None
        self.dedicated: Any = None
        self.g_footsteps: Any = None
        self.g_monsterfootsteps: Any = None
        self.g_fix_triggered: Any = None
        self.g_commanderbody_nogod: Any = None
        self.filterban: Any = None
        self.sv_maxvelocity: Any = None
        self.sv_gravity: Any = None
        self.sv_rollspeed: Any = None
        self.sv_rollangle: Any = None
        self.gun_x: Any = None
        self.gun_y: Any = None
        self.gun_z: Any = None
        self.g_gun_bob: Any = None
        self.g_gun_idle: Any = None
        self.run_pitch: Any = None
        self.run_roll: Any = None
        self.bob_up: Any = None
        self.bob_pitch: Any = None
        self.bob_roll: Any = None
        self.sv_cheats: Any = None
        self.flood_msgs: Any = None
        self.flood_persecond: Any = None
        self.flood_waitdelay: Any = None
        self.sv_maplist: Any = None
        self.gib_on: Any = None
        self.aimfix: Any = None
        self.g_machinegun_norecoil: Any = None
        self.g_quick_weap: Any = None
        self.g_swap_speed: Any = None

    @functools.cached_property
    def random(self) -> rand.Kiss:
        """The game's random numbers: its own generator, seeded, as Yamagi's
        game library has its own copy of rand.c. ``get_game_api`` gives it
        a fresh one each time the game is loaded."""
        return seeded_generator()


def seeded_generator() -> rand.Kiss:
    """A new generator, seeded as GetGameAPI seeds the library's fresh one."""
    generator = rand.Kiss()
    generator.seed()
    return generator


# The game the server runs: one for the process, as the C's library. Only
# get_game_api uses it; everything else is given the game.
game = Game()

NEEDPASS_PLAYER = 1
NEEDPASS_SPECTATOR = 2


def shutdown_game(game: "Game") -> None:
    gi = game.gi
    gi.dprintf("==== ShutdownGame ====\n")
    gi.free_tags(TAG_LEVEL)
    gi.free_tags(TAG_GAME)


def get_game_api(imports: Any) -> Any:
    """The game's exports, for the server's imports: the game's functions,
    given the game."""
    game.gi = imports
    exports = game.exports
    exports.api_version = api.GAME_API_VERSION
    for name, function in (
            ("init", savegame.init_game),
            ("shutdown", shutdown_game),
            ("spawn_entities", spawn.spawn_entities),
            ("write_game", savegame.write_game),
            ("read_game", savegame.read_game),
            ("write_level", savegame.write_level),
            ("read_level", savegame.read_level),
            ("client_think", p_client.client_think),
            ("client_connect", p_client.client_connect),
            ("client_userinfo_changed", p_client.client_userinfo_changed),
            ("client_disconnect", p_client.client_disconnect),
            ("client_begin", p_client.client_begin),
            ("client_command", commands.client_command),
            ("run_frame", run_frame),
            ("server_command", server_commands.server_command)):
        setattr(exports, name, functools.partial(function, game))
    # Yamagi's game library has its own generator, fresh each time it is
    # loaded, which GetGameAPI seeds: the game's numbers don't follow the
    # engine's
    game.random = seeded_generator()
    return exports


def _players(game: "Game") -> list[Edict]:
    return game.edicts[1:int(game.maxclients.value) + 1]


def client_end_server_frames(game: "Game") -> None:
    """The players' views, now that the frame's pushes and damage are in."""
    for ent in _players(game):
        if ent.inuse and ent.client:
            p_view.view.end_server_frame(game, ent)


def create_target_changelevel(game: "Game", map_name: str | None) -> Edict | None:
    """A changelevel to a map, for the end of a deathmatch level."""
    if map_name is None:
        return None
    ent = utils.spawn(game)
    ent.classname = "target_changelevel"
    level = game.level
    level.nextmap = map_name
    ent.map = level.nextmap
    return ent


def _next_in_map_list(game: "Game", maps: list[str]) -> str | None:
    # the map after this one in sv_maplist (round to the first), or None if
    # it isn't there; a list of only this map gives the map as it's named now
    level = game.level
    for i, name in enumerate(maps):
        if caseless_equal(name, level.mapname):
            if i + 1 < len(maps):
                return maps[i + 1]
            return maps[0] if i else level.mapname
    return None


def end_dm_level(game: "Game") -> None:
    """The time or frag limit is hit: on to the same map (with
    DF_SAME_LEVEL), the next in sv_maplist, the level's next map, its
    changelevel, or else the same map again."""
    level = game.level
    sv_maplist = game.sv_maplist
    if int(game.dmflags.value) & DF_SAME_LEVEL:
        p_hud.begin_intermission(game, create_target_changelevel(game, level.mapname))
        return
    if sv_maplist.string:
        next_map = _next_in_map_list(game, sv_maplist.string.replace(",", " ").split())
        if next_map is not None:
            p_hud.begin_intermission(game, create_target_changelevel(game, next_map))
            return
    if level.nextmap:
        p_hud.begin_intermission(game, create_target_changelevel(game, level.nextmap))
        return
    ent = utils.find(game, None, "classname", "target_changelevel")
    # a map without a changelevel goes round again
    p_hud.begin_intermission(game, ent or create_target_changelevel(game, level.mapname))


def check_need_pass(game: "Game") -> None:
    """Keep needpass (for the server browsers) up to date with the
    passwords."""
    password = game.password
    spectator_password = game.spectator_password
    if not password.modified and not spectator_password.modified:
        return
    password.modified = spectator_password.modified = False
    need = 0
    if password.string and not caseless_equal(password.string, "none"):
        need |= NEEDPASS_PLAYER
    if spectator_password.string and not caseless_equal(spectator_password.string, "none"):
        need |= NEEDPASS_SPECTATOR
    game.gi.cvar_set("needpass", f"{need}")


def check_dm_rules(game: "Game") -> None:
    gi = game.gi
    level = game.level
    timelimit = game.timelimit
    fraglimit = game.fraglimit
    if level.intermissiontime or not game.deathmatch.value:
        return
    if timelimit.value and level.time >= timelimit.value * 60:
        gi.bprintf(PRINT_HIGH, "Timelimit hit.\n")
        end_dm_level(game)
        return
    if fraglimit.value:
        for client, ent in zip(game.persistent.clients, _players(game), strict=False):
            if ent.inuse and client.resp.score >= fraglimit.value:
                gi.bprintf(PRINT_HIGH, "Fraglimit hit.\n")
                end_dm_level(game)
                return


def exit_level(game: "Game") -> None:
    """Leave the intermission for the next map; the players keep no more
    health than their maximum."""
    level = game.level
    game.gi.add_command_string(f'gamemap "{level.changemap}"\n')
    level.changemap = None
    level.exitintermission = 0
    level.intermissiontime = 0
    client_end_server_frames(game)
    for ent in _players(game):
        if ent.inuse and ent.health > ent.max_health:
            ent.health = ent.max_health
    game.debris_this_frame = 0
    game.gibs_this_frame = 0


def run_frame(game: "Game") -> None:
    """A tenth of a second of the world: every entity in use runs (the world
    too), the players' last; then the deathmatch rules and the players'
    views."""
    level = game.level
    level.framenum += 1
    level.time = level.framenum * FRAMETIME
    game.gibs_this_frame = 0
    game.debris_this_frame = 0
    # the player the monsters look for this frame
    ai.set_sight_client(game)
    if level.exitintermission:
        exit_level(game)
        return

    players = int(game.maxclients.value)
    edicts = game.edicts
    for i in range(game.exports.num_edicts):
        ent = edicts[i]
        if not ent.inuse:
            continue
        level.current_entity = ent
        vectors.vector_copy(ent.s.origin, ent.s.old_origin)
        # off a ground entity that moved
        ground = ent.groundentity
        if ground and ground.linkcount != ent.groundentity_linkcount:
            ent.groundentity = None
            if (not ent.flags & (FL_SWIM | FL_FLY)
                    and ent.svflags & edict.SVF_MONSTER):
                common.check_ground(game, ent)
        if 0 < i <= players:
            p_client.client_begin_server_frame(game, ent)
            continue
        physics.run_entity(game, ent)

    check_dm_rules(game)
    check_need_pass(game)
    client_end_server_frames(game)
