"""The targets (Yamagi's g_target.c): the point entities that do something when
used: temporary effects, speakers, the help computer's messages, secrets and
goals, explosions, the level's exits, splashes, spawners, blasters, the
cross-level triggers, lasers, light ramps and earthquakes.

The spawn functions and the callbacks keep their C names: the spawn table and
the save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat, shots, spawn, utils
from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.damage import (
    DAMAGE_ENERGY,
    MOD_EXIT,
    MOD_EXPLOSIVE,
    MOD_SPLASH,
    MOD_TARGET_BLASTER,
    MOD_TARGET_LASER,
)
from quake2.game.edict import (
    FL_IMMUNE_LASER,
    MOVETYPE_NONE,
    SOLID_NOT,
    SVF_MONSTER,
    SVF_NOCLIENT,
    Edict,
)
from quake2.game.player import hud as p_hud
from quake2.game.random_numbers import crandom
from quake2.game.state import FRAMETIME, SFL_CROSS_TRIGGER_MASK
from quake2.shared import text, vectors
from quake2.shared.contents import CONTENTS_DEADMONSTER, CONTENTS_MONSTER, CONTENTS_SOLID
from quake2.shared.effects import EF_BLASTER, RF_BEAM, RF_TRANSLUCENT, TempEvent
from quake2.shared.game_api import (
    ATTN_NONE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_RELIABLE,
    CHAN_VOICE,
    DF_ALLOW_EXIT,
    PRINT_HIGH,
    Multicast,
)
from quake2.shared.limits import CS_CDTRACK, CS_LIGHTS

if TYPE_CHECKING:
    from quake2.game.main import Game

# spawnflags
SPEAKER_LOOPED_ON = 1
SPEAKER_LOOPED_OFF = 2
SPEAKER_RELIABLE = 4
HELP_PRIMARY = 1  # the main objective, else the secondary
LASER_ON = 1
LASER_FAT = 64  # its diameter
LASER_SPARKS = 0x80000000  # the port's: sparks on the next hit (the direction changed)
LIGHTRAMP_TOGGLE = 1

HELP_THINK_DELAY = 0.3
HELP_MESSAGE_SIZE = 512  # the C's buffers
SECRET_SOUND = "misc/secret.wav"
# a laser's colours, by spawnflag (the first set), its skin the palette indexes
LASER_COLOURS = ((2, 0xF2F2F0F0), (4, 0xD0D1D2D3), (8, 0xF3F3F1F1), (16, 0xDCDDDEDF),
                 (32, 0xE0E1E2E3))
LASER_RANGE = 2048
LASER_CONTENTS = CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_DEADMONSTER


def _origin(ent: Edict) -> str:
    return utils.vtos(ent.s.origin)


def _remove_in_deathmatch(game: "Game", ent: Edict) -> bool:
    if game.deathmatch.value:
        utils.free_edict(game, ent)
        return True
    return False


def _temp_entity(game: "Game", event: int, origin: Any, multicast: int,
                 *fields: tuple[str, Any]) -> None:
    """A temporary entity at origin: the event, then the fields, then the position."""
    gi = game.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(event)
    for kind, value in fields:
        getattr(gi, kind)(value)
    gi.multicast(origin, multicast)


# target_temp_entity: fires a temporary entity, "style" its event


def use_target_tent(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    _temp_entity(game, ent.style, ent.s.origin, Multicast.PVS, ("write_position", ent.s.origin))


def spawn_target_temp_entity(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.use = use_target_tent


# target_speaker: plays a sound, or switches a looped one


def use_target_speaker(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    if ent.spawnflags & (SPEAKER_LOOPED_ON | SPEAKER_LOOPED_OFF):
        ent.s.sound = 0 if ent.s.sound else ent.noise_index
        return
    channel = CHAN_VOICE
    if ent.spawnflags & SPEAKER_RELIABLE:
        channel |= CHAN_RELIABLE
    # positioned: the speaker is invisible, so it isn't sent to the clients
    game.gi.positioned_sound(ent.s.origin, ent, channel, ent.noise_index, ent.volume,
                             ent.attenuation, 0)


def spawn_target_speaker(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    noise = game.spawn_temp.noise
    if not noise:
        game.gi.dprintf("target_speaker with no noise set at %s\n", _origin(ent))
        return
    ent.noise_index = game.gi.soundindex(noise if ".wav" in noise else f"{noise}.wav")
    if not ent.volume:
        ent.volume = 1.0
    if not ent.attenuation:
        ent.attenuation = 1.0
    elif ent.attenuation == -1:  # -1 is none: 0 is the default, 1
        ent.attenuation = 0
    if ent.spawnflags & SPEAKER_LOOPED_ON:
        ent.s.sound = ent.noise_index
    ent.use = use_target_speaker
    # linked for its areas and clusters: the server sends the sound by them
    game.gi.linkentity(ent)


# target_help: sets the help computer's objectives


def apply_help_message(game: "Game", message: str | None, primary: int) -> None:
    if message is None:
        return
    persistent = game.persistent
    field = "helpmessage1" if primary else "helpmessage2"
    if getattr(persistent, field) == message:
        return
    setattr(persistent, field, message[:HELP_MESSAGE_SIZE - 2])  # the C's Q_strlcpy(sz - 1)
    persistent.helpchanged += 1


def target_help_think(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    apply_help_message(game, ent.message, ent.spawnflags & HELP_PRIMARY)
    ent.think = None


def use_target_help(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    if game.level.time > HELP_THINK_DELAY:
        apply_help_message(game, ent.message, ent.spawnflags & HELP_PRIMARY)
    else:
        # Yamagi: while the level loads the change waits, or it would leak into
        # the game state that save games keep
        ent.think = target_help_think
        ent.nextthink = HELP_THINK_DELAY


def spawn_target_help(game: "Game", ent: Edict) -> None:
    if not ent or _remove_in_deathmatch(game, ent):
        return
    if not ent.message:
        game.gi.dprintf("%s with no message at %s\n", ent.classname, _origin(ent))
        utils.free_edict(game, ent)
        return
    ent.use = use_target_help


# target_secret and target_goal: counted for the help computer


def use_target_secret(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    game.gi.sound(ent, CHAN_VOICE, ent.noise_index, 1, ATTN_NORM, 0)
    game.level.found_secrets += 1
    utils.use_targets(game, ent, activator)
    utils.free_edict(game, ent)


def _counted(game: "Game", ent: Edict) -> None:
    if not game.spawn_temp.noise:
        game.spawn_temp.noise = SECRET_SOUND
    ent.noise_index = game.gi.soundindex(game.spawn_temp.noise)
    ent.svflags = SVF_NOCLIENT


def spawn_target_secret(game: "Game", ent: Edict) -> None:
    if not ent or _remove_in_deathmatch(game, ent):
        return
    ent.use = use_target_secret
    _counted(game, ent)
    game.level.total_secrets += 1
    # a map's bug: this secret has no message
    if text.caseless_equal(game.level.mapname, "mine3") and tuple(ent.s.origin) == (
            280, -2048, -624):
        ent.message = "You have found a secret area."


def use_target_goal(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    level = game.level
    game.gi.sound(ent, CHAN_VOICE, ent.noise_index, 1, ATTN_NORM, 0)
    level.found_goals += 1
    if level.found_goals == level.total_goals:
        game.gi.configstring(CS_CDTRACK, "0")  # the music stops
    utils.use_targets(game, ent, activator)
    utils.free_edict(game, ent)


def spawn_target_goal(game: "Game", ent: Edict) -> None:
    if not ent or _remove_in_deathmatch(game, ent):
        return
    ent.use = use_target_goal
    _counted(game, ent)
    game.level.total_goals += 1


# target_explosion: an explosion with radius damage, after "delay"


def target_explosion_explode(game: "Game", self: Edict) -> None:
    if not self:
        return
    _temp_entity(game, TempEvent.EXPLOSION1, self.s.origin, Multicast.PHS,
                 ("write_position", self.s.origin))
    combat.deal_radius_damage(game, self, self.activator, self.dmg, None, self.dmg + 40,
                            MOD_EXPLOSIVE)
    # the targets now: the delay was the explosion's
    delay, self.delay = self.delay, 0
    utils.use_targets(game, self, self.activator)
    self.delay = delay


def use_target_explosion(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    self.activator = activator
    if not self.delay:
        target_explosion_explode(game, self)
        return
    self.think = target_explosion_explode
    self.nextthink = game.level.time + self.delay


def spawn_target_explosion(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.use = use_target_explosion
    ent.svflags = SVF_NOCLIENT


# target_changelevel: the level's exit


def use_target_changelevel(game: "Game", self: Edict, other: Edict,
                           activator: Edict | None) -> None:
    if not self or not other:
        return
    level, edicts = game.level, game.edicts
    if level.intermissiontime:
        return  # already exiting
    if not game.deathmatch.value and not game.coop.value and edicts[1].health <= 0:
        return  # not when the player is dead
    if (game.deathmatch.value and not (int(game.dmflags.value) & DF_ALLOW_EXIT)
            and other is not edicts[0]):
        # no exiting deathmatch: whoever tries dies. The port spared the first
        # player instead of the world
        combat.deal_damage(game, other, self, self, vectors.ORIGIN, other.s.origin,
                          vectors.ORIGIN, 10 * other.max_health, 1000, 0, MOD_EXIT)
        return
    if game.deathmatch.value and activator and activator.client:
        game.gi.bprintf(PRINT_HIGH, "%s exited the level.\n",
                        activator.client.pers.netname)
    if "*" in self.map:  # a new unit: the cross-level triggers are cleared
        game.persistent.serverflags &= ~SFL_CROSS_TRIGGER_MASK
    p_hud.begin_intermission(game, self)


def spawn_target_changelevel(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if not ent.map:
        game.gi.dprintf("target_changelevel with no map at %s\n", _origin(ent))
        utils.free_edict(game, ent)
        return
    # a map's bug: fact1's secret exit goes to fact3's secret spot
    if (text.caseless_equal(game.level.mapname, "fact1")
            and text.caseless_equal(ent.map, "fact3")):
        ent.map = "fact3$secret1"
    ent.use = use_target_changelevel
    ent.svflags = SVF_NOCLIENT


# target_splash: a splash of particles, "sounds" its kind


def use_target_splash(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self or not activator:
        return
    _temp_entity(game, TempEvent.SPLASH, self.s.origin, Multicast.PVS, ("write_byte", self.count),
                 ("write_position", self.s.origin), ("write_dir", self.movedir),
                 ("write_byte", self.sounds))
    if self.dmg:
        combat.deal_radius_damage(game, self, activator, self.dmg, None, self.dmg + 40,
                                MOD_SPLASH)


def spawn_target_splash(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.use = use_target_splash
    utils.set_movedir(self)
    if not self.count:
        self.count = 32
    self.svflags = SVF_NOCLIENT


# target_spawner: spawns its target's class, thrown at "speed"

FACT2_BAD_SPAWNER = (-1504, 512, 72)


def use_target_spawner(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    ent = utils.spawn(game)
    ent.classname = self.target
    ent.s.origin[:] = self.s.origin
    ent.s.angles[:] = self.s.angles
    spawn.call_spawn(game, ent)
    game.gi.unlinkentity(ent)
    utils.kill_box(game, ent)
    game.gi.linkentity(ent)
    if self.speed:
        ent.velocity[:] = self.movedir


def spawn_target_spawner(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.use = use_target_spawner
    self.svflags = SVF_NOCLIENT
    # a map's bug (from KMQuake2): fact2's spawner is in the floor
    if text.caseless_equal(game.level.mapname, "fact2") and vectors.vectors_equal(
            self.s.origin, np.array(FACT2_BAD_SPAWNER, dtype=np.float32)):
        up = np.array((0, 0, 1), dtype=np.float32)
        vectors.vector_ma(self.s.origin, -8, up, self.s.origin)
    if self.speed:
        utils.set_movedir(self)
        vectors.vector_scale(self.movedir, self.speed, self.movedir)


# target_blaster: fires a blaster bolt


def use_target_blaster(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    shots.fire_blaster(game, self, self.s.origin, self.movedir, self.dmg, self.speed,
                       EF_BLASTER, MOD_TARGET_BLASTER)
    game.gi.sound(self, CHAN_VOICE, self.noise_index, 1, ATTN_NORM, 0)


def spawn_target_blaster(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.use = use_target_blaster
    utils.set_movedir(self)
    self.noise_index = game.gi.soundindex("weapons/laser2.wav")
    if not self.dmg:
        self.dmg = 15
    if not self.speed:
        self.speed = 1000
    self.svflags = SVF_NOCLIENT


# the cross-level triggers: a unit's levels pass flags in the server flags


def trigger_crosslevel_trigger_use(game: "Game", self: Edict, other: Edict,
                                   activator: Edict | None) -> None:
    if not self or not activator:
        return
    game.persistent.serverflags |= self.spawnflags
    utils.use_targets(game, self, activator)
    utils.free_edict(game, self)


def spawn_target_crosslevel_trigger(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.svflags = SVF_NOCLIENT
    self.use = trigger_crosslevel_trigger_use


def target_crosslevel_target_think(game: "Game", self: Edict) -> None:
    """Fires once the level starts if all its flags are set."""
    if not self:
        return
    if self.spawnflags == (game.persistent.serverflags & SFL_CROSS_TRIGGER_MASK
                           & self.spawnflags):
        utils.use_targets(game, self, self)
        utils.free_edict(game, self)


def spawn_target_crosslevel_target(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.delay:
        self.delay = 1
    self.svflags = SVF_NOCLIENT
    self.think = target_crosslevel_target_think
    self.nextthink = game.level.time + self.delay


# target_laser: a beam that hurts what it passes through, aimed at its target


def target_laser_think(game: "Game", self: Edict) -> None:
    if not self:
        return
    gi = game.gi
    sparks = 8 if self.spawnflags & LASER_SPARKS else 4
    if self.enemy:
        # follows the target; sparks once more when it moves
        last_movedir = self.movedir.copy()
        point = vectors.ORIGIN.copy()
        vectors.vector_ma(self.enemy.absmin, 0.5, self.enemy.size, point)
        vectors.vector_subtract(point, self.s.origin, self.movedir)
        vectors.vector_normalize(self.movedir)
        if not vectors.vectors_equal(self.movedir, last_movedir):
            self.spawnflags |= LASER_SPARKS
    ignore = self
    start = self.s.origin.copy()
    end = vectors.ORIGIN.copy()
    vectors.vector_ma(start, LASER_RANGE, self.movedir, end)
    while True:
        trace = gi.trace(start, None, None, end, ignore, LASER_CONTENTS)
        hit = trace.ent
        if not hit:
            break
        if hit.takedamage and not (hit.flags & FL_IMMUNE_LASER):
            combat.deal_damage(game, hit, self, self.activator, self.movedir, trace.endpos,
                              vectors.ORIGIN, self.dmg, 1, DAMAGE_ENERGY,
                              MOD_TARGET_LASER)
        # through monsters and players, to the first other thing
        if not (hit.svflags & SVF_MONSTER) and not hit.client:
            if self.spawnflags & LASER_SPARKS:
                self.spawnflags &= ~LASER_SPARKS
                _temp_entity(game, TempEvent.LASER_SPARKS, trace.endpos, Multicast.PVS,
                             ("write_byte", sparks), ("write_position", trace.endpos),
                             ("write_dir", trace.plane.normal), ("write_byte", self.s.skinnum))
            break
        ignore = hit
        start[:] = trace.endpos
    self.s.old_origin[:] = trace.endpos  # the beam's end
    self.nextthink = game.level.time + FRAMETIME


def target_laser_on(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.activator:
        self.activator = self
    self.spawnflags |= LASER_SPARKS | LASER_ON
    self.svflags &= ~SVF_NOCLIENT
    target_laser_think(game, self)


def target_laser_off(self: Edict) -> None:
    if not self:
        return
    self.spawnflags &= ~LASER_ON
    self.svflags |= SVF_NOCLIENT
    self.nextthink = 0


def target_laser_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self or not activator:
        return
    self.activator = activator
    if self.spawnflags & LASER_ON:
        target_laser_off(self)
    else:
        target_laser_on(game, self)


def target_laser_start(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_NONE
    self.solid = SOLID_NOT
    self.s.renderfx |= RF_BEAM | RF_TRANSLUCENT
    self.s.modelindex = 1  # must be non-zero to be sent
    self.s.frame = 16 if self.spawnflags & LASER_FAT else 4  # the diameter
    for flag, skin in LASER_COLOURS:
        if self.spawnflags & flag:
            self.s.skinnum = skin
            break
    if not self.enemy:
        if self.target:
            ent = utils.find(game, None, "targetname", self.target)
            if not ent:
                game.gi.dprintf("%s at %s: %s is a bad target\n", self.classname,
                                _origin(self), self.target)
            self.enemy = ent
        else:
            utils.set_movedir(self)
    self.use = target_laser_use
    self.think = target_laser_think
    if not self.dmg:
        self.dmg = 1
    self.mins[:] = (-8, -8, -8)
    self.maxs[:] = (8, 8, 8)
    game.gi.linkentity(self)
    if self.spawnflags & LASER_ON:
        target_laser_on(game, self)
    else:
        target_laser_off(self)


def spawn_target_laser(game: "Game", self: Edict) -> None:
    if not self:
        return
    # it starts a second in, once everything else has spawned
    self.think = target_laser_start
    self.nextthink = game.level.time + 1


# target_lightramp: ramps a light's style between two letters over "speed"
# seconds; movedir holds the ramp: the start, the end and the step a frame


def target_lightramp_think(game: "Game", self: Edict) -> None:
    if not self:
        return
    level = game.level
    elapsed = level.time - self.timestamp
    style = chr(ord("a") + int(self.movedir[0] + elapsed / FRAMETIME * self.movedir[2]))
    game.gi.configstring(CS_LIGHTS + self.enemy.style, style)
    if elapsed < self.speed:
        self.nextthink = level.time + FRAMETIME
    elif self.spawnflags & LIGHTRAMP_TOGGLE:
        # the next use ramps back
        self.movedir[0], self.movedir[1] = self.movedir[1], self.movedir[0]
        self.movedir[2] *= -1


def target_lightramp_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    gi = game.gi
    if not self.enemy:
        # the last light among the targets
        ent = None
        while ent := utils.find(game, ent, "targetname", self.target):
            if ent.classname != "light":
                gi.dprintf("%s at %s ", self.classname, _origin(self))
                gi.dprintf("target %s (%s at %s) is not a light\n", self.target, ent.classname,
                           _origin(ent))
            else:
                self.enemy = ent
        if not self.enemy:
            gi.dprintf("%s target %s not found at %s\n", self.classname, self.target,
                       _origin(self))
            utils.free_edict(game, self)
            return
    self.timestamp = game.level.time
    target_lightramp_think(game, self)


def _valid_ramp(message: str | None) -> bool:
    """Two different letters, a to z."""
    return (bool(message) and len(message) == 2 and all("a" <= c <= "z" for c in message)
            and message[0] != message[1])


def spawn_target_lightramp(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not _valid_ramp(self.message):
        game.gi.dprintf("target_lightramp has bad ramp (%s) at %s\n", self.message,
                        _origin(self))
        utils.free_edict(game, self)
        return
    if _remove_in_deathmatch(game, self):
        return
    if not self.target:
        game.gi.dprintf("%s with no target at %s\n", self.classname, _origin(self))
        utils.free_edict(game, self)
        return
    self.svflags |= SVF_NOCLIENT
    self.use = target_lightramp_use
    self.think = target_lightramp_think
    self.movedir[0] = ord(self.message[0]) - ord("a")
    self.movedir[1] = ord(self.message[1]) - ord("a")
    self.movedir[2] = (self.movedir[1] - self.movedir[0]) / (self.speed / FRAMETIME)


# target_earthquake: shakes the players on the ground for "count" seconds


def target_earthquake_think(game: "Game", self: Edict) -> None:
    if not self:
        return
    level = game.level
    if self.last_move_time < level.time:
        game.gi.positioned_sound(self.s.origin, self, CHAN_AUTO, self.noise_index,
                                 1.0, ATTN_NONE, 0)
        self.last_move_time = level.time + 0.5
    edicts = game.edicts
    for index in range(1, game.exports.num_edicts):
        ent = edicts[index]
        if not ent.inuse or not ent.client or not ent.groundentity:
            continue
        ent.groundentity = None
        ent.velocity[0] += crandom(game) * 150
        ent.velocity[1] += crandom(game) * 150
        ent.velocity[2] = self.speed * (100.0 / ent.mass)
    if level.time < self.timestamp:
        self.nextthink = level.time + FRAMETIME


def target_earthquake_use(game: "Game", self: Edict, other: Edict,
                          activator: Edict | None) -> None:
    if not self or not activator:
        return
    level = game.level
    self.timestamp = level.time + self.count
    self.nextthink = level.time + FRAMETIME
    self.activator = activator
    self.last_move_time = 0


def spawn_target_earthquake(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.targetname:
        game.gi.dprintf("untargeted %s at %s\n", self.classname, _origin(self))
    if not self.count:
        self.count = 5
    if not self.speed:
        self.speed = 200
    self.svflags |= SVF_NOCLIENT
    self.think = target_earthquake_think
    self.use = target_earthquake_use
    self.noise_index = game.gi.soundindex("world/quake.wav")
