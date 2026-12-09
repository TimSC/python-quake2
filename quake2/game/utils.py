"""The game's utilities (Yamagi's g_utils.c): finding entities, firing
targets, spawning and freeing entities, touching triggers, telefragging, and
the vector helpers the entities use.

``free_edict`` and ``think_delay`` are saved as callbacks under their C names,
``G_FreeEdict`` and ``Think_Delay`` (see game/savegame/tables/names.py).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat
from quake2.game.damage import DAMAGE_NO_PROTECTION, MOD_TELEFRAG
from quake2.game.edict import SOLID_NOT, SVF_MONSTER, Edict
from quake2.game.state import BODY_QUEUE_SIZE
from quake2.shared import text, vectors
from quake2.shared.contents import MASK_PLAYERSOLID
from quake2.shared.game_api import AREA_TRIGGERS, ATTN_NORM, CHAN_AUTO
from quake2.shared.limits import CS_CDTRACK, MAX_EDICTS
from quake2.shared.vectors import PITCH, YAW

if TYPE_CHECKING:
    from quake2.game.main import Game

VEC_UP = np.array([0, -1, 0], dtype=np.float32)  # the editors' angles for straight up
MOVEDIR_UP = np.array([0, 0, 1], dtype=np.float32)
MOVEDIR_DOWN = np.array([0, 0, -1], dtype=np.float32)
# the editors' angles for straight down; straight up is VEC_UP
ANGLES_DOWN = np.array([0, -2, 0], dtype=np.float32)

MAX_CHOICES = 8  # pick_target picks among the first eight
# a new entity doesn't reuse one freed less than this long ago, so the
# clients don't see it morph into something else (but the level's start
# frees and allocates a lot, so the first two seconds don't wait)
FREE_WAIT = 0.5
FREE_WAIT_START = 2.0
TELEFRAG_DAMAGE = 100000


def cheats_allowed(game: "Game") -> bool:
    """Whether cheats may be used: always in single player, and with the
    cheats cvar in multiplayer."""
    return not ((game.deathmatch.value or game.coop.value) and not game.sv_cheats.value)


def project_source(point: Any, distance: Any, forward: Any, right: Any) -> np.ndarray:
    """A point offset from another: forward, right, and up."""
    return np.array(
        [point[0] + forward[0] * distance[0] + right[0] * distance[1],
         point[1] + forward[1] * distance[0] + right[1] * distance[1],
         point[2] + forward[2] * distance[0] + right[2] * distance[1] + distance[2]],
        dtype=np.float32)


def find(game: "Game", start: Any, field: str, match: str | None) -> Edict | None:
    """The next entity in use after start (or the first) whose field matches,
    ignoring case; None at the end."""
    if match is None:
        return None
    edicts = game.edicts
    first = edicts.index(start) + 1 if start else 0
    for i in range(first, game.exports.num_edicts):
        ent = edicts[i]
        if not ent.inuse:
            continue
        value = getattr(ent, field)
        if value and text.caseless_equal(value, match):
            return ent
    return None


def find_all(game: "Game", field: str, match: str | None) -> Iterator[Edict]:
    """Every entity in use whose field matches, ignoring case. As the C's
    loop over find, one freed on the way is passed over, one spawned beyond
    is found."""
    ent = None
    while ent := find(game, ent, field, match):
        yield ent


def find_radius(game: "Game", start: Any, origin: Any, radius: float) -> Edict | None:
    """The next solid entity in use after start (or the first) whose centre is
    within radius of origin; None at the end."""
    edicts = game.edicts
    first = edicts.index(start) + 1 if start else 0
    offset = np.zeros(3, dtype=np.float32)
    for i in range(first, game.exports.num_edicts):
        ent = edicts[i]
        if not ent.inuse or ent.solid == SOLID_NOT:
            continue
        for j in range(3):
            offset[j] = origin[j] - (ent.s.origin[j] + (ent.mins[j] + ent.maxs[j]) * 0.5)
        if not vectors.vector_length(offset) > radius:
            return ent
    return None


def pick_target(game: "Game", targetname: str | None) -> Edict | None:
    """One of the entities with a targetname, at random (among the first
    eight)."""
    if targetname is None:
        game.gi.dprintf("G_PickTarget called with NULL targetname\n")
        return None
    choices = []
    for ent in find_all(game, "targetname", targetname):
        choices.append(ent)
        if len(choices) == MAX_CHOICES:
            break
    if not choices:
        game.gi.dprintf("G_PickTarget: target %s not found\n", targetname)
        return None
    return choices[game.random.randk() % len(choices)]


def think_delay(game: "Game", ent: Edict) -> None:
    """A delayed use: fire the targets now."""
    if not ent:
        return
    use_targets(game, ent, ent.activator)
    free_edict(game, ent)


def _delay(game: "Game", ent: Edict, activator: Edict | None) -> None:
    # a temporary entity fires the targets later, with the message
    delayed = spawn(game)
    delayed.classname = "DelayedUse"
    delayed.nextthink = game.level.time + ent.delay
    delayed.think = think_delay
    delayed.activator = activator
    if not activator:
        game.gi.dprintf("Think_Delay with no activator\n")
    delayed.message = ent.message
    delayed.target = ent.target
    delayed.killtarget = ent.killtarget


def _remove_target(game: "Game", ent: Edict) -> None:
    # a removed secret or goal isn't counted; with the last goal found the
    # music stops
    level = game.level
    if text.caseless_equal(ent.classname, "target_secret"):
        level.total_secrets -= 1
    elif text.caseless_equal(ent.classname, "target_goal"):
        level.total_goals -= 1
        if level.found_goals >= level.total_goals:
            game.gi.configstring(CS_CDTRACK, "0")
    free_edict(game, ent)


def _is_door(ent: Edict) -> bool:
    return text.caseless_equal(ent.classname, "func_door") or text.caseless_equal(
        ent.classname, "func_door_rotating")


def use_targets(game: "Game", ent: Edict, activator: Edict | None) -> None:
    """Fire an entity's targets, after its delay if it has one: show its
    message to the activator (unless a monster), remove its killtargets, and
    use every entity named by its target."""
    if not ent:
        return
    if ent.delay:
        _delay(game, ent, activator)
        return

    gi = game.gi
    if activator and ent.message and not activator.svflags & SVF_MONSTER:
        gi.centerprintf(activator, "%s", ent.message)
        noise = ent.noise_index or gi.soundindex("misc/talk1.wav")
        gi.sound(activator, CHAN_AUTO, noise, 1, ATTN_NORM, 0)

    if ent.killtarget:
        for target in find_all(game, "targetname", ent.killtarget):
            _remove_target(game, target)
            if not ent.inuse:
                gi.dprintf("entity was removed while using killtargets\n")
                return

    if ent.target:
        for target in find_all(game, "targetname", ent.target):
            # the doors open their area portals themselves
            if text.caseless_equal(target.classname, "func_areaportal") and _is_door(ent):
                continue
            if target is ent:
                gi.dprintf("WARNING: %s used itself.\n", target.classname)
            elif target.use:
                target.use(game, target, ent, activator)
            if not ent.inuse:
                gi.dprintf("entity was removed while using targets\n")
                return


def vtos(v: Any) -> str:
    """A vector for printing, in whole units."""
    return f"({int(v[0])} {int(v[1])} {int(v[2])})"


def set_movedir(ent: Edict) -> None:
    """A mover's or trigger's direction from its angles, which are cleared:
    the editors give straight up and down as special angles."""
    angles = ent.s.angles
    if vectors.vectors_equal(angles, VEC_UP):
        ent.movedir[:] = MOVEDIR_UP
    elif vectors.vectors_equal(angles, ANGLES_DOWN):
        ent.movedir[:] = MOVEDIR_DOWN
    else:
        vectors.angle_vectors(angles, ent.movedir, None, None)
    angles[:] = 0


def vector_to_yaw(vec: Any) -> int:
    """A direction's yaw, in whole degrees (0 to 359), as the C truncates."""
    if vec[PITCH] == 0:
        if vec[YAW] > 0:
            return 90
        if vec[YAW] < 0:
            return -90
        return 0
    yaw = int(math.atan2(vec[YAW], vec[PITCH]) * 180 / math.pi)
    return yaw + 360 if yaw < 0 else yaw


def vector_to_angles(vec: Any) -> np.ndarray:
    """A direction's angles (pitch, yaw, no roll), in whole degrees, as the C
    truncates."""
    if vec[1] == 0 and vec[0] == 0:
        yaw = 0
        pitch = 90 if vec[2] > 0 else 270
    else:
        if vec[0]:
            yaw = int(math.atan2(vec[1], vec[0]) * 180 / math.pi)
        else:
            yaw = 90 if vec[1] > 0 else -90
        if yaw < 0:
            yaw += 360
        forward = math.sqrt(vec[0] * vec[0] + vec[1] * vec[1])
        pitch = int(math.atan2(vec[2], forward) * 180 / math.pi)
        if pitch < 0:
            pitch += 360
    return np.array([-pitch, yaw, 0], dtype=np.float32)


def init_edict(game: "Game", ent: Edict) -> None:
    ent.inuse = True
    ent.classname = "noclass"
    ent.gravity = 1.0
    ent.s.number = game.edicts.index(ent)


def _find_free_edict(game: "Game", desperate: bool) -> Edict | None:
    level_time = game.level.time
    edicts = game.edicts
    for i in range(game.persistent.maxclients + 1, game.exports.num_edicts):
        ent = edicts[i]
        if not ent.inuse and (desperate or ent.freetime < FREE_WAIT_START
                              or level_time - ent.freetime > FREE_WAIT):
            init_edict(game, ent)
            return ent
    return None


def spawn_optional(game: "Game") -> Edict | None:
    """A free entity, or None if there are none left (for the things a level
    can do without: gibs, debris, noises)."""
    ent = _find_free_edict(game, desperate=False)
    if ent:
        return ent
    if game.exports.num_edicts >= game.persistent.maxentities:
        return _find_free_edict(game, desperate=True)
    ent = game.edicts[game.exports.num_edicts]
    game.exports.num_edicts += 1
    init_edict(game, ent)
    return ent


def spawn(game: "Game") -> Edict:
    """A free entity: one not freed lately, else a new one; an error when
    there are none left."""
    ent = spawn_optional(game)
    if not ent:
        game.gi.error("%s: no free edicts", "G_Spawn")
    return ent


def free_edict(game: "Game", ent: Edict) -> None:
    """Unlink an entity and clear it. The players' entities (and in
    multiplayer the body queue's) are never freed."""
    if not ent:
        return
    game.gi.unlinkentity(ent)
    kept = game.maxclients.value
    if game.deathmatch.value or game.coop.value:
        kept += BODY_QUEUE_SIZE
    if game.edicts.index(ent) <= kept:
        return
    ent.clear()
    ent.classname = "freed"
    ent.freetime = game.level.time
    ent.inuse = False


def touch_triggers(game: "Game", ent: Edict) -> None:
    """Touch the triggers a player or monster is in (dead ones don't)."""
    if not ent:
        return
    if (ent.client or ent.svflags & SVF_MONSTER) and ent.health <= 0:
        return
    touched = [None] * MAX_EDICTS
    count = game.gi.box_edicts(ent.absmin, ent.absmax, touched, MAX_EDICTS,
                               AREA_TRIGGERS)
    # one may be removed by an earlier one's touch (a killtarget)
    for hit in touched[:count]:
        if hit.inuse and hit.touch:
            hit.touch(game, hit, ent, None, None)


def kill_box(game: "Game", ent: Edict) -> bool:
    """Telefrag everything where an entity (unlinked) is to go; False if
    something there survives."""
    if not ent:
        return False
    while True:
        trace = game.gi.trace(ent.s.origin, ent.mins, ent.maxs, ent.s.origin, None,
                              MASK_PLAYERSOLID)
        if not trace.ent:
            return True
        combat.deal_damage(game, trace.ent, ent, ent, vectors.ORIGIN, ent.s.origin,
                          vectors.ORIGIN, TELEFRAG_DAMAGE, 0, DAMAGE_NO_PROTECTION,
                          MOD_TELEFRAG)
        if trace.ent.solid:
            return False
