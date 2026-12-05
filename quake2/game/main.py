"""The game's entry points and state (Yamagi's g_main.c): the exports the
server calls, the frame that runs every entity, and the deathmatch rules.

The game's state is this module's, as the C's globals: the server's imports
(``gi``), the exports (``glob``), the entities, the game and level, the
spawn temporaries and the cvars (looked up in ``savegame.init_game``).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from quake2.engine import rand, shared, vectors
from quake2.engine.text import caseless_equal
from quake2.game import (
    api,
    commands,
    edict,
    gibs,
    local,
    physics,
    server_commands,
    spawn,
    utils,
)
from quake2.game.monsters import ai, common
from quake2.game.player import client as p_client
from quake2.game.player import hud as p_hud
from quake2.game.player import view as p_view
from quake2.game.savegame import savegame

gi = api.GameImports()
glob = api.GameExports()  # the C's globals, the game's exports
g_edicts: Any = None
game = local.GameLocals()
level = local.LevelLocals()
st = local.SpawnTemp()
sm_meat_index = 0
snd_fry = 0
means_of_death = 0  # the last damage's means, for the obituary

deathmatch: Any = None
coop: Any = None
coop_pickup_weapons: Any = None
coop_elevator_delay: Any = None
dmflags: Any = None
skill: Any = None
fraglimit: Any = None
timelimit: Any = None
password: Any = None
spectator_password: Any = None
needpass: Any = None
maxclients: Any = None
maxspectators: Any = None
maxentities: Any = None
g_select_empty: Any = None
dedicated: Any = None
g_footsteps: Any = None
g_monsterfootsteps: Any = None
g_fix_triggered: Any = None
g_commanderbody_nogod: Any = None
filterban: Any = None
sv_maxvelocity: Any = None
sv_gravity: Any = None
sv_rollspeed: Any = None
sv_rollangle: Any = None
gun_x: Any = None
gun_y: Any = None
gun_z: Any = None
run_pitch: Any = None
run_roll: Any = None
bob_up: Any = None
bob_pitch: Any = None
bob_roll: Any = None
sv_cheats: Any = None
flood_msgs: Any = None
flood_persecond: Any = None
flood_waitdelay: Any = None
sv_maplist: Any = None
gib_on: Any = None
aimfix: Any = None
g_machinegun_norecoil: Any = None
g_quick_weap: Any = None
g_swap_speed: Any = None

NEEDPASS_PLAYER = 1
NEEDPASS_SPECTATOR = 2


def shutdown_game() -> None:
    gi.dprintf("==== ShutdownGame ====\n")
    gi.free_tags(local.TAG_LEVEL)
    gi.free_tags(local.TAG_GAME)


def get_game_api(imports: Any) -> Any:
    """The game's exports, for the server's imports."""
    global gi
    gi = imports
    glob.api_version = api.GAME_API_VERSION
    glob.init = savegame.init_game
    glob.shutdown = shutdown_game
    glob.spawn_entities = spawn.spawn_entities
    glob.write_game = savegame.write_game
    glob.read_game = savegame.read_game
    glob.write_level = savegame.write_level
    glob.read_level = savegame.read_level
    glob.client_think = p_client.client_think
    glob.client_connect = p_client.client_connect
    glob.client_userinfo_changed = p_client.client_userinfo_changed
    glob.client_disconnect = p_client.client_disconnect
    glob.client_begin = p_client.client_begin
    glob.client_command = commands.client_command
    glob.run_frame = run_frame
    glob.server_command = server_commands.server_command
    rand.randk_seed()
    return glob


def _players() -> list[Any]:
    return g_edicts[1:int(maxclients.value) + 1]


def client_end_server_frames() -> None:
    """The players' views, now that the frame's pushes and damage are in."""
    for ent in _players():
        if ent.inuse and ent.client:
            p_view.view.end_server_frame(ent)


def create_target_changelevel(map_name: str | None) -> Any:
    """A changelevel to a map, for the end of a deathmatch level."""
    if map_name is None:
        return None
    ent = utils.spawn()
    ent.classname = "target_changelevel"
    level.nextmap = map_name
    ent.map = level.nextmap
    return ent


def _next_in_map_list(maps: list[str]) -> str | None:
    # the map after this one in sv_maplist (round to the first), or None if
    # it isn't there; a list of only this map gives the map as it's named now
    for i, name in enumerate(maps):
        if caseless_equal(name, level.mapname):
            if i + 1 < len(maps):
                return maps[i + 1]
            return maps[0] if i else level.mapname
    return None


def end_dm_level() -> None:
    """The time or frag limit is hit: on to the same map (with
    DF_SAME_LEVEL), the next in sv_maplist, the level's next map, its
    changelevel, or else the same map again."""
    if int(dmflags.value) & shared.DF_SAME_LEVEL:
        p_hud.begin_intermission(create_target_changelevel(level.mapname))
        return
    if sv_maplist.string:
        next_map = _next_in_map_list(sv_maplist.string.replace(",", " ").split())
        if next_map is not None:
            p_hud.begin_intermission(create_target_changelevel(next_map))
            return
    if level.nextmap:
        p_hud.begin_intermission(create_target_changelevel(level.nextmap))
        return
    ent = utils.find(None, "classname", "target_changelevel")
    # a map without a changelevel goes round again
    p_hud.begin_intermission(ent or create_target_changelevel(level.mapname))


def check_need_pass() -> None:
    """Keep needpass (for the server browsers) up to date with the
    passwords."""
    if not password.modified and not spectator_password.modified:
        return
    password.modified = spectator_password.modified = False
    need = 0
    if password.string and not caseless_equal(password.string, "none"):
        need |= NEEDPASS_PLAYER
    if spectator_password.string and not caseless_equal(spectator_password.string, "none"):
        need |= NEEDPASS_SPECTATOR
    gi.cvar_set("needpass", f"{need}")


def check_dm_rules() -> None:
    if level.intermissiontime or not deathmatch.value:
        return
    if timelimit.value and level.time >= timelimit.value * 60:
        gi.bprintf(shared.PRINT_HIGH, "Timelimit hit.\n")
        end_dm_level()
        return
    if fraglimit.value:
        for client, ent in zip(game.clients, _players(), strict=False):
            if ent.inuse and client.resp.score >= fraglimit.value:
                gi.bprintf(shared.PRINT_HIGH, "Fraglimit hit.\n")
                end_dm_level()
                return


def exit_level() -> None:
    """Leave the intermission for the next map; the players keep no more
    health than their maximum."""
    gi.add_command_string(f'gamemap "{level.changemap}"\n')
    level.changemap = None
    level.exitintermission = 0
    level.intermissiontime = 0
    client_end_server_frames()
    for ent in _players():
        if ent.inuse and ent.health > ent.max_health:
            ent.health = ent.max_health
    gibs.debristhisframe = 0
    gibs.gibsthisframe = 0


def run_frame() -> None:
    """A tenth of a second of the world: every entity in use runs (the world
    too), the players' last; then the deathmatch rules and the players'
    views."""
    level.framenum += 1
    level.time = level.framenum * local.FRAMETIME
    gibs.gibsthisframe = 0
    gibs.debristhisframe = 0
    # the player the monsters look for this frame
    ai.set_sight_client()
    if level.exitintermission:
        exit_level()
        return

    players = int(maxclients.value)
    for i in range(glob.num_edicts):
        ent = g_edicts[i]
        if not ent.inuse:
            continue
        level.current_entity = ent
        vectors.vector_copy(ent.s.origin, ent.s.old_origin)
        # off a ground entity that moved
        ground = ent.groundentity
        if ground and ground.linkcount != ent.groundentity_linkcount:
            ent.groundentity = None
            if (not ent.flags & (local.FL_SWIM | local.FL_FLY)
                    and ent.svflags & edict.SVF_MONSTER):
                common.check_ground(ent)
        if 0 < i <= players:
            p_client.client_begin_server_frame(ent)
            continue
        physics.run_entity(ent)

    check_dm_rules()
    check_need_pass()
    client_end_server_frames()
