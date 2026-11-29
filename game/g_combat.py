"""Damage and death (Yamagi's g_combat.c): hurting an entity through its
armor and power armor, knockback, the monsters' anger, killing, and the
explosions' radius damage.

Who is involved in a hurt: the target; the inflictor, what hurts it (a
rocket); and the attacker, who is to blame (the player who fired it).

The damage flags (``local.DAMAGE_*``): radius (an explosion near by), no armor,
energy (armor protects less), no knockback (only the view kicks), bullet
(sparks for a ricochet), no protection (through god mode, armor, everything).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import Any

import numpy as np

from common.header import shared
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_ai, g_cmds, g_items, g_main, g_monster, g_utils
from game.header import local
from game.header.game import SVF_MONSTER
from game.header.local import SVC_TEMP_ENTITY

TE_BLOOD = shared.temp_event_t.TE_BLOOD.value
TE_SPARKS = shared.temp_event_t.TE_SPARKS.value
TE_SCREEN_SPARKS = shared.temp_event_t.TE_SCREEN_SPARKS.value
TE_SHIELD_SPARKS = shared.temp_event_t.TE_SHIELD_SPARKS.value
TE_BULLET_SPARKS = shared.temp_event_t.TE_BULLET_SPARKS.value
MULTICAST_PVS = shared.multicast_t.MULTICAST_PVS.value

# what an explosion can hurt round a corner: the target's centre and four
# points about it
CORNERS = ((15.0, 15.0), (15.0, -15.0), (-15.0, 15.0), (-15.0, -15.0))
# the monsters that spray too much to anger their own kind
SPRAYERS = frozenset(("monster_tank", "monster_supertank", "monster_makron", "monster_jorg"))
# the movers and fixtures: they die without the monsters' death use
FIXED = (local.MOVETYPE_PUSH, local.MOVETYPE_STOP, local.MOVETYPE_NONE)
NO_KNOCKBACK_MOVES = (local.MOVETYPE_NONE, local.MOVETYPE_BOUNCE, local.MOVETYPE_PUSH,
                      local.MOVETYPE_STOP)
MIN_MASS = 50
KNOCKBACK_SCALE = 500.0
ROCKET_JUMP_SCALE = 1600.0  # a player's own knockback: rocket jumps


def _clear_shot(start: Any, end: Any, inflictor: Any) -> Any:
    return g_main.gi.trace(start, vec3_origin, vec3_origin, end, inflictor, shared.MASK_SOLID)


def can_damage(target: Any, inflictor: Any) -> bool:
    """Whether the inflictor can hurt the target directly: nothing solid
    between them (explosions and melee)."""
    if not target or not inflictor:
        return False
    start = inflictor.s.origin
    # a brush model's origin is 0, 0, 0: aim at its middle
    if target.movetype == local.MOVETYPE_PUSH:
        middle = np.zeros(3, dtype=np.float32)
        shared.VectorAdd(target.absmin, target.absmax, middle)
        shared_c.VectorScale(middle, 0.5, middle)
        trace = _clear_shot(start, middle, inflictor)
        return trace.fraction == 1.0 or trace.ent is target
    if _clear_shot(start, target.s.origin, inflictor).fraction == 1.0:
        return True
    point = np.zeros(3, dtype=np.float32)
    for dx, dy in CORNERS:
        point[:] = target.s.origin
        point[0] += dx
        point[1] += dy
        if _clear_shot(start, point, inflictor).fraction == 1.0:
            return True
    return False


def killed(target: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not target or not inflictor or not attacker:
        return
    target.enemy = attacker
    dying_monster = target.svflags & SVF_MONSTER and target.deadflag != local.DEAD_DEAD
    if dying_monster and not target.monsterinfo.aiflags & local.AI_GOOD_GUY:
        g_main.level.killed_monsters += 1
        if g_main.coop.value and attacker.client:
            attacker.client.resp.score += 1
        # a medic won't heal a monster it killed itself
        if attacker.classname == "monster_medic":
            target.owner = attacker
    if target.movetype in FIXED:  # doors, triggers, ...
        target.die(target, inflictor, attacker, damage, point)
        return
    if dying_monster:
        target.touch = None
        g_monster.monster_death_use(target)
    target.die(target, inflictor, attacker, damage, point)


def spawn_damage(kind: int, origin: Any, normal: Any) -> None:
    """The temporary entity for a hit: blood, sparks."""
    gi = g_main.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(kind)
    gi.write_position(origin)
    gi.write_dir(normal)
    gi.multicast(origin, MULTICAST_PVS)


def _power_armor_saves(ent: Any, point: Any, normal: Any, damage: int, dflags: int) -> int:
    """How much of the damage the power armor (a player's, using cells, or a
    monster's) takes."""
    if not ent or not damage or dflags & local.DAMAGE_NO_ARMOR:
        return 0
    client = ent.client
    index = 0
    power = 0
    if client:
        armor = g_items.power_armor_type(ent)
        if armor != local.POWER_ARMOR_NONE:
            index = g_items.items.index(g_items.find_item("Cells"))
            power = client.pers.inventory[index]
    elif ent.svflags & SVF_MONSTER:
        armor = ent.monsterinfo.power_armor_type
        power = ent.monsterinfo.power_armor_power
    else:
        return 0
    if armor == local.POWER_ARMOR_NONE or not power:
        return 0

    if armor == local.POWER_ARMOR_SCREEN:
        # the screen only stops what hits it from the front
        forward = np.zeros(3, dtype=np.float32)
        to_point = np.zeros(3, dtype=np.float32)
        shared_c.AngleVectors(ent.s.angles, forward, None, None)
        shared.VectorSubtract(point, ent.s.origin, to_point)
        shared_c.VectorNormalize(to_point)
        if shared.DotProduct(to_point, forward) <= 0.3:
            return 0
        damage_per_cell = 1
        sparks = TE_SCREEN_SPARKS
        damage = int(damage / 3)
    else:
        damage_per_cell = 2
        sparks = TE_SHIELD_SPARKS
        damage = int((2 * damage) / 3)

    saved = power * damage_per_cell
    if not saved:
        return 0
    # as the C: a hit too small to save anything still sparks
    saved = min(saved, damage)
    spawn_damage(sparks, point, normal)
    ent.powerarmor_time = g_main.level.time + 0.2
    used = int(saved / damage_per_cell)
    if client:
        client.pers.inventory[index] -= used
    else:
        ent.monsterinfo.power_armor_power -= used
    return saved


def _armor_saves(ent: Any, point: Any, normal: Any, damage: int, sparks: int,
                 dflags: int) -> int:
    """How much of the damage a player's armor takes (rounded up), at most
    what's left of it."""
    if not ent or not damage or not ent.client or dflags & local.DAMAGE_NO_ARMOR:
        return 0
    inventory = ent.client.pers.inventory
    index = g_items.armor_index(ent)
    if not index:
        return 0
    info = g_items.get_item_by_index(index).info
    protection = info.energy_protection if dflags & local.DAMAGE_ENERGY else info.normal_protection
    # in float, as the C (ceil(0.3f * 50) is 16; in double it's 15)
    saved = min(int(math.ceil(np.float32(protection) * np.float32(damage))), inventory[index])
    if not saved:
        return 0
    inventory[index] -= saved
    spawn_damage(sparks, point, normal)
    return saved


def _get_angry(target: Any, enemy: Any) -> None:
    # the player it was after is kept for later
    if target.enemy and target.enemy.client:
        target.oldenemy = target.enemy
    target.enemy = enemy
    if not target.monsterinfo.aiflags & local.AI_DUCKED:
        g_ai.found_target(target)


def react_to_damage(target: Any, attacker: Any) -> None:
    """A hurt monster turns on whoever hurt it: a player always; a monster of
    its kind of movement but another class (not those that spray); one that
    meant to hurt it; or else whoever that one is after."""
    if not target or not attacker or target.health <= 0:
        return
    if not attacker.client and not attacker.svflags & SVF_MONSTER:
        return
    if attacker is target or attacker is target.enemy:
        return
    info = target.monsterinfo
    # good guys don't turn on players or other good guys
    if info.aiflags & local.AI_GOOD_GUY and (
            attacker.client or attacker.monsterinfo.aiflags & local.AI_GOOD_GUY):
        return

    if attacker.client:
        info.aiflags &= ~local.AI_SOUND_TARGET
        # in coop, a monster after one player keeps at them while it can
        # see them
        if target.enemy and target.enemy.client:
            if g_ai.visible(target, target.enemy):
                target.oldenemy = attacker
                return
            target.oldenemy = target.enemy
        target.enemy = attacker
        if not info.aiflags & local.AI_DUCKED:
            g_ai.found_target(target)
        return

    movement = local.FL_FLY | local.FL_SWIM
    if (target.flags & movement == attacker.flags & movement
            and target.classname != attacker.classname
            and attacker.classname not in SPRAYERS):
        _get_angry(target, attacker)
    elif attacker.enemy is target:
        _get_angry(target, attacker)
    elif attacker.enemy:
        _get_angry(target, attacker.enemy)


def _knockback(target: Any, direction: Any, knockback: float, scale: float) -> None:
    if not knockback:
        return
    mass = float(MIN_MASS) if target.mass < MIN_MASS else float(target.mass)
    push = np.zeros(3, dtype=np.float32)
    shared_c.VectorNormalize2(direction, push)
    shared_c.VectorScale(push, scale * (knockback / mass), push)
    shared.VectorAdd(target.velocity, push, target.velocity)


def _friendly_fire(target: Any, attacker: Any, damage: int, mod: int) -> tuple[int, int]:
    # with teams in deathmatch, and in coop, teammates aren't hurt (with
    # no friendly fire), or the death is marked friendly fire; but one can
    # always hurt oneself, and the knockback is the same
    dmflags = int(g_main.dmflags.value)
    teams = g_main.deathmatch.value and dmflags & (shared.DF_MODELTEAMS | shared.DF_SKINTEAMS)
    if target is not attacker and (teams or g_main.coop.value):
        if g_cmds.on_same_team(target, attacker):
            if dmflags & shared.DF_NO_FRIENDLY_FIRE:
                return 0, mod
            return damage, mod | local.MOD_FRIENDLY_FIRE
    return damage, mod


def _pain(target: Any, attacker: Any, knockback: int, take: int) -> None:
    client = target.client
    if target.svflags & SVF_MONSTER:
        react_to_damage(target, attacker)
        if not target.monsterinfo.aiflags & local.AI_DUCKED and take:
            target.pain(target, attacker, knockback, take)
            # nightmare mode monsters don't go into pain frames often
            if g_main.skill.value == local.SKILL_HARDPLUS:
                target.pain_debounce_time = g_main.level.time + 5
    elif client:
        if not target.flags & local.FL_GODMODE and take:
            target.pain(target, attacker, knockback, take)
    elif take and target.pain:
        target.pain(target, attacker, knockback, take)


def deal_damage(target: Any, inflictor: Any, attacker: Any, direction: Any, point: Any,
                normal: Any, damage: int, knockback: int, dflags: int, mod: int) -> None:
    """Hurt an entity: the knockback, then god mode, invulnerability, power
    armor and armor save what they can; what's left is taken from its health,
    and it dies or feels pain. A player's view is kicked by it at the end of
    the frame."""
    if not target or not inflictor or not attacker or not target.takedamage:
        return
    damage, mod = _friendly_fire(target, attacker, damage, mod)
    g_main.means_of_death = mod
    level = g_main.level
    client = target.client

    # easy mode takes half damage
    if g_main.skill.value == local.SKILL_EASY and g_main.deathmatch.value == 0 and client:
        damage = int(damage * 0.5) or 1
    sparks = TE_BULLET_SPARKS if dflags & local.DAMAGE_BULLET else TE_SPARKS
    # a surprised monster takes double
    if (not dflags & local.DAMAGE_RADIUS and target.svflags & SVF_MONSTER and attacker.client
            and not target.enemy and target.health > 0):
        damage *= 2

    if target.flags & local.FL_NO_KNOCKBACK:
        knockback = 0
    if not dflags & local.DAMAGE_NO_KNOCKBACK and target.movetype not in NO_KNOCKBACK_MOVES:
        scale = ROCKET_JUMP_SCALE if client and attacker is target else KNOCKBACK_SCALE
        _knockback(target, direction, knockback, scale)

    take = damage
    saved = 0
    protected = not dflags & local.DAMAGE_NO_PROTECTION
    if target.flags & local.FL_GODMODE and protected:
        take = 0
        saved = damage
        spawn_damage(sparks, point, normal)
    if client and client.invincible_framenum > level.framenum and protected:
        if target.pain_debounce_time < level.time:
            g_main.gi.sound(target, shared.CHAN_ITEM, g_main.gi.soundindex("items/protect4.wav"),
                            1, shared.ATTN_NORM, 0)
            target.pain_debounce_time = level.time + 2
        take = 0
        saved = damage

    power_saved = _power_armor_saves(target, point, normal, take, dflags)
    take -= power_saved
    armor_saved = _armor_saves(target, point, normal, take, sparks, dflags)
    take -= armor_saved
    # god mode's and the invulnerability's savings show as armor's
    armor_saved += saved

    if take:
        living = target.svflags & SVF_MONSTER or client
        spawn_damage(TE_BLOOD if living else sparks, point, normal)
        target.health = target.health - take
        if target.health <= 0:
            if living:
                target.flags |= local.FL_NO_KNOCKBACK
            killed(target, inflictor, attacker, take, point)
            return

    _pain(target, attacker, knockback, take)

    # the frame's damage to a player: screen blends and view kicks
    if client:
        client.damage_parmor += power_saved
        client.damage_armor += armor_saved
        client.damage_blood += take
        client.damage_knockback += knockback
        shared.VectorCopy(point, client.damage_from)


def deal_radius_damage(inflictor: Any, attacker: Any, damage: float, ignore: Any,
                       radius: float, mod: int) -> None:
    """An explosion: everything within the radius that it can reach is hurt,
    less with distance from its centre; the attacker half as much."""
    if not inflictor or not attacker:
        return
    centre = np.zeros(3, dtype=np.float32)
    direction = np.zeros(3, dtype=np.float32)
    origin = inflictor.s.origin
    ent = None
    while (ent := g_utils.find_radius(ent, origin, radius)) is not None:
        if ent is ignore or not ent.takedamage:
            continue
        shared.VectorAdd(ent.mins, ent.maxs, centre)
        shared_c.VectorMA(ent.s.origin, 0.5, centre, centre)
        shared.VectorSubtract(origin, centre, centre)
        points = damage - 0.5 * shared_c.VectorLength(centre)
        if ent is attacker:
            points = points * 0.5
        if points > 0 and can_damage(ent, inflictor):
            shared.VectorSubtract(ent.s.origin, origin, direction)
            deal_damage(ent, inflictor, attacker, direction, origin, vec3_origin, int(points),
                        int(points), local.DAMAGE_RADIUS, mod)
