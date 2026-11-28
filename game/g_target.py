"""The targets (Yamagi's g_target.c): the point entities that do something when
used: temporary effects, speakers, the help computer's messages, secrets and
goals, explosions, the level's exits, splashes, spawners, blasters, the
cross-level triggers, lasers, light ramps and earthquakes.

The spawn functions and the callbacks keep their C names: the spawn table and
the save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.shared import shared as shared_c
from game import g_combat, g_main, g_spawn, g_utils, g_weapon
from game.header import local
from game.header.game import SOLID_NOT, SVF_MONSTER, SVF_NOCLIENT
from game.player import hud as p_hud

MULTICAST_PVS = shared.multicast_t.MULTICAST_PVS.value
MULTICAST_PHS = shared.multicast_t.MULTICAST_PHS.value
TE_EXPLOSION1 = shared.temp_event_t.TE_EXPLOSION1.value
TE_SPLASH = shared.temp_event_t.TE_SPLASH.value
TE_LASER_SPARKS = shared.temp_event_t.TE_LASER_SPARKS.value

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
LASER_CONTENTS = shared.CONTENTS_SOLID | shared.CONTENTS_MONSTER | shared.CONTENTS_DEADMONSTER


def _origin(ent: Any) -> str:
    return g_utils.vtos(ent.s.origin)


def _remove_in_deathmatch(ent: Any) -> bool:
    if g_main.deathmatch.value:
        g_utils.G_FreeEdict(ent)
        return True
    return False


def _temp_entity(event: int, origin: Any, multicast: int, *fields: tuple[str, Any]) -> None:
    """A temporary entity at origin: the event, then the fields, then the position."""
    gi = g_main.gi
    gi.WriteByte(local.svc_temp_entity)
    gi.WriteByte(event)
    for kind, value in fields:
        getattr(gi, kind)(value)
    gi.multicast(origin, multicast)


# target_temp_entity: fires a temporary entity, "style" its event


def Use_Target_Tent(ent: Any, other: Any, activator: Any) -> None:  # noqa: N802
    if not ent:
        return
    _temp_entity(ent.style, ent.s.origin, MULTICAST_PVS, ("WritePosition", ent.s.origin))


def SP_target_temp_entity(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    ent.use = Use_Target_Tent


# target_speaker: plays a sound, or switches a looped one


def Use_Target_Speaker(ent: Any, other: Any, activator: Any) -> None:  # noqa: N802
    if not ent:
        return
    if ent.spawnflags & (SPEAKER_LOOPED_ON | SPEAKER_LOOPED_OFF):
        ent.s.sound = 0 if ent.s.sound else ent.noise_index
        return
    channel = shared.CHAN_VOICE
    if ent.spawnflags & SPEAKER_RELIABLE:
        channel |= shared.CHAN_RELIABLE
    # positioned: the speaker is invisible, so it isn't sent to the clients
    g_main.gi.positioned_sound(ent.s.origin, ent, channel, ent.noise_index, ent.volume,
                               ent.attenuation, 0)


def SP_target_speaker(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    noise = g_main.st.noise
    if not noise:
        g_main.gi.dprintf("target_speaker with no noise set at %s\n", _origin(ent))
        return
    ent.noise_index = g_main.gi.soundindex(noise if ".wav" in noise else f"{noise}.wav")
    if not ent.volume:
        ent.volume = 1.0
    if not ent.attenuation:
        ent.attenuation = 1.0
    elif ent.attenuation == -1:  # -1 is none: 0 is the default, 1
        ent.attenuation = 0
    if ent.spawnflags & SPEAKER_LOOPED_ON:
        ent.s.sound = ent.noise_index
    ent.use = Use_Target_Speaker
    # linked for its areas and clusters: the server sends the sound by them
    g_main.gi.linkentity(ent)


# target_help: sets the help computer's objectives


def apply_help_message(message: str | None, primary: int) -> None:
    if message is None:
        return
    game = g_main.game
    field = "helpmessage1" if primary else "helpmessage2"
    if getattr(game, field) == message:
        return
    setattr(game, field, message[:HELP_MESSAGE_SIZE - 2])  # the C's Q_strlcpy(sz - 1)
    game.helpchanged += 1


def Target_Help_Think(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    apply_help_message(ent.message, ent.spawnflags & HELP_PRIMARY)
    ent.think = None


def Use_Target_Help(ent: Any, other: Any, activator: Any) -> None:  # noqa: N802
    if not ent:
        return
    if g_main.level.time > HELP_THINK_DELAY:
        apply_help_message(ent.message, ent.spawnflags & HELP_PRIMARY)
    else:
        # Yamagi: while the level loads the change waits, or it would leak into
        # the game state that save games keep
        ent.think = Target_Help_Think
        ent.nextthink = HELP_THINK_DELAY


def SP_target_help(ent: Any) -> None:  # noqa: N802
    if not ent or _remove_in_deathmatch(ent):
        return
    if not ent.message:
        g_main.gi.dprintf("%s with no message at %s\n", ent.classname, _origin(ent))
        g_utils.G_FreeEdict(ent)
        return
    ent.use = Use_Target_Help


# target_secret and target_goal: counted for the help computer


def use_target_secret(ent: Any, other: Any, activator: Any) -> None:
    if not ent:
        return
    g_main.gi.sound(ent, shared.CHAN_VOICE, ent.noise_index, 1, shared.ATTN_NORM, 0)
    g_main.level.found_secrets += 1
    g_utils.G_UseTargets(ent, activator)
    g_utils.G_FreeEdict(ent)


def _counted(ent: Any) -> None:
    if not g_main.st.noise:
        g_main.st.noise = SECRET_SOUND
    ent.noise_index = g_main.gi.soundindex(g_main.st.noise)
    ent.svflags = SVF_NOCLIENT


def SP_target_secret(ent: Any) -> None:  # noqa: N802
    if not ent or _remove_in_deathmatch(ent):
        return
    ent.use = use_target_secret
    _counted(ent)
    g_main.level.total_secrets += 1
    # a map's bug: this secret has no message
    if shared_c.Q_stricmp(g_main.level.mapname, "mine3") == 0 and tuple(ent.s.origin) == (
            280, -2048, -624):
        ent.message = "You have found a secret area."


def use_target_goal(ent: Any, other: Any, activator: Any) -> None:
    if not ent:
        return
    level = g_main.level
    g_main.gi.sound(ent, shared.CHAN_VOICE, ent.noise_index, 1, shared.ATTN_NORM, 0)
    level.found_goals += 1
    if level.found_goals == level.total_goals:
        g_main.gi.configstring(shared.CS_CDTRACK, "0")  # the music stops
    g_utils.G_UseTargets(ent, activator)
    g_utils.G_FreeEdict(ent)


def SP_target_goal(ent: Any) -> None:  # noqa: N802
    if not ent or _remove_in_deathmatch(ent):
        return
    ent.use = use_target_goal
    _counted(ent)
    g_main.level.total_goals += 1


# target_explosion: an explosion with radius damage, after "delay"


def target_explosion_explode(self: Any) -> None:
    if not self:
        return
    _temp_entity(TE_EXPLOSION1, self.s.origin, MULTICAST_PHS, ("WritePosition", self.s.origin))
    g_combat.T_RadiusDamage(self, self.activator, self.dmg, None, self.dmg + 40,
                            local.MOD_EXPLOSIVE)
    # the targets now: the delay was the explosion's
    delay, self.delay = self.delay, 0
    g_utils.G_UseTargets(self, self.activator)
    self.delay = delay


def use_target_explosion(self: Any, other: Any, activator: Any) -> None:
    self.activator = activator
    if not self.delay:
        target_explosion_explode(self)
        return
    self.think = target_explosion_explode
    self.nextthink = g_main.level.time + self.delay


def SP_target_explosion(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    ent.use = use_target_explosion
    ent.svflags = SVF_NOCLIENT


# target_changelevel: the level's exit


def use_target_changelevel(self: Any, other: Any, activator: Any) -> None:
    if not self or not other:
        return
    level, edicts = g_main.level, g_main.g_edicts
    if level.intermissiontime:
        return  # already exiting
    if not g_main.deathmatch.value and not g_main.coop.value and edicts[1].health <= 0:
        return  # not when the player is dead
    if (g_main.deathmatch.value and not (int(g_main.dmflags.value) & shared.DF_ALLOW_EXIT)
            and other is not edicts[0]):
        # no exiting deathmatch: whoever tries dies. The port spared the first
        # player instead of the world
        g_combat.T_Damage(other, self, self, shared_c.vec3_origin, other.s.origin,
                          shared_c.vec3_origin, 10 * other.max_health, 1000, 0, local.MOD_EXIT)
        return
    if g_main.deathmatch.value and activator and activator.client:
        g_main.gi.bprintf(shared.PRINT_HIGH, "%s exited the level.\n",
                          activator.client.pers.netname)
    if "*" in self.map:  # a new unit: the cross-level triggers are cleared
        g_main.game.serverflags &= ~local.SFL_CROSS_TRIGGER_MASK
    p_hud.begin_intermission(self)


def SP_target_changelevel(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    if not ent.map:
        g_main.gi.dprintf("target_changelevel with no map at %s\n", _origin(ent))
        g_utils.G_FreeEdict(ent)
        return
    # a map's bug: fact1's secret exit goes to fact3's secret spot
    if (shared_c.Q_stricmp(g_main.level.mapname, "fact1") == 0
            and shared_c.Q_stricmp(ent.map, "fact3") == 0):
        ent.map = "fact3$secret1"
    ent.use = use_target_changelevel
    ent.svflags = SVF_NOCLIENT


# target_splash: a splash of particles, "sounds" its kind


def use_target_splash(self: Any, other: Any, activator: Any) -> None:
    if not self or not activator:
        return
    _temp_entity(TE_SPLASH, self.s.origin, MULTICAST_PVS, ("WriteByte", self.count),
                 ("WritePosition", self.s.origin), ("WriteDir", self.movedir),
                 ("WriteByte", self.sounds))
    if self.dmg:
        g_combat.T_RadiusDamage(self, activator, self.dmg, None, self.dmg + 40,
                                local.MOD_SPLASH)


def SP_target_splash(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.use = use_target_splash
    g_utils.G_SetMovedir(self.s.angles, self.movedir)
    if not self.count:
        self.count = 32
    self.svflags = SVF_NOCLIENT


# target_spawner: spawns its target's class, thrown at "speed"

FACT2_BAD_SPAWNER = (-1504, 512, 72)


def use_target_spawner(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    ent = g_utils.G_Spawn()
    ent.classname = self.target
    ent.s.origin[:] = self.s.origin
    ent.s.angles[:] = self.s.angles
    g_spawn.ED_CallSpawn(ent)
    g_main.gi.unlinkentity(ent)
    g_utils.KillBox(ent)
    g_main.gi.linkentity(ent)
    if self.speed:
        ent.velocity[:] = self.movedir


def SP_target_spawner(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.use = use_target_spawner
    self.svflags = SVF_NOCLIENT
    # a map's bug (from KMQuake2): fact2's spawner is in the floor
    if not shared_c.Q_stricmp(g_main.level.mapname, "fact2") and shared_c.VectorCompare(
            self.s.origin, np.array(FACT2_BAD_SPAWNER, dtype=np.float32)):
        up = np.array((0, 0, 1), dtype=np.float32)
        shared_c.VectorMA(self.s.origin, -8, up, self.s.origin)
    if self.speed:
        g_utils.G_SetMovedir(self.s.angles, self.movedir)
        shared_c.VectorScale(self.movedir, self.speed, self.movedir)


# target_blaster: fires a blaster bolt


def use_target_blaster(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    g_weapon.fire_blaster(self, self.s.origin, self.movedir, self.dmg, self.speed,
                          shared.EF_BLASTER, local.MOD_TARGET_BLASTER)
    g_main.gi.sound(self, shared.CHAN_VOICE, self.noise_index, 1, shared.ATTN_NORM, 0)


def SP_target_blaster(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.use = use_target_blaster
    g_utils.G_SetMovedir(self.s.angles, self.movedir)
    self.noise_index = g_main.gi.soundindex("weapons/laser2.wav")
    if not self.dmg:
        self.dmg = 15
    if not self.speed:
        self.speed = 1000
    self.svflags = SVF_NOCLIENT


# the cross-level triggers: a unit's levels pass flags in the server flags


def trigger_crosslevel_trigger_use(self: Any, other: Any, activator: Any) -> None:
    if not self or not activator:
        return
    g_main.game.serverflags |= self.spawnflags
    g_utils.G_UseTargets(self, activator)
    g_utils.G_FreeEdict(self)


def SP_target_crosslevel_trigger(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.svflags = SVF_NOCLIENT
    self.use = trigger_crosslevel_trigger_use


def target_crosslevel_target_think(self: Any) -> None:
    """Fires once the level starts if all its flags are set."""
    if not self:
        return
    if self.spawnflags == (g_main.game.serverflags & local.SFL_CROSS_TRIGGER_MASK
                           & self.spawnflags):
        g_utils.G_UseTargets(self, self)
        g_utils.G_FreeEdict(self)


def SP_target_crosslevel_target(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if not self.delay:
        self.delay = 1
    self.svflags = SVF_NOCLIENT
    self.think = target_crosslevel_target_think
    self.nextthink = g_main.level.time + self.delay


# target_laser: a beam that hurts what it passes through, aimed at its target


def target_laser_think(self: Any) -> None:
    if not self:
        return
    gi = g_main.gi
    sparks = 8 if self.spawnflags & LASER_SPARKS else 4
    if self.enemy:
        # follows the target; sparks once more when it moves
        last_movedir = self.movedir.copy()
        point = shared_c.vec3_origin.copy()
        shared_c.VectorMA(self.enemy.absmin, 0.5, self.enemy.size, point)
        shared.VectorSubtract(point, self.s.origin, self.movedir)
        shared_c.VectorNormalize(self.movedir)
        if not shared_c.VectorCompare(self.movedir, last_movedir):
            self.spawnflags |= LASER_SPARKS
    ignore = self
    start = self.s.origin.copy()
    end = shared_c.vec3_origin.copy()
    shared_c.VectorMA(start, LASER_RANGE, self.movedir, end)
    while True:
        trace = gi.trace(start, None, None, end, ignore, LASER_CONTENTS)
        hit = trace.ent
        if not hit:
            break
        if hit.takedamage and not (hit.flags & local.FL_IMMUNE_LASER):
            g_combat.T_Damage(hit, self, self.activator, self.movedir, trace.endpos,
                              shared_c.vec3_origin, self.dmg, 1, local.DAMAGE_ENERGY,
                              local.MOD_TARGET_LASER)
        # through monsters and players, to the first other thing
        if not (hit.svflags & SVF_MONSTER) and not hit.client:
            if self.spawnflags & LASER_SPARKS:
                self.spawnflags &= ~LASER_SPARKS
                _temp_entity(TE_LASER_SPARKS, trace.endpos, MULTICAST_PVS,
                             ("WriteByte", sparks), ("WritePosition", trace.endpos),
                             ("WriteDir", trace.plane.normal), ("WriteByte", self.s.skinnum))
            break
        ignore = hit
        start[:] = trace.endpos
    self.s.old_origin[:] = trace.endpos  # the beam's end
    self.nextthink = g_main.level.time + local.FRAMETIME


def target_laser_on(self: Any) -> None:
    if not self:
        return
    if not self.activator:
        self.activator = self
    self.spawnflags |= LASER_SPARKS | LASER_ON
    self.svflags &= ~SVF_NOCLIENT
    target_laser_think(self)


def target_laser_off(self: Any) -> None:
    if not self:
        return
    self.spawnflags &= ~LASER_ON
    self.svflags |= SVF_NOCLIENT
    self.nextthink = 0


def target_laser_use(self: Any, other: Any, activator: Any) -> None:
    if not self or not activator:
        return
    self.activator = activator
    if self.spawnflags & LASER_ON:
        target_laser_off(self)
    else:
        target_laser_on(self)


def target_laser_start(self: Any) -> None:
    if not self:
        return
    self.movetype = local.MOVETYPE_NONE
    self.solid = SOLID_NOT
    self.s.renderfx |= shared.RF_BEAM | shared.RF_TRANSLUCENT
    self.s.modelindex = 1  # must be non-zero to be sent
    self.s.frame = 16 if self.spawnflags & LASER_FAT else 4  # the diameter
    for flag, skin in LASER_COLOURS:
        if self.spawnflags & flag:
            self.s.skinnum = skin
            break
    if not self.enemy:
        if self.target:
            ent = g_utils.G_Find(None, "targetname", self.target)
            if not ent:
                g_main.gi.dprintf("%s at %s: %s is a bad target\n", self.classname,
                                  _origin(self), self.target)
            self.enemy = ent
        else:
            g_utils.G_SetMovedir(self.s.angles, self.movedir)
    self.use = target_laser_use
    self.think = target_laser_think
    if not self.dmg:
        self.dmg = 1
    self.mins[:] = (-8, -8, -8)
    self.maxs[:] = (8, 8, 8)
    g_main.gi.linkentity(self)
    if self.spawnflags & LASER_ON:
        target_laser_on(self)
    else:
        target_laser_off(self)


def SP_target_laser(self: Any) -> None:  # noqa: N802
    if not self:
        return
    # it starts a second in, once everything else has spawned
    self.think = target_laser_start
    self.nextthink = g_main.level.time + 1


# target_lightramp: ramps a light's style between two letters over "speed"
# seconds; movedir holds the ramp: the start, the end and the step a frame


def target_lightramp_think(self: Any) -> None:
    if not self:
        return
    level = g_main.level
    elapsed = level.time - self.timestamp
    style = chr(ord("a") + int(self.movedir[0] + elapsed / local.FRAMETIME * self.movedir[2]))
    g_main.gi.configstring(shared.CS_LIGHTS + self.enemy.style, style)
    if elapsed < self.speed:
        self.nextthink = level.time + local.FRAMETIME
    elif self.spawnflags & LIGHTRAMP_TOGGLE:
        # the next use ramps back
        self.movedir[0], self.movedir[1] = self.movedir[1], self.movedir[0]
        self.movedir[2] *= -1


def target_lightramp_use(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    gi = g_main.gi
    if not self.enemy:
        # the last light among the targets
        ent = None
        while ent := g_utils.G_Find(ent, "targetname", self.target):
            if ent.classname != "light":
                gi.dprintf("%s at %s ", self.classname, _origin(self))
                gi.dprintf("target %s (%s at %s) is not a light\n", self.target, ent.classname,
                           _origin(ent))
            else:
                self.enemy = ent
        if not self.enemy:
            gi.dprintf("%s target %s not found at %s\n", self.classname, self.target,
                       _origin(self))
            g_utils.G_FreeEdict(self)
            return
    self.timestamp = g_main.level.time
    target_lightramp_think(self)


def _valid_ramp(message: str | None) -> bool:
    """Two different letters, a to z."""
    return (bool(message) and len(message) == 2 and all("a" <= c <= "z" for c in message)
            and message[0] != message[1])


def SP_target_lightramp(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if not _valid_ramp(self.message):
        g_main.gi.dprintf("target_lightramp has bad ramp (%s) at %s\n", self.message,
                          _origin(self))
        g_utils.G_FreeEdict(self)
        return
    if _remove_in_deathmatch(self):
        return
    if not self.target:
        g_main.gi.dprintf("%s with no target at %s\n", self.classname, _origin(self))
        g_utils.G_FreeEdict(self)
        return
    self.svflags |= SVF_NOCLIENT
    self.use = target_lightramp_use
    self.think = target_lightramp_think
    self.movedir[0] = ord(self.message[0]) - ord("a")
    self.movedir[1] = ord(self.message[1]) - ord("a")
    self.movedir[2] = (self.movedir[1] - self.movedir[0]) / (self.speed / local.FRAMETIME)


# target_earthquake: shakes the players on the ground for "count" seconds


def target_earthquake_think(self: Any) -> None:
    if not self:
        return
    level = g_main.level
    if self.last_move_time < level.time:
        g_main.gi.positioned_sound(self.s.origin, self, shared.CHAN_AUTO, self.noise_index,
                                   1.0, shared.ATTN_NONE, 0)
        self.last_move_time = level.time + 0.5
    edicts = g_main.g_edicts
    for index in range(1, g_main.glob.num_edicts):
        ent = edicts[index]
        if not ent.inuse or not ent.client or not ent.groundentity:
            continue
        ent.groundentity = None
        ent.velocity[0] += local.crandom() * 150
        ent.velocity[1] += local.crandom() * 150
        ent.velocity[2] = self.speed * (100.0 / ent.mass)
    if level.time < self.timestamp:
        self.nextthink = level.time + local.FRAMETIME


def target_earthquake_use(self: Any, other: Any, activator: Any) -> None:
    if not self or not activator:
        return
    level = g_main.level
    self.timestamp = level.time + self.count
    self.nextthink = level.time + local.FRAMETIME
    self.activator = activator
    self.last_move_time = 0


def SP_target_earthquake(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if not self.targetname:
        g_main.gi.dprintf("untargeted %s at %s\n", self.classname, _origin(self))
    if not self.count:
        self.count = 5
    if not self.speed:
        self.speed = 200
    self.svflags |= SVF_NOCLIENT
    self.think = target_earthquake_think
    self.use = target_earthquake_use
    self.noise_index = g_main.gi.soundindex("world/quake.wav")
