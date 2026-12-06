"""The weapons' shots (Yamagi's g_weapon.c), for the players and the
monsters: melee hits, bullets and pellets, blaster bolts, grenades, rockets,
the railgun and the BFG.

The missiles' touches and thinks keep their C names: the save games name
them.

The vectors keep the port's types (lists, float32 arrays): where a shot
goes depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat, gibs, utils
from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.damage import (
    DAMAGE_BULLET,
    DAMAGE_ENERGY,
    DAMAGE_NO_KNOCKBACK,
    DAMAGE_RADIUS,
    MOD_BFG_BLAST,
    MOD_BFG_EFFECT,
    MOD_BFG_LASER,
    MOD_BLASTER,
    MOD_G_SPLASH,
    MOD_GRENADE,
    MOD_HANDGRENADE,
    MOD_HELD_GRENADE,
    MOD_HG_SPLASH,
    MOD_HIT,
    MOD_HYPERBLASTER,
    MOD_R_SPLASH,
    MOD_RAILGUN,
    MOD_ROCKET,
)
from quake2.game.edict import (
    FL_IMMUNE_LASER,
    MOVETYPE_BOUNCE,
    MOVETYPE_FLYMISSILE,
    SOLID_BBOX,
    SOLID_NOT,
    SVF_DEADMONSTER,
    SVF_MONSTER,
    Edict,
)
from quake2.game.monsters import ai
from quake2.game.monsters.info import PNOISE_IMPACT
from quake2.game.player import weapon as p_weapon
from quake2.game.random_numbers import crandom, random
from quake2.game.state import FRAMETIME, SKILL_EASY
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.contents import (
    CONTENTS_DEADMONSTER,
    CONTENTS_LAVA,
    CONTENTS_MONSTER,
    CONTENTS_SLIME,
    CONTENTS_SOLID,
    CONTENTS_WATER,
    MASK_SHOT,
    MASK_WATER,
    SURF_FLOWING,
    SURF_SKY,
    SURF_TRANS33,
    SURF_TRANS66,
    SURF_WARP,
)
from quake2.shared.effects import (
    EF_ANIM_ALLFAST,
    EF_BFG,
    EF_GRENADE,
    EF_ROCKET,
    RF_NOSHADOW,
    SPLASH_BLUE_WATER,
    SPLASH_BROWN_WATER,
    SPLASH_LAVA,
    SPLASH_SLIME,
    SPLASH_UNKNOWN,
    TempEvent,
)
from quake2.shared.game_api import ATTN_NORM, CHAN_VOICE, CHAN_WEAPON, Multicast
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game

HYPERBLASTER_BOLT = 1  # a bolt's spawnflag
HAND_GRENADE = 1  # a grenade's spawnflags
HELD_GRENADE = 2
SHOT_RANGE = 8192
BFG_LASER_RANGE = 256
NO_DEBRIS_SURFACES = (SURF_WARP | SURF_TRANS33 | SURF_TRANS66
                      | SURF_FLOWING)
SPLASH_COLOURS = ((CONTENTS_SLIME, SPLASH_SLIME),
                  (CONTENTS_LAVA, SPLASH_LAVA))


def _write_temp_entity(game: "Game", event: int, *writes: tuple[str, Any]) -> None:
    gi = game.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(event)
    for kind, value in writes:
        getattr(gi, kind)(value)


def _impact_noise(game: "Game", owner: Edict, origin: Any) -> None:
    # the monsters hear where a player's shot lands
    if owner and owner.client:
        p_weapon.player_noise(game, owner, origin, PNOISE_IMPACT)


def check_dodge(game: "Game", self: Edict, start: Any, direction: Any, speed: float) -> None:
    """A monster the player shoots at may dodge (in easy, a quarter of the
    time): it's told how long the shot will take."""
    if not self:
        return
    if game.skill.value == SKILL_EASY and random(game) > 0.25:
        return
    end = [0, 0, 0]
    vectors.vector_ma(start, SHOT_RANGE, direction, end)
    tr = game.gi.trace(start, None, None, end, self, MASK_SHOT)
    target = tr.ent
    if (target and target.svflags & SVF_MONSTER and target.health > 0
            and target.monsterinfo.dodge and ai.infront(target, self)):
        to_target = [0, 0, 0]
        vectors.vector_subtract(tr.endpos, start, to_target)
        eta = (vectors.vector_length(to_target) - target.maxs[0]) / speed
        target.monsterinfo.dodge(game, target, self, eta)


def fire_hit(game: "Game", self: Edict, aim: Any, damage: int, kick: int) -> bool:
    """A melee hit (a punch, a slash) at the enemy, if it's in reach: aim is
    the reach, how far right and how far up."""
    if not self:
        return False
    enemy = self.enemy
    forward = [0, 0, 0]
    right = [0, 0, 0]
    up = [0, 0, 0]
    point = [0, 0, 0]
    direction = [0, 0, 0]
    vectors.vector_subtract(enemy.s.origin, self.s.origin, direction)
    reach = vectors.vector_length(direction)
    if reach > aim[0]:
        return False
    if self.mins[0] < aim[1] < self.maxs[0]:
        # straight on: as far as the edge of its box
        reach -= enemy.maxs[0]
    else:
        # from the side: out to the edge of its box
        aim[1] = enemy.mins[0] if aim[1] < 0 else enemy.maxs[0]
    vectors.vector_ma(self.s.origin, reach, direction, point)
    tr = game.gi.trace(self.s.origin, None, None, point, self, MASK_SHOT)
    if tr.fraction < 1:
        if not tr.ent.takedamage:
            return False
        # a player or monster in the way: the enemy is hit instead
        if tr.ent.svflags & SVF_MONSTER or tr.ent.client:
            tr.ent = enemy

    vectors.angle_vectors(self.s.angles, forward, right, up)
    vectors.vector_ma(self.s.origin, reach, forward, point)
    vectors.vector_ma(point, aim[1], right, point)
    vectors.vector_ma(point, aim[2], up, point)
    vectors.vector_subtract(point, enemy.s.origin, direction)
    combat.deal_damage(game, tr.ent, self, self, direction, point, ORIGIN, damage, kick // 2,
                         DAMAGE_NO_KNOCKBACK, MOD_HIT)
    if not tr.ent.svflags & SVF_MONSTER and not tr.ent.client:
        return False

    # the hit's own knockback, from the point toward the enemy's centre
    push = [0, 0, 0]
    vectors.vector_ma(enemy.absmin, 0.5, enemy.size, push)
    vectors.vector_subtract(push, point, push)
    vectors.vector_normalize(push)
    vectors.vector_ma(enemy.velocity, kick, push, enemy.velocity)
    if enemy.velocity[2] > 0:
        enemy.groundentity = None
    return True


def _splash_colour(tr: Any) -> int:
    if tr.contents & CONTENTS_WATER:
        if tr.surface.name == "*brwater":
            return SPLASH_BROWN_WATER
        return SPLASH_BLUE_WATER
    for contents, colour in SPLASH_COLOURS:
        if tr.contents & contents:
            return colour
    return SPLASH_UNKNOWN


def _spread_end(game: "Game", start: Any, forward: Any, right: Any, up: Any, hspread: float,
                vspread: float, end: Any) -> None:
    r = crandom(game) * hspread
    u = crandom(game) * vspread
    vectors.vector_ma(start, SHOT_RANGE, forward, end)
    vectors.vector_ma(end, r, right, end)
    vectors.vector_ma(end, u, up, end)


def _bubble_trail(game: "Game", tr: Any, water_start: Any, direction: Any) -> None:
    # from where it went in to where it stopped (or left the water)
    pos = [0, 0, 0]
    vectors.vector_subtract(tr.endpos, water_start, direction)
    vectors.vector_normalize(direction)
    vectors.vector_ma(tr.endpos, -2, direction, pos)
    if game.gi.pointcontents(pos) & MASK_WATER:
        vectors.vector_copy(pos, tr.endpos)
    else:
        tr = game.gi.trace(pos, None, None, water_start, tr.ent, MASK_WATER)
    vectors.vector_add(water_start, tr.endpos, pos)
    vectors.vector_scale(pos, 0.5, pos)
    _write_temp_entity(game, TempEvent.BUBBLETRAIL, ("write_position", water_start),
                       ("write_position", tr.endpos))
    game.gi.multicast(pos, Multicast.PVS)


def fire_lead(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, kick: int,
              te_impact: int,
              hspread: float, vspread: float, mod: int) -> None:
    """A bullet or pellet: spread about the aim; into water it splashes,
    turns (spread twice as far) and leaves a trail of bubbles."""
    if not self:
        return
    gi = game.gi
    direction = [0, 0, 0]
    forward = [0, 0, 0]
    right = [0, 0, 0]
    up = [0, 0, 0]
    end = [0, 0, 0]
    water_start = [0, 0, 0]
    water = False
    content_mask = MASK_SHOT | MASK_WATER

    # a muzzle in a wall: the shot hits the wall
    tr = gi.trace(self.s.origin, None, None, start, self, MASK_SHOT)
    if not tr.fraction < 1.0:
        direction[:] = utils.vector_to_angles(aimdir)
        vectors.angle_vectors(direction, forward, right, up)
        _spread_end(game, start, forward, right, up, hspread, vspread, end)
        if gi.pointcontents(start) & MASK_WATER:
            water = True
            vectors.vector_copy(start, water_start)
            content_mask &= ~MASK_WATER
        tr = gi.trace(start, None, None, end, self, content_mask)
        if tr.contents & MASK_WATER:
            water = True
            vectors.vector_copy(tr.endpos, water_start)
            if not vectors.vectors_equal(start, tr.endpos):
                colour = _splash_colour(tr)
                if colour != SPLASH_UNKNOWN:
                    _write_temp_entity(game, TempEvent.SPLASH, ("write_byte", 8),
                                       ("write_position", tr.endpos),
                                       ("write_dir", tr.plane.normal), ("write_byte", colour))
                    gi.multicast(tr.endpos, Multicast.PVS)
                # its course changes in the water
                vectors.vector_subtract(end, start, direction)
                direction[:] = utils.vector_to_angles(direction)
                vectors.angle_vectors(direction, forward, right, up)
                _spread_end(game, water_start, forward, right, up, hspread * 2, vspread * 2, end)
            # on, through the water
            tr = gi.trace(water_start, None, None, end, self, MASK_SHOT)

    # the puff, unless it went into the sky
    if not (tr.surface and tr.surface.flags & SURF_SKY) and tr.fraction < 1.0:
        if tr.ent.takedamage:
            combat.deal_damage(game, tr.ent, self, self, aimdir, tr.endpos, tr.plane.normal,
                               damage,
                                 kick, DAMAGE_BULLET, mod)
        elif tr.surface and tr.surface.name[:3] != "sky":
            _write_temp_entity(game, te_impact, ("write_position", tr.endpos),
                               ("write_dir", tr.plane.normal))
            gi.multicast(tr.endpos, Multicast.PVS)
            if self.client:
                p_weapon.player_noise(game, self, tr.endpos, PNOISE_IMPACT)
    if water:
        _bubble_trail(game, tr, water_start, direction)


def fire_bullet(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, kick: int,
                hspread: float,
                vspread: float, mod: int) -> None:
    """A round of the machinegun or chaingun."""
    if self:
        fire_lead(game, self, start, aimdir, damage, kick, TempEvent.GUNSHOT, hspread, vspread,
                  mod)


def fire_shotgun(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, kick: int,
                 hspread: float,
                 vspread: float, count: int, mod: int) -> None:
    """The pellets of the shotgun or super shotgun."""
    if not self:
        return
    for _ in range(count):
        fire_lead(game, self, start, aimdir, damage, kick, TempEvent.SHOTGUN, hspread, vspread,
                  mod)


def _missile_lost(game: "Game", self: Edict, other: Edict, surf: CollisionSurface | None) -> bool:
    # gone without a hit: nothing touched, or into the sky; or it touched its
    # owner (and goes on)
    if not self or not other:
        utils.free_edict(game, self)
        return True
    if other is self.owner:
        return True
    if surf and surf.flags & SURF_SKY:
        utils.free_edict(game, self)
        return True
    return False


def blaster_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                  surf: CollisionSurface | None) -> None:
    if _missile_lost(game, self, other, surf):
        return
    _impact_noise(game, self.owner, self.s.origin)
    if other.takedamage:
        mod = MOD_HYPERBLASTER if self.spawnflags & HYPERBLASTER_BOLT else MOD_BLASTER
        # fire_blaster touches with no plane when the bolt starts in its
        # target: the C reads plane->normal anyway (rarely, so no crash)
        normal = plane.normal if plane else ORIGIN
        combat.deal_damage(game, other, self, self.owner, self.velocity, self.s.origin, normal,
                             self.dmg, 1, DAMAGE_ENERGY, mod)
    else:
        _write_temp_entity(game, TempEvent.BLASTER, ("write_position", self.s.origin),
                           ("write_dir", plane.normal if plane else ORIGIN))
        game.gi.multicast(self.s.origin, Multicast.PVS)
    utils.free_edict(game, self)


def _missile(game: "Game", start: Any, direction: Any, speed: float, owner: Edict,
             model: str) -> Edict:
    missile = utils.spawn(game)
    vectors.vector_copy(start, missile.s.origin)
    missile.s.angles[:] = utils.vector_to_angles(direction)
    vectors.vector_scale(direction, speed, missile.velocity)
    missile.movetype = MOVETYPE_FLYMISSILE
    missile.clipmask = MASK_SHOT
    missile.solid = SOLID_BBOX
    vectors.vector_clear(missile.mins)
    vectors.vector_clear(missile.maxs)
    missile.s.modelindex = game.gi.modelindex(model)
    missile.owner = owner
    return missile


def fire_blaster(game: "Game", self: Edict, start: Any, direction: Any, damage: int, speed: float,
                 effect: int,
                 hyper: bool) -> None:
    """A bolt of the blaster or hyperblaster (and the monsters' blasters)."""
    if not self:
        return
    vectors.vector_normalize(direction)
    bolt = utils.spawn(game)
    bolt.svflags = SVF_DEADMONSTER
    vectors.vector_copy(start, bolt.s.origin)
    vectors.vector_copy(start, bolt.s.old_origin)
    bolt.s.angles[:] = utils.vector_to_angles(direction)
    vectors.vector_scale(direction, speed, bolt.velocity)
    bolt.movetype = MOVETYPE_FLYMISSILE
    bolt.clipmask = MASK_SHOT
    bolt.solid = SOLID_BBOX
    bolt.s.effects |= effect
    bolt.s.renderfx |= RF_NOSHADOW
    vectors.vector_clear(bolt.mins)
    vectors.vector_clear(bolt.maxs)
    bolt.s.modelindex = game.gi.modelindex("models/objects/laser/tris.md2")
    bolt.s.sound = game.gi.soundindex("misc/lasfly.wav")
    bolt.owner = self
    bolt.touch = blaster_touch
    bolt.nextthink = game.level.time + 2
    bolt.think = utils.free_edict
    bolt.dmg = damage
    bolt.classname = "bolt"
    if hyper:
        bolt.spawnflags = HYPERBLASTER_BOLT
    game.gi.linkentity(bolt)
    if self.client:
        check_dodge(game, self, bolt.s.origin, direction, speed)
    # a muzzle in something: it's hit at once
    tr = game.gi.trace(self.s.origin, None, None, bolt.s.origin, bolt, MASK_SHOT)
    if tr.fraction < 1.0:
        vectors.vector_ma(bolt.s.origin, -10, direction, bolt.s.origin)
        bolt.touch(game, bolt, tr.ent, None, None)


def grenade_explode(game: "Game", ent: Edict) -> None:
    """What it hit takes the full blast, less with its distance from the
    centre; everything round about takes the radius damage."""
    if not ent:
        return
    _impact_noise(game, ent.owner, ent.s.origin)
    if ent.enemy:
        v = [0, 0, 0]
        direction = [0, 0, 0]
        vectors.vector_add(ent.enemy.mins, ent.enemy.maxs, v)
        vectors.vector_ma(ent.enemy.s.origin, 0.5, v, v)
        vectors.vector_subtract(ent.s.origin, v, v)
        points = ent.dmg - 0.5 * vectors.vector_length(v)
        vectors.vector_subtract(ent.enemy.s.origin, ent.s.origin, direction)
        mod = MOD_HANDGRENADE if ent.spawnflags & HAND_GRENADE else MOD_GRENADE
        combat.deal_damage(game, ent.enemy, ent, ent.owner, direction, ent.s.origin, ORIGIN,
                             int(points), int(points), DAMAGE_RADIUS, mod)
    if ent.spawnflags & HELD_GRENADE:
        mod = MOD_HELD_GRENADE
    elif ent.spawnflags & HAND_GRENADE:
        mod = MOD_HG_SPLASH
    else:
        mod = MOD_G_SPLASH
    combat.deal_radius_damage(game, ent, ent.owner, ent.dmg, ent.enemy, ent.dmg_radius, mod)

    origin = [0, 0, 0]
    vectors.vector_ma(ent.s.origin, -0.02, ent.velocity, origin)
    if ent.waterlevel:
        event = (TempEvent.GRENADE_EXPLOSION_WATER if ent.groundentity
                 else TempEvent.ROCKET_EXPLOSION_WATER)
    else:
        event = TempEvent.GRENADE_EXPLOSION if ent.groundentity else TempEvent.ROCKET_EXPLOSION
    _write_temp_entity(game, event.value, ("write_position", origin))
    game.gi.multicast(ent.s.origin, Multicast.PHS)
    utils.free_edict(game, ent)


def grenade_touch(game: "Game", ent: Edict, other: Edict, plane: Plane | None,
                  surf: CollisionSurface | None) -> None:
    """A grenade bounces off what can't be hurt, and explodes on what can."""
    if _missile_lost(game, ent, other, surf):
        return
    if not other.takedamage:
        if ent.spawnflags & HAND_GRENADE:
            bounce = "weapons/hgrenb1a.wav" if random(game) > 0.5 else "weapons/hgrenb2a.wav"
        else:
            bounce = "weapons/grenlb1b.wav"
        game.gi.sound(ent, CHAN_VOICE, game.gi.soundindex(bounce), 1,
                      ATTN_NORM, 0)
        return
    ent.enemy = other
    grenade_explode(game, ent)


def _grenade(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, speed: float,
             timer: float,
             damage_radius: float, model: str, classname: str) -> Edict:
    forward = [0, 0, 0]
    right = [0, 0, 0]
    up = [0, 0, 0]
    angles = utils.vector_to_angles(aimdir)
    vectors.angle_vectors(angles, forward, right, up)
    grenade = utils.spawn(game)
    vectors.vector_copy(start, grenade.s.origin)
    # thrown up a little, and spread a little
    vectors.vector_scale(aimdir, speed, grenade.velocity)
    vectors.vector_ma(grenade.velocity, 200 + crandom(game) * 10.0, up, grenade.velocity)
    vectors.vector_ma(grenade.velocity, crandom(game) * 10.0, right, grenade.velocity)
    vectors.vector_set(grenade.avelocity, 300, 300, 300)
    grenade.movetype = MOVETYPE_BOUNCE
    grenade.clipmask = MASK_SHOT
    grenade.solid = SOLID_BBOX
    grenade.s.effects |= EF_GRENADE
    vectors.vector_clear(grenade.mins)
    vectors.vector_clear(grenade.maxs)
    grenade.s.modelindex = game.gi.modelindex(model)
    grenade.owner = self
    grenade.touch = grenade_touch
    grenade.nextthink = game.level.time + timer
    grenade.think = grenade_explode
    grenade.dmg = damage
    grenade.dmg_radius = damage_radius
    grenade.classname = classname
    return grenade


def fire_grenade(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, speed: float,
                 timer: float,
                 damage_radius: float) -> None:
    """A grenade launcher's grenade."""
    if not self:
        return
    grenade = _grenade(game, self, start, aimdir, damage, speed, timer, damage_radius,
                       "models/objects/grenade/tris.md2", "grenade")
    game.gi.linkentity(grenade)


def fire_grenade2(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, speed: float,
                  timer: float,
                  damage_radius: float, held: bool) -> None:
    """A hand grenade: one held too long explodes in the hand."""
    if not self:
        return
    grenade = _grenade(game, self, start, aimdir, damage, speed, timer, damage_radius,
                       "models/objects/grenade2/tris.md2", "hgrenade")
    grenade.spawnflags = HAND_GRENADE | HELD_GRENADE if held else HAND_GRENADE
    grenade.s.sound = game.gi.soundindex("weapons/hgrenc1b.wav")
    if timer <= 0.0:
        grenade_explode(game, grenade)
    else:
        game.gi.sound(self, CHAN_WEAPON,
                      game.gi.soundindex("weapons/hgrent1a.wav"),
                      1, ATTN_NORM, 0)
        game.gi.linkentity(grenade)


def rocket_touch(game: "Game", ent: Edict, other: Edict, plane: Plane | None,
                 surf: CollisionSurface | None) -> None:
    """A rocket hits: its damage to what it hit, debris off the walls (not in
    multiplayer), and its radius damage."""
    origin = np.zeros(3, dtype=np.float32)
    if _missile_lost(game, ent, other, surf):
        return
    _impact_noise(game, ent.owner, ent.s.origin)
    # the explosion a little back from the wall
    vectors.vector_ma(ent.s.origin, -0.02, ent.velocity, origin)
    if other.takedamage:
        normal = plane.normal if plane else ORIGIN
        combat.deal_damage(game, other, ent, ent.owner, ent.velocity, ent.s.origin, normal,
                           ent.dmg,
                             0, 0, MOD_ROCKET)
    elif not game.deathmatch.value and not game.coop.value:
        if surf and not surf.flags & NO_DEBRIS_SURFACES:
            for _ in range(game.random.randk() % 5):
                gibs.throw_debris(game, ent, "models/objects/debris2/tris.md2", 2, ent.s.origin)
    combat.deal_radius_damage(game, ent, ent.owner, ent.radius_dmg, other, ent.dmg_radius,
                                MOD_R_SPLASH)
    event = TempEvent.ROCKET_EXPLOSION_WATER if ent.waterlevel else TempEvent.ROCKET_EXPLOSION
    _write_temp_entity(game, event.value, ("write_position", origin))
    game.gi.multicast(ent.s.origin, Multicast.PHS)
    utils.free_edict(game, ent)


def fire_rocket(game: "Game", self: Edict, start: Any, direction: Any, damage: int, speed: float,
                damage_radius: float, radius_damage: int) -> None:
    if not self:
        return
    rocket = _missile(game, start, direction, speed, self, "models/objects/rocket/tris.md2")
    vectors.vector_copy(direction, rocket.movedir)
    rocket.s.effects |= EF_ROCKET
    rocket.touch = rocket_touch
    rocket.nextthink = game.level.time + 8000 / speed
    rocket.think = utils.free_edict
    rocket.dmg = damage
    rocket.radius_dmg = radius_damage
    rocket.dmg_radius = damage_radius
    rocket.s.sound = game.gi.soundindex("weapons/rockfly.wav")
    rocket.classname = "rocket"
    if self.client:
        check_dodge(game, self, rocket.s.origin, direction, speed)
    game.gi.linkentity(rocket)


def fire_rail(game: "Game", self: Edict, start: Any, aimdir: Any, damage: int, kick: int) -> None:
    """A rail: through every player, monster and gib in its way (Zoid's), and
    through slime and lava (shown twice)."""
    if not self:
        return
    gi = game.gi
    from_ = [0, 0, 0]
    end = [0, 0, 0]
    ignore = self
    water = False
    mask = MASK_SHOT | CONTENTS_SLIME | CONTENTS_LAVA
    vectors.vector_ma(start, SHOT_RANGE, aimdir, end)
    vectors.vector_copy(start, from_)
    while ignore:
        tr = gi.trace(from_, None, None, end, ignore, mask)
        if tr.contents & (CONTENTS_SLIME | CONTENTS_LAVA):
            mask &= ~(CONTENTS_SLIME | CONTENTS_LAVA)
            water = True
        else:
            hit = tr.ent
            if hit.svflags & SVF_MONSTER or hit.client or hit.solid == SOLID_BBOX:
                ignore = hit
            else:
                ignore = None
            if hit is not self and hit.takedamage:
                combat.deal_damage(game, hit, self, self, aimdir, tr.endpos, tr.plane.normal,
                                   damage,
                                     kick, 0, MOD_RAILGUN)
            else:
                ignore = None
        vectors.vector_copy(tr.endpos, from_)

    _write_temp_entity(game, TempEvent.RAILTRAIL, ("write_position", start),
                       ("write_position", tr.endpos))
    gi.multicast(self.s.origin, Multicast.PHS)
    if water:
        _write_temp_entity(game, TempEvent.RAILTRAIL, ("write_position", start),
                           ("write_position", tr.endpos))
        gi.multicast(tr.endpos, Multicast.PHS)
    if self.client:
        p_weapon.player_noise(game, self, tr.endpos, PNOISE_IMPACT)


def bfg_explode(game: "Game", self: Edict) -> None:
    """The BFG's explosion: on its first frame, everything in its radius
    that it and its owner can both reach is hurt (more the nearer); five
    frames, then it's gone."""
    if not self:
        return
    if self.s.frame == 0:
        v = [0, 0, 0]
        ent = None
        while (ent := utils.find_radius(game, ent, self.s.origin, self.dmg_radius)) is not None:
            if not ent.takedamage or ent is self.owner:
                continue
            if not combat.can_damage(game, ent, self) or not combat.can_damage(game, ent,
                                                                               self.owner):
                continue
            vectors.vector_add(ent.mins, ent.maxs, v)
            vectors.vector_ma(ent.s.origin, 0.5, v, v)
            vectors.vector_subtract(self.s.origin, v, v)
            dist = vectors.vector_length(v)
            points = self.radius_dmg * (1.0 - math.sqrt(dist / self.dmg_radius))
            # (the C halves it for the owner, who was passed over)
            _write_temp_entity(game, TempEvent.BFG_EXPLOSION, ("write_position", ent.s.origin))
            game.gi.multicast(ent.s.origin, Multicast.PHS)
            combat.deal_damage(game, ent, self, self.owner, self.velocity, ent.s.origin, ORIGIN,
                               int(points), 0, DAMAGE_ENERGY, MOD_BFG_EFFECT)
    self.nextthink = game.level.time + FRAMETIME
    self.s.frame += 1
    if self.s.frame == 5:
        self.think = utils.free_edict


def bfg_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
              surf: CollisionSurface | None) -> None:
    """The BFG's ball hits: its core damage, then it stops and explodes."""
    if _missile_lost(game, self, other, surf):
        return
    _impact_noise(game, self.owner, self.s.origin)
    gi = game.gi
    # the core (so it can't be fired into a wall at one's feet)
    if other.takedamage:
        normal = plane.normal if plane else ORIGIN
        combat.deal_damage(game, other, self, self.owner, self.velocity, self.s.origin, normal,
                           200,
                             0, 0, MOD_BFG_BLAST)
    combat.deal_radius_damage(game, self, self.owner, 200, other, 100, MOD_BFG_BLAST)
    gi.sound(self, CHAN_VOICE, gi.soundindex("weapons/bfg__x1b.wav"), 1,
             ATTN_NORM, 0)
    self.solid = SOLID_NOT
    self.touch = None
    # back from a wall, so the effect isn't cut off
    if not other.takedamage:
        vectors.vector_normalize(self.velocity)
        vectors.vector_ma(self.s.origin, -40.0, self.velocity, self.s.origin)
    vectors.vector_clear(self.velocity)
    self.s.modelindex = gi.modelindex("sprites/s_bfg3.sp2")
    self.s.frame = 0
    self.s.sound = 0
    self.s.effects &= ~EF_ANIM_ALLFAST
    self.think = bfg_explode
    self.nextthink = game.level.time + FRAMETIME
    self.enemy = other
    gi.linkentity(self)
    _write_temp_entity(game, TempEvent.BFG_BIGEXPLOSION, ("write_position", self.s.origin))
    gi.multicast(self.s.origin, Multicast.PVS)


def _bfg_laser(game: "Game", self: Edict, target: Edict, damage: int) -> None:
    # a laser at a player, monster or barrel: through those, hurting each
    # (not its owner, nor what's immune), to the first other thing
    gi = game.gi
    point = [0, 0, 0]
    direction = [0, 0, 0]
    start = [0, 0, 0]
    end = [0, 0, 0]
    vectors.vector_ma(target.absmin, 0.5, target.size, point)
    vectors.vector_subtract(point, self.s.origin, direction)
    vectors.vector_normalize(direction)
    ignore = self
    vectors.vector_copy(self.s.origin, start)
    vectors.vector_ma(start, 2048, direction, end)
    contents = CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_DEADMONSTER
    while True:
        tr = gi.trace(start, None, None, end, ignore, contents)
        hit = tr.ent
        if not hit:
            break
        if hit.takedamage and not hit.flags & FL_IMMUNE_LASER and hit is not self.owner:
            combat.deal_damage(game, hit, self, self.owner, direction, tr.endpos, ORIGIN, damage,
                                 1, DAMAGE_ENERGY, MOD_BFG_LASER)
        if not hit.svflags & SVF_MONSTER and not hit.client:
            _write_temp_entity(game, TempEvent.LASER_SPARKS, ("write_byte", 4),
                               ("write_position", tr.endpos), ("write_dir", tr.plane.normal),
                               ("write_byte", self.s.skinnum))
            gi.multicast(tr.endpos, Multicast.PVS)
            break
        ignore = hit
        vectors.vector_copy(tr.endpos, start)
    _write_temp_entity(game, TempEvent.BFG_LASER, ("write_position", self.s.origin),
                       ("write_position", tr.endpos))
    gi.multicast(self.s.origin, Multicast.PHS)


def bfg_think(game: "Game", self: Edict) -> None:
    """The flying ball's lasers, each frame, at what's near."""
    if not self:
        return
    damage = 5 if game.deathmatch.value else 10
    ent = None
    while (ent := utils.find_radius(game, ent, self.s.origin, BFG_LASER_RANGE)) is not None:
        if ent is self or ent is self.owner or not ent.takedamage:
            continue
        if not ent.svflags & SVF_MONSTER and not ent.client and ent.classname != "misc_explobox":
            continue
        _bfg_laser(game, self, ent, damage)
    self.nextthink = game.level.time + FRAMETIME


def fire_bfg(game: "Game", self: Edict, start: Any, direction: Any, damage: int, speed: float,
             damage_radius: float) -> None:
    if not self:
        return
    bfg = _missile(game, start, direction, speed, self, "sprites/s_bfg1.sp2")
    vectors.vector_copy(direction, bfg.movedir)
    bfg.s.effects |= EF_BFG | EF_ANIM_ALLFAST
    bfg.touch = bfg_touch
    bfg.radius_dmg = damage
    bfg.dmg_radius = damage_radius
    bfg.classname = "bfg blast"
    bfg.s.sound = game.gi.soundindex("weapons/bfg__l1a.wav")
    bfg.think = bfg_think
    bfg.nextthink = game.level.time + FRAMETIME
    bfg.teammaster = bfg
    bfg.teamchain = None
    if self.client:
        check_dodge(game, self, bfg.s.origin, direction, speed)
    game.gi.linkentity(bfg)
