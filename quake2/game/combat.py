"""Damage and death (Yamagi's g_combat.c): hurting an entity through its
armor and power armor, knockback, the monsters' anger, killing, and the
explosions' radius damage.

Who is involved in a hurt: the target; the inflictor, what hurts it (a
rocket); and the attacker, who is to blame (the player who fired it).

The damage flags (``damage.DAMAGE_*``): radius (an explosion near by), no armor,
energy (armor protects less), no knockback (only the view kicks), bullet
(sparks for a ricochet), no protection (through god mode, armor, everything).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import commands, items, utils
from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.damage import (
    DAMAGE_BULLET,
    DAMAGE_ENERGY,
    DAMAGE_NO_ARMOR,
    DAMAGE_NO_KNOCKBACK,
    DAMAGE_NO_PROTECTION,
    DAMAGE_RADIUS,
    MOD_FRIENDLY_FIRE,
)
from quake2.game.edict import (
    DEAD_DEAD,
    FL_FLY,
    FL_GODMODE,
    FL_NO_KNOCKBACK,
    FL_SWIM,
    MOVETYPE_BOUNCE,
    MOVETYPE_NONE,
    MOVETYPE_PUSH,
    MOVETYPE_STOP,
    SVF_MONSTER,
    Edict,
)
from quake2.game.item_flags import POWER_ARMOR_NONE, POWER_ARMOR_SCREEN
from quake2.game.monsters import ai, common
from quake2.game.monsters.info import AI_DUCKED, AI_GOOD_GUY, AI_SOUND_TARGET
from quake2.game.state import SKILL_EASY, SKILL_HARDPLUS
from quake2.shared import vectors
from quake2.shared.contents import MASK_SOLID
from quake2.shared.effects import TempEvent
from quake2.shared.game_api import (
    ATTN_NORM,
    CHAN_ITEM,
    DF_MODELTEAMS,
    DF_NO_FRIENDLY_FIRE,
    DF_SKINTEAMS,
    Multicast,
)
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game

# what an explosion can hurt round a corner: the target's centre and four
# points about it
CORNERS = ((15.0, 15.0), (15.0, -15.0), (-15.0, 15.0), (-15.0, -15.0))
# the monsters that spray too much to anger their own kind
SPRAYERS = frozenset(("monster_tank", "monster_supertank", "monster_makron", "monster_jorg"))
# the movers and fixtures: they die without the monsters' death use
FIXED = (MOVETYPE_PUSH, MOVETYPE_STOP, MOVETYPE_NONE)
NO_KNOCKBACK_MOVES = (MOVETYPE_NONE, MOVETYPE_BOUNCE, MOVETYPE_PUSH,
                      MOVETYPE_STOP)
MIN_MASS = 50
KNOCKBACK_SCALE = 500.0
ROCKET_JUMP_SCALE = 1600.0  # a player's own knockback: rocket jumps


def _clear_shot(game: "Game", start: Any, end: Any, inflictor: Edict) -> Any:
    return game.gi.trace(start, ORIGIN, ORIGIN, end, inflictor, MASK_SOLID)


def can_damage(game: "Game", target: Edict, inflictor: Edict) -> bool:
    """Whether the inflictor can hurt the target directly: nothing solid
    between them (explosions and melee)."""
    if not target or not inflictor:
        return False
    start = inflictor.s.origin
    # a brush model's origin is 0, 0, 0: aim at its middle
    if target.movetype == MOVETYPE_PUSH:
        middle = np.zeros(3, dtype=np.float32)
        vectors.vector_add(target.absmin, target.absmax, middle)
        vectors.vector_scale(middle, 0.5, middle)
        trace = _clear_shot(game, start, middle, inflictor)
        return trace.fraction == 1.0 or trace.ent is target
    if _clear_shot(game, start, target.s.origin, inflictor).fraction == 1.0:
        return True
    point = np.zeros(3, dtype=np.float32)
    for dx, dy in CORNERS:
        point[:] = target.s.origin
        point[0] += dx
        point[1] += dy
        if _clear_shot(game, start, point, inflictor).fraction == 1.0:
            return True
    return False


def killed(game: "Game", target: Edict, inflictor: Edict, attacker: Edict, damage: int,
           point: Any) -> None:
    if not target or not inflictor or not attacker:
        return
    target.enemy = attacker
    dying_monster = target.svflags & SVF_MONSTER and target.deadflag != DEAD_DEAD
    if dying_monster and not target.monsterinfo.aiflags & AI_GOOD_GUY:
        game.level.killed_monsters += 1
        if game.coop.value and attacker.client:
            attacker.client.resp.score += 1
        # a medic won't heal a monster it killed itself
        if attacker.classname == "monster_medic":
            target.owner = attacker
    if target.movetype in FIXED:  # doors, triggers, ...
        target.die(game, target, inflictor, attacker, damage, point)
        return
    if dying_monster:
        target.touch = None
        common.monster_death_use(game, target)
    target.die(game, target, inflictor, attacker, damage, point)


def spawn_damage(game: "Game", kind: int, origin: Any, normal: Any) -> None:
    """The temporary entity for a hit: blood, sparks."""
    gi = game.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(kind)
    gi.write_position(origin)
    gi.write_dir(normal)
    gi.multicast(origin, Multicast.PVS)


def _power_armor_saves(game: "Game", ent: Edict, point: Any, normal: Any, damage: int,
                       dflags: int) -> int:
    """How much of the damage the power armor (a player's, using cells, or a
    monster's) takes."""
    if not ent or not damage or dflags & DAMAGE_NO_ARMOR:
        return 0
    client = ent.client
    index = 0
    power = 0
    if client:
        armor = items.power_armor_type(game, ent)
        if armor != POWER_ARMOR_NONE:
            index = game.items.index(items.find_item(game, "Cells"))
            power = client.pers.inventory[index]
    elif ent.svflags & SVF_MONSTER:
        armor = ent.monsterinfo.power_armor_type
        power = ent.monsterinfo.power_armor_power
    else:
        return 0
    if armor == POWER_ARMOR_NONE or not power:
        return 0

    if armor == POWER_ARMOR_SCREEN:
        # the screen only stops what hits it from the front
        forward = np.zeros(3, dtype=np.float32)
        to_point = np.zeros(3, dtype=np.float32)
        vectors.angle_vectors(ent.s.angles, forward, None, None)
        vectors.vector_subtract(point, ent.s.origin, to_point)
        vectors.vector_normalize(to_point)
        if vectors.dot_product(to_point, forward) <= 0.3:
            return 0
        damage_per_cell = 1
        sparks = TempEvent.SCREEN_SPARKS
        damage = int(damage / 3)
    else:
        damage_per_cell = 2
        sparks = TempEvent.SHIELD_SPARKS
        damage = int((2 * damage) / 3)

    saved = power * damage_per_cell
    if not saved:
        return 0
    # as the C: a hit too small to save anything still sparks
    saved = min(saved, damage)
    spawn_damage(game, sparks, point, normal)
    ent.powerarmor_time = game.level.time + 0.2
    used = int(saved / damage_per_cell)
    if client:
        client.pers.inventory[index] -= used
    else:
        ent.monsterinfo.power_armor_power -= used
    return saved


def _armor_saves(game: "Game", ent: Edict, point: Any, normal: Any, damage: int, sparks: int,
                 dflags: int) -> int:
    """How much of the damage a player's armor takes (rounded up), at most
    what's left of it."""
    if not ent or not damage or not ent.client or dflags & DAMAGE_NO_ARMOR:
        return 0
    inventory = ent.client.pers.inventory
    index = items.armor_index(game, ent)
    if not index:
        return 0
    info = items.get_item_by_index(game, index).info
    protection = info.energy_protection if dflags & DAMAGE_ENERGY else info.normal_protection
    # in float, as the C (ceil(0.3f * 50) is 16; in double it's 15)
    saved = min(int(math.ceil(np.float32(protection) * np.float32(damage))), inventory[index])
    if not saved:
        return 0
    inventory[index] -= saved
    spawn_damage(game, sparks, point, normal)
    return saved


def _get_angry(game: "Game", target: Edict, enemy: Edict) -> None:
    # the player it was after is kept for later
    if target.enemy and target.enemy.client:
        target.oldenemy = target.enemy
    target.enemy = enemy
    if not target.monsterinfo.aiflags & AI_DUCKED:
        ai.found_target(game, target)


def react_to_damage(game: "Game", target: Edict, attacker: Edict) -> None:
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
    if info.aiflags & AI_GOOD_GUY and (
            attacker.client or attacker.monsterinfo.aiflags & AI_GOOD_GUY):
        return

    if attacker.client:
        info.aiflags &= ~AI_SOUND_TARGET
        # in coop, a monster after one player keeps at them while it can
        # see them
        if target.enemy and target.enemy.client:
            if ai.visible(game, target, target.enemy):
                target.oldenemy = attacker
                return
            target.oldenemy = target.enemy
        target.enemy = attacker
        if not info.aiflags & AI_DUCKED:
            ai.found_target(game, target)
        return

    movement = FL_FLY | FL_SWIM
    if (target.flags & movement == attacker.flags & movement
            and target.classname != attacker.classname
            and attacker.classname not in SPRAYERS):
        _get_angry(game, target, attacker)
    elif attacker.enemy is target:
        _get_angry(game, target, attacker)
    elif attacker.enemy:
        _get_angry(game, target, attacker.enemy)


def _knockback(target: Edict, direction: Any, knockback: float, scale: float) -> None:
    if not knockback:
        return
    mass = float(MIN_MASS) if target.mass < MIN_MASS else float(target.mass)
    push = np.zeros(3, dtype=np.float32)
    vectors.vector_normalize_to(direction, push)
    vectors.vector_scale(push, scale * (knockback / mass), push)
    vectors.vector_add(target.velocity, push, target.velocity)


def _friendly_fire(
        game: "Game", target: Edict, attacker: Edict, damage: int,
        mod: int) -> tuple[int,
                                                                                             int]:
    # with teams in deathmatch, and in coop, teammates aren't hurt (with
    # no friendly fire), or the death is marked friendly fire; but one can
    # always hurt oneself, and the knockback is the same
    dmflags = int(game.dmflags.value)
    teams = game.deathmatch.value and dmflags & (DF_MODELTEAMS | DF_SKINTEAMS)
    if target is not attacker and (teams or game.coop.value):
        if commands.on_same_team(game, target, attacker):
            if dmflags & DF_NO_FRIENDLY_FIRE:
                return 0, mod
            return damage, mod | MOD_FRIENDLY_FIRE
    return damage, mod


def _pain(game: "Game", target: Edict, attacker: Edict, knockback: int, take: int) -> None:
    client = target.client
    if target.svflags & SVF_MONSTER:
        react_to_damage(game, target, attacker)
        if not target.monsterinfo.aiflags & AI_DUCKED and take:
            target.pain(game, target, attacker, knockback, take)
            # nightmare mode monsters don't go into pain frames often
            if game.skill.value == SKILL_HARDPLUS:
                target.pain_debounce_time = game.level.time + 5
    elif client:
        if not target.flags & FL_GODMODE and take:
            target.pain(game, target, attacker, knockback, take)
    elif take and target.pain:
        target.pain(game, target, attacker, knockback, take)


def deal_damage(game: "Game", target: Edict, inflictor: Edict, attacker: Edict, direction: Any,
                point: Any,
                normal: Any, damage: int, knockback: int, dflags: int, mod: int) -> None:
    """Hurt an entity: the knockback, then god mode, invulnerability, power
    armor and armor save what they can; what's left is taken from its health,
    and it dies or feels pain. A player's view is kicked by it at the end of
    the frame."""
    if not target or not inflictor or not attacker or not target.takedamage:
        return
    damage, mod = _friendly_fire(game, target, attacker, damage, mod)
    game.means_of_death = mod
    level = game.level
    client = target.client

    # easy mode takes half damage
    if game.skill.value == SKILL_EASY and game.deathmatch.value == 0 and client:
        damage = int(damage * 0.5) or 1
    sparks = TempEvent.BULLET_SPARKS if dflags & DAMAGE_BULLET else TempEvent.SPARKS
    # a surprised monster takes double
    if (not dflags & DAMAGE_RADIUS and target.svflags & SVF_MONSTER and attacker.client
            and not target.enemy and target.health > 0):
        damage *= 2

    if target.flags & FL_NO_KNOCKBACK:
        knockback = 0
    if not dflags & DAMAGE_NO_KNOCKBACK and target.movetype not in NO_KNOCKBACK_MOVES:
        scale = ROCKET_JUMP_SCALE if client and attacker is target else KNOCKBACK_SCALE
        _knockback(target, direction, knockback, scale)

    take = damage
    saved = 0
    protected = not dflags & DAMAGE_NO_PROTECTION
    if target.flags & FL_GODMODE and protected:
        take = 0
        saved = damage
        spawn_damage(game, sparks, point, normal)
    if client and client.invincible_framenum > level.framenum and protected:
        if target.pain_debounce_time < level.time:
            game.gi.sound(target, CHAN_ITEM,
                          game.gi.soundindex("items/protect4.wav"),
                          1, ATTN_NORM, 0)
            target.pain_debounce_time = level.time + 2
        take = 0
        saved = damage

    power_saved = _power_armor_saves(game, target, point, normal, take, dflags)
    take -= power_saved
    armor_saved = _armor_saves(game, target, point, normal, take, sparks, dflags)
    take -= armor_saved
    # god mode's and the invulnerability's savings show as armor's
    armor_saved += saved

    if take:
        living = target.svflags & SVF_MONSTER or client
        spawn_damage(game, TempEvent.BLOOD if living else sparks, point, normal)
        target.health = target.health - take
        if target.health <= 0:
            if living:
                target.flags |= FL_NO_KNOCKBACK
            killed(game, target, inflictor, attacker, take, point)
            return

    _pain(game, target, attacker, knockback, take)

    # the frame's damage to a player: screen blends and view kicks
    if client:
        client.damage_parmor += power_saved
        client.damage_armor += armor_saved
        client.damage_blood += take
        client.damage_knockback += knockback
        vectors.vector_copy(point, client.damage_from)


def deal_radius_damage(game: "Game", inflictor: Edict, attacker: Edict | None, damage: float,
                       ignore: Edict | None, radius: float, mod: int) -> None:
    """An explosion: everything within the radius that it can reach is hurt,
    less with distance from its centre; the attacker half as much."""
    if not inflictor or not attacker:
        return
    centre = np.zeros(3, dtype=np.float32)
    direction = np.zeros(3, dtype=np.float32)
    origin = inflictor.s.origin
    ent = None
    while (ent := utils.find_radius(game, ent, origin, radius)) is not None:
        if ent is ignore or not ent.takedamage:
            continue
        vectors.vector_add(ent.mins, ent.maxs, centre)
        vectors.vector_ma(ent.s.origin, 0.5, centre, centre)
        vectors.vector_subtract(origin, centre, centre)
        points = damage - 0.5 * vectors.vector_length(centre)
        if ent is attacker:
            points = points * 0.5
        if points > 0 and can_damage(game, ent, inflictor):
            vectors.vector_subtract(ent.s.origin, origin, direction)
            deal_damage(game, ent, inflictor, attacker, direction, origin, ORIGIN, int(points),
                        int(points), DAMAGE_RADIUS, mod)
