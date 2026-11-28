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
from typing import Any

import numpy as np

from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_ai, g_combat, g_main, g_misc, g_utils
from game.header import local
from game.header.game import SOLID_BBOX, SOLID_NOT, SVF_DEADMONSTER, SVF_MONSTER
from game.header.local import svc_temp_entity
from game.player import weapon as p_weapon

MULTICAST_PVS = shared.multicast_t.MULTICAST_PVS.value
MULTICAST_PHS = shared.multicast_t.MULTICAST_PHS.value
TE = shared.temp_event_t

HYPERBLASTER_BOLT = 1  # a bolt's spawnflag
HAND_GRENADE = 1  # a grenade's spawnflags
HELD_GRENADE = 2
SHOT_RANGE = 8192
BFG_LASER_RANGE = 256
NO_DEBRIS_SURFACES = (shared.SURF_WARP | shared.SURF_TRANS33 | shared.SURF_TRANS66
                      | shared.SURF_FLOWING)
SPLASH_COLOURS = ((shared.CONTENTS_SLIME, shared.SPLASH_SLIME),
                  (shared.CONTENTS_LAVA, shared.SPLASH_LAVA))


def _write_temp_entity(event: int, *writes: tuple[str, Any]) -> None:
    gi = g_main.gi
    gi.WriteByte(svc_temp_entity)
    gi.WriteByte(event)
    for kind, value in writes:
        getattr(gi, kind)(value)


def _impact_noise(owner: Any, origin: Any) -> None:
    # the monsters hear where a player's shot lands
    if owner and owner.client:
        p_weapon.player_noise(owner, origin, local.PNOISE_IMPACT)


def check_dodge(self: Any, start: Any, direction: Any, speed: float) -> None:
    """A monster the player shoots at may dodge (in easy, a quarter of the
    time): it's told how long the shot will take."""
    if not self:
        return
    if g_main.skill.value == local.SKILL_EASY and local.random() > 0.25:
        return
    end = [0, 0, 0]
    shared_c.VectorMA(start, SHOT_RANGE, direction, end)
    tr = g_main.gi.trace(start, None, None, end, self, shared.MASK_SHOT)
    target = tr.ent
    if (target and target.svflags & SVF_MONSTER and target.health > 0
            and target.monsterinfo.dodge and g_ai.infront(target, self)):
        to_target = [0, 0, 0]
        shared.VectorSubtract(tr.endpos, start, to_target)
        eta = (shared_c.VectorLength(to_target) - target.maxs[0]) / speed
        target.monsterinfo.dodge(target, self, eta)


def fire_hit(self: Any, aim: Any, damage: int, kick: int) -> bool:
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
    shared.VectorSubtract(enemy.s.origin, self.s.origin, direction)
    reach = shared_c.VectorLength(direction)
    if reach > aim[0]:
        return False
    if self.mins[0] < aim[1] < self.maxs[0]:
        # straight on: as far as the edge of its box
        reach -= enemy.maxs[0]
    else:
        # from the side: out to the edge of its box
        aim[1] = enemy.mins[0] if aim[1] < 0 else enemy.maxs[0]
    shared_c.VectorMA(self.s.origin, reach, direction, point)
    tr = g_main.gi.trace(self.s.origin, None, None, point, self, shared.MASK_SHOT)
    if tr.fraction < 1:
        if not tr.ent.takedamage:
            return False
        # a player or monster in the way: the enemy is hit instead
        if tr.ent.svflags & SVF_MONSTER or tr.ent.client:
            tr.ent = enemy

    shared_c.AngleVectors(self.s.angles, forward, right, up)
    shared_c.VectorMA(self.s.origin, reach, forward, point)
    shared_c.VectorMA(point, aim[1], right, point)
    shared_c.VectorMA(point, aim[2], up, point)
    shared.VectorSubtract(point, enemy.s.origin, direction)
    g_combat.deal_damage(tr.ent, self, self, direction, point, vec3_origin, damage, kick // 2,
                         local.DAMAGE_NO_KNOCKBACK, local.MOD_HIT)
    if not tr.ent.svflags & SVF_MONSTER and not tr.ent.client:
        return False

    # the hit's own knockback, from the point toward the enemy's centre
    push = [0, 0, 0]
    shared_c.VectorMA(enemy.absmin, 0.5, enemy.size, push)
    shared.VectorSubtract(push, point, push)
    shared_c.VectorNormalize(push)
    shared_c.VectorMA(enemy.velocity, kick, push, enemy.velocity)
    if enemy.velocity[2] > 0:
        enemy.groundentity = None
    return True


def _splash_colour(tr: Any) -> int:
    if tr.contents & shared.CONTENTS_WATER:
        if tr.surface.name == "*brwater":
            return shared.SPLASH_BROWN_WATER
        return shared.SPLASH_BLUE_WATER
    for contents, colour in SPLASH_COLOURS:
        if tr.contents & contents:
            return colour
    return shared.SPLASH_UNKNOWN


def _spread_end(start: Any, forward: Any, right: Any, up: Any, hspread: float,
                vspread: float, end: Any) -> None:
    r = local.crandom() * hspread
    u = local.crandom() * vspread
    shared_c.VectorMA(start, SHOT_RANGE, forward, end)
    shared_c.VectorMA(end, r, right, end)
    shared_c.VectorMA(end, u, up, end)


def _bubble_trail(tr: Any, water_start: Any, direction: Any) -> None:
    # from where it went in to where it stopped (or left the water)
    pos = [0, 0, 0]
    shared.VectorSubtract(tr.endpos, water_start, direction)
    shared_c.VectorNormalize(direction)
    shared_c.VectorMA(tr.endpos, -2, direction, pos)
    if g_main.gi.pointcontents(pos) & shared.MASK_WATER:
        shared.VectorCopy(pos, tr.endpos)
    else:
        tr = g_main.gi.trace(pos, None, None, water_start, tr.ent, shared.MASK_WATER)
    shared.VectorAdd(water_start, tr.endpos, pos)
    shared_c.VectorScale(pos, 0.5, pos)
    _write_temp_entity(TE.TE_BUBBLETRAIL.value, ("WritePosition", water_start),
                       ("WritePosition", tr.endpos))
    g_main.gi.multicast(pos, MULTICAST_PVS)


def fire_lead(self: Any, start: Any, aimdir: Any, damage: int, kick: int, te_impact: int,
              hspread: float, vspread: float, mod: int) -> None:
    """A bullet or pellet: spread about the aim; into water it splashes,
    turns (spread twice as far) and leaves a trail of bubbles."""
    if not self:
        return
    gi = g_main.gi
    direction = [0, 0, 0]
    forward = [0, 0, 0]
    right = [0, 0, 0]
    up = [0, 0, 0]
    end = [0, 0, 0]
    water_start = [0, 0, 0]
    water = False
    content_mask = shared.MASK_SHOT | shared.MASK_WATER

    # a muzzle in a wall: the shot hits the wall
    tr = gi.trace(self.s.origin, None, None, start, self, shared.MASK_SHOT)
    if not tr.fraction < 1.0:
        direction[:] = g_utils.vector_to_angles(aimdir)
        shared_c.AngleVectors(direction, forward, right, up)
        _spread_end(start, forward, right, up, hspread, vspread, end)
        if gi.pointcontents(start) & shared.MASK_WATER:
            water = True
            shared.VectorCopy(start, water_start)
            content_mask &= ~shared.MASK_WATER
        tr = gi.trace(start, None, None, end, self, content_mask)
        if tr.contents & shared.MASK_WATER:
            water = True
            shared.VectorCopy(tr.endpos, water_start)
            if not shared_c.VectorCompare(start, tr.endpos):
                colour = _splash_colour(tr)
                if colour != shared.SPLASH_UNKNOWN:
                    _write_temp_entity(TE.TE_SPLASH.value, ("WriteByte", 8),
                                       ("WritePosition", tr.endpos),
                                       ("WriteDir", tr.plane.normal), ("WriteByte", colour))
                    gi.multicast(tr.endpos, MULTICAST_PVS)
                # its course changes in the water
                shared.VectorSubtract(end, start, direction)
                direction[:] = g_utils.vector_to_angles(direction)
                shared_c.AngleVectors(direction, forward, right, up)
                _spread_end(water_start, forward, right, up, hspread * 2, vspread * 2, end)
            # on, through the water
            tr = gi.trace(water_start, None, None, end, self, shared.MASK_SHOT)

    # the puff, unless it went into the sky
    if not (tr.surface and tr.surface.flags & shared.SURF_SKY) and tr.fraction < 1.0:
        if tr.ent.takedamage:
            g_combat.deal_damage(tr.ent, self, self, aimdir, tr.endpos, tr.plane.normal, damage,
                                 kick, local.DAMAGE_BULLET, mod)
        elif tr.surface and tr.surface.name[:3] != "sky":
            _write_temp_entity(te_impact, ("WritePosition", tr.endpos),
                               ("WriteDir", tr.plane.normal))
            gi.multicast(tr.endpos, MULTICAST_PVS)
            if self.client:
                p_weapon.player_noise(self, tr.endpos, local.PNOISE_IMPACT)
    if water:
        _bubble_trail(tr, water_start, direction)


def fire_bullet(self: Any, start: Any, aimdir: Any, damage: int, kick: int, hspread: float,
                vspread: float, mod: int) -> None:
    """A round of the machinegun or chaingun."""
    if self:
        fire_lead(self, start, aimdir, damage, kick, TE.TE_GUNSHOT.value, hspread, vspread, mod)


def fire_shotgun(self: Any, start: Any, aimdir: Any, damage: int, kick: int, hspread: float,
                 vspread: float, count: int, mod: int) -> None:
    """The pellets of the shotgun or super shotgun."""
    if not self:
        return
    for _ in range(count):
        fire_lead(self, start, aimdir, damage, kick, TE.TE_SHOTGUN.value, hspread, vspread, mod)


def _missile_lost(self: Any, other: Any, surf: Any) -> bool:
    # gone without a hit: nothing touched, or into the sky; or it touched its
    # owner (and goes on)
    if not self or not other:
        g_utils.free_edict(self)
        return True
    if other is self.owner:
        return True
    if surf and surf.flags & shared.SURF_SKY:
        g_utils.free_edict(self)
        return True
    return False


def blaster_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if _missile_lost(self, other, surf):
        return
    _impact_noise(self.owner, self.s.origin)
    if other.takedamage:
        mod = local.MOD_HYPERBLASTER if self.spawnflags & HYPERBLASTER_BOLT else local.MOD_BLASTER
        # fire_blaster touches with no plane when the bolt starts in its
        # target: the C reads plane->normal anyway (rarely, so no crash)
        normal = plane.normal if plane else vec3_origin
        g_combat.deal_damage(other, self, self.owner, self.velocity, self.s.origin, normal,
                             self.dmg, 1, local.DAMAGE_ENERGY, mod)
    else:
        _write_temp_entity(TE.TE_BLASTER.value, ("WritePosition", self.s.origin),
                           ("WriteDir", plane.normal if plane else vec3_origin))
        g_main.gi.multicast(self.s.origin, MULTICAST_PVS)
    g_utils.free_edict(self)


def _missile(start: Any, direction: Any, speed: float, owner: Any, model: str) -> Any:
    missile = g_utils.spawn()
    shared.VectorCopy(start, missile.s.origin)
    missile.s.angles[:] = g_utils.vector_to_angles(direction)
    shared_c.VectorScale(direction, speed, missile.velocity)
    missile.movetype = local.MOVETYPE_FLYMISSILE
    missile.clipmask = shared.MASK_SHOT
    missile.solid = SOLID_BBOX
    shared.VectorClear(missile.mins)
    shared.VectorClear(missile.maxs)
    missile.s.modelindex = g_main.gi.modelindex(model)
    missile.owner = owner
    return missile


def fire_blaster(self: Any, start: Any, direction: Any, damage: int, speed: float, effect: int,
                 hyper: bool) -> None:
    """A bolt of the blaster or hyperblaster (and the monsters' blasters)."""
    if not self:
        return
    shared_c.VectorNormalize(direction)
    bolt = g_utils.spawn()
    bolt.svflags = SVF_DEADMONSTER
    shared.VectorCopy(start, bolt.s.origin)
    shared.VectorCopy(start, bolt.s.old_origin)
    bolt.s.angles[:] = g_utils.vector_to_angles(direction)
    shared_c.VectorScale(direction, speed, bolt.velocity)
    bolt.movetype = local.MOVETYPE_FLYMISSILE
    bolt.clipmask = shared.MASK_SHOT
    bolt.solid = SOLID_BBOX
    bolt.s.effects |= effect
    bolt.s.renderfx |= shared.RF_NOSHADOW
    shared.VectorClear(bolt.mins)
    shared.VectorClear(bolt.maxs)
    bolt.s.modelindex = g_main.gi.modelindex("models/objects/laser/tris.md2")
    bolt.s.sound = g_main.gi.soundindex("misc/lasfly.wav")
    bolt.owner = self
    bolt.touch = blaster_touch
    bolt.nextthink = g_main.level.time + 2
    bolt.think = g_utils.free_edict
    bolt.dmg = damage
    bolt.classname = "bolt"
    if hyper:
        bolt.spawnflags = HYPERBLASTER_BOLT
    g_main.gi.linkentity(bolt)
    if self.client:
        check_dodge(self, bolt.s.origin, direction, speed)
    # a muzzle in something: it's hit at once
    tr = g_main.gi.trace(self.s.origin, None, None, bolt.s.origin, bolt, shared.MASK_SHOT)
    if tr.fraction < 1.0:
        shared_c.VectorMA(bolt.s.origin, -10, direction, bolt.s.origin)
        bolt.touch(bolt, tr.ent, None, None)


def Grenade_Explode(ent: Any) -> None:  # noqa: N802
    """What it hit takes the full blast, less with its distance from the
    centre; everything round about takes the radius damage."""
    if not ent:
        return
    _impact_noise(ent.owner, ent.s.origin)
    if ent.enemy:
        v = [0, 0, 0]
        direction = [0, 0, 0]
        shared.VectorAdd(ent.enemy.mins, ent.enemy.maxs, v)
        shared_c.VectorMA(ent.enemy.s.origin, 0.5, v, v)
        shared.VectorSubtract(ent.s.origin, v, v)
        points = ent.dmg - 0.5 * shared_c.VectorLength(v)
        shared.VectorSubtract(ent.enemy.s.origin, ent.s.origin, direction)
        mod = local.MOD_HANDGRENADE if ent.spawnflags & HAND_GRENADE else local.MOD_GRENADE
        g_combat.deal_damage(ent.enemy, ent, ent.owner, direction, ent.s.origin, vec3_origin,
                             int(points), int(points), local.DAMAGE_RADIUS, mod)
    if ent.spawnflags & HELD_GRENADE:
        mod = local.MOD_HELD_GRENADE
    elif ent.spawnflags & HAND_GRENADE:
        mod = local.MOD_HG_SPLASH
    else:
        mod = local.MOD_G_SPLASH
    g_combat.deal_radius_damage(ent, ent.owner, ent.dmg, ent.enemy, ent.dmg_radius, mod)

    origin = [0, 0, 0]
    shared_c.VectorMA(ent.s.origin, -0.02, ent.velocity, origin)
    if ent.waterlevel:
        event = (TE.TE_GRENADE_EXPLOSION_WATER if ent.groundentity
                 else TE.TE_ROCKET_EXPLOSION_WATER)
    else:
        event = TE.TE_GRENADE_EXPLOSION if ent.groundentity else TE.TE_ROCKET_EXPLOSION
    _write_temp_entity(event.value, ("WritePosition", origin))
    g_main.gi.multicast(ent.s.origin, MULTICAST_PHS)
    g_utils.free_edict(ent)


def Grenade_Touch(ent: Any, other: Any, plane: Any, surf: Any) -> None:  # noqa: N802
    """A grenade bounces off what can't be hurt, and explodes on what can."""
    if _missile_lost(ent, other, surf):
        return
    if not other.takedamage:
        if ent.spawnflags & HAND_GRENADE:
            bounce = "weapons/hgrenb1a.wav" if local.random() > 0.5 else "weapons/hgrenb2a.wav"
        else:
            bounce = "weapons/grenlb1b.wav"
        g_main.gi.sound(ent, shared.CHAN_VOICE, g_main.gi.soundindex(bounce), 1,
                        shared.ATTN_NORM, 0)
        return
    ent.enemy = other
    Grenade_Explode(ent)


def _grenade(self: Any, start: Any, aimdir: Any, damage: int, speed: float, timer: float,
             damage_radius: float, model: str, classname: str) -> Any:
    forward = [0, 0, 0]
    right = [0, 0, 0]
    up = [0, 0, 0]
    angles = g_utils.vector_to_angles(aimdir)
    shared_c.AngleVectors(angles, forward, right, up)
    grenade = g_utils.spawn()
    shared.VectorCopy(start, grenade.s.origin)
    # thrown up a little, and spread a little
    shared_c.VectorScale(aimdir, speed, grenade.velocity)
    shared_c.VectorMA(grenade.velocity, 200 + local.crandom() * 10.0, up, grenade.velocity)
    shared_c.VectorMA(grenade.velocity, local.crandom() * 10.0, right, grenade.velocity)
    shared.VectorSet(grenade.avelocity, 300, 300, 300)
    grenade.movetype = local.MOVETYPE_BOUNCE
    grenade.clipmask = shared.MASK_SHOT
    grenade.solid = SOLID_BBOX
    grenade.s.effects |= shared.EF_GRENADE
    shared.VectorClear(grenade.mins)
    shared.VectorClear(grenade.maxs)
    grenade.s.modelindex = g_main.gi.modelindex(model)
    grenade.owner = self
    grenade.touch = Grenade_Touch
    grenade.nextthink = g_main.level.time + timer
    grenade.think = Grenade_Explode
    grenade.dmg = damage
    grenade.dmg_radius = damage_radius
    grenade.classname = classname
    return grenade


def fire_grenade(self: Any, start: Any, aimdir: Any, damage: int, speed: float, timer: float,
                 damage_radius: float) -> None:
    """A grenade launcher's grenade."""
    if not self:
        return
    grenade = _grenade(self, start, aimdir, damage, speed, timer, damage_radius,
                       "models/objects/grenade/tris.md2", "grenade")
    g_main.gi.linkentity(grenade)


def fire_grenade2(self: Any, start: Any, aimdir: Any, damage: int, speed: float, timer: float,
                  damage_radius: float, held: bool) -> None:
    """A hand grenade: one held too long explodes in the hand."""
    if not self:
        return
    grenade = _grenade(self, start, aimdir, damage, speed, timer, damage_radius,
                       "models/objects/grenade2/tris.md2", "hgrenade")
    grenade.spawnflags = HAND_GRENADE | HELD_GRENADE if held else HAND_GRENADE
    grenade.s.sound = g_main.gi.soundindex("weapons/hgrenc1b.wav")
    if timer <= 0.0:
        Grenade_Explode(grenade)
    else:
        g_main.gi.sound(self, shared.CHAN_WEAPON, g_main.gi.soundindex("weapons/hgrent1a.wav"),
                        1, shared.ATTN_NORM, 0)
        g_main.gi.linkentity(grenade)


def rocket_touch(ent: Any, other: Any, plane: Any, surf: Any) -> None:
    """A rocket hits: its damage to what it hit, debris off the walls (not in
    multiplayer), and its radius damage."""
    origin = np.zeros(3, dtype=np.float32)
    if _missile_lost(ent, other, surf):
        return
    _impact_noise(ent.owner, ent.s.origin)
    # the explosion a little back from the wall
    shared_c.VectorMA(ent.s.origin, -0.02, ent.velocity, origin)
    if other.takedamage:
        normal = plane.normal if plane else vec3_origin
        g_combat.deal_damage(other, ent, ent.owner, ent.velocity, ent.s.origin, normal, ent.dmg,
                             0, 0, local.MOD_ROCKET)
    elif not g_main.deathmatch.value and not g_main.coop.value:
        if surf and not surf.flags & NO_DEBRIS_SURFACES:
            for _ in range(rand.randk() % 5):
                g_misc.throw_debris(ent, "models/objects/debris2/tris.md2", 2, ent.s.origin)
    g_combat.deal_radius_damage(ent, ent.owner, ent.radius_dmg, other, ent.dmg_radius,
                                local.MOD_R_SPLASH)
    event = TE.TE_ROCKET_EXPLOSION_WATER if ent.waterlevel else TE.TE_ROCKET_EXPLOSION
    _write_temp_entity(event.value, ("WritePosition", origin))
    g_main.gi.multicast(ent.s.origin, MULTICAST_PHS)
    g_utils.free_edict(ent)


def fire_rocket(self: Any, start: Any, direction: Any, damage: int, speed: float,
                damage_radius: float, radius_damage: int) -> None:
    if not self:
        return
    rocket = _missile(start, direction, speed, self, "models/objects/rocket/tris.md2")
    shared.VectorCopy(direction, rocket.movedir)
    rocket.s.effects |= shared.EF_ROCKET
    rocket.touch = rocket_touch
    rocket.nextthink = g_main.level.time + 8000 / speed
    rocket.think = g_utils.free_edict
    rocket.dmg = damage
    rocket.radius_dmg = radius_damage
    rocket.dmg_radius = damage_radius
    rocket.s.sound = g_main.gi.soundindex("weapons/rockfly.wav")
    rocket.classname = "rocket"
    if self.client:
        check_dodge(self, rocket.s.origin, direction, speed)
    g_main.gi.linkentity(rocket)


def fire_rail(self: Any, start: Any, aimdir: Any, damage: int, kick: int) -> None:
    """A rail: through every player, monster and gib in its way (Zoid's), and
    through slime and lava (shown twice)."""
    if not self:
        return
    gi = g_main.gi
    from_ = [0, 0, 0]
    end = [0, 0, 0]
    ignore = self
    water = False
    mask = shared.MASK_SHOT | shared.CONTENTS_SLIME | shared.CONTENTS_LAVA
    shared_c.VectorMA(start, SHOT_RANGE, aimdir, end)
    shared.VectorCopy(start, from_)
    while ignore:
        tr = gi.trace(from_, None, None, end, ignore, mask)
        if tr.contents & (shared.CONTENTS_SLIME | shared.CONTENTS_LAVA):
            mask &= ~(shared.CONTENTS_SLIME | shared.CONTENTS_LAVA)
            water = True
        else:
            hit = tr.ent
            if hit.svflags & SVF_MONSTER or hit.client or hit.solid == SOLID_BBOX:
                ignore = hit
            else:
                ignore = None
            if hit is not self and hit.takedamage:
                g_combat.deal_damage(hit, self, self, aimdir, tr.endpos, tr.plane.normal, damage,
                                     kick, 0, local.MOD_RAILGUN)
            else:
                ignore = None
        shared.VectorCopy(tr.endpos, from_)

    _write_temp_entity(TE.TE_RAILTRAIL.value, ("WritePosition", start),
                       ("WritePosition", tr.endpos))
    gi.multicast(self.s.origin, MULTICAST_PHS)
    if water:
        _write_temp_entity(TE.TE_RAILTRAIL.value, ("WritePosition", start),
                           ("WritePosition", tr.endpos))
        gi.multicast(tr.endpos, MULTICAST_PHS)
    if self.client:
        p_weapon.player_noise(self, tr.endpos, local.PNOISE_IMPACT)


def bfg_explode(self: Any) -> None:
    """The BFG's explosion: on its first frame, everything in its radius
    that it and its owner can both reach is hurt (more the nearer); five
    frames, then it's gone."""
    if not self:
        return
    if self.s.frame == 0:
        v = [0, 0, 0]
        ent = None
        while (ent := g_utils.find_radius(ent, self.s.origin, self.dmg_radius)) is not None:
            if not ent.takedamage or ent is self.owner:
                continue
            if not g_combat.can_damage(ent, self) or not g_combat.can_damage(ent, self.owner):
                continue
            shared.VectorAdd(ent.mins, ent.maxs, v)
            shared_c.VectorMA(ent.s.origin, 0.5, v, v)
            shared.VectorSubtract(self.s.origin, v, v)
            dist = shared_c.VectorLength(v)
            points = self.radius_dmg * (1.0 - math.sqrt(dist / self.dmg_radius))
            # (the C halves it for the owner, who was passed over)
            _write_temp_entity(TE.TE_BFG_EXPLOSION.value, ("WritePosition", ent.s.origin))
            g_main.gi.multicast(ent.s.origin, MULTICAST_PHS)
            g_combat.deal_damage(ent, self, self.owner, self.velocity, ent.s.origin, vec3_origin,
                                 int(points), 0, local.DAMAGE_ENERGY, local.MOD_BFG_EFFECT)
    self.nextthink = g_main.level.time + local.FRAMETIME
    self.s.frame += 1
    if self.s.frame == 5:
        self.think = g_utils.free_edict


def bfg_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    """The BFG's ball hits: its core damage, then it stops and explodes."""
    if _missile_lost(self, other, surf):
        return
    _impact_noise(self.owner, self.s.origin)
    gi = g_main.gi
    # the core (so it can't be fired into a wall at one's feet)
    if other.takedamage:
        normal = plane.normal if plane else vec3_origin
        g_combat.deal_damage(other, self, self.owner, self.velocity, self.s.origin, normal, 200,
                             0, 0, local.MOD_BFG_BLAST)
    g_combat.deal_radius_damage(self, self.owner, 200, other, 100, local.MOD_BFG_BLAST)
    gi.sound(self, shared.CHAN_VOICE, gi.soundindex("weapons/bfg__x1b.wav"), 1,
             shared.ATTN_NORM, 0)
    self.solid = SOLID_NOT
    self.touch = None
    # back from a wall, so the effect isn't cut off
    if not other.takedamage:
        shared_c.VectorNormalize(self.velocity)
        shared_c.VectorMA(self.s.origin, -40.0, self.velocity, self.s.origin)
    shared.VectorClear(self.velocity)
    self.s.modelindex = gi.modelindex("sprites/s_bfg3.sp2")
    self.s.frame = 0
    self.s.sound = 0
    self.s.effects &= ~shared.EF_ANIM_ALLFAST
    self.think = bfg_explode
    self.nextthink = g_main.level.time + local.FRAMETIME
    self.enemy = other
    gi.linkentity(self)
    _write_temp_entity(TE.TE_BFG_BIGEXPLOSION.value, ("WritePosition", self.s.origin))
    gi.multicast(self.s.origin, MULTICAST_PVS)


def _bfg_laser(self: Any, target: Any, damage: int) -> None:
    # a laser at a player, monster or barrel: through those, hurting each
    # (not its owner, nor what's immune), to the first other thing
    gi = g_main.gi
    point = [0, 0, 0]
    direction = [0, 0, 0]
    start = [0, 0, 0]
    end = [0, 0, 0]
    shared_c.VectorMA(target.absmin, 0.5, target.size, point)
    shared.VectorSubtract(point, self.s.origin, direction)
    shared_c.VectorNormalize(direction)
    ignore = self
    shared.VectorCopy(self.s.origin, start)
    shared_c.VectorMA(start, 2048, direction, end)
    contents = shared.CONTENTS_SOLID | shared.CONTENTS_MONSTER | shared.CONTENTS_DEADMONSTER
    while True:
        tr = gi.trace(start, None, None, end, ignore, contents)
        hit = tr.ent
        if not hit:
            break
        if hit.takedamage and not hit.flags & local.FL_IMMUNE_LASER and hit is not self.owner:
            g_combat.deal_damage(hit, self, self.owner, direction, tr.endpos, vec3_origin, damage,
                                 1, local.DAMAGE_ENERGY, local.MOD_BFG_LASER)
        if not hit.svflags & SVF_MONSTER and not hit.client:
            _write_temp_entity(TE.TE_LASER_SPARKS.value, ("WriteByte", 4),
                               ("WritePosition", tr.endpos), ("WriteDir", tr.plane.normal),
                               ("WriteByte", self.s.skinnum))
            gi.multicast(tr.endpos, MULTICAST_PVS)
            break
        ignore = hit
        shared.VectorCopy(tr.endpos, start)
    _write_temp_entity(TE.TE_BFG_LASER.value, ("WritePosition", self.s.origin),
                       ("WritePosition", tr.endpos))
    gi.multicast(self.s.origin, MULTICAST_PHS)


def bfg_think(self: Any) -> None:
    """The flying ball's lasers, each frame, at what's near."""
    if not self:
        return
    damage = 5 if g_main.deathmatch.value else 10
    ent = None
    while (ent := g_utils.find_radius(ent, self.s.origin, BFG_LASER_RANGE)) is not None:
        if ent is self or ent is self.owner or not ent.takedamage:
            continue
        if not ent.svflags & SVF_MONSTER and not ent.client and ent.classname != "misc_explobox":
            continue
        _bfg_laser(self, ent, damage)
    self.nextthink = g_main.level.time + local.FRAMETIME


def fire_bfg(self: Any, start: Any, direction: Any, damage: int, speed: float,
             damage_radius: float) -> None:
    if not self:
        return
    bfg = _missile(start, direction, speed, self, "sprites/s_bfg1.sp2")
    shared.VectorCopy(direction, bfg.movedir)
    bfg.s.effects |= shared.EF_BFG | shared.EF_ANIM_ALLFAST
    bfg.touch = bfg_touch
    bfg.radius_dmg = damage
    bfg.dmg_radius = damage_radius
    bfg.classname = "bfg blast"
    bfg.s.sound = g_main.gi.soundindex("weapons/bfg__l1a.wav")
    bfg.think = bfg_think
    bfg.nextthink = g_main.level.time + local.FRAMETIME
    bfg.teammaster = bfg
    bfg.teamchain = None
    if self.client:
        check_dodge(self, bfg.s.origin, direction, speed)
    g_main.gi.linkentity(bfg)
