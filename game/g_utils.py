"""The game's utilities (Yamagi's g_utils.c): finding entities, firing
targets, spawning and freeing entities, touching triggers, telefragging, and
the vector helpers the entities use.

``free_edict`` and ``think_delay`` are saved as callbacks under their C names,
``G_FreeEdict`` and ``Think_Delay`` (see game/savegame/tables/names.py).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Iterator
from typing import Any

import numpy as np

from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c
from game import g_combat, g_main
from game.header import local
from game.header.game import SOLID_NOT, SVF_MONSTER, edict_t

MOVEDIR_UP = np.array([0, 0, 1], dtype=np.float32)
MOVEDIR_DOWN = np.array([0, 0, -1], dtype=np.float32)
# the editors' angles for straight down; straight up is local.VEC_UP
ANGLES_DOWN = np.array([0, -2, 0], dtype=np.float32)

MAX_CHOICES = 8  # pick_target picks among the first eight
# a new entity doesn't reuse one freed less than this long ago, so the
# clients don't see it morph into something else (but the level's start
# frees and allocates a lot, so the first two seconds don't wait)
FREE_WAIT = 0.5
FREE_WAIT_START = 2.0
TELEFRAG_DAMAGE = 100000


def project_source(point: Any, distance: Any, forward: Any, right: Any) -> np.ndarray:
    """A point offset from another: forward, right, and up."""
    return np.array(
        [point[0] + forward[0] * distance[0] + right[0] * distance[1],
         point[1] + forward[1] * distance[0] + right[1] * distance[1],
         point[2] + forward[2] * distance[0] + right[2] * distance[1] + distance[2]],
        dtype=np.float32)


def find(start: Any, field: str, match: str | None) -> Any:
    """The next entity in use after start (or the first) whose field matches,
    ignoring case; None at the end."""
    if match is None:
        return None
    edicts = g_main.g_edicts
    first = edicts.index(start) + 1 if start else 0
    for i in range(first, g_main.glob.num_edicts):
        ent = edicts[i]
        if not ent.inuse:
            continue
        value = getattr(ent, field)
        if value and not shared_c.Q_stricmp(value, match):
            return ent
    return None


def find_all(field: str, match: str | None) -> Iterator[Any]:
    """Every entity in use whose field matches, ignoring case. As the C's
    loop over find, one freed on the way is passed over, one spawned beyond
    is found."""
    ent = None
    while ent := find(ent, field, match):
        yield ent


def find_radius(start: Any, origin: Any, radius: float) -> Any:
    """The next solid entity in use after start (or the first) whose centre is
    within radius of origin; None at the end."""
    edicts = g_main.g_edicts
    first = edicts.index(start) + 1 if start else 0
    offset = np.zeros(3, dtype=np.float32)
    for i in range(first, g_main.glob.num_edicts):
        ent = edicts[i]
        if not ent.inuse or ent.solid == SOLID_NOT:
            continue
        for j in range(3):
            offset[j] = origin[j] - (ent.s.origin[j] + (ent.mins[j] + ent.maxs[j]) * 0.5)
        if not shared_c.VectorLength(offset) > radius:
            return ent
    return None


def pick_target(targetname: str | None) -> Any:
    """One of the entities with a targetname, at random (among the first
    eight)."""
    if targetname is None:
        g_main.gi.dprintf("G_PickTarget called with NULL targetname\n")
        return None
    choices = []
    for ent in find_all("targetname", targetname):
        choices.append(ent)
        if len(choices) == MAX_CHOICES:
            break
    if not choices:
        g_main.gi.dprintf("G_PickTarget: target %s not found\n", targetname)
        return None
    return choices[rand.randk() % len(choices)]


def think_delay(ent: Any) -> None:
    """A delayed use: fire the targets now."""
    if not ent:
        return
    use_targets(ent, ent.activator)
    free_edict(ent)


def _delay(ent: Any, activator: Any) -> None:
    # a temporary entity fires the targets later, with the message
    delayed = spawn()
    delayed.classname = "DelayedUse"
    delayed.nextthink = g_main.level.time + ent.delay
    delayed.think = think_delay
    delayed.activator = activator
    if not activator:
        g_main.gi.dprintf("Think_Delay with no activator\n")
    delayed.message = ent.message
    delayed.target = ent.target
    delayed.killtarget = ent.killtarget


def _remove_target(ent: Any) -> None:
    # a removed secret or goal isn't counted; with the last goal found the
    # music stops
    level = g_main.level
    if not shared_c.Q_stricmp(ent.classname, "target_secret"):
        level.total_secrets -= 1
    elif not shared_c.Q_stricmp(ent.classname, "target_goal"):
        level.total_goals -= 1
        if level.found_goals >= level.total_goals:
            g_main.gi.configstring(shared.CS_CDTRACK, "0")
    free_edict(ent)


def _is_door(ent: Any) -> bool:
    return not shared_c.Q_stricmp(ent.classname, "func_door") or not shared_c.Q_stricmp(
        ent.classname, "func_door_rotating")


def use_targets(ent: Any, activator: Any) -> None:
    """Fire an entity's targets, after its delay if it has one: show its
    message to the activator (unless a monster), remove its killtargets, and
    use every entity named by its target."""
    if not ent:
        return
    if ent.delay:
        _delay(ent, activator)
        return

    gi = g_main.gi
    if activator and ent.message and not activator.svflags & SVF_MONSTER:
        gi.centerprintf(activator, "%s", ent.message)
        noise = ent.noise_index or gi.soundindex("misc/talk1.wav")
        gi.sound(activator, shared.CHAN_AUTO, noise, 1, shared.ATTN_NORM, 0)

    if ent.killtarget:
        for target in find_all("targetname", ent.killtarget):
            _remove_target(target)
            if not ent.inuse:
                gi.dprintf("entity was removed while using killtargets\n")
                return

    if ent.target:
        for target in find_all("targetname", ent.target):
            # the doors open their area portals themselves
            if not shared_c.Q_stricmp(target.classname, "func_areaportal") and _is_door(ent):
                continue
            if target is ent:
                gi.dprintf("WARNING: %s used itself.\n", target.classname)
            elif target.use:
                target.use(target, ent, activator)
            if not ent.inuse:
                gi.dprintf("entity was removed while using targets\n")
                return


def vtos(v: Any) -> str:
    """A vector for printing, in whole units."""
    return f"({int(v[0])} {int(v[1])} {int(v[2])})"


def set_movedir(ent: Any) -> None:
    """A mover's or trigger's direction from its angles, which are cleared:
    the editors give straight up and down as special angles."""
    angles = ent.s.angles
    if shared_c.VectorCompare(angles, local.VEC_UP):
        ent.movedir[:] = MOVEDIR_UP
    elif shared_c.VectorCompare(angles, ANGLES_DOWN):
        ent.movedir[:] = MOVEDIR_DOWN
    else:
        shared_c.AngleVectors(angles, ent.movedir, None, None)
    angles[:] = 0


def vector_to_yaw(vec: Any) -> int:
    """A direction's yaw, in whole degrees (0 to 359), as the C truncates."""
    if vec[shared.PITCH] == 0:
        if vec[shared.YAW] > 0:
            return 90
        if vec[shared.YAW] < 0:
            return -90
        return 0
    yaw = int(math.atan2(vec[shared.YAW], vec[shared.PITCH]) * 180 / math.pi)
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


def init_edict(ent: Any) -> None:
    ent.inuse = True
    ent.classname = "noclass"
    ent.gravity = 1.0
    ent.s.number = g_main.g_edicts.index(ent)


def _find_free_edict(desperate: bool) -> Any:
    level_time = g_main.level.time
    edicts = g_main.g_edicts
    for i in range(g_main.game.maxclients + 1, g_main.glob.num_edicts):
        ent = edicts[i]
        if not ent.inuse and (desperate or ent.freetime < FREE_WAIT_START
                              or level_time - ent.freetime > FREE_WAIT):
            init_edict(ent)
            return ent
    return None


def spawn_optional() -> Any:
    """A free entity, or None if there are none left (for the things a level
    can do without: gibs, debris, noises)."""
    ent = _find_free_edict(desperate=False)
    if ent:
        return ent
    if g_main.glob.num_edicts >= g_main.game.maxentities:
        return _find_free_edict(desperate=True)
    ent = g_main.g_edicts[g_main.glob.num_edicts]
    g_main.glob.num_edicts += 1
    init_edict(ent)
    return ent


def spawn() -> Any:
    """A free entity: one not freed lately, else a new one; an error when
    there are none left."""
    ent = spawn_optional()
    if not ent:
        g_main.gi.error("%s: no free edicts", "G_Spawn")
    return ent


def free_edict(ent: Any) -> None:
    """Unlink an entity and clear it. The players' entities (and in
    multiplayer the body queue's) are never freed."""
    if not ent:
        return
    g_main.gi.unlinkentity(ent)
    kept = g_main.maxclients.value
    if g_main.deathmatch.value or g_main.coop.value:
        kept += local.BODY_QUEUE_SIZE
    if g_main.g_edicts.index(ent) <= kept:
        return
    ent.__dict__.update(edict_t().__dict__)
    ent.classname = "freed"
    ent.freetime = g_main.level.time
    ent.inuse = False


def touch_triggers(ent: Any) -> None:
    """Touch the triggers a player or monster is in (dead ones don't)."""
    if not ent:
        return
    if (ent.client or ent.svflags & SVF_MONSTER) and ent.health <= 0:
        return
    touched = [None] * shared.MAX_EDICTS
    count = g_main.gi.BoxEdicts(ent.absmin, ent.absmax, touched, shared.MAX_EDICTS,
                                shared.AREA_TRIGGERS)
    # one may be removed by an earlier one's touch (a killtarget)
    for hit in touched[:count]:
        if hit.inuse and hit.touch:
            hit.touch(hit, ent, None, None)


def kill_box(ent: Any) -> bool:
    """Telefrag everything where an entity (unlinked) is to go; False if
    something there survives."""
    if not ent:
        return False
    while True:
        trace = g_main.gi.trace(ent.s.origin, ent.mins, ent.maxs, ent.s.origin, None,
                                shared.MASK_PLAYERSOLID)
        if not trace.ent:
            return True
        g_combat.deal_damage(trace.ent, ent, ent, shared_c.vec3_origin, ent.s.origin,
                          shared_c.vec3_origin, TELEFRAG_DAMAGE, 0, local.DAMAGE_NO_PROTECTION,
                          local.MOD_TELEFRAG)
        if trace.ent.solid:
            return False
