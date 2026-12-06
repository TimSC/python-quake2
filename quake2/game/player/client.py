"""The players (Yamagi's player/client.c): connecting, entering the game
and respawning, what a player keeps between levels, the userinfo, and each
command's movement (``client_think``). The spawn points are in
``spawn_points``, dying in ``death``.

The callbacks the save games name keep their names: the save tables find
them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import (
    chase,
    edict,
    items,
    utils,
)
from quake2.game.api import SVC_MUZZLEFLASH, SVC_STUFFTEXT
from quake2.game.edict import (
    DAMAGE_AIM,
    DEAD_NO,
    FL_GODMODE,
    FL_NO_KNOCKBACK,
    FL_NOTARGET,
    FL_POWER_ARMOR,
    MOVETYPE_NOCLIP,
    MOVETYPE_WALK,
    SOLID_BBOX,
    SOLID_NOT,
    ClientPersistent,
    ClientRespawn,
    Edict,
    GameClient,
)
from quake2.game.monsters import ai
from quake2.game.monsters.info import PNOISE_SELF
from quake2.game.player import death, spawn_points
from quake2.game.player import hud as p_hud
from quake2.game.player import trail as p_trail
from quake2.game.player import view as p_view
from quake2.game.player import weapon as p_weapon
from quake2.shared import vectors
from quake2.shared.contents import MASK_DEADSOLID, MASK_PLAYERSOLID
from quake2.shared.effects import MZ_LOGIN, MZ_LOGOUT, EntityEvent
from quake2.shared.game_api import (
    ATTN_NORM,
    CHAN_VOICE,
    DF_FIXED_FOV,
    DF_FORCE_RESPAWN,
    PRINT_HIGH,
    Multicast,
    PlayerState,
)
from quake2.shared.infostring import MAX_INFO_STRING, set_value_for_key, value_for_key
from quake2.shared.limits import CS_PLAYERSKINS
from quake2.shared.movement import (
    BUTTON_ANY,
    BUTTON_ATTACK,
    PMF_JUMP_HELD,
    PMF_NO_PREDICTION,
    PMF_TIME_TELEPORT,
    Pmove,
    PmoveState,
    PmType,
)
from quake2.shared.text import caseless_equal, parse_int
from quake2.shared.vectors import PITCH, ROLL, YAW, angle_to_short, short_to_angle, to_short

if TYPE_CHECKING:
    from quake2.game.main import Game

PLAYER_MODEL = 255  # s.modelindex while the player is in the player model
NETNAME_SIZE = 16  # the C's buffer: names are cut to fit
SPAWN_MINS = (-16, -16, -24)
SPAWN_MAXS = (16, 16, 32)


def mapname_is(game: "Game", name: str) -> bool:
    return caseless_equal(game.level.mapname, name)


def number(game: "Game", ent: Edict) -> int:
    return game.edicts.index(ent)


def _muzzle_flash(game: "Game", ent: Edict, flash: int) -> None:
    gi = game.gi
    gi.write_byte(SVC_MUZZLEFLASH)
    gi.write_short(number(game, ent))
    gi.write_byte(flash)
    gi.multicast(ent.s.origin, Multicast.PVS)


def _stuff(game: "Game", ent: Edict, text: str) -> None:
    gi = game.gi
    gi.write_byte(SVC_STUFFTEXT)
    gi.write_string(text)
    gi.unicast(ent, True)


def _password_refused(cvar: Any, given: str) -> bool:
    """Whether a password cvar is set (and not "none") and given isn't it."""
    password = cvar.string or ""
    return bool(password) and password != "none" and password != given


def _count_spectators(game: "Game") -> int:
    edicts = game.edicts
    return sum(1 for i in range(1, int(game.maxclients.value) + 1)
               if edicts[i].inuse and edicts[i].client.pers.spectator)


def player_edicts(game: "Game") -> list[Edict]:
    return [game.edicts[i] for i in range(1, int(game.maxclients.value) + 1)]


def init_client_persistant(game: "Game", client: GameClient) -> None:
    """A new player's state: the blaster and full health."""
    if client is None:
        return
    pers = client.pers = ClientPersistent()
    item = items.find_item(game, "Blaster")
    pers.selected_item = game.items.index(item)
    pers.inventory[pers.selected_item] = 1
    pers.weapon = item
    pers.health = pers.max_health = 100
    pers.max_bullets = 200
    pers.max_shells = 100
    pers.max_rockets = 50
    pers.max_grenades = 50
    pers.max_cells = 200
    pers.max_slugs = 50
    pers.connected = True


def init_client_resp(game: "Game", client: GameClient) -> None:
    if client is None:
        return
    client.resp = ClientRespawn()
    client.resp.enterframe = game.level.framenum
    # a copy, as the C's struct assignment: the port shared one, so the
    # keys kept at death were cleared with the inventory
    client.resp.coop_respawn = client.pers.copy()


def save_client_data(game: "Game") -> None:
    """Keeps the players' health and flags across a level change (and the score in coop)."""
    persistent = game.persistent
    for index in range(int(persistent.maxclients)):
        ent = game.edicts[1 + index]
        if not ent.inuse:
            continue
        pers = persistent.clients[index].pers
        pers.health = ent.health
        pers.max_health = ent.max_health
        pers.savedFlags = ent.flags & (FL_GODMODE | FL_NOTARGET
                                       | FL_POWER_ARMOR)
        if int(game.coop.value):
            pers.score = ent.client.resp.score


def _fetch_client_ent_data(game: "Game", ent: Edict) -> None:
    pers = ent.client.pers
    ent.health = pers.health
    ent.max_health = pers.max_health
    ent.flags |= pers.savedFlags
    if int(game.coop.value):
        ent.client.resp.score = pers.score


def respawn(game: "Game", self: Edict) -> None:
    """In coop and deathmatch a new player at a spawn point; in single player
    the load game menu."""
    if self is None:
        return
    if not (int(game.deathmatch.value) or int(game.coop.value)):
        game.gi.add_command_string("menu_loadgame\n")  # the whole server starts again
        return
    if self.movetype != MOVETYPE_NOCLIP:
        death.copy_to_body_queue(game, self)  # spectators leave no body
    self.svflags &= ~edict.SVF_NOCLIENT
    put_client_in_server(game, self)
    self.s.event = EntityEvent.PLAYER_TELEPORT
    # held in place briefly
    self.client.ps.pmove.pm_flags = PMF_TIME_TELEPORT
    self.client.ps.pmove.pm_time = 14
    self.client.respawn_time = game.level.time


def _refuse_spectator_change(game: "Game", ent: Edict, message: str, spectator: bool) -> None:
    game.gi.cprintf(ent, PRINT_HIGH, message)
    ent.client.pers.spectator = spectator
    _stuff(game, ent, f"spectator {int(spectator)}\n")


def spectator_respawn(game: "Game", ent: Edict) -> None:
    """Joins the spectators or the game (the spectator userinfo changed), if the
    password and the spectator limit allow."""
    if ent is None:
        return
    pers = ent.client.pers
    if pers.spectator:
        if _password_refused(game.spectator_password, value_for_key(pers.userinfo, "spectator")):
            _refuse_spectator_change(game, ent, "Spectator password incorrect.\n", False)
            return
        if _count_spectators(game) >= int(game.maxspectators.value):
            _refuse_spectator_change(game, ent, "Server spectator limit is full.", False)
            return
    elif _password_refused(game.password, value_for_key(pers.userinfo, "password")):
        _refuse_spectator_change(game, ent, "Password incorrect.\n", True)
        return

    ent.client.resp.score = pers.score = 0
    ent.svflags &= ~edict.SVF_NOCLIENT
    put_client_in_server(game, ent)
    if not pers.spectator:
        _muzzle_flash(game, ent, MZ_LOGIN)  # the teleport effect
        ent.client.ps.pmove.pm_flags = PMF_TIME_TELEPORT  # held briefly
        ent.client.ps.pmove.pm_time = 14
    ent.client.respawn_time = game.level.time
    if pers.spectator:
        game.gi.bprintf(PRINT_HIGH, f"{pers.netname} has moved to the sidelines\n")
    else:
        game.gi.bprintf(PRINT_HIGH, f"{pers.netname} joined the game\n")


def _clamped_fov(game: "Game", userinfo: str) -> int:
    if int(game.deathmatch.value) and int(game.dmflags.value) & DF_FIXED_FOV:
        return 90
    fov = parse_int(value_for_key(userinfo, "fov"))
    if fov < 1:
        return 90
    return min(fov, 160)


def put_client_in_server(game: "Game", ent: Edict) -> None:
    """Puts the player at a spawn point, its state new but what it keeps."""
    if ent is None:
        return
    spawn_origin = np.zeros(3, dtype=np.float32)
    spawn_angles = np.zeros(3, dtype=np.float32)
    # before the health is back up, so the farthest spot doesn't count this player
    spawn_points.select_spawn_point(game, ent, spawn_origin, spawn_angles)

    index = number(game, ent) - 1
    client = ent.client
    if int(game.deathmatch.value):
        # deathmatch wipes most of it each spawn
        userinfo = client.pers.userinfo
        resp = client.resp
        init_client_persistant(game, client)
        client_userinfo_changed(game, ent, userinfo)
    elif int(game.coop.value):
        userinfo = client.pers.userinfo
        resp = client.resp
        resp.coop_respawn.game_helpchanged = client.pers.game_helpchanged
        resp.coop_respawn.helpchanged = client.pers.helpchanged
        # the C's struct copy: the port's deepcopy also copied the items, so
        # the weapon wasn't in the item list any more
        client.pers = resp.coop_respawn.copy()
        client_userinfo_changed(game, ent, userinfo)
        if resp.score > client.pers.score:
            client.pers.score = resp.score
    else:
        resp = ClientRespawn()
        client_userinfo_changed(game, ent, None)

    # all but the persistent state goes
    saved = client.pers
    client.clear()
    client.pers = saved
    if client.pers.health <= 0:
        init_client_persistant(game, client)
    client.resp = resp
    _fetch_client_ent_data(game, ent)

    ent.groundentity = None
    ent.client = game.persistent.clients[index]
    ent.takedamage = DAMAGE_AIM
    ent.movetype = MOVETYPE_WALK
    ent.viewheight = 22
    ent.inuse = True
    ent.classname = "player"
    ent.mass = 200
    ent.solid = SOLID_BBOX
    ent.deadflag = DEAD_NO
    ent.air_finished = game.level.time + 12
    ent.clipmask = MASK_PLAYERSOLID
    ent.model = "players/male/tris.md2"
    ent.pain = death.player_pain
    ent.die = death.player_die
    ent.waterlevel = 0
    ent.watertype = 0
    ent.flags &= ~FL_NO_KNOCKBACK
    ent.svflags = 0
    ent.mins[:] = SPAWN_MINS
    ent.maxs[:] = SPAWN_MAXS
    vectors.vector_clear(ent.velocity)

    client.ps = PlayerState()
    client = ent.client
    for axis in range(3):
        client.ps.pmove.origin[axis] = int(spawn_origin[axis] * 8)
    client.ps.fov = _clamped_fov(game, client.pers.userinfo)
    client.ps.gunindex = game.gi.modelindex(client.pers.weapon.view_model)

    ent.s.effects = 0
    ent.s.modelindex = PLAYER_MODEL  # the skin's model
    ent.s.modelindex2 = 255  # the weapon's
    # the player's number; changing weapon adds the weapon's
    ent.s.skinnum = number(game, ent) - 1
    ent.s.frame = 0
    vectors.vector_copy(spawn_origin, ent.s.origin)
    ent.s.origin[2] += 1  # off the ground
    vectors.vector_copy(ent.s.origin, ent.s.old_origin)

    for axis in range(3):
        client.ps.pmove.delta_angles[axis] = to_short(
            angle_to_short(spawn_angles[axis] - client.resp.cmd_angles[axis]))
    ent.s.angles[PITCH] = 0
    ent.s.angles[YAW] = spawn_angles[YAW]
    ent.s.angles[ROLL] = 0
    vectors.vector_copy(ent.s.angles, client.ps.viewangles)
    vectors.vector_copy(ent.s.angles, client.v_angle)

    if client.pers.spectator:
        client.chase_target = None
        client.resp.spectator = True
        ent.movetype = MOVETYPE_NOCLIP
        ent.solid = SOLID_NOT
        ent.svflags |= edict.SVF_NOCLIENT
        ent.client.ps.gunindex = 0
        game.gi.linkentity(ent)
        return
    client.resp.spectator = False

    utils.kill_box(game, ent)  # whatever is there dies
    game.gi.linkentity(ent)
    # the weapon up
    client.newweapon = client.pers.weapon
    p_weapon.change_weapon(game, ent)


def _client_begin_deathmatch(game: "Game", ent: Edict) -> None:
    utils.init_edict(game, ent)
    init_client_resp(game, ent.client)
    put_client_in_server(game, ent)
    if game.level.intermissiontime:
        p_hud.move_client_to_intermission(game, ent)
    else:
        _muzzle_flash(game, ent, MZ_LOGIN)
    game.gi.bprintf(PRINT_HIGH, f"{ent.client.pers.netname} entered the game\n")
    p_view.view.end_server_frame(game, ent)  # the view's state valid


def client_begin(game: "Game", ent: Edict) -> None:
    """The client is in: the player spawns (or takes its body from a save)."""
    if ent is None:
        return
    ent.client = game.persistent.clients[number(game, ent) - 1]
    if int(game.deathmatch.value):
        _client_begin_deathmatch(game, ent)
        return
    if ent.inuse:
        # a body waiting, from a load: the client cleared its view angles on
        # connecting, which the deltas make up for
        for axis in range(3):
            ent.client.ps.pmove.delta_angles[axis] = to_short(
                angle_to_short(ent.client.ps.viewangles[axis]))
    else:
        # all new but the persistent state ClientConnect made
        utils.init_edict(game, ent)
        ent.classname = "player"
        init_client_resp(game, ent.client)
        put_client_in_server(game, ent)
    if game.level.intermissiontime:
        p_hud.move_client_to_intermission(game, ent)
    elif game.persistent.maxclients > 1:
        _muzzle_flash(game, ent, MZ_LOGIN)
        game.gi.bprintf(PRINT_HIGH, f"{ent.client.pers.netname} entered the game\n")
    p_view.view.end_server_frame(game, ent)


def client_userinfo_changed(game: "Game", ent: Edict, userinfo: str | None) -> None:
    """The name, spectator, skin, fov and hand from the userinfo (None: the kept one)."""
    if ent is None:
        return
    pers = ent.client.pers
    if userinfo is None:
        userinfo = pers.userinfo
    if not isinstance(userinfo, str):  # the C's Info_Validate
        userinfo = "\\name\\badinfo\\skin\\male/grunt"
    pers.netname = value_for_key(userinfo, "name")[:NETNAME_SIZE - 1]
    # spectators in deathmatch only
    spectator = value_for_key(userinfo, "spectator")
    pers.spectator = bool(int(game.deathmatch.value) and spectator and spectator != "0")
    # the name and skin in the player's configstring
    game.gi.configstring(CS_PLAYERSKINS + number(game, ent) - 1,
                         f"{pers.netname}\\{value_for_key(userinfo, 'skin')}")
    ent.client.ps.fov = _clamped_fov(game, userinfo)
    hand = value_for_key(userinfo, "hand")
    if hand:
        pers.hand = parse_int(hand)
    if userinfo != pers.userinfo:
        pers.userinfo = userinfo[:MAX_INFO_STRING - 1]


def _refused(userinfo: str, reason: str) -> tuple[bool, str]:
    # the server tells the client the reason (rejmsg); the port's game added
    # it to its own copy of the string, which the server never saw
    return False, set_value_for_key(userinfo, "rejmsg", reason)


def client_connect(game: "Game", ent: Edict, userinfo: str) -> tuple[bool, str]:
    """Whether the client may join, and its userinfo (with the reason, rejmsg,
    when it may not)."""
    if ent is None or userinfo is None:
        return False, userinfo
    if game.ip_filters.is_banned(game, value_for_key(userinfo, "ip")):
        return _refused(userinfo, "Banned.")
    spectator = value_for_key(userinfo, "spectator")
    if int(game.deathmatch.value) and spectator and spectator != "0":
        if _password_refused(game.spectator_password, spectator):
            return _refused(userinfo, "Spectator password required or incorrect.")
        if _count_spectators(game) >= int(game.maxspectators.value):
            return _refused(userinfo, "Server spectator limit is full.")
    elif _password_refused(game.password, value_for_key(userinfo, "password")):
        return _refused(userinfo, "Password required or incorrect.")

    ent.client = game.persistent.clients[number(game, ent) - 1]
    # a body waiting (a load) keeps its state; otherwise a new one
    if not ent.inuse:
        init_client_resp(game, ent.client)
        if not game.persistent.autosaved or not ent.client.pers.weapon:
            init_client_persistant(game, ent.client)
    client_userinfo_changed(game, ent, userinfo)
    if game.persistent.maxclients > 1:
        game.gi.dprintf(f"{ent.client.pers.netname} connected\n")
    ent.svflags = 0
    ent.client.pers.connected = True
    return True, userinfo


def client_disconnect(game: "Game", ent: Edict) -> None:
    if ent is None or not ent.client:
        return
    game.gi.bprintf(PRINT_HIGH, f"{ent.client.pers.netname} disconnected\n")
    _muzzle_flash(game, ent, MZ_LOGOUT)
    game.gi.unlinkentity(ent)
    ent.s.modelindex = 0
    ent.solid = SOLID_NOT
    ent.inuse = False
    ent.classname = "disconnected"
    ent.client.pers.connected = False
    game.gi.configstring(CS_PLAYERSKINS + number(game, ent) - 1, "")


def _pmove_trace(game: "Game", ent: Edict, start: Any, mins: Any, maxs: Any, end: Any) -> Any:
    """The movement's traces for the player ent: the dead go through other
    bodies."""
    mask = MASK_PLAYERSOLID if ent.health > 0 else MASK_DEADSOLID
    return game.gi.trace(start, mins, maxs, end, ent, mask)


def _copy_pmove_state(state: Any) -> Any:
    copy = PmoveState()
    copy.pm_type = state.pm_type
    copy.origin = state.origin.copy()
    copy.velocity = state.velocity.copy()
    copy.pm_flags = state.pm_flags
    copy.pm_time = state.pm_time
    copy.gravity = state.gravity
    copy.delta_angles = state.delta_angles.copy()
    return copy


def _pmove_changed(state: Any, old: Any) -> bool:
    """The C's memcmp of the movement states (the delta angles aside, as the port's)."""
    return (list(state.origin) != list(old.origin) or list(state.velocity) != list(old.velocity)
            or state.pm_flags != old.pm_flags or state.pm_time != old.pm_time
            or state.pm_type != old.pm_type or state.gravity != old.gravity)


def _set_cmd_angles(client: GameClient, ucmd: Any) -> None:
    for axis in range(3):
        client.resp.cmd_angles[axis] = short_to_angle(ucmd.angles[axis])


def _move(game: "Game", ent: Edict, ucmd: Any) -> None:
    """Runs the player's movement, then touches what it moved into."""
    client = ent.client
    pm = Pmove()
    if ent.movetype == MOVETYPE_NOCLIP:
        client.ps.pmove.pm_type = PmType.SPECTATOR
    elif ent.s.modelindex != PLAYER_MODEL:
        client.ps.pmove.pm_type = PmType.GIB
    elif ent.deadflag:
        client.ps.pmove.pm_type = PmType.DEAD
    else:
        client.ps.pmove.pm_type = PmType.NORMAL
    client.ps.pmove.gravity = game.sv_gravity.value
    pm.s = client.ps.pmove
    for axis in range(3):
        pm.s.origin[axis] = int(ent.s.origin[axis] * 8)
        pm.s.velocity[axis] = int(ent.velocity[axis] * 8)
    if _pmove_changed(pm.s, client.old_pmove):
        pm.snapinitial = True
    pm.cmd = ucmd
    pm.trace = lambda start, mins, maxs, end: _pmove_trace(game, ent, start, mins, maxs, end)
    pm.pointcontents = game.gi.pointcontents
    game.gi.pmove(pm)

    client.ps.pmove = pm.s
    client.old_pmove = _copy_pmove_state(pm.s)
    for axis in range(3):
        ent.s.origin[axis] = pm.s.origin[axis] * 0.125
        ent.velocity[axis] = pm.s.velocity[axis] * 0.125
    vectors.vector_copy(pm.mins, ent.mins)
    vectors.vector_copy(pm.maxs, ent.maxs)
    _set_cmd_angles(client, ucmd)

    if ent.groundentity and not pm.groundentity and pm.cmd.upmove >= 10 and pm.waterlevel == 0:
        game.gi.sound(ent, CHAN_VOICE, game.gi.soundindex("*jump1.wav"), 1,
                      ATTN_NORM, 0)
        p_weapon.player_noise(game, ent, ent.s.origin, PNOISE_SELF)
    ent.viewheight = pm.viewheight
    ent.waterlevel = pm.waterlevel
    ent.watertype = pm.watertype
    ent.groundentity = pm.groundentity
    if pm.groundentity:
        ent.groundentity_linkcount = pm.groundentity.linkcount
    if ent.deadflag:
        client.ps.viewangles[ROLL] = 40
        client.ps.viewangles[PITCH] = -15
        client.ps.viewangles[YAW] = client.killer_yaw
    else:
        vectors.vector_copy(pm.viewangles, client.v_angle)
        vectors.vector_copy(pm.viewangles, client.ps.viewangles)
    game.gi.linkentity(ent)
    if ent.movetype != MOVETYPE_NOCLIP:
        utils.touch_triggers(game, ent)

    touched = pm.touchents[:pm.numtouch]
    for index, other in enumerate(touched):
        if other in touched[:index]:
            continue  # once each
        if other.touch:
            other.touch(game, other, ent, None, None)


def client_think(game: "Game", ent: Edict, ucmd: Any) -> None:
    """A command from the player: its movement, the buttons, the weapon, the
    spectators' chase cameras."""
    if ent is None or not ucmd:
        return
    level, client = game.level, ent.client
    level.current_entity = ent
    if level.intermissiontime:
        client.ps.pmove.pm_type = PmType.FREEZE
        # the intermission may end after five seconds
        if level.time > level.intermissiontime + 5.0 and ucmd.buttons & BUTTON_ANY:
            level.exitintermission = True
        return

    if client.chase_target:
        _set_cmd_angles(client, ucmd)
    else:
        _move(game, ent, ucmd)

    client.oldbuttons = client.buttons
    client.buttons = ucmd.buttons
    client.latched_buttons |= client.buttons & ~client.oldbuttons
    # the light the player stands in, for the monsters' sight
    ent.light_level = ucmd.lightlevel

    # the weapon fires from the final position
    if client.latched_buttons & BUTTON_ATTACK:
        if client.resp.spectator:
            client.latched_buttons = 0
            if client.chase_target:
                client.chase_target = None
                client.ps.pmove.pm_flags &= ~PMF_NO_PREDICTION
            else:
                chase.get_chase_target(game, ent)
        elif not client.weapon_thunk:
            client.weapon_thunk = True
            p_weapon.think_weapon(game, ent)

    if client.resp.spectator:
        if ucmd.upmove >= 10:
            if not client.ps.pmove.pm_flags & PMF_JUMP_HELD:
                client.ps.pmove.pm_flags |= PMF_JUMP_HELD
                if client.chase_target:
                    chase.chase_next(game, ent)
                else:
                    chase.get_chase_target(game, ent)
        else:
            client.ps.pmove.pm_flags &= ~PMF_JUMP_HELD

    for other in player_edicts(game):
        if other.inuse and other.client.chase_target == ent:
            chase.update_chase_cam(game, other)


def client_begin_server_frame(game: "Game", ent: Edict) -> None:
    """Before the frame's entities run: the weapon (if no command ran it), the
    respawn after death, and the trail."""
    if ent is None or game.level.intermissiontime:
        return
    level, client = game.level, ent.client
    deathmatch = int(game.deathmatch.value)
    if (deathmatch and client.pers.spectator != client.resp.spectator
            and level.time - client.respawn_time >= 5):
        spectator_respawn(game, ent)
        return
    if not client.weapon_thunk and not client.resp.spectator:
        p_weapon.think_weapon(game, ent)
    else:
        client.weapon_thunk = False

    if ent.deadflag:
        # any button going down (in deathmatch the attack) respawns
        if level.time > client.respawn_time:
            buttons = BUTTON_ATTACK if deathmatch else -1
            if client.latched_buttons & buttons or (
                    deathmatch and int(game.dmflags.value) & DF_FORCE_RESPAWN):
                respawn(game, ent)
                client.latched_buttons = 0
        return

    # the trail monsters follow
    if not deathmatch and not ai.visible(game, ent, p_trail.trail.last_spot()):
        p_trail.trail.add(game, ent.s.old_origin)
    client.latched_buttons = 0
