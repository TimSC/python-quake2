"""The entities' physics (Yamagi's g_phys.c), by movetype:

- push and stop (doors, plats, trains: SOLID_BSP): no gravity, and they don't
  touch triggers or each other, but they push and carry the other entities
  (or are blocked by them, and everything they moved goes back);
- none: only thinks;
- noclip: moves through everything;
- toss, bounce, fly and flymissile (items, gibs, corpses, crates, missiles):
  fall and slide, bounce, or fly straight, and rest on the ground;
- step (the walking and flying monsters): fall when off the ground, else move
  in steps of their own, with friction.

SOLID_EDGE items only clip against brush models. The player's movement isn't
here: the client predicts it with pmove.

The arithmetic keeps the port's types (float32 arrays, Python floats), as
where an entity ends up depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import edict, utils
from quake2.game.edict import (
    FL_FLY,
    FL_SWIM,
    FL_TEAMSLAVE,
    MOVETYPE_BOUNCE,
    MOVETYPE_FLY,
    MOVETYPE_FLYMISSILE,
    MOVETYPE_NOCLIP,
    MOVETYPE_NONE,
    MOVETYPE_PUSH,
    MOVETYPE_STEP,
    MOVETYPE_STOP,
    MOVETYPE_TOSS,
    SOLID_BSP,
    SOLID_NOT,
    Edict,
)
from quake2.game.monsters import common
from quake2.game.monsters import movement as m_move
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.contents import MASK_MONSTERSOLID, MASK_SOLID, MASK_WATER
from quake2.shared.effects import EF_GIB
from quake2.shared.game_api import CHAN_AUTO
from quake2.shared.limits import MAX_EDICTS
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game

STOP_EPSILON = 0.1
MAX_CLIP_PLANES = 5
MAX_BUMPS = 4
STOPSPEED = 100
FRICTION = 6
WATERFRICTION = 1
FLOOR_NORMAL = 0.7  # a slope less steep than this is ground
BOUNCE = 1.5
BOUNCE_STOP_SPEED = 60  # a bounce slower than this up comes to rest

# fly_move's blocked flags
BLOCKED_FLOOR = 1
BLOCKED_WALL = 2  # a wall or a step
BLOCKED_STOP = 4  # stopped dead in a crease
TRAPPED = BLOCKED_FLOOR | BLOCKED_WALL

PUSHERS = (MOVETYPE_PUSH, MOVETYPE_STOP)
NOT_PUSHED = (MOVETYPE_PUSH, MOVETYPE_STOP, MOVETYPE_NONE,
              MOVETYPE_NOCLIP)
TOSSED = (MOVETYPE_TOSS, MOVETYPE_BOUNCE, MOVETYPE_FLY,
          MOVETYPE_FLYMISSILE)
FLYING = (MOVETYPE_FLY, MOVETYPE_FLYMISSILE)
PLANE_Z = 2  # a plane's type when it's level (its normal is along z)


def test_entity_position(game: "Game", ent: Edict) -> Edict | None:
    """The world if the entity is stuck in something, else None. Corpses
    only test against the world, so they never block a pusher."""
    if not ent:
        return None
    if ent.clipmask and not ent.svflags & edict.SVF_DEADMONSTER:
        mask = ent.clipmask
    else:
        mask = MASK_SOLID
    trace = game.gi.trace(ent.s.origin, ent.mins, ent.maxs, ent.s.origin, ent, mask)
    return game.edicts[0] if trace.startsolid else None


def check_velocity(game: "Game", ent: Edict) -> None:
    """No faster than sv_maxvelocity."""
    if not ent:
        return
    if vectors.vector_length(ent.velocity) > game.sv_maxvelocity.value:
        vectors.vector_normalize(ent.velocity)
        vectors.vector_scale(ent.velocity, game.sv_maxvelocity.value, ent.velocity)


def run_think(game: "Game", ent: Edict) -> bool:
    """Think if it's time; True if it didn't (the entity can move on)."""
    if not ent:
        return False
    thinktime = ent.nextthink
    if thinktime <= 0 or thinktime > game.level.time + 0.001:
        return True
    ent.nextthink = 0
    if ent.think:
        ent.think(game, ent)
    return False


def impact(game: "Game", ent: Edict, trace: Any) -> None:
    """Two entities touched: both their touches run."""
    if not ent or not trace:
        return
    other = trace.ent
    if ent.touch and ent.solid != SOLID_NOT:
        ent.touch(game, ent, other, trace.plane, trace.surface)
    if other.touch and other.solid != SOLID_NOT:
        other.touch(game, other, ent, None, None)


def clip_velocity(velocity: Any, normal: Any, overbounce: float) -> np.ndarray:
    """A velocity slid along a plane (bounced off it with an overbounce over
    1); the tiny components stop."""
    backoff = vectors.dot_product(velocity, normal) * overbounce
    out = np.zeros(3, dtype=np.float32)
    for i in range(3):
        change = normal[i] * backoff
        out[i] = velocity[i] - change
        if -STOP_EPSILON < out[i] < STOP_EPSILON:
            out[i] = 0
    return out


def _slide_velocity(velocity: Any, planes: list[np.ndarray]) -> np.ndarray | None:
    # the velocity clipped to the first plane that leaves it moving away
    # from all the others, or None if there's none
    for i, plane in enumerate(planes):
        clipped = clip_velocity(velocity, plane, 1)
        if all(j == i or vectors.vectors_equal(plane, other)
               or not vectors.dot_product(clipped, other) < 0 for j, other in enumerate(planes)):
            return clipped
    return None


def fly_move(game: "Game", ent: Edict, time: float, mask: int) -> int:
    """Move by the velocity for a time, sliding along up to five planes;
    the blocked flags (BLOCKED_*) if something solid was hit."""
    if not ent:
        return 0
    blocked = 0
    original_velocity = np.array(ent.velocity, dtype=np.float32)
    primal_velocity = np.array(ent.velocity, dtype=np.float32)
    planes: list[np.ndarray] = []
    end = np.zeros(3, dtype=np.float32)
    time_left = time
    ent.groundentity = None

    for _ in range(MAX_BUMPS):
        for i in range(3):
            end[i] = ent.s.origin[i] + time_left * ent.velocity[i]
        trace = game.gi.trace(ent.s.origin, ent.mins, ent.maxs, end, ent, mask)
        if trace.allsolid:
            # trapped in something
            ent.velocity[:] = ORIGIN
            return TRAPPED
        if trace.fraction > 0:
            # it got somewhere
            ent.s.origin[:] = trace.endpos
            original_velocity[:] = ent.velocity
            planes = []
        if trace.fraction == 1:
            break

        hit = trace.ent
        if trace.plane.normal[2] > FLOOR_NORMAL:
            blocked |= BLOCKED_FLOOR
            if hit.solid == SOLID_BSP:
                ent.groundentity = hit
                ent.groundentity_linkcount = hit.linkcount
        if not trace.plane.normal[2]:
            blocked |= BLOCKED_WALL
        impact(game, ent, trace)
        if not ent.inuse:
            break  # removed by the touch
        time_left -= time_left * trace.fraction

        if len(planes) >= MAX_CLIP_PLANES:
            # this shouldn't really happen
            ent.velocity[:] = ORIGIN
            return TRAPPED
        planes.append(np.array(trace.plane.normal, dtype=np.float32))
        slide = _slide_velocity(original_velocity, planes)
        if slide is not None:
            ent.velocity[:] = slide
        elif len(planes) != 2:
            ent.velocity[:] = ORIGIN
            return BLOCKED_FLOOR | BLOCKED_WALL | BLOCKED_STOP
        else:
            # along the crease
            crease = np.zeros(3, dtype=np.float32)
            vectors.cross_product(planes[0], planes[1], crease)
            speed = vectors.dot_product(crease, ent.velocity)
            vectors.vector_scale(crease, speed, ent.velocity)
        # turned back against its first velocity: stop dead, so it doesn't
        # jitter in sloping corners
        if vectors.dot_product(ent.velocity, primal_velocity) <= 0:
            ent.velocity[:] = ORIGIN
            return blocked
    return blocked


def add_gravity(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.velocity[2] -= ent.gravity * game.sv_gravity.value * FRAMETIME


def real_bounding_box(ent: Edict) -> tuple[np.ndarray, np.ndarray]:
    """A brush model's bounds as it's turned now. Quake II's absmin and
    absmax hold it at any angle, which makes false blocks for the pushers
    near another brush model."""
    forward = np.zeros(3, dtype=np.float32)
    left = np.zeros(3, dtype=np.float32)
    up = np.zeros(3, dtype=np.float32)
    vectors.angle_vectors(ent.s.angles, forward, left, up)
    bounds = (np.asarray(ent.mins, dtype=np.float32), np.asarray(ent.maxs, dtype=np.float32))
    corners = np.zeros((8, 3), dtype=np.float32)
    for index in range(8):
        x = bounds[index & 1][0]
        y = bounds[(index >> 1) & 1][1]
        z = bounds[(index >> 2) & 1][2]
        # added in the C's order, each rounded to float32 as its vectors
        corner = ent.s.origin + forward * x
        corner = corner + left * -y
        corners[index] = corner + up * z
    return corners.min(axis=0), corners.max(axis=0)


def _clip_mask(ent: Edict) -> int:
    return ent.clipmask or MASK_SOLID


def push_entity(game: "Game", ent: Edict, push: Any) -> Any:
    """Move an entity (not its velocity) as far as it goes, touching what it
    hits; again if what it hit went away."""
    start = np.array(ent.s.origin, dtype=np.float32)
    end = np.zeros(3, dtype=np.float32)
    vectors.vector_add(start, push, end)
    gi = game.gi
    while True:
        mask = _clip_mask(ent)
        trace = gi.trace(start, ent.mins, ent.maxs, end, ent, mask)
        # startsolid joins different contents (a monster's box and the
        # floor of a lift): try again against the world alone, to keep it
        # out of solid
        if trace.startsolid and mask & ~MASK_SOLID:
            trace = gi.trace(start, ent.mins, ent.maxs, end, ent, MASK_SOLID)
        ent.s.origin[:] = trace.endpos
        gi.linkentity(ent)
        # off a sloping surface a little, so the origin isn't in the plane
        # (the entity would be lit black); only gibs, debris and dead
        # monsters, as anything else could slide off or stick in a map
        if trace.plane.type != PLANE_Z:
            if ((ent.classname[:8] == "monster_" and ent.health < 1)
                    or ent.classname == "debris" or ent.s.effects & EF_GIB):
                vectors.vector_add(ent.s.origin, trace.plane.normal, ent.s.origin)
        if trace.fraction != 1.0:
            impact(game, ent, trace)
            # what it hit went away (and it didn't): back, and again
            if not trace.ent.inuse and ent.inuse:
                ent.s.origin[:] = start
                gi.linkentity(ent)
                continue
        break
    if ent.inuse:
        utils.touch_triggers(game, ent)
    return trace


class PushedStack:
    """The entities a push moved, with where they were, to put them back if
    the push is blocked. As many as there are entities."""

    def __init__(self) -> None:
        self.moved: list[tuple[Any, np.ndarray, np.ndarray]] = []

    def clear(self) -> None:
        self.moved.clear()

    def append(self, ent: Edict) -> bool:
        if len(self.moved) >= MAX_EDICTS:
            return False
        self.moved.append((ent, np.array(ent.s.origin, dtype=np.float32),
                           np.array(ent.s.angles, dtype=np.float32)))
        return True

    def pop(self) -> None:
        if self.moved:
            self.moved.pop()

    def undo(self, game: "Game") -> None:
        # backwards: one pushed twice goes back to where it started
        for ent, origin, angles in reversed(self.moved):
            ent.s.origin[:] = origin
            ent.s.angles[:] = angles
            game.gi.linkentity(ent)
        self.moved.clear()

    def touch_triggers(self, game: "Game") -> None:
        for ent, _, _ in reversed(self.moved):
            utils.touch_triggers(game, ent)


pushed = PushedStack()  # the C's static; only used within a push


def _snap_to_eighths(move: Any) -> None:
    # the network sends positions in eighths: the clients predict on them
    for i in range(3):
        temp = move[i] * 8.0
        if temp > 0.0:
            temp += 0.5
        else:
            temp -= 0.5
        move[i] = 0.125 * int(temp)


def _outside(check: Edict, mins: Any, maxs: Any) -> bool:
    return bool(check.absmin[0] >= maxs[0] or check.absmin[1] >= maxs[1]
                or check.absmin[2] >= maxs[2] or check.absmax[0] <= mins[0]
                or check.absmax[1] <= mins[1] or check.absmax[2] <= mins[2])


def push(game: "Game", pusher: Edict, move: Any, amove: Any) -> Edict | None:
    """Move and turn a pusher (its move snapped to eighths), carrying what
    rides it and pushing what's in the way. The entity that blocks it, after
    everything is put back, or None."""
    if not pusher:
        return None
    _snap_to_eighths(move)
    # turning the riders: the axes of the pusher's turn, backwards
    back = np.zeros(3, dtype=np.float32)
    forward = np.zeros(3, dtype=np.float32)
    right = np.zeros(3, dtype=np.float32)
    up = np.zeros(3, dtype=np.float32)
    vectors.vector_subtract(ORIGIN, amove, back)
    vectors.angle_vectors(back, forward, right, up)

    if not pushed.append(pusher):
        return None
    vectors.vector_add(pusher.s.origin, move, pusher.s.origin)
    vectors.vector_add(pusher.s.angles, amove, pusher.s.angles)
    game.gi.linkentity(pusher)
    mins, maxs = real_bounding_box(pusher)

    offset = np.zeros(3, dtype=np.float32)
    for e in range(1, game.exports.num_edicts):
        check = game.edicts[e]
        if not check.inuse or check.movetype in NOT_PUSHED:
            continue
        if not check.area.prev:
            continue  # not linked in
        # a rider is moved; anything else only if it's in the way
        riding = check.groundentity is pusher
        if not riding and (_outside(check, mins, maxs) or not test_entity_position(game, check)):
            continue
        if pusher.movetype == MOVETYPE_PUSH or riding:
            if not pushed.append(check):
                continue
            vectors.vector_add(check.s.origin, move, check.s.origin)
            # and round with the pusher's turn
            turned = np.zeros(3, dtype=np.float32)
            shift = np.zeros(3, dtype=np.float32)
            vectors.vector_subtract(check.s.origin, pusher.s.origin, offset)
            turned[0] = vectors.dot_product(offset, forward)
            turned[1] = -vectors.dot_product(offset, right)
            turned[2] = vectors.dot_product(offset, up)
            vectors.vector_subtract(turned, offset, shift)
            vectors.vector_add(check.s.origin, shift, check.s.origin)
            # it may be pushed off an edge
            if check.groundentity is not pusher:
                check.groundentity = None
            if not test_entity_position(game, check):
                game.gi.linkentity(check)
                continue
            # a rider that can stay where it was does (not one pushed)
            vectors.vector_subtract(check.s.origin, move, check.s.origin)
            if not test_entity_position(game, check):
                pushed.pop()
                continue
        # blocked: everything back
        pushed.undo(game)
        return check
    pushed.touch_triggers(game)
    return None


def physics_pusher(game: "Game", ent: Edict) -> None:
    """A team captain moves its whole team, or none of it if one part is
    blocked (and then nothing thinks, and the part's blocked runs)."""
    if not ent or ent.flags & FL_TEAMSLAVE:
        return
    pushed.clear()
    move = np.zeros(3, dtype=np.float32)
    amove = np.zeros(3, dtype=np.float32)
    obstacle = None
    part = ent
    while part:
        if not (vectors.vectors_equal(part.velocity, ORIGIN)
                and vectors.vectors_equal(part.avelocity, ORIGIN)):
            vectors.vector_scale(part.velocity, FRAMETIME, move)
            vectors.vector_scale(part.avelocity, FRAMETIME, amove)
            obstacle = push(game, part, move, amove)
            if obstacle:
                break
        part = part.teamchain
    if part:
        # blocked: the thinks wait a frame
        member = ent
        while member:
            if member.nextthink > 0:
                member.nextthink += FRAMETIME
            member = member.teamchain
        if part.blocked:
            part.blocked(game, part, obstacle)
    else:
        part = ent
        while part:
            run_think(game, part)
            part = part.teamchain


def physics_none(game: "Game", ent: Edict) -> None:
    if ent:
        run_think(game, ent)


def physics_noclip(game: "Game", ent: Edict) -> None:
    if not ent or not run_think(game, ent):
        return
    vectors.vector_ma(ent.s.angles, FRAMETIME, ent.avelocity, ent.s.angles)
    vectors.vector_ma(ent.s.origin, FRAMETIME, ent.velocity, ent.s.origin)
    game.gi.linkentity(ent)


def _splash(game: "Game", origin: Any) -> None:
    gi = game.gi
    gi.positioned_sound(origin, game.edicts[0], CHAN_AUTO,
                        gi.soundindex("misc/h2ohit1.wav"), 1, 1, 0)


def physics_toss(game: "Game", ent: Edict) -> None:
    """Toss, bounce and fly: nothing while it rests on the ground."""
    if not ent:
        return
    run_think(game, ent)
    # entities are often freed by their thinks
    if not ent.inuse or ent.flags & FL_TEAMSLAVE:
        return
    if ent.velocity[2] > 0:
        ent.groundentity = None
    if ent.groundentity and not ent.groundentity.inuse:
        ent.groundentity = None
    if ent.groundentity:
        return

    old_origin = np.array(ent.s.origin, dtype=np.float32)
    check_velocity(game, ent)
    if ent.movetype not in FLYING:
        add_gravity(game, ent)
    vectors.vector_ma(ent.s.angles, FRAMETIME, ent.avelocity, ent.s.angles)
    move = np.zeros(3, dtype=np.float32)
    vectors.vector_scale(ent.velocity, FRAMETIME, move)
    trace = push_entity(game, ent, move)
    if not ent.inuse:
        return

    if trace.fraction < 1:
        backoff = BOUNCE if ent.movetype == MOVETYPE_BOUNCE else 1
        ent.velocity[:] = clip_velocity(ent.velocity, trace.plane.normal, backoff)
        # at rest on the ground (a bounce only once it's slow)
        if trace.plane.normal[2] > FLOOR_NORMAL:
            if ent.velocity[2] < BOUNCE_STOP_SPEED or ent.movetype != MOVETYPE_BOUNCE:
                ent.groundentity = trace.ent
                ent.groundentity_linkcount = trace.ent.linkcount
                ent.velocity[:] = ORIGIN
                ent.avelocity[:] = ORIGIN

    was_in_water = ent.watertype & MASK_WATER
    ent.watertype = game.gi.pointcontents(ent.s.origin)
    in_water = ent.watertype & MASK_WATER
    ent.waterlevel = 1 if in_water else 0
    if not was_in_water and in_water:
        # not for the entities in water as the level starts
        if game.level.framenum > 3:
            _splash(game, old_origin)
    elif was_in_water and not in_water:
        _splash(game, ent.s.origin)

    slave = ent.teamchain
    while slave:
        slave.s.origin[:] = ent.s.origin
        game.gi.linkentity(slave)
        slave = slave.teamchain


def add_rotational_friction(ent: Edict) -> None:
    if not ent:
        return
    vectors.vector_ma(ent.s.angles, FRAMETIME, ent.avelocity, ent.s.angles)
    adjustment = FRAMETIME * STOPSPEED * FRICTION
    for n in range(3):
        if ent.avelocity[n] > 0:
            ent.avelocity[n] -= adjustment
            if ent.avelocity[n] < 0:
                ent.avelocity[n] = 0
        else:
            ent.avelocity[n] += adjustment
            if ent.avelocity[n] > 0:
                ent.avelocity[n] = 0


def _vertical_friction(ent: Edict, friction: float) -> None:
    speed = abs(ent.velocity[2])
    control = STOPSPEED if speed < STOPSPEED else speed
    newspeed = speed - (FRAMETIME * control * friction)
    if newspeed < 0:
        newspeed = 0
    newspeed /= speed
    ent.velocity[2] *= newspeed


def _ground_friction(ent: Edict) -> None:
    vel = ent.velocity
    speed = math.sqrt(vel[0] * vel[0] + vel[1] * vel[1])
    if speed:
        control = STOPSPEED if speed < STOPSPEED else speed
        newspeed = speed - FRAMETIME * control * FRICTION
        if newspeed < 0:
            newspeed = 0
        newspeed /= speed
        vel[0] *= newspeed
        vel[1] *= newspeed


def physics_step(game: "Game", ent: Edict) -> None:
    """The monsters: they fall off the ground (the fliers, and the swimmers
    in deep water, don't), slow with friction, and slide along what they
    hit; then they think."""
    if not ent:
        return
    # in the air, they look for the ground
    if not ent.groundentity:
        common.check_ground(game, ent)
    was_on_ground = bool(ent.groundentity)
    check_velocity(game, ent)
    if ent.avelocity[0] or ent.avelocity[1] or ent.avelocity[2]:
        add_rotational_friction(ent)

    hitsound = False
    if (not was_on_ground and not ent.flags & FL_FLY
            and not (ent.flags & FL_SWIM and ent.waterlevel > 2)):
        if ent.velocity[2] < game.sv_gravity.value * -0.1:
            hitsound = True
        if ent.waterlevel == 0:
            add_gravity(game, ent)
    # fliers and swimmers given a vertical speed are slowed
    if ent.flags & FL_FLY and ent.velocity[2] != 0:
        _vertical_friction(ent, FRICTION / 3)
    if ent.flags & FL_SWIM and ent.velocity[2] != 0:
        _vertical_friction(ent, WATERFRICTION * ent.waterlevel)

    if ent.velocity[2] or ent.velocity[1] or ent.velocity[0]:
        # friction on the ground (a dead monster not wholly on it slides)
        if was_on_ground or ent.flags & (FL_SWIM | FL_FLY):
            if not (ent.health <= 0.0 and not m_move.check_bottom(game, ent)):
                _ground_friction(ent)
        if ent.svflags & edict.SVF_MONSTER:
            mask = MASK_MONSTERSOLID
        else:
            mask = MASK_SOLID
        old_origin = np.array(ent.s.origin, dtype=np.float32)
        fly_move(game, ent, FRAMETIME, mask)
        # Yamagi's: a move that ends in the world (dead parasites fell
        # through it into the void) is undone
        if not vectors.vectors_equal(ent.s.origin, old_origin):
            trace = game.gi.trace(ent.s.origin, ent.mins, ent.maxs, ent.s.origin, ent, mask)
            if trace.startsolid:
                ent.s.origin[:] = old_origin
        game.gi.linkentity(ent)
        utils.touch_triggers(game, ent)
        if not ent.inuse:
            return
        if ent.groundentity and not was_on_ground and hitsound:
            game.gi.sound(ent, 0, game.gi.soundindex("world/land.wav"), 1, 1, 0)
    run_think(game, ent)


def run_entity(game: "Game", ent: Edict) -> None:
    """An entity's frame: its prethink, then its physics."""
    if not ent:
        return
    if ent.prethink:
        ent.prethink(game, ent)
    movetype = int(ent.movetype)
    if movetype in PUSHERS:
        physics_pusher(game, ent)
    elif movetype == MOVETYPE_NONE:
        physics_none(game, ent)
    elif movetype == MOVETYPE_NOCLIP:
        physics_noclip(game, ent)
    elif movetype == MOVETYPE_STEP:
        physics_step(game, ent)
    elif movetype in TOSSED:
        physics_toss(game, ent)
    else:
        # Yamagi's: a bad movetype is reported and made none
        game.gi.dprintf("%s:%d has bad movetype: %d\n", ent.classname, ent.s.number,
                        ent.movetype)
        ent.movetype = MOVETYPE_NONE
        physics_none(game, ent)
