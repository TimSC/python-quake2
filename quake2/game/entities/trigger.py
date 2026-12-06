"""The triggers (Yamagi's g_trigger.c): the brush entities that fire their
targets when touched (or used), push, hurt, change gravity, take keys, count,
and make monsters jump.

The spawn functions and the callbacks keep their C names: the spawn table and
the save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

from quake2.game import combat, items, utils
from quake2.game.damage import DAMAGE_NO_PROTECTION, MOD_TRIGGER_HURT
from quake2.game.edict import (
    FL_FLY,
    FL_SWIM,
    MOVETYPE_NONE,
    SOLID_NOT,
    SOLID_TRIGGER,
    SVF_DEADMONSTER,
    SVF_MONSTER,
    SVF_NOCLIENT,
    Edict,
)
from quake2.game.state import FRAMETIME
from quake2.shared import text, vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.game_api import AREA_SOLID, ATTN_NORM, CHAN_AUTO
from quake2.shared.limits import MAX_EDICTS
from quake2.shared.vectors import YAW

if TYPE_CHECKING:
    from quake2.game.main import Game

# spawnflags
MULTI_MONSTER = 1  # monsters set it off
MULTI_NOT_PLAYER = 2
MULTI_TRIGGERED = 4  # off until used
ONCE_OLD_TRIGGERED = 1  # trigger_once's TRIGGERED, on the wrong bit in old maps
COUNTER_NO_MESSAGE = 1
PUSH_ONCE = 1
HURT_START_OFF = 1
HURT_TOGGLE = 2
HURT_SILENT = 4
HURT_NO_PROTECTION = 8
HURT_SLOW = 16  # once a second

MULTI_SOUNDS = {1: "misc/secret.wav", 2: "misc/talk.wav", 3: "misc/trigger1.wav"}
POWER_CUBE_BITS = 8


def _has_angles(ent: Edict) -> bool:
    return not vectors.vectors_equal(ent.s.angles, vectors.ORIGIN)


def init_trigger(game: "Game", self: Edict) -> None:
    """An invisible brush, touched from inside, its angles its direction."""
    if not self:
        return
    if _has_angles(self):
        utils.set_movedir(self)
    self.solid = SOLID_TRIGGER
    self.movetype = MOVETYPE_NONE
    game.gi.setmodel(self, self.model)
    self.svflags = SVF_NOCLIENT


def multi_wait(game: "Game", ent: Edict) -> None:  # the wait is over: the trigger can fire again
    if not ent:
        return
    ent.nextthink = 0


def multi_trigger(game: "Game", ent: Edict) -> None:
    """Fires the targets (the activator set), then waits or goes."""
    if not ent or ent.nextthink:
        return  # already fired
    utils.use_targets(game, ent, ent.activator)
    if ent.wait > 0:
        ent.think = multi_wait
        ent.nextthink = game.level.time + ent.wait
    else:
        # freed a frame later: this is a touch, called while the area links are
        # walked
        ent.touch = None
        ent.nextthink = game.level.time + FRAMETIME
        ent.think = utils.free_edict


def use_multi(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent or not activator:
        return
    ent.activator = activator
    multi_trigger(game, ent)


def touch_multi(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                surf: CollisionSurface | None) -> None:
    if not self or not other:
        return
    if other.client:
        if self.spawnflags & MULTI_NOT_PLAYER:
            return
    elif other.svflags & SVF_MONSTER:
        if not (self.spawnflags & MULTI_MONSTER):
            return
    else:
        return
    if not vectors.vectors_equal(self.movedir, vectors.ORIGIN):
        # with angles, only touched by those facing that way
        forward = [0.0, 0.0, 0.0]
        vectors.angle_vectors(other.s.angles, forward, None, None)
        if vectors.dot_product(forward, self.movedir) < 0:
            return
    self.activator = other
    multi_trigger(game, self)


def trigger_enable(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    """A TRIGGERED trigger_multiple's use: it's switched on."""
    if not self:
        return
    self.solid = SOLID_TRIGGER
    self.use = use_multi
    game.gi.linkentity(self)


def spawn_trigger_multiple(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if ent.sounds in MULTI_SOUNDS:
        ent.noise_index = game.gi.soundindex(MULTI_SOUNDS[ent.sounds])
    if not ent.wait:
        ent.wait = 0.2
    ent.touch = touch_multi
    ent.movetype = MOVETYPE_NONE
    ent.svflags |= SVF_NOCLIENT
    if ent.spawnflags & MULTI_TRIGGERED:
        ent.solid = SOLID_NOT
        ent.use = trigger_enable
    else:
        ent.solid = SOLID_TRIGGER
        ent.use = use_multi
    if _has_angles(ent):
        utils.set_movedir(ent)
    game.gi.setmodel(ent, ent.model)
    game.gi.linkentity(ent)


def spawn_trigger_once(game: "Game", ent: Edict) -> None:
    """A trigger_multiple that fires once."""
    if not ent:
        return
    if ent.spawnflags & ONCE_OLD_TRIGGERED:
        # old maps have TRIGGERED on the first bit
        center = [0.0, 0.0, 0.0]
        vectors.vector_ma(ent.mins, 0.5, ent.size, center)
        ent.spawnflags = (ent.spawnflags & ~ONCE_OLD_TRIGGERED) | MULTI_TRIGGERED
        game.gi.dprintf("fixed TRIGGERED flag on %s at %s\n", ent.classname,
                        utils.vtos(center))
    ent.wait = -1
    spawn_trigger_multiple(game, ent)


def trigger_relay_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self or not activator:
        return
    utils.use_targets(game, self, activator)


def spawn_trigger_relay(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.use = trigger_relay_use


def _players(game: "Game") -> list[Edict]:
    edicts = game.edicts
    return [ent for ent in (edicts[i] for i in range(1, int(game.persistent.maxclients) + 1))
            if ent.inuse and ent.client]


def trigger_key_use(game: "Game", self: Edict, other: Edict, activator: Edict) -> None:
    """Fires once the activator has the key, which it takes."""
    if not self or not activator or not self.item or not activator.client:
        return
    gi, level = game.gi, game.level
    index = game.items.index(self.item)
    if not activator.client.pers.inventory[index]:
        if level.time < self.touch_debounce_time:
            return
        self.touch_debounce_time = level.time + 5.0
        gi.centerprintf(activator, "You need the %s", self.item.pickup_name)
        gi.sound(activator, CHAN_AUTO, gi.soundindex("misc/keytry.wav"), 1,
                 ATTN_NORM, 0)
        return
    gi.sound(activator, CHAN_AUTO, gi.soundindex("misc/keyuse.wav"), 1,
             ATTN_NORM, 0)
    if game.coop.value:
        # in coop every player carries the keys: everyone's goes
        if self.item.classname == "key_power_cube":
            # the activator's first cube, from whoever has it
            cubes = activator.client.pers.power_cubes
            cube = next((c for c in range(POWER_CUBE_BITS) if cubes & (1 << c)),
                        POWER_CUBE_BITS)
            for ent in _players(game):
                if ent.client.pers.power_cubes & (1 << cube):
                    ent.client.pers.inventory[index] -= 1
                    ent.client.pers.power_cubes &= ~(1 << cube)
        else:
            for ent in _players(game):
                ent.client.pers.inventory[index] = 0
    else:
        activator.client.pers.inventory[index] -= 1
    utils.use_targets(game, self, activator)
    self.use = None


def spawn_trigger_key(game: "Game", self: Edict) -> None:
    if not self:
        return
    gi, st = game.gi, game.spawn_temp
    if not st.item:
        gi.dprintf("no key item for trigger_key at %s\n", utils.vtos(self.s.origin))
        return
    self.item = items.find_item_by_classname(game, st.item)
    if not self.item:
        gi.dprintf("item %s not found for trigger_key at %s\n", st.item,
                   utils.vtos(self.s.origin))
        return
    if not self.target:
        gi.dprintf("%s at %s has no target\n", self.classname, utils.vtos(self.s.origin))
        return
    gi.soundindex("misc/keytry.wav")
    gi.soundindex("misc/keyuse.wav")
    self.use = trigger_key_use


def trigger_counter_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    """Fires on the count'th use, counting down out loud."""
    if not self or not activator or self.count == 0:
        return
    gi = game.gi
    self.count -= 1
    talk = not (self.spawnflags & COUNTER_NO_MESSAGE)
    if self.count:
        if talk:
            gi.centerprintf(activator, "%i more to go...", self.count)
            gi.sound(activator, CHAN_AUTO, gi.soundindex("misc/talk1.wav"), 1,
                     ATTN_NORM, 0)
        return
    if talk:
        gi.centerprintf(activator, "Sequence completed!")
        gi.sound(activator, CHAN_AUTO, gi.soundindex("misc/talk1.wav"), 1,
                 ATTN_NORM, 0)
    self.activator = activator
    multi_trigger(game, self)


def spawn_trigger_counter(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.wait = -1
    if not self.count:
        self.count = 2
    self.use = trigger_counter_use


def spawn_trigger_always(game: "Game", ent: Edict) -> None:
    """Fires at the level's start, after a delay so that its targets exist."""
    if not ent:
        return
    if ent.delay < 0.2:
        ent.delay = 0.2
    utils.use_targets(game, ent, ent)


def trigger_push_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                       surf: CollisionSurface | None) -> None:
    if not self or not other:
        return
    if other.classname == "grenade":
        vectors.vector_scale(self.movedir, self.speed * 10, other.velocity)
    elif other.health > 0:
        vectors.vector_scale(self.movedir, self.speed * 10, other.velocity)
        if other.client:
            # no falling damage from the push itself
            other.client.oldvelocity[:] = other.velocity
            if other.fly_sound_debounce_time < game.level.time:
                other.fly_sound_debounce_time = game.level.time + 1.5
                game.gi.sound(other, CHAN_AUTO, game.wind_sound, 1, ATTN_NORM, 0)
    if self.spawnflags & PUSH_ONCE:
        utils.free_edict(game, self)


def spawn_trigger_push(game: "Game", self: Edict) -> None:
    if not self:
        return
    init_trigger(game, self)
    game.wind_sound = game.gi.soundindex("misc/windfly.wav")
    self.touch = trigger_push_touch
    if not self.speed:
        self.speed = 1000
    game.gi.linkentity(self)


def hurt_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
               surf: CollisionSurface | None) -> None:
    """Hurts what's in it: every frame, or every second if SLOW."""
    if not self or not other or not other.takedamage:
        return
    level = game.level
    if self.timestamp > level.time:
        return
    self.timestamp = level.time + (1 if self.spawnflags & HURT_SLOW else FRAMETIME)
    if not (self.spawnflags & HURT_SILENT) and level.framenum % 10 == 0:
        game.gi.sound(other, CHAN_AUTO, self.noise_index, 1, ATTN_NORM, 0)
    dflags = DAMAGE_NO_PROTECTION if self.spawnflags & HURT_NO_PROTECTION else 0
    combat.deal_damage(game, other, self, self, vectors.ORIGIN, other.s.origin,
                       vectors.ORIGIN, self.dmg, self.dmg, dflags, MOD_TRIGGER_HURT)


def hurt_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    """Switches a trigger_hurt on or off (once, unless TOGGLE)."""
    if not self:
        return
    if self.solid == SOLID_NOT:
        self.solid = SOLID_TRIGGER
        # Yamagi: hurts what's already in it at once (idle monsters don't move)
        touching: list[Any] = [None] * MAX_EDICTS
        count = game.gi.box_edicts(self.absmin, self.absmax, touching, MAX_EDICTS,
                                   AREA_SOLID)
        for ent in touching[:count]:
            hurt_touch(game, self, ent, None, None)
    else:
        self.solid = SOLID_NOT
    game.gi.linkentity(self)
    if not (self.spawnflags & HURT_TOGGLE):
        self.use = None


def spawn_trigger_hurt(game: "Game", self: Edict) -> None:
    if not self:
        return
    init_trigger(game, self)
    self.noise_index = game.gi.soundindex("world/electro.wav")
    self.touch = hurt_touch
    if not self.dmg:
        self.dmg = 5
    self.solid = SOLID_NOT if self.spawnflags & HURT_START_OFF else SOLID_TRIGGER
    if self.spawnflags & HURT_TOGGLE:
        self.use = hurt_use
    game.gi.linkentity(self)


def trigger_gravity_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                          surf: CollisionSurface | None) -> None:
    if not self or not other:
        return
    other.gravity = self.gravity


def spawn_trigger_gravity(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.spawn_temp.gravity is None:
        # the port compared the key with 0 and crashed on it
        game.gi.dprintf("trigger_gravity without gravity set at %s\n",
                        utils.vtos(self.s.origin))
        utils.free_edict(game, self)
        return
    init_trigger(game, self)
    self.gravity = text.parse_int(game.spawn_temp.gravity)
    self.touch = trigger_gravity_touch


def trigger_monsterjump_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                              surf: CollisionSurface | None) -> None:
    if not self or not other:
        return
    if other.flags & (FL_FLY | FL_SWIM) or other.svflags & SVF_DEADMONSTER:
        return
    if not (other.svflags & SVF_MONSTER):
        return
    # the speed along even in the air, so the jump clears ledges
    other.velocity[0] = self.movedir[0] * self.speed
    other.velocity[1] = self.movedir[1] * self.speed
    if not other.groundentity:
        return
    other.groundentity = None
    other.velocity[2] = self.movedir[2]  # the height


def spawn_trigger_monsterjump(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.speed:
        self.speed = 200
    if not game.spawn_temp.height:
        game.spawn_temp.height = 200
    if self.s.angles[YAW] == 0:
        self.s.angles[YAW] = 360
    init_trigger(game, self)
    self.touch = trigger_monsterjump_touch
    self.movedir[2] = game.spawn_temp.height
