"""The players (Yamagi's player/client.c): their spawn points, connecting,
entering the game and respawning, dying and the obituaries, the userinfo,
and each command's movement (``client_think``).

The spawn functions (``SP_info_player_start``, ...) and the callbacks the
save games name (``player_pain``, ``player_die``, ``body_die``,
``SP_FixCoopSpots``, ...) keep their C names: the spawn and save tables
find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import Any

import numpy as np

from common import cvar, pmove
from common.header import shared
from common.header.shared import ANGLE2SHORT, PITCH, ROLL, SHORT2ANGLE, YAW
from common.shared import rand
from common.shared import shared as shared_c
from common.shared.shared import TO_SHORT, Info_SetValueForKey, Info_ValueForKey, Q_stricmp
from game import g_ai, g_chase, g_cmds, g_items, g_main, g_misc, g_utils
from game.header import game as game_h
from game.header import local
from game.header.game import solid_t
from game.monster.misc import player as frames
from game.player import hud as p_hud
from game.player import trail as p_trail
from game.player import view as p_view
from game.player import weapon as p_weapon

MULTICAST_PVS = shared.multicast_t.MULTICAST_PVS.value
PM = shared.pmtype_t
PLAYER_MODEL = 255  # s.modelindex while the player is in the player model
NETNAME_SIZE = 16  # the C's buffer: names are cut to fit
SPAWN_MINS = (-16, -16, -24)
SPAWN_MAXS = (16, 16, 32)
GIB_HEALTH = -40  # under it a body gibs
GIB_MODEL = "models/objects/gibs/sm_meat/tris.md2"

# the maps whose coop spots need fixing: the gross hack's
COOP_SPOT_FIX_MAPS = ("jail2", "jail4", "mintro", "mine1", "mine2", "mine3", "mine4", "lab",
                      "boss1", "fact1", "fact3", "waste1", "biggun", "space", "command",
                      "power2", "strike", "city2")
# maps with no unnamed info_player_start: (map, the spot to copy one from)
UNNAMED_SPAWNS = (("mine1", "mintro"), ("mine2", "mine1"), ("mine3", "mine2a"),
                  ("mine4", "mine3"), ("power2", "power1"), ("waste1", "power2"),
                  ("waste2", "waste1"), ("city2", "city2NL"))
# the obituaries for deaths no player caused
WORLD_DEATHS = {
    local.MOD_SUICIDE: "suicides", local.MOD_FALLING: "cratered",
    local.MOD_CRUSH: "was squished", local.MOD_WATER: "sank like a rock",
    local.MOD_SLIME: "melted", local.MOD_LAVA: "does a back flip into the lava",
    local.MOD_EXPLOSIVE: "blew up", local.MOD_BARREL: "blew up",
    local.MOD_EXIT: "found a way out", local.MOD_TARGET_LASER: "saw the light",
    local.MOD_TARGET_BLASTER: "got blasted", local.MOD_BOMB: "was in the wrong place",
    local.MOD_SPLASH: "was in the wrong place", local.MOD_TRIGGER_HURT: "was in the wrong place",
}
# killing oneself: the message, with the pronoun's three forms
SUICIDES = {
    local.MOD_HG_SPLASH: "tripped on {} own grenade",
    local.MOD_G_SPLASH: "tripped on {} own grenade",
    local.MOD_R_SPLASH: "blew {}self up",
}
PRONOUNS = {"tripped on {} own grenade": ("its", "her", "his"),
            "blew {}self up": ("it", "her", "him"), "killed {}self": ("it", "her", "him")}
# killed by a player: (message, what follows the killer's name)
KILLS = {
    local.MOD_BLASTER: ("was blasted by", ""), local.MOD_SHOTGUN: ("was gunned down by", ""),
    local.MOD_SSHOTGUN: ("was blown away by", "'s super shotgun"),
    local.MOD_MACHINEGUN: ("was machinegunned by", ""),
    local.MOD_CHAINGUN: ("was cut in half by", "'s chaingun"),
    local.MOD_GRENADE: ("was popped by", "'s grenade"),
    local.MOD_G_SPLASH: ("was shredded by", "'s shrapnel"),
    local.MOD_ROCKET: ("ate", "'s rocket"), local.MOD_R_SPLASH: ("almost dodged", "'s rocket"),
    local.MOD_HYPERBLASTER: ("was melted by", "'s hyperblaster"),
    local.MOD_RAILGUN: ("was railed by", ""),
    local.MOD_BFG_LASER: ("saw the pretty lights from", "'s BFG"),
    local.MOD_BFG_BLAST: ("was disintegrated by", "'s BFG blast"),
    local.MOD_BFG_EFFECT: ("couldn't hide from", "'s BFG"),
    local.MOD_HANDGRENADE: ("caught", "'s handgrenade"),
    local.MOD_HG_SPLASH: ("didn't see", "'s handgrenade"),
    local.MOD_HELD_GRENADE: ("feels", "'s pain"),
    local.MOD_TELEFRAG: ("tried to invade", "'s personal space"),
}
# the standing death animations, taken in turn
DEATH_ANIMATIONS = ((frames.FRAME_death101, frames.FRAME_death106),
                    (frames.FRAME_death201, frames.FRAME_death206),
                    (frames.FRAME_death301, frames.FRAME_death308))


class Players:
    """The C's file statics: the player being moved (for the movement's
    traces) and the death animation counter, which goes round all players."""

    def __init__(self) -> None:
        self.moving: Any = None
        self.death_animation = 0


players = Players()


def _mapname_is(name: str) -> bool:
    return Q_stricmp(g_main.level.mapname, name) == 0


def _number(ent: Any) -> int:
    return g_main.g_edicts.index(ent)


def _muzzle_flash(ent: Any, flash: int) -> None:
    gi = g_main.gi
    gi.WriteByte(local.svc_muzzleflash)
    gi.WriteShort(_number(ent))
    gi.WriteByte(flash)
    gi.multicast(ent.s.origin, MULTICAST_PVS)


def _stuff(ent: Any, text: str) -> None:
    gi = g_main.gi
    gi.WriteByte(local.svc_stufftext)
    gi.WriteString(text)
    gi.unicast(ent, True)


def _password_refused(cvar_name: str, given: str) -> bool:
    """Whether a password cvar is set (and not "none") and given isn't it."""
    password = cvar.Cvar_VariableString(cvar_name) or ""
    return bool(password) and password != "none" and password != given


def _count_spectators() -> int:
    edicts = g_main.g_edicts
    return sum(1 for i in range(1, int(g_main.maxclients.value) + 1)
               if edicts[i].inuse and edicts[i].client.pers.spectator)


def _player_edicts() -> list[Any]:
    return [g_main.g_edicts[i] for i in range(1, int(g_main.maxclients.value) + 1)]


# Spawn points

def SP_FixCoopSpots(self: Any) -> None:  # noqa: N802
    """Gives a coop spot the name of the start it's by (an ugly fix of some maps)."""
    if self is None:
        return
    spot = None
    while True:
        spot = g_utils.G_Find(spot, local.FOFS("classname"), "info_player_start")
        if not spot:
            return
        if not spot.targetname:
            continue
        if shared_c.VectorLength(self.s.origin - spot.s.origin) < 550:
            if not self.targetname or Q_stricmp(self.targetname, spot.targetname) != 0:
                self.targetname = spot.targetname
            return


def SP_CreateCoopSpots(self: Any) -> None:  # noqa: N802
    """Security has no coop spots: three by the jail."""
    if self is None or not _mapname_is("security"):
        return
    for x in (188 - 64, 188 + 64, 188 + 128):
        spot = g_utils.G_Spawn()
        spot.classname = "info_player_coop"
        spot.s.origin[0] = x
        spot.s.origin[1] = -164
        spot.s.origin[2] = 80
        spot.targetname = "jail3"
        spot.s.angles[1] = 90


def _create_unnamed_spawnpoint(self: Any, mapname: str, spotname: str) -> None:
    if not _mapname_is(mapname):
        return
    if not self.targetname or Q_stricmp(self.targetname, spotname) != 0:
        return
    spot = g_utils.G_SpawnOptional()
    if not spot:
        return
    spot.classname = "info_player_start"
    shared.VectorCopy(self.s.origin, spot.s.origin)
    spot.s.angles[1] = self.s.angles[1]


def SP_CreateUnnamedSpawn(self: Any) -> None:  # noqa: N802
    """Some maps have no unnamed start, where a map loaded from the console
    starts the player: one where the previous map's would put them."""
    if self is None:
        return
    for mapname, spotname in UNNAMED_SPAWNS:
        _create_unnamed_spawnpoint(self, mapname, spotname)


def SP_info_player_start(self: Any) -> None:  # noqa: N802
    """QUAKED info_player_start (1 0 0) (-16 -16 -24) (16 16 32): a level's start."""
    if self is None:
        return
    self.think = SP_CreateUnnamedSpawn
    self.nextthink = g_main.level.time + local.FRAMETIME
    if g_main.coop.value and _mapname_is("security"):
        self.think = SP_CreateCoopSpots  # one of the gross, ugly, disgusting hacks
        self.nextthink = g_main.level.time + local.FRAMETIME


def SP_info_player_deathmatch(self: Any) -> None:  # noqa: N802
    """QUAKED info_player_deathmatch (1 0 1) (-16 -16 -24) (16 16 32)."""
    if self is None:
        return
    if not int(g_main.deathmatch.value):
        g_utils.G_FreeEdict(self)
        return
    g_misc.SP_misc_teleporter_dest(self)


def SP_info_player_coop(self: Any) -> None:  # noqa: N802
    """QUAKED info_player_coop (1 0 1) (-16 -16 -24) (16 16 32)."""
    if self is None:
        return
    if not int(g_main.coop.value):
        g_utils.G_FreeEdict(self)
        return
    if any(_mapname_is(name) for name in COOP_SPOT_FIX_MAPS):
        self.think = SP_FixCoopSpots
        self.nextthink = g_main.level.time + local.FRAMETIME


def SP_info_player_intermission(self: Any) -> None:  # noqa: N802
    """QUAKED info_player_intermission (1 0 1) (-16 -16 -24) (16 16 32)."""


def player_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    """The pain is the view's, at the frame's end (damage_feedback)."""


# Deaths

def _gender(ent: Any) -> str:
    return Info_ValueForKey(ent.client.pers.userinfo, "gender")


def is_female(ent: Any) -> bool:
    if ent is None or not ent.client:
        return False
    gender = _gender(ent)
    return "crakhor" in gender or gender[:1] in ("f", "F")


def is_neutral(ent: Any) -> bool:
    if ent is None or not ent.client:
        return False
    gender = _gender(ent)
    return "crakhor" not in gender and gender[:1] not in ("f", "F", "m", "M")


def _pronoun(ent: Any, message: str) -> str:
    neutral, female, male = PRONOUNS[message]
    return message.format(neutral if is_neutral(ent) else female if is_female(ent) else male)


def client_obituary(self: Any, inflictor: Any, attacker: Any) -> None:
    """Who killed whom, to everyone, and the frags (in coop and deathmatch)."""
    gi = g_main.gi
    deathmatch = int(g_main.deathmatch.value)
    if int(g_main.coop.value) and attacker and attacker.client:
        g_main.meansOfDeath |= local.MOD_FRIENDLY_FIRE

    if deathmatch or int(g_main.coop.value):
        friendly_fire = bool(g_main.meansOfDeath & local.MOD_FRIENDLY_FIRE)
        mod = g_main.meansOfDeath & ~local.MOD_FRIENDLY_FIRE
        message = WORLD_DEATHS.get(mod)
        if attacker == self:
            if mod == local.MOD_HELD_GRENADE:
                message = "tried to put the pin back in"
            elif mod == local.MOD_BFG_BLAST:
                message = "should have used a smaller gun"
            else:
                message = _pronoun(self, SUICIDES.get(mod, "killed {}self"))
        if message:
            gi.bprintf(shared.PRINT_MEDIUM, f"{self.client.pers.netname} {message}.\n")
            if deathmatch:
                self.client.resp.score -= 1
            self.enemy = None
            return

        self.enemy = attacker
        if attacker and attacker.client and mod in KILLS:
            message, after = KILLS[mod]
            gi.bprintf(shared.PRINT_MEDIUM, f"{self.client.pers.netname} {message} "
                       f"{attacker.client.pers.netname}{after}\n")
            if deathmatch:
                attacker.client.resp.score += -1 if friendly_fire else 1
            return

    gi.bprintf(shared.PRINT_MEDIUM, f"{self.client.pers.netname} died.\n")
    if deathmatch:
        self.client.resp.score -= 1


def toss_client_weapon(self: Any) -> None:
    """In deathmatch the dead drop their weapon, and the quad (DF_QUAD_DROP)."""
    if self is None or not int(g_main.deathmatch.value):
        return
    client, level = self.client, g_main.level
    item = client.pers.weapon
    if not client.pers.inventory[client.ammo_index]:
        item = None
    if item and item.pickup_name == "Blaster":
        item = None
    quad = bool(int(g_main.dmflags.value) & shared.DF_QUAD_DROP) and (
        client.quad_framenum > level.framenum + 10)
    spread = 22.5 if item and quad else 0.0  # the two apart
    if item:
        client.v_angle[YAW] -= spread
        drop = g_items.Drop_Item(self, item)
        client.v_angle[YAW] += spread
        drop.spawnflags = local.DROPPED_PLAYER_ITEM
    if quad:
        client.v_angle[YAW] += spread
        drop = g_items.Drop_Item(self, g_items.FindItemByClassname("item_quad"))
        client.v_angle[YAW] -= spread
        drop.spawnflags |= local.DROPPED_PLAYER_ITEM
        drop.touch = g_items.Touch_Item
        drop.nextthink = level.time + (client.quad_framenum - level.framenum) * local.FRAMETIME
        drop.think = g_utils.G_FreeEdict


def look_at_killer(self: Any, inflictor: Any, attacker: Any) -> None:
    """Turns the dead player's view to the killer (or what killed them)."""
    if self is None:
        return
    world = g_main.g_edicts[0]
    if attacker and attacker is not world and attacker is not self:
        direction = attacker.s.origin - self.s.origin
    elif inflictor and inflictor is not world and inflictor is not self:
        direction = inflictor.s.origin - self.s.origin
    else:
        self.client.killer_yaw = self.s.angles[YAW]
        return
    if direction[0]:
        self.client.killer_yaw = 180.0 / math.pi * math.atan2(direction[1], direction[0])
    else:
        self.client.killer_yaw = 0
        if direction[1] > 0:
            self.client.killer_yaw = 90
        elif direction[1] < 0:
            self.client.killer_yaw = -90
    if self.client.killer_yaw < 0:
        self.client.killer_yaw += 360


def player_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self is None or inflictor is None or attacker is None:
        return
    client, gi = self.client, g_main.gi
    shared.VectorClear(self.avelocity)
    self.takedamage = local.damage_t.DAMAGE_YES.value
    self.movetype = local.MOVETYPE_TOSS
    self.s.modelindex2 = 0  # the weapon model goes
    self.s.angles[0] = 0
    self.s.angles[2] = 0
    self.s.sound = 0
    client.weapon_sound = 0
    self.maxs[2] = -8
    self.svflags |= game_h.SVF_DEADMONSTER

    if not self.deadflag:
        client.respawn_time = g_main.level.time + 1.0
        look_at_killer(self, inflictor, attacker)
        client.ps.pmove.pm_type = PM.PM_DEAD.value
        client_obituary(self, inflictor, attacker)
        toss_client_weapon(self)
        if int(g_main.deathmatch.value):
            g_cmds.Cmd_Help_f(self)  # the scores
        # the inventory goes; in coop the keys are kept for the respawn
        for index in range(g_items.itemlist_len):
            if int(g_main.coop.value) and g_items.itemlist[index].flags & local.IT_KEY:
                client.resp.coop_respawn.inventory[index] = client.pers.inventory[index]
            client.pers.inventory[index] = 0

    # and the powerups
    client.quad_framenum = client.invincible_framenum = 0
    client.breather_framenum = client.enviro_framenum = 0
    self.flags &= ~local.FL_POWER_ARMOR

    if self.health < GIB_HEALTH:
        # the sound is played at the frame's end
        self.sounds = gi.soundindex("misc/udeath.wav")
        for _ in range(4):
            g_misc.ThrowGib(self, GIB_MODEL, damage, local.GIB_ORGANIC)
        g_misc.ThrowClientHead(self, damage)
        self.takedamage = local.damage_t.DAMAGE_NO.value
    elif not self.deadflag:
        players.death_animation = (players.death_animation + 1) % 3
        client.anim_priority = local.ANIM_DEATH
        if client.ps.pmove.pm_flags & shared.PMF_DUCKED:
            self.s.frame = frames.FRAME_crdeath1 - 1
            client.anim_end = frames.FRAME_crdeath5
        else:
            first, last = DEATH_ANIMATIONS[players.death_animation]
            self.s.frame = first - 1
            client.anim_end = last
        if not self.sounds:
            self.sounds = gi.soundindex(f"*death{rand.randk() % 4 + 1}.wav")

    self.deadflag = local.DEAD_DEAD
    gi.linkentity(self)


# What a player keeps

def init_client_persistant(client: Any) -> None:
    """A new player's state: the blaster and full health."""
    if client is None:
        return
    pers = client.pers = local.client_persistant_t()
    item = g_items.FindItem("Blaster")
    pers.selected_item = local.ITEM_INDEX(item)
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


def init_client_resp(client: Any) -> None:
    if client is None:
        return
    client.resp = local.client_respawn_t()
    client.resp.enterframe = g_main.level.framenum
    # a copy, as the C's struct assignment: the port shared one, so the
    # keys kept at death were cleared with the inventory
    client.resp.coop_respawn = client.pers.copy()


def save_client_data() -> None:
    """Keeps the players' health and flags across a level change (and the score in coop)."""
    game = g_main.game
    for index in range(int(game.maxclients)):
        ent = g_main.g_edicts[1 + index]
        if not ent.inuse:
            continue
        pers = game.clients[index].pers
        pers.health = ent.health
        pers.max_health = ent.max_health
        pers.savedFlags = ent.flags & (local.FL_GODMODE | local.FL_NOTARGET
                                       | local.FL_POWER_ARMOR)
        if int(g_main.coop.value):
            pers.score = ent.client.resp.score


def _fetch_client_ent_data(ent: Any) -> None:
    pers = ent.client.pers
    ent.health = pers.health
    ent.max_health = pers.max_health
    ent.flags |= pers.savedFlags
    if int(g_main.coop.value):
        ent.client.resp.score = pers.score


# Choosing a spawn point

def players_range_from_spot(spot: Any) -> float:
    """The distance to the nearest living player."""
    if spot is None:
        return 0.0
    best = 9999999
    for player in _player_edicts():
        if not player.inuse or player.health <= 0:
            continue
        distance = shared_c.VectorLength(spot.s.origin - player.s.origin)
        if distance < best:
            best = distance
    return best


def _deathmatch_spots(spot: Any = None) -> Any:
    return g_utils.G_Find(spot, local.FOFS("classname"), "info_player_deathmatch")


def select_random_deathmatch_spawn_point() -> Any:
    """A random spot, but not the two nearest a player (with more than two)."""
    spot = spot1 = spot2 = None
    range1 = range2 = 99999
    count = 0
    while (spot := _deathmatch_spots(spot)):
        count += 1
        distance = players_range_from_spot(spot)
        if distance < range1:
            range1, spot1 = distance, spot
        elif distance < range2:
            range2, spot2 = distance, spot
    if not count:
        return None
    if count <= 2:
        spot1 = spot2 = None
    else:
        count -= bool(spot1) + bool(spot2)

    selection = rand.randk() % count
    spot = None
    # the C's do { ... } while (selection--): the port stopped a spot early,
    # and could pick one of the two nearest
    while True:
        spot = _deathmatch_spots(spot)
        if spot is spot1 or spot is spot2:
            selection += 1
        if selection == 0:
            return spot
        selection -= 1


def select_farthest_deathmatch_spawn_point() -> Any:
    best_spot = None
    best_distance = 0
    spot = None
    while (spot := _deathmatch_spots(spot)):
        distance = players_range_from_spot(spot)
        if distance > best_distance:
            best_spot, best_distance = spot, distance
    # a player on every spot: someone gets telefragged
    return best_spot or _deathmatch_spots()


def select_deathmatch_spawn_point() -> Any:
    if int(g_main.dmflags.value) & shared.DF_SPAWN_FARTHEST:
        return select_farthest_deathmatch_spawn_point()
    return select_random_deathmatch_spawn_point()


def select_coop_spawn_point(ent: Any) -> Any:
    """The nth coop spot named for the spawn point, for the nth player; the
    first player takes the normal start."""
    if ent is None:
        return None
    index = _number(ent) - 1
    if not index:
        return None
    spot = None
    while True:  # four coop spots by each spawn point, it's assumed
        spot = g_utils.G_Find(spot, local.FOFS("classname"), "info_player_coop")
        if not spot:
            return None
        if Q_stricmp(g_main.game.spawnpoint, spot.targetname or "") == 0:
            index -= 1
            if not index:
                return spot


def _single_player_start() -> Any:
    """The start named for the spawn point (an unnamed one without a spawn point)."""
    spawnpoint = g_main.game.spawnpoint
    spot = None
    while (spot := g_utils.G_Find(spot, local.FOFS("classname"), "info_player_start")):
        if not spawnpoint and not spot.targetname:
            return spot
        if spawnpoint and spot.targetname and Q_stricmp(spawnpoint, spot.targetname) == 0:
            return spot
    if not spawnpoint:
        # no unnamed one: any
        spot = g_utils.G_Find(None, local.FOFS("classname"), "info_player_start")
    if not spot:
        g_main.gi.error(f"Couldn't find spawn point {spawnpoint}\n")
    return spot


def select_spawn_point(ent: Any, origin: Any, angles: Any) -> None:
    shared.VectorClear(origin)
    shared.VectorClear(angles)
    if ent is None:
        return
    spot = None
    if int(g_main.deathmatch.value):
        spot = select_deathmatch_spawn_point()
    elif int(g_main.coop.value):
        spot = select_coop_spawn_point(ent)
    if not spot:
        spot = _single_player_start()
        if not spot:
            return

    # In coop, with no coop spot found (a map's bug, or a map loaded from
    # the console), one within 550 units
    if g_main.coop.value:
        index = g_main.game.clients.index(ent.client)
        if Q_stricmp(spot.classname, "info_player_start") == 0 and index != 0:
            counter = 0
            while counter < 3:
                # FIXME: as in the C, the search starts again each pass, so
                # this never ends if the first coop spot is 550 or more away
                coop_spot = g_utils.G_Find(None, local.FOFS("classname"), "info_player_coop")
                if not coop_spot:
                    break
                distance = np.zeros(3, dtype=np.float32)
                shared.VectorSubtract(coop_spot.s.origin, spot.s.origin, distance)
                if shared_c.VectorLength(distance) < 550:
                    if index == counter:
                        spot = coop_spot
                        break
                    counter += 1

    shared.VectorCopy(spot.s.origin, origin)
    origin[2] += 9
    shared.VectorCopy(spot.s.angles, angles)


# The bodies the dead leave in coop and deathmatch

def init_body_queue() -> None:
    if g_main.deathmatch.value or g_main.coop.value:
        g_main.level.body_que = 0
        for _ in range(local.BODY_QUEUE_SIZE):
            g_utils.G_Spawn().classname = "bodyque"


def body_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self is None or self.health >= GIB_HEALTH:
        return
    gi = g_main.gi
    gi.sound(self, shared.CHAN_BODY, gi.soundindex("misc/udeath.wav"), 1, shared.ATTN_NORM, 0)
    for _ in range(4):
        g_misc.ThrowGib(self, GIB_MODEL, damage, local.GIB_ORGANIC)
    self.s.origin[2] -= 48
    g_misc.ThrowClientHead(self, damage)
    self.takedamage = local.damage_t.DAMAGE_NO.value


def _copy_to_body_queue(ent: Any) -> None:
    """Leaves the player's body behind, in the next of the queue's bodies."""
    level = g_main.level
    body = g_main.g_edicts[int(g_main.maxclients.value) + level.body_que + 1]
    level.body_que = (level.body_que + 1) % local.BODY_QUEUE_SIZE
    g_main.gi.unlinkentity(ent)
    g_main.gi.unlinkentity(body)
    # a copy, as the C's struct assignment: the port shared the player's,
    # so the body moved with the respawned player (and renumbered it)
    body.s.copy(ent.s)
    body.s.number = _number(body)
    body.svflags = ent.svflags
    for field in ("mins", "maxs", "absmin", "absmax", "size"):
        shared.VectorCopy(getattr(ent, field), getattr(body, field))
    body.solid = ent.solid
    body.clipmask = ent.clipmask
    body.owner = ent.owner
    body.movetype = ent.movetype
    body.die = body_die
    body.takedamage = local.damage_t.DAMAGE_YES.value
    g_main.gi.linkentity(body)


# Spawning and respawning

def respawn(self: Any) -> None:
    """In coop and deathmatch a new player at a spawn point; in single player
    the load game menu."""
    if self is None:
        return
    if not (int(g_main.deathmatch.value) or int(g_main.coop.value)):
        g_main.gi.AddCommandString("menu_loadgame\n")  # the whole server starts again
        return
    if self.movetype != local.MOVETYPE_NOCLIP:
        _copy_to_body_queue(self)  # spectators leave no body
    self.svflags &= ~game_h.SVF_NOCLIENT
    put_client_in_server(self)
    self.s.event = shared.EV_PLAYER_TELEPORT
    # held in place briefly
    self.client.ps.pmove.pm_flags = shared.PMF_TIME_TELEPORT
    self.client.ps.pmove.pm_time = 14
    self.client.respawn_time = g_main.level.time


def _refuse_spectator_change(ent: Any, message: str, spectator: bool) -> None:
    g_main.gi.cprintf(ent, shared.PRINT_HIGH, message)
    ent.client.pers.spectator = spectator
    _stuff(ent, f"spectator {int(spectator)}\n")


def spectator_respawn(ent: Any) -> None:
    """Joins the spectators or the game (the spectator userinfo changed), if the
    password and the spectator limit allow."""
    if ent is None:
        return
    pers = ent.client.pers
    if pers.spectator:
        if _password_refused("spectator_password", Info_ValueForKey(pers.userinfo, "spectator")):
            _refuse_spectator_change(ent, "Spectator password incorrect.\n", False)
            return
        if _count_spectators() >= int(cvar.Cvar_VariableValue("maxspectators")):
            _refuse_spectator_change(ent, "Server spectator limit is full.", False)
            return
    elif _password_refused("password", Info_ValueForKey(pers.userinfo, "password")):
        _refuse_spectator_change(ent, "Password incorrect.\n", True)
        return

    ent.client.resp.score = pers.score = 0
    ent.svflags &= ~game_h.SVF_NOCLIENT
    put_client_in_server(ent)
    if not pers.spectator:
        _muzzle_flash(ent, shared.MZ_LOGIN)  # the teleport effect
        ent.client.ps.pmove.pm_flags = shared.PMF_TIME_TELEPORT  # held briefly
        ent.client.ps.pmove.pm_time = 14
    ent.client.respawn_time = g_main.level.time
    if pers.spectator:
        g_main.gi.bprintf(shared.PRINT_HIGH, f"{pers.netname} has moved to the sidelines\n")
    else:
        g_main.gi.bprintf(shared.PRINT_HIGH, f"{pers.netname} joined the game\n")


def _clamped_fov(userinfo: str) -> int:
    if int(g_main.deathmatch.value) and int(g_main.dmflags.value) & shared.DF_FIXED_FOV:
        return 90
    fov = shared_c.atoi(Info_ValueForKey(userinfo, "fov"))
    if fov < 1:
        return 90
    return min(fov, 160)


def put_client_in_server(ent: Any) -> None:
    """Puts the player at a spawn point, its state new but what it keeps."""
    if ent is None:
        return
    spawn_origin = np.zeros(3, dtype=np.float32)
    spawn_angles = np.zeros(3, dtype=np.float32)
    # before the health is back up, so the farthest spot doesn't count this player
    select_spawn_point(ent, spawn_origin, spawn_angles)

    index = _number(ent) - 1
    client = ent.client
    if int(g_main.deathmatch.value):
        # deathmatch wipes most of it each spawn
        userinfo = client.pers.userinfo
        resp = client.resp
        init_client_persistant(client)
        client_userinfo_changed(ent, userinfo)
    elif int(g_main.coop.value):
        userinfo = client.pers.userinfo
        resp = client.resp
        resp.coop_respawn.game_helpchanged = client.pers.game_helpchanged
        resp.coop_respawn.helpchanged = client.pers.helpchanged
        # the C's struct copy: the port's deepcopy also copied the items, so
        # the weapon wasn't in the item list any more
        client.pers = resp.coop_respawn.copy()
        client_userinfo_changed(ent, userinfo)
        if resp.score > client.pers.score:
            client.pers.score = resp.score
    else:
        resp = local.client_respawn_t()
        client_userinfo_changed(ent, None)

    # all but the persistent state goes
    saved = client.pers
    client.clear()
    client.pers = saved
    if client.pers.health <= 0:
        init_client_persistant(client)
    client.resp = resp
    _fetch_client_ent_data(ent)

    ent.groundentity = None
    ent.client = g_main.game.clients[index]
    ent.takedamage = local.damage_t.DAMAGE_AIM.value
    ent.movetype = local.MOVETYPE_WALK
    ent.viewheight = 22
    ent.inuse = True
    ent.classname = "player"
    ent.mass = 200
    ent.solid = solid_t.SOLID_BBOX.value
    ent.deadflag = local.DEAD_NO
    ent.air_finished = g_main.level.time + 12
    ent.clipmask = shared.MASK_PLAYERSOLID
    ent.model = "players/male/tris.md2"
    ent.pain = player_pain
    ent.die = player_die
    ent.waterlevel = 0
    ent.watertype = 0
    ent.flags &= ~local.FL_NO_KNOCKBACK
    ent.svflags = 0
    ent.mins[:] = SPAWN_MINS
    ent.maxs[:] = SPAWN_MAXS
    shared.VectorClear(ent.velocity)

    client.ps = shared.player_state_t()
    client = ent.client
    for axis in range(3):
        client.ps.pmove.origin[axis] = int(spawn_origin[axis] * 8)
    client.ps.fov = _clamped_fov(client.pers.userinfo)
    client.ps.gunindex = g_main.gi.modelindex(client.pers.weapon.view_model)

    ent.s.effects = 0
    ent.s.modelindex = PLAYER_MODEL  # the skin's model
    ent.s.modelindex2 = 255  # the weapon's
    # the player's number; changing weapon adds the weapon's
    ent.s.skinnum = _number(ent) - 1
    ent.s.frame = 0
    shared.VectorCopy(spawn_origin, ent.s.origin)
    ent.s.origin[2] += 1  # off the ground
    shared.VectorCopy(ent.s.origin, ent.s.old_origin)

    for axis in range(3):
        client.ps.pmove.delta_angles[axis] = TO_SHORT(
            ANGLE2SHORT(spawn_angles[axis] - client.resp.cmd_angles[axis]))
    ent.s.angles[PITCH] = 0
    ent.s.angles[YAW] = spawn_angles[YAW]
    ent.s.angles[ROLL] = 0
    shared.VectorCopy(ent.s.angles, client.ps.viewangles)
    shared.VectorCopy(ent.s.angles, client.v_angle)

    if client.pers.spectator:
        client.chase_target = None
        client.resp.spectator = True
        ent.movetype = local.MOVETYPE_NOCLIP
        ent.solid = solid_t.SOLID_NOT.value
        ent.svflags |= game_h.SVF_NOCLIENT
        ent.client.ps.gunindex = 0
        g_main.gi.linkentity(ent)
        return
    client.resp.spectator = False

    g_utils.KillBox(ent)  # whatever is there dies
    g_main.gi.linkentity(ent)
    # the weapon up
    client.newweapon = client.pers.weapon
    p_weapon.change_weapon(ent)


def _client_begin_deathmatch(ent: Any) -> None:
    g_utils.G_InitEdict(ent)
    init_client_resp(ent.client)
    put_client_in_server(ent)
    if g_main.level.intermissiontime:
        p_hud.move_client_to_intermission(ent)
    else:
        _muzzle_flash(ent, shared.MZ_LOGIN)
    g_main.gi.bprintf(shared.PRINT_HIGH, f"{ent.client.pers.netname} entered the game\n")
    p_view.view.end_server_frame(ent)  # the view's state valid


def client_begin(ent: Any) -> None:
    """The client is in: the player spawns (or takes its body from a save)."""
    if ent is None:
        return
    ent.client = g_main.game.clients[_number(ent) - 1]
    if int(g_main.deathmatch.value):
        _client_begin_deathmatch(ent)
        return
    if ent.inuse:
        # a body waiting, from a load: the client cleared its view angles on
        # connecting, which the deltas make up for
        for axis in range(3):
            ent.client.ps.pmove.delta_angles[axis] = TO_SHORT(
                ANGLE2SHORT(ent.client.ps.viewangles[axis]))
    else:
        # all new but the persistent state ClientConnect made
        g_utils.G_InitEdict(ent)
        ent.classname = "player"
        init_client_resp(ent.client)
        put_client_in_server(ent)
    if g_main.level.intermissiontime:
        p_hud.move_client_to_intermission(ent)
    elif g_main.game.maxclients > 1:
        _muzzle_flash(ent, shared.MZ_LOGIN)
        g_main.gi.bprintf(shared.PRINT_HIGH, f"{ent.client.pers.netname} entered the game\n")
    p_view.view.end_server_frame(ent)


def client_userinfo_changed(ent: Any, userinfo: str | None) -> None:
    """The name, spectator, skin, fov and hand from the userinfo (None: the kept one)."""
    if ent is None:
        return
    pers = ent.client.pers
    if userinfo is None:
        userinfo = pers.userinfo
    if not isinstance(userinfo, str):  # the C's Info_Validate
        userinfo = "\\name\\badinfo\\skin\\male/grunt"
    pers.netname = Info_ValueForKey(userinfo, "name")[:NETNAME_SIZE - 1]
    # spectators in deathmatch only
    spectator = Info_ValueForKey(userinfo, "spectator")
    pers.spectator = bool(int(g_main.deathmatch.value) and spectator and spectator != "0")
    # the name and skin in the player's configstring
    g_main.gi.configstring(shared.CS_PLAYERSKINS + _number(ent) - 1,
                           f"{pers.netname}\\{Info_ValueForKey(userinfo, 'skin')}")
    ent.client.ps.fov = _clamped_fov(userinfo)
    hand = Info_ValueForKey(userinfo, "hand")
    if hand:
        pers.hand = shared_c.atoi(hand)
    if userinfo != pers.userinfo:
        pers.userinfo = userinfo[:shared.MAX_INFO_STRING - 1]


def _refused(userinfo: str, reason: str) -> tuple[bool, str]:
    # the server tells the client the reason (rejmsg); the port's game added
    # it to its own copy of the string, which the server never saw
    return False, Info_SetValueForKey(userinfo, "rejmsg", reason)


def client_connect(ent: Any, userinfo: str) -> tuple[bool, str]:
    """Whether the client may join, and its userinfo (with the reason, rejmsg,
    when it may not)."""
    if ent is None or userinfo is None:
        return False, userinfo
    # the banned addresses: the port doesn't filter them
    spectator = Info_ValueForKey(userinfo, "spectator")
    if int(g_main.deathmatch.value) and spectator and spectator != "0":
        if _password_refused("spectator_password", spectator):
            return _refused(userinfo, "Spectator password required or incorrect.")
        if _count_spectators() >= int(cvar.Cvar_VariableValue("maxspectators")):
            return _refused(userinfo, "Server spectator limit is full.")
    elif _password_refused("password", Info_ValueForKey(userinfo, "password")):
        return _refused(userinfo, "Password required or incorrect.")

    ent.client = g_main.game.clients[_number(ent) - 1]
    # a body waiting (a load) keeps its state; otherwise a new one
    if not ent.inuse:
        init_client_resp(ent.client)
        if not g_main.game.autosaved or not ent.client.pers.weapon:
            init_client_persistant(ent.client)
    client_userinfo_changed(ent, userinfo)
    if g_main.game.maxclients > 1:
        g_main.gi.dprintf(f"{ent.client.pers.netname} connected\n")
    ent.svflags = 0
    ent.client.pers.connected = True
    return True, userinfo


def client_disconnect(ent: Any) -> None:
    if ent is None or not ent.client:
        return
    g_main.gi.bprintf(shared.PRINT_HIGH, f"{ent.client.pers.netname} disconnected\n")
    _muzzle_flash(ent, shared.MZ_LOGOUT)
    g_main.gi.unlinkentity(ent)
    ent.s.modelindex = 0
    ent.solid = solid_t.SOLID_NOT.value
    ent.inuse = False
    ent.classname = "disconnected"
    ent.client.pers.connected = False
    g_main.gi.configstring(shared.CS_PLAYERSKINS + _number(ent) - 1, "")


# The player's movement

def _pmove_trace(start: Any, mins: Any, maxs: Any, end: Any) -> Any:
    """The movement's traces: the dead go through other bodies."""
    ent = players.moving
    mask = shared.MASK_PLAYERSOLID if ent.health > 0 else shared.MASK_DEADSOLID
    return g_main.gi.trace(start, mins, maxs, end, ent, mask)


def _copy_pmove_state(state: Any) -> Any:
    copy = shared.pmove_state_t()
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


def _set_cmd_angles(client: Any, ucmd: Any) -> None:
    for axis in range(3):
        client.resp.cmd_angles[axis] = SHORT2ANGLE(ucmd.angles[axis])


def _move(ent: Any, ucmd: Any) -> None:
    """Runs the player's movement, then touches what it moved into."""
    client = ent.client
    pm = shared.pmove_t()
    if ent.movetype == local.MOVETYPE_NOCLIP:
        client.ps.pmove.pm_type = PM.PM_SPECTATOR.value
    elif ent.s.modelindex != PLAYER_MODEL:
        client.ps.pmove.pm_type = PM.PM_GIB.value
    elif ent.deadflag:
        client.ps.pmove.pm_type = PM.PM_DEAD.value
    else:
        client.ps.pmove.pm_type = PM.PM_NORMAL.value
    client.ps.pmove.gravity = g_main.sv_gravity.value
    pm.s = client.ps.pmove
    for axis in range(3):
        pm.s.origin[axis] = int(ent.s.origin[axis] * 8)
        pm.s.velocity[axis] = int(ent.velocity[axis] * 8)
    if _pmove_changed(pm.s, client.old_pmove):
        pm.snapinitial = True
    pm.cmd = ucmd
    pm.trace = _pmove_trace
    pm.pointcontents = g_main.gi.pointcontents
    pmove.Pmove(pm)

    client.ps.pmove = pm.s
    client.old_pmove = _copy_pmove_state(pm.s)
    for axis in range(3):
        ent.s.origin[axis] = pm.s.origin[axis] * 0.125
        ent.velocity[axis] = pm.s.velocity[axis] * 0.125
    shared.VectorCopy(pm.mins, ent.mins)
    shared.VectorCopy(pm.maxs, ent.maxs)
    _set_cmd_angles(client, ucmd)

    if ent.groundentity and not pm.groundentity and pm.cmd.upmove >= 10 and pm.waterlevel == 0:
        g_main.gi.sound(ent, shared.CHAN_VOICE, g_main.gi.soundindex("*jump1.wav"), 1,
                        shared.ATTN_NORM, 0)
        p_weapon.player_noise(ent, ent.s.origin, local.PNOISE_SELF)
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
        shared.VectorCopy(pm.viewangles, client.v_angle)
        shared.VectorCopy(pm.viewangles, client.ps.viewangles)
    g_main.gi.linkentity(ent)
    if ent.movetype != local.MOVETYPE_NOCLIP:
        g_utils.G_TouchTriggers(ent)

    touched = pm.touchents[:pm.numtouch]
    for index, other in enumerate(touched):
        if other in touched[:index]:
            continue  # once each
        if other.touch:
            other.touch(other, ent, None, None)


def client_think(ent: Any, ucmd: Any) -> None:
    """A command from the player: its movement, the buttons, the weapon, the
    spectators' chase cameras."""
    if ent is None or not ucmd:
        return
    level, client = g_main.level, ent.client
    level.current_entity = ent
    if level.intermissiontime:
        client.ps.pmove.pm_type = PM.PM_FREEZE.value
        # the intermission may end after five seconds
        if level.time > level.intermissiontime + 5.0 and ucmd.buttons & shared.BUTTON_ANY:
            level.exitintermission = True
        return

    players.moving = ent
    if client.chase_target:
        _set_cmd_angles(client, ucmd)
    else:
        _move(ent, ucmd)

    client.oldbuttons = client.buttons
    client.buttons = ucmd.buttons
    client.latched_buttons |= client.buttons & ~client.oldbuttons
    # the light the player stands in, for the monsters' sight
    ent.light_level = ucmd.lightlevel

    # the weapon fires from the final position
    if client.latched_buttons & shared.BUTTON_ATTACK:
        if client.resp.spectator:
            client.latched_buttons = 0
            if client.chase_target:
                client.chase_target = None
                client.ps.pmove.pm_flags &= ~shared.PMF_NO_PREDICTION
            else:
                g_chase.GetChaseTarget(ent)
        elif not client.weapon_thunk:
            client.weapon_thunk = True
            p_weapon.think_weapon(ent)

    if client.resp.spectator:
        if ucmd.upmove >= 10:
            if not client.ps.pmove.pm_flags & shared.PMF_JUMP_HELD:
                client.ps.pmove.pm_flags |= shared.PMF_JUMP_HELD
                if client.chase_target:
                    g_chase.ChaseNext(ent)
                else:
                    g_chase.GetChaseTarget(ent)
        else:
            client.ps.pmove.pm_flags &= ~shared.PMF_JUMP_HELD

    for other in _player_edicts():
        if other.inuse and other.client.chase_target == ent:
            g_chase.UpdateChaseCam(other)


def client_begin_server_frame(ent: Any) -> None:
    """Before the frame's entities run: the weapon (if no command ran it), the
    respawn after death, and the trail."""
    if ent is None or g_main.level.intermissiontime:
        return
    level, client = g_main.level, ent.client
    deathmatch = int(g_main.deathmatch.value)
    if (deathmatch and client.pers.spectator != client.resp.spectator
            and level.time - client.respawn_time >= 5):
        spectator_respawn(ent)
        return
    if not client.weapon_thunk and not client.resp.spectator:
        p_weapon.think_weapon(ent)
    else:
        client.weapon_thunk = False

    if ent.deadflag:
        # any button going down (in deathmatch the attack) respawns
        if level.time > client.respawn_time:
            buttons = shared.BUTTON_ATTACK if deathmatch else -1
            if client.latched_buttons & buttons or (
                    deathmatch and int(g_main.dmflags.value) & shared.DF_FORCE_RESPAWN):
                respawn(ent)
                client.latched_buttons = 0
        return

    # the trail monsters follow
    if not deathmatch and not g_ai.visible(ent, p_trail.trail.last_spot()):
        p_trail.trail.add(ent.s.old_origin)
    client.latched_buttons = 0
