"""Temporary entities (Yamagi's cl_tempentities.c).

The server sends ``svc_temp_entity`` for short-lived effects that aren't
entities of their own: impacts, explosions, beams, lasers and the
"sustained" effects (steam, the widow's beam, the nuke) that run for a
while. ``TempEntities.parse`` reads one, through the ``TEMP_ENTITIES``
table of handlers; ``add_to_view`` adds what is still running to the
frame.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import scene
from quake2.client.particles import ParticleSystem
from quake2.client.vid import vid
from quake2.engine import printing, protocol
from quake2.engine.messages import SizeBuffer
from quake2.shared import rand, vectors
from quake2.shared.effects import (
    RF_BEAM,
    RF_FULLBRIGHT,
    RF_NOSHADOW,
    RF_TRANSLUCENT,
    RF_WEAPONMODEL,
    SPLASH_SPARKS,
    TempEvent,
)
from quake2.shared.game_api import ATTN_NONE, ATTN_NORM, ATTN_STATIC, CHAN_WEAPON

if TYPE_CHECKING:
    from quake2.client.main import Client

MAX_EXPLOSIONS = 64
MAX_BEAMS = 64
MAX_LASERS = 64
MAX_SUSTAINS = 32
NUM_FOOTSTEPS = 4

# the sounds the effects play, by name
SOUNDS = {
    "ric1": "world/ric1.wav",
    "ric2": "world/ric2.wav",
    "ric3": "world/ric3.wav",
    "lashit": "weapons/lashit.wav",
    "spark5": "world/spark5.wav",
    "spark6": "world/spark6.wav",
    "spark7": "world/spark7.wav",
    "railg": "weapons/railgf1a.wav",
    "rockexp": "weapons/rocklx1a.wav",
    "grenexp": "weapons/grenlx1a.wav",
    "watrexp": "weapons/xpld_wat.wav",
    "lightning": "weapons/tesla.wav",
    "disrexp": "weapons/disrupthit.wav",
}
# sounds only loaded ahead, for the player
PRECACHED_SOUNDS = ("player/land1.wav", "player/fall2.wav", "player/fall1.wav")
FOOTSTEP_SOUNDS = tuple(f"player/step{i + 1}.wav" for i in range(NUM_FOOTSTEPS))

# the models the effects draw, by name
MODELS = {
    "explode": "models/objects/explode/tris.md2",
    "smoke": "models/objects/smoke/tris.md2",
    "flash": "models/objects/flash/tris.md2",
    "parasite_segment": "models/monsters/parasite/segment/tris.md2",
    "grapple_cable": "models/ctf/segment/tris.md2",
    "parasite_tip": "models/monsters/parasite/tip/tris.md2",
    "explo4": "models/objects/r_explode/tris.md2",
    "bfg_explo": "sprites/s_bfg2.sp2",
    "powerscreen": "models/items/armor/effect/tris.md2",
    "explo4_big": "models/objects/r_explode2/tris.md2",
    "lightning": "models/proj/lightning/tris.md2",
    "heatbeam": "models/proj/beam/tris.md2",
}
# models and pictures only loaded ahead, registered in this order after
# `powerscreen` (the order models are registered in is kept)
PRECACHED_MODELS = (
    "models/objects/laser/tris.md2",
    "models/objects/grenade2/tris.md2",
    "models/weapons/v_machn/tris.md2",
    "models/weapons/v_handgr/tris.md2",
    "models/weapons/v_shotg2/tris.md2",
    "models/objects/gibs/bone/tris.md2",
    "models/objects/gibs/sm_meat/tris.md2",
    "models/objects/gibs/bone2/tris.md2",
)

PRECACHED_PICS = ("w_machinegun", "a_bullets", "i_health", "a_grenades")

# TE_SPLASH's colors, by the kind of splash
SPLASH_COLORS = (0x00, 0xE0, 0xB0, 0x50, 0xD0, 0xE0, 0xE8)
# Q2RTX's lights of explosions when path traced (ex_poly_light and
# ex_blaster_light): the colour, the sphere's radius and its height above
# the explosion, at even steps over its life, at EXPLOSION_LIGHT_INTENSITY
POLY_LIGHT_CURVE = np.array([
    (0.4, 0.2, 0.02, 12.5, 20.00),
    (0.351563, 0.175781, 0.017578, 15.0, 23.27),
    (0.30625, 0.153125, 0.015312, 20.0, 24.95),
    (0.264062, 0.132031, 0.013203, 22.5, 25.01),
    (0.225, 0.1125, 0.01125, 25.0, 27.53),
    (0.189063, 0.094531, 0.009453, 27.5, 28.55),
    (0.15625, 0.078125, 0.007813, 30.0, 30.80),
    (0.126563, 0.063281, 0.006328, 27.5, 40.43),
    (0.1, 0.05, 0.005, 25.0, 49.02),
    (0.076563, 0.038281, 0.003828, 22.5, 58.15),
    (0.05625, 0.028125, 0.002812, 20.0, 61.03),
    (0.039063, 0.019531, 0.001953, 17.5, 63.59),
    (0.025, 0.0125, 0.00125, 15.0, 66.47),
    (0.014063, 0.007031, 0.000703, 12.5, 71.34),
    (0.0, 0.0, 0.0, 10.0, 72.00),
], dtype=np.float32)
BLASTER_LIGHT_CURVE = np.array([
    (0.04, 0.02, 0.0, 5.0, 15.0),
    (0.2, 0.15, 0.01, 15.0, 15.0),
    (0.04, 0.02, 0.0, 5.0, 15.0),
], dtype=np.float32)
EXPLOSION_LIGHT_INTENSITY = 500.0
# the offset of the player's heat beam from the gun
PLAYER_HEATBEAM_OFFSET = np.array([2, 7, -3], dtype=np.float32)


class ExplosionType(Enum):
    FREE = 0
    EXPLOSION = 1
    MISC = 2  # fades out over its frames
    FLASH = 3  # lasts one frame
    MFLASH = 4
    POLY = 5  # the rocket and grenade fireballs
    POLY2 = 6
    # Q2RTX's blaster impact (ex_blaster): drawn and faded as MISC, with
    # its own light when path traced
    BLASTER = 7


EXPLOSION_LIGHT_CURVES = {
    ExplosionType.POLY: POLY_LIGHT_CURVE,
    ExplosionType.BLASTER: BLASTER_LIGHT_CURVE,
}


def _vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True, eq=False)
class Explosion:
    type: ExplosionType = ExplosionType.FREE
    ent: scene.Entity = field(default_factory=scene.Entity)
    frames: int = 0
    light: float = 0.0
    lightcolor: np.ndarray = field(default_factory=_vector)
    start: float = 0.0  # server time (ms)
    baseframe: int = 0
    frametime: int = 0  # ms a frame, 0 for Quake II's 100 (Q2RTX's sprites)


@dataclass(slots=True, eq=False)
class Beam:
    entity: int = 0
    dest_entity: int = 0
    model: Any = None
    endtime: int = 0
    offset: np.ndarray = field(default_factory=_vector)
    start: np.ndarray = field(default_factory=_vector)
    end: np.ndarray = field(default_factory=_vector)


@dataclass(slots=True, eq=False)
class Laser:
    ent: scene.Entity = field(default_factory=scene.Entity)
    endtime: int = 0


@dataclass(slots=True, eq=False)
class Sustain:
    """An effect that runs ``think`` every ``thinkinterval`` ms until ``endtime``."""

    id: int = 0  # 0 for a free slot
    type: int = 0
    endtime: int = 0
    nextthink: int = 0
    thinkinterval: int = 0
    org: np.ndarray = field(default_factory=_vector)
    dir: np.ndarray = field(default_factory=_vector)
    color: int = 0
    count: int = 0
    magnitude: int = 0
    think: Callable[["Sustain"], None] | None = None


def pitch_yaw(direction: np.ndarray) -> tuple[float, float]:
    """The pitch and yaw (degrees, 0 to 360) a beam along ``direction`` is drawn at."""
    if direction[1] == 0 and direction[0] == 0:
        return (90 if direction[2] > 0 else 270), 0
    if direction[0]:
        yaw = float(math.atan2(direction[1], direction[0])) * 180 / math.pi
    else:
        yaw = 90 if direction[1] > 0 else 270
    if yaw < 0:
        yaw += 360
    forward = math.sqrt(direction[0] * direction[0] + direction[1] * direction[1])
    pitch = float(math.atan2(direction[2], forward)) * -180.0 / math.pi
    if pitch < 0:
        pitch += 360
    return pitch, yaw


def impact_angles(direction: np.ndarray) -> tuple[float, float]:
    """The pitch and yaw of a blaster impact's model, facing out of the wall."""
    pitch = math.acos(direction[2]) / math.pi * 180
    if direction[0]:
        yaw = math.atan2(direction[1], direction[0]) / math.pi * 180
    elif direction[1] > 0:
        yaw = 90
    elif direction[1] < 0:
        yaw = 270
    else:
        yaw = 0
    return pitch, yaw


def beam_segments(length: float, model_length: float) -> tuple[int, float]:
    """How many models a beam of ``length`` is drawn with, and the step between them."""
    steps = math.ceil(length / model_length)
    # with one step the C divides by zero; the step only moves the origin
    # after the last segment is drawn, so 0 does the same
    step = (length - model_length) / (steps - 1) if steps != 1 else 0.0
    return steps, step


def _read_pos(msg: SizeBuffer) -> np.ndarray:
    pos = _vector()
    msg.read_pos(pos)
    return pos


def _read_dir(msg: SizeBuffer) -> np.ndarray:
    direction = _vector()
    msg.read_dir(direction)
    return direction


class TempEntities:
    """The running temporary effects, and the sounds and models they use."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.explosions = [Explosion() for _ in range(MAX_EXPLOSIONS)]
        self.beams = [Beam() for _ in range(MAX_BEAMS)]
        self.heat_beams = [Beam() for _ in range(MAX_BEAMS)]
        self.lasers = [Laser() for _ in range(MAX_LASERS)]
        self.sustains = [Sustain() for _ in range(MAX_SUSTAINS)]
        self.sounds: dict[str, Any] = dict.fromkeys(SOUNDS)
        self.footsteps: list[Any] = [None] * NUM_FOOTSTEPS
        self.models: dict[str, Any] = dict.fromkeys(MODELS)
        self.explosion_sprites: list[Any] = []
        # cl_explosion_sprites and cl_explosion_frametime, once there are sprites
        self.sprite_cvars: tuple[Any, Any] | None = None

    # --- loading and clearing

    def _hand_multiplier(self) -> float:
        """1 for a right-handed gun, -1 left-handed, 0 centred."""
        hand = self.client.cvars.hand
        if not hand:
            return 1.0
        return {1: -1.0, 2: 0.0}.get(hand.value, 1.0)

    def _apply_beam_offset(self, offset: np.ndarray, hand: float, out: np.ndarray) -> None:
        cl = self.client.level
        vectors.vector_ma(out, hand * offset[0], cl.v_right, out)
        vectors.vector_ma(out, offset[1], cl.v_forward, out)
        vectors.vector_ma(out, offset[2], cl.v_up, out)
        if hand == 0.0:
            vectors.vector_ma(out, -1, cl.v_up, out)

    def _gun_position(self, offset: np.ndarray, hand: float, out: np.ndarray) -> None:
        """Where the player's gun is, lerped as the view is, plus a beam's offset."""
        cl = self.client.level
        ps = cl.frame.player_state
        oldframe = cl.frames[(cl.frame.server_frame - 1) & protocol.UPDATE_MASK]
        if oldframe.server_frame != cl.frame.server_frame - 1 or not oldframe.valid:
            # the previous frame was dropped or invalid
            oldframe = cl.frame
        ops = oldframe.player_state
        for i in range(3):
            out[i] = (cl.refdef.vieworg[i] + ops.gunoffset[i]
                      + cl.lerpfrac * (ps.gunoffset[i] - ops.gunoffset[i]))
        self._apply_beam_offset(offset, hand, out)

    def _start_sound(self, pos: np.ndarray, sfx: Any,
                     attenuation: float = ATTN_NORM) -> None:
        self.client.sound.start_sound(pos, 0, 0, sfx, 1, attenuation, 0)

    def register_sounds(self) -> None:
        sounds = iter(SOUNDS.items())
        # the C's order: lightning and disrexp after the player's sounds
        for name, path in sounds:
            self.sounds[name] = self.client.sound.register(path)
            if name == "watrexp":
                break
        for path in PRECACHED_SOUNDS:
            self.client.sound.register(path)
        self.footsteps = [self.client.sound.register(path) for path in FOOTSTEP_SOUNDS]
        for name, path in sounds:
            self.sounds[name] = self.client.sound.register(path)

    def register_models(self) -> None:
        models = iter(MODELS.items())
        # the C's order: the precached models and pictures after powerscreen
        for name, path in models:
            self.models[name] = vid.register_model(path)
            if name == "powerscreen":
                break
        for path in PRECACHED_MODELS:
            vid.register_model(path)
        for pic in PRECACHED_PICS:
            vid.find_pic(pic)
        for name, path in models:
            self.models[name] = vid.register_model(path)
        # Only the sprites there are: without the media pack (other
        # renderers) none are registered and the cvars aren't made.
        exists = self.engine.filesystem.file_exists
        self.explosion_sprites = [
            model for model in (vid.register_model(path)
                                for path in scene.EXPLOSION_SPRITES if exists(path))
            if model is not None
        ]
        if self.explosion_sprites and self.sprite_cvars is None:
            self.sprite_cvars = (self.engine.cvars.get("cl_explosion_sprites", "1", 0),
                                 self.engine.cvars.get("cl_explosion_frametime", "20", 0))

    def clear_models(self) -> None:
        """Forgets the models (the renderer is restarting) and what draws them."""
        self.explosions[:] = [Explosion() for _ in range(MAX_EXPLOSIONS)]
        self.beams[:] = [Beam() for _ in range(MAX_BEAMS)]
        self.heat_beams[:] = [Beam() for _ in range(MAX_BEAMS)]
        self.models = dict.fromkeys(MODELS)
        self.explosion_sprites = []

    def clear(self) -> None:
        self.clear_models()
        self.lasers[:] = [Laser() for _ in range(MAX_LASERS)]
        self.sustains[:] = [Sustain() for _ in range(MAX_SUSTAINS)]
        self.sounds = dict.fromkeys(SOUNDS)
        self.footsteps = [None] * NUM_FOOTSTEPS

    def random_footstep(self) -> Any:
        return self.footsteps[rand.randk() % NUM_FOOTSTEPS]

    # --- making effects

    def alloc_explosion(self) -> Explosion:
        """A cleared explosion: a free one, else the one that started first."""
        index = next((i for i, ex in enumerate(self.explosions)
                      if ex.type == ExplosionType.FREE), None)
        if index is None:
            time = self.client.level.time
            index = 0
            for i, ex in enumerate(self.explosions):
                if ex.start < time:
                    time = ex.start
                    index = i
        explosion = self.explosions[index] = Explosion()
        return explosion

    def _explosion(self, pos: np.ndarray, kind: ExplosionType, flags: int, model: str,
                   frames: int, light: float = 0.0, color: tuple[float, float, float] = (0, 0, 0),
                   age: float = 100.0) -> Explosion:
        ex = self.alloc_explosion()
        ex.ent.origin[:] = pos
        ex.type = kind
        ex.ent.flags = flags
        # drawn from its second frame
        ex.start = self.client.level.frame.server_time - age
        ex.light = light
        ex.lightcolor[:] = color
        ex.ent.model = self.models[model]
        ex.frames = frames
        return ex

    def smoke_and_flash(self, origin: np.ndarray) -> None:
        self._explosion(origin, ExplosionType.MISC, RF_TRANSLUCENT, "smoke", 4)
        self._explosion(origin, ExplosionType.FLASH, RF_FULLBRIGHT, "flash", 2)

    def _fireball(self, pos: np.ndarray, model: str) -> Explosion:
        """A rocket or grenade explosion's fireball (``frames`` and ``baseframe`` to set)."""
        return self._explosion(pos, ExplosionType.POLY, RF_FULLBRIGHT | RF_NOSHADOW,
                               model, 0, 350, (1.0, 0.5, 0.5))

    def _explosion_sprite(self, ex: Explosion) -> bool:
        """Draw a fireball as one of Q2RTX's explosion sprites instead of its
        model (CL_PlainExplosion), when there are any and
        cl_explosion_sprites is on; false otherwise. The sprite follows the
        fireball's random yaw rather than a random number of its own, so
        the client's effects draw the same random numbers whatever the
        renderer."""
        if not self.explosion_sprites or self.sprite_cvars is None:
            return False
        enabled, frametime = self.sprite_cvars
        if not enabled.value:
            return False
        model = self.explosion_sprites[int(ex.ent.angles[1]) % len(self.explosion_sprites)]
        ex.ent.model = model
        ex.frames = model.extra_data.num_frames
        ex.baseframe = 0
        ex.frametime = int(frametime.value)
        return True

    def _beam_slot(self, beams: list[Beam], src: int, dest: int) -> tuple[Beam | None, bool]:
        """The beam between the same entities (and True), else a free one, else None."""
        for beam in beams:
            if (src < 0 or beam.entity == src) and (dest < 0 or beam.dest_entity == dest):
                return beam, True
        time = self.client.level.time
        for beam in beams:
            if not beam.model or beam.endtime < time:
                return beam, False
        printing.printf("beam list overflow!\n")
        return None, False

    def _set_beam(self, beam: Beam, src: int, dest: int, model: Any, start: np.ndarray,
                  end: np.ndarray, offset: np.ndarray | None, duration: int) -> None:
        beam.entity = src
        beam.dest_entity = dest
        beam.model = model
        beam.start[:] = start
        beam.end[:] = end
        beam.offset[:] = 0 if offset is None else offset
        beam.endtime = self.client.level.time + duration

    def _free_sustain(self) -> Sustain:
        """A free sustain slot, or a throwaway one when all are in use."""
        return next((s for s in self.sustains if s.id == 0), None) or Sustain()

    # --- parsing

    def parse(self) -> None:
        """Reads one svc_temp_entity from the message."""
        msg = self.engine.net_message
        kind = msg.read_byte()
        handler = TEMP_ENTITIES.get(kind)
        if handler is None:
            printing.error(protocol.ERR_DROP, "CL_ParseTEnt: bad type")
            return
        handler(self, msg, kind)

    def _gunshot(self, msg: SizeBuffer, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        if kind == TempEvent.GUNSHOT:
            self.client.particles.particle_effect(pos, direction, 0, 40)
        else:
            self.client.particles.particle_effect(pos, direction, 0xE0, 6)
        if kind == TempEvent.SPARKS:
            return
        self.smoke_and_flash(pos)
        # a ricochet now and then; each test rolls again, as the C does
        for i, name in enumerate(("ric1", "ric2", "ric3"), 1):
            if rand.randk() & 15 == i:
                self._start_sound(pos, self.sounds[name])
                break

    def _power_sparks(self, msg: SizeBuffer, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        color = 0xD0 if kind == TempEvent.SCREEN_SPARKS else 0xB0
        self.client.particles.particle_effect(pos, direction, color, 40)
        if self.client.cvars.limitsparksounds.value:
            # Many of these sounds in one frame (the super shotgun into a
            # brain's power screen) made OpenAL Soft before 0.19 turn every
            # other sound and the music down. Yamagi keeps its limit of 16
            # a frame behind this cvar, for old OpenALs and for players who
            # like it.
            self.client.power_sounds += 1
            if self.client.power_sounds >= 16:
                return
        self._start_sound(pos, self.sounds["lashit"])

    def _shotgun(self, msg: SizeBuffer, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        self.client.particles.particle_effect(pos, direction, 0, 20)
        self.smoke_and_flash(pos)

    def _splash(self, msg: SizeBuffer, kind: int) -> None:
        count = msg.read_byte()
        pos, direction = _read_pos(msg), _read_dir(msg)
        splash = msg.read_byte()
        color = SPLASH_COLORS[splash] if 0 <= splash < len(SPLASH_COLORS) else 0x00
        self.client.particles.particle_effect(pos, direction, color, count)
        if splash != SPLASH_SPARKS:
            return
        if rand.randk() & 3 == 0:
            sound = "spark5"
        elif rand.randk() & 3 == 1:
            sound = "spark6"
        else:
            sound = "spark7"
        self._start_sound(pos, self.sounds[sound], ATTN_STATIC)

    def _counted_sparks(self, msg: SizeBuffer, kind: int) -> None:
        """Laser, welding and tunnel sparks: a count and color from the server."""
        count = msg.read_byte()
        pos, direction = _read_pos(msg), _read_dir(msg)
        color = msg.read_byte()
        if kind == TempEvent.TUNNEL_SPARKS:
            self.client.particles.particle_effect3(pos, direction, color, count)
            return
        self.client.particles.particle_effect2(pos, direction, color, count)
        if kind == TempEvent.WELDING_SPARKS:
            # the C's start is 0.1 ms back, not 100
            self._explosion(pos, ExplosionType.FLASH, RF_BEAM, "flash", 2,
                            100 + (rand.randk() % 75), (1.0, 1.0, 0.3), age=0.1)

    def _blaster(self, msg: SizeBuffer, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        self.client.effects.blaster_particles(pos, direction)
        # Yamagi draws this impact solid; Q2RTX draws it like the others,
        # fullbright and translucent
        flags = RF_FULLBRIGHT | RF_TRANSLUCENT if vid.path_traced() else 0
        ex = self._explosion(pos, ExplosionType.BLASTER, flags, "explode", 4, 150, (1, 1, 0))
        ex.ent.angles[0], ex.ent.angles[1] = impact_angles(direction)
        self._start_sound(pos, self.sounds["lashit"])

    def _blaster2(self, msg: SizeBuffer, kind: int) -> None:
        """The green blaster, and the flechette's impact."""
        pos, direction = _read_pos(msg), _read_dir(msg)
        blaster2 = kind == TempEvent.BLASTER2
        self.client.effects.blaster_particles2(pos, direction, 0xD0 if blaster2 else 0x6)
        color = (0, 1, 0) if blaster2 else (0.19, 0.41, 0.75)
        ex = self._explosion(pos, ExplosionType.BLASTER, RF_FULLBRIGHT | RF_TRANSLUCENT,
                             "explode", 4, 150, color)
        ex.ent.angles[0], ex.ent.angles[1] = impact_angles(direction)
        ex.ent.skinnum = 1 if blaster2 else 2
        self._start_sound(pos, self.sounds["lashit"])

    def _blue_hyperblaster(self, msg: SizeBuffer, kind: int) -> None:
        # the direction is sent as a position
        pos, direction = _read_pos(msg), _read_pos(msg)
        self.client.effects.blaster_particles(pos, direction)

    def _railtrail(self, msg: SizeBuffer, kind: int) -> None:
        start, end = _read_pos(msg), _read_pos(msg)
        self.client.effects.rail_trail(start, end)
        self._start_sound(end, self.sounds["railg"])

    def _grenade_explosion(self, msg: SizeBuffer, kind: int) -> None:
        pos = _read_pos(msg)
        ex = self._fireball(pos, "explo4")
        ex.frames = 19
        ex.baseframe = 30
        ex.ent.angles[1] = rand.randk() % 360
        self._explosion_sprite(ex)
        self.client.effects.explosion_particles(pos)
        water = kind == TempEvent.GRENADE_EXPLOSION_WATER
        self._start_sound(pos, self.sounds["watrexp" if water else "grenexp"])

    def _rocket_explosion(self, msg: SizeBuffer, kind: int) -> None:
        pos = _read_pos(msg)
        big = kind == TempEvent.EXPLOSION1_BIG
        ex = self._fireball(pos, "explo4")
        ex.ent.angles[1] = rand.randk() % 360
        if big:
            ex.ent.model = self.models["explo4_big"]
        if rand.frandk() < 0.5:
            ex.baseframe = 15
        ex.frames = 15
        if not big:
            self._explosion_sprite(ex)
        if not big and kind != TempEvent.EXPLOSION1_NP:
            self.client.effects.explosion_particles(pos)
        water = kind == TempEvent.ROCKET_EXPLOSION_WATER
        self._start_sound(pos, self.sounds["watrexp" if water else "rockexp"])

    def _plain_explosion(self, msg: SizeBuffer, kind: int) -> None:
        pos = _read_pos(msg)
        ex = self._fireball(pos, "explo4")
        ex.ent.angles[1] = rand.randk() % 360
        if rand.frandk() < 0.5:
            ex.baseframe = 15
        ex.frames = 15
        self._explosion_sprite(ex)
        self._start_sound(pos, self.sounds["rockexp"])

    def _bfg_explosion(self, msg: SizeBuffer, kind: int) -> None:
        pos = _read_pos(msg)
        flags = RF_FULLBRIGHT | RF_NOSHADOW | RF_TRANSLUCENT
        ex = self._explosion(pos, ExplosionType.POLY, flags, "bfg_explo", 4, 350, (0.0, 1.0, 0.0))
        ex.ent.alpha = 0.30

    def _bfg_laser(self, msg: SizeBuffer, kind: int) -> None:
        self._laser(msg, 0xD0D1D2D3)

    def _laser(self, msg: SizeBuffer, colors: int) -> None:
        """A laser beam for 100 ms, in one of the four colors packed in ``colors``."""
        start, end = _read_pos(msg), _read_pos(msg)
        time = self.client.level.time
        laser = next((laser for laser in self.lasers if laser.endtime < time), None)
        if laser is None:
            return
        laser.ent.flags = RF_TRANSLUCENT | RF_BEAM
        laser.ent.origin[:] = start
        laser.ent.oldorigin[:] = end
        laser.ent.alpha = min(max(self.client.cvars.laseralpha.value, 0.0), 1.0)
        laser.ent.skinnum = (colors >> ((rand.randk() % 4) * 8)) & 0xFF
        laser.ent.model = None
        laser.ent.frame = 4  # the beam's width
        laser.endtime = time + 100

    def _beam(self, msg: SizeBuffer, model: str, with_offset: bool) -> None:
        ent = msg.read_short()
        start, end = _read_pos(msg), _read_pos(msg)
        offset = _read_pos(msg) if with_offset else _vector()
        if not self.models[model]:
            return
        # replaces any beam from the same entity
        beam, _ = self._beam_slot(self.beams, ent, -1)
        if beam:
            self._set_beam(beam, ent, 0, self.models[model], start, end, offset, 200)

    def _parasite_beam(self, msg: SizeBuffer, kind: int) -> None:
        self._beam(msg, "parasite_segment", False)

    def _grapple_cable(self, msg: SizeBuffer, kind: int) -> None:
        self._beam(msg, "grapple_cable", True)

    def _heat_beam(self, msg: SizeBuffer, kind: int) -> None:
        ent = msg.read_short()
        start, end = _read_pos(msg), _read_pos(msg)
        model = self.models["heatbeam"]
        if not model:
            return
        monster = kind == TempEvent.MONSTER_HEATBEAM
        offset = vectors.ORIGIN if monster else PLAYER_HEATBEAM_OFFSET
        # one beam per entity; a new one lasts 100 ms, not 200, so a
        # player's beams don't pile up
        beam, reused = self._beam_slot(self.heat_beams, ent, -1)
        if beam:
            self._set_beam(beam, ent, 0, model, start, end, offset, 200 if reused else 100)

    def _lightning(self, msg: SizeBuffer, kind: int) -> None:
        src = msg.read_short()
        if src < 0:
            printing.error(protocol.ERR_DROP, "%s: unexpected message end",
                           "CL_ParseLightning")
        dest = msg.read_short()
        if dest < 0:
            printing.error(protocol.ERR_DROP, "%s: unexpected message end",
                           "CL_ParseLightning")
        start, end = _read_pos(msg), _read_pos(msg)
        model = self.models["lightning"]
        if model:
            # replaces any beam between the same two entities
            beam, _ = self._beam_slot(self.beams, src, dest)
            if beam:
                self._set_beam(beam, src, dest, model, start, end, None, 200)
        self.client.sound.start_sound(None, src, CHAN_WEAPON, self.sounds["lightning"], 1,
                                      ATTN_NORM, 0)

    def _puff(self, msg: SizeBuffer, kind: int) -> None:
        """The impacts that are only a puff of particles (and maybe a sound)."""
        pos, direction = _read_pos(msg), _read_dir(msg)
        effect, color, count, sound = PUFFS[kind]
        effect(self.client.particles, pos, direction, color, count)
        if sound:
            self._start_sound(pos, self.sounds[sound])

    def _trail(self, msg: SizeBuffer, kind: int) -> None:
        start, end = _read_pos(msg), _read_pos(msg)
        if kind == TempEvent.BUBBLETRAIL:
            self.client.effects.bubble_trail(start, end)
        elif kind == TempEvent.DEBUGTRAIL:
            self.client.effects.debug_trail(start, end)
        else:
            self.client.effects.bubble_trail2(start, end, 8)
            self._start_sound(start, self.sounds["lashit"])

    def _at_position(self, msg: SizeBuffer, kind: int) -> None:
        """The effects that only need a position."""
        pos = _read_pos(msg)
        if kind == TempEvent.BFG_BIGEXPLOSION:
            self.client.effects.bfg_explosion_particles(pos)
        elif kind == TempEvent.BOSSTPORT:
            # the boss teleporting to the station
            self.client.effects.big_teleport_particles(pos)
            self._start_sound(pos, self.client.sound.register("misc/bigtele.wav"),
                              ATTN_NONE)
        elif kind == TempEvent.TRACKER_EXPLOSION:
            self.client.effects.color_flash(pos, 0, 150, -1, -1, -1)
            self.client.effects.color_explosion_particles(pos, 0, 1)
            self._start_sound(pos, self.sounds["disrexp"])
        elif kind == TempEvent.WIDOWSPLASH:
            self.client.effects.widow_splash(pos)
        else:  # TE_TELEPORT_EFFECT, TE_DBALL_GOAL
            self.client.effects.teleport_particles(pos)

    def _flashlight(self, msg: SizeBuffer, kind: int) -> None:
        pos = _read_pos(msg)
        self.client.effects.flashlight(msg.read_short(), pos)

    def _forcewall(self, msg: SizeBuffer, kind: int) -> None:
        start, end = _read_pos(msg), _read_pos(msg)
        self.client.effects.force_wall(start, end, msg.read_byte())

    def _heatbeam_steam(self, msg: SizeBuffer, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        if kind == TempEvent.HEATBEAM_SPARKS:
            self.client.effects.particle_steam_effect(pos, direction, 8, 50, 60)
        else:
            self.client.effects.particle_steam_effect(pos, direction, 0xE0, 20, 60)
        self._start_sound(pos, self.sounds["lashit"])

    def _chainfist_smoke(self, msg: SizeBuffer, kind: int) -> None:
        up = np.array([0, 0, 1], dtype=np.float32)
        self.client.effects.particle_smoke_effect(_read_pos(msg), up, 0, 20, 20)

    def _steam(self, msg: SizeBuffer, kind: int) -> None:
        cl = self.client.level
        sustain_id = msg.read_short()
        if sustain_id == -1:
            # an instant effect
            count = msg.read_byte()
            pos, direction = _read_pos(msg), _read_dir(msg)
            color = msg.read_byte() & 0xFF
            magnitude = msg.read_short()
            self.client.effects.particle_steam_effect(pos, direction, color, count, magnitude)
            return
        s = self._free_sustain()
        s.id = sustain_id
        s.count = msg.read_byte()
        msg.read_pos(s.org)
        msg.read_dir(s.dir)
        s.color = msg.read_byte() & 0xFF
        s.magnitude = msg.read_short()
        s.endtime = cl.time + msg.read_long()
        s.think = self.client.effects.steam_sustain
        s.thinkinterval = 100
        s.nextthink = cl.time

    def _widow_beam_out(self, msg: SizeBuffer, kind: int) -> None:
        sustain_id = msg.read_short()
        s = self._free_sustain()
        s.id = sustain_id
        msg.read_pos(s.org)
        self._start_sustain(s, 2100, self.client.effects.widow_beam_out)

    def _nuke_blast(self, msg: SizeBuffer, kind: int) -> None:
        s = self._free_sustain()
        s.id = 21000
        msg.read_pos(s.org)
        self._start_sustain(s, 1000, self.client.effects.nuke_blast)

    def _start_sustain(self, s: Sustain, duration: int,
                       think: Callable[[Sustain], None]) -> None:
        """Starts a sustain that thinks every frame for ``duration`` ms."""
        s.endtime = self.client.level.time + duration
        s.think = think
        s.thinkinterval = 1
        s.nextthink = self.client.level.time

    # --- adding to the view

    def add_to_view(self) -> None:
        self._add_beams()
        self._add_heat_beams()
        self._add_explosions()
        self._add_lasers()
        self._run_sustains()

    def _add_beams(self) -> None:
        cl = self.client.level
        lightning = self.models["lightning"]
        dist = _vector()
        org = _vector()
        for b in self.beams:
            if not b.model or b.endtime < cl.time:
                continue
            if b.entity == cl.player_number + 1:
                # from the player: starts from the view, less its height
                org[:] = cl.refdef.vieworg
                org[2] -= 22
                vectors.vector_add(org, b.offset, org)
            else:
                vectors.vector_add(b.start, b.offset, org)

            vectors.vector_subtract(b.end, org, dist)
            pitch, yaw = pitch_yaw(dist)
            d = vectors.vector_normalize(dist)
            if b.model is lightning:
                model_length = 35.0
                d -= 20.0  # so it doesn't end in the middle of the tesla
            else:
                model_length = 30.0
            _, step = beam_segments(d, model_length)

            ent = scene.Entity()
            if b.model is lightning and d <= model_length:
                # lightning shorter than its model is drawn from the end
                # back, so it goes through the target, not the tesla mine
                ent.origin[:] = b.end
                ent.model = b.model
                ent.flags = RF_FULLBRIGHT
                ent.angles[0] = pitch
                ent.angles[1] = yaw
                ent.angles[2] = rand.randk() % 360
                self.client.scene.add_entity(ent)
                continue

            while d > 0:
                ent.origin[:] = org
                ent.model = b.model
                if b.model is lightning:
                    ent.angles[0] = -pitch
                    ent.angles[1] = yaw + 180.0
                else:
                    ent.angles[0] = pitch
                    ent.angles[1] = yaw
                ent.angles[2] = rand.randk() % 360
                self.client.scene.add_entity(ent)
                vectors.vector_ma(org, step, dist, org)
                d -= model_length

    def _add_heat_beams(self) -> None:
        cl = self.client.level
        dist = _vector()
        org = _vector()
        hand = self._hand_multiplier()
        for b in self.heat_beams:
            if not b.model or b.endtime < cl.time:
                continue
            by_us = b.entity == cl.player_number + 1
            if by_us:
                self._gun_position(b.offset, hand, org)
            else:
                org[:] = b.start

            vectors.vector_subtract(b.end, org, dist)
            if by_us:
                length = vectors.vector_length(dist)
                vectors.vector_scale(cl.v_forward, length, dist)
                self._apply_beam_offset(b.offset, hand, dist)
            pitch, yaw = pitch_yaw(dist)

            if by_us:
                frame = 1
                self.client.effects.heatbeam(org, dist)  # the rings
            else:
                frame = 2
                self.client.effects.monster_plasma_shell(org)

            # left-handed: RF_WEAPONMODEL mirrors the beam's start, so
            # start it on the right for the renderer to mirror to the left
            if by_us and hand == -1.0:
                self._gun_position(b.offset, 1.0, org)
                vectors.vector_subtract(b.end, org, dist)
                length = vectors.vector_length(dist)
                vectors.vector_scale(cl.v_forward, length, dist)
                self._apply_beam_offset(b.offset, 1.0, dist)
                pitch, yaw = pitch_yaw(dist)

            d = vectors.vector_normalize(dist)
            model_length = 32.0
            _, step = beam_segments(d, model_length)
            ent = scene.Entity()
            ent.model = b.model
            ent.flags = RF_FULLBRIGHT
            # DG: fix rogue heatbeam high FOV rendering
            if by_us and hand != 0.0:
                ent.flags |= RF_WEAPONMODEL
            ent.angles[0] = -pitch
            ent.angles[1] = yaw + 180.0
            ent.angles[2] = cl.time % 360
            ent.frame = frame
            while d > 0:
                ent.origin[:] = org
                self.client.scene.add_entity(ent)
                vectors.vector_ma(org, step, dist, org)
                d -= model_length

    def _add_explosions(self) -> None:
        cl = self.client.level
        for ex in self.explosions:
            if ex.type == ExplosionType.FREE:
                continue
            frac = (cl.time - ex.start) / float(ex.frametime or 100)
            f = math.floor(frac)
            ent = ex.ent
            last = 1 if ex.type == ExplosionType.FLASH else ex.frames - 1
            # the C has no case for EXPLOSION, so it is never freed here
            if f >= last and ex.type != ExplosionType.EXPLOSION:
                ex.type = ExplosionType.FREE
                continue
            if ex.type in (ExplosionType.MISC, ExplosionType.BLASTER):
                ent.alpha = 1.0 - frac / (ex.frames - 1)
            elif ex.type == ExplosionType.FLASH:
                ent.alpha = 1.0
            elif ex.type == ExplosionType.POLY and ex.frametime:
                # Q2RTX's sprite fades over its frames along a smoothstep
                alpha = min(max((ex.frames - f) / ex.frames, 0.0), 1.0)
                ent.alpha = alpha * alpha * (3.0 - 2.0 * alpha)
            elif ex.type == ExplosionType.POLY:
                ent.alpha = (16.0 - float(f)) / 16.0
                if f < 10:
                    ent.skinnum = max(f >> 1, 0)
                else:
                    ent.flags |= RF_TRANSLUCENT
                    ent.skinnum = 5 if f < 13 else 6
            elif ex.type == ExplosionType.POLY2:
                ent.alpha = (5.0 - float(f)) / 5.0
                ent.skinnum = 0
                ent.flags |= RF_TRANSLUCENT

            if vid.path_traced():
                # Q2RTX lights only its fireballs and blaster impacts then,
                # along their curves
                curve = EXPLOSION_LIGHT_CURVES.get(ex.type)
                if curve is not None and ex.frames > 1:
                    self._curve_light(ex, curve, frac / (ex.frames - 1))
            elif ex.light:
                self.client.scene.add_light(ent.origin, ex.light * ent.alpha, *ex.lightcolor)
            ent.oldorigin[:] = ent.origin
            f = max(f, 0)
            ent.frame = ex.baseframe + f + 1
            ent.oldframe = ex.baseframe + f
            ent.backlerp = 1.0 - cl.lerpfrac
            self.client.scene.add_entity(ent)

    def _curve_light(self, ex: Explosion, curve: np.ndarray, phase: float) -> None:
        """Q2RTX's light of an explosion at this phase of its life, 0 to 1
        (CL_AddExplosionLight): the curve's two nearest steps mixed, a
        sphere above the explosion along its up."""
        steps = len(curve)
        time = (steps - 1) * phase
        base = min(max(math.floor(time), 0), steps - 2)
        weight = time - base
        red, green, blue, radius, height = (
            curve[base] * (1.0 - weight) + curve[base + 1] * weight
        )
        up = [0.0] * 3
        vectors.angle_vectors(list(ex.ent.angles), None, None, up)
        origin = ex.ent.origin + float(height) * np.asarray(up, dtype=np.float32)
        self.client.scene.add_light(origin, EXPLOSION_LIGHT_INTENSITY, float(red), float(green),
                                    float(blue), float(radius))

    def _add_lasers(self) -> None:
        for laser in self.lasers:
            if laser.endtime >= self.client.level.time:
                self.client.scene.add_entity(laser.ent)

    def _run_sustains(self) -> None:
        time = self.client.level.time
        for s in self.sustains:
            if not s.id:
                continue
            if s.endtime >= time and time >= s.nextthink:
                s.think(s)
            elif s.endtime < time:
                s.id = 0


# the puffs of TE_* that need only a position and direction:
# (the particle system's effect, color, count, sound)
PUFFS: dict[int, tuple[Callable[..., None], int, int, str | None]] = {
    TempEvent.BLOOD: (ParticleSystem.particle_effect, 0xE8, 60, None),  # bullet hitting flesh
    TempEvent.GREENBLOOD: (ParticleSystem.particle_effect2, 0xDF, 30, None),
    TempEvent.MOREBLOOD: (ParticleSystem.particle_effect, 0xE8, 250, None),
    TempEvent.ELECTRIC_SPARKS: (ParticleSystem.particle_effect, 0x75, 40, "lashit"),
}

# each TE_* the server sends, and its handler
TEMP_ENTITIES: dict[int, Callable[[TempEntities, SizeBuffer, int], None]] = {
    **{kind: TempEntities._puff for kind in PUFFS},
    **{kind.value: handler for kinds, handler in (
        ((TempEvent.GUNSHOT, TempEvent.SPARKS, TempEvent.BULLET_SPARKS), TempEntities._gunshot),
        ((TempEvent.SCREEN_SPARKS, TempEvent.SHIELD_SPARKS), TempEntities._power_sparks),
        ((TempEvent.SHOTGUN,), TempEntities._shotgun),
        ((TempEvent.SPLASH,), TempEntities._splash),
        ((TempEvent.LASER_SPARKS, TempEvent.WELDING_SPARKS, TempEvent.TUNNEL_SPARKS),
         TempEntities._counted_sparks),
        ((TempEvent.BLUEHYPERBLASTER,), TempEntities._blue_hyperblaster),
        ((TempEvent.BLASTER,), TempEntities._blaster),
        ((TempEvent.BLASTER2, TempEvent.FLECHETTE), TempEntities._blaster2),
        ((TempEvent.RAILTRAIL,), TempEntities._railtrail),
        ((TempEvent.EXPLOSION2, TempEvent.GRENADE_EXPLOSION, TempEvent.GRENADE_EXPLOSION_WATER),
         TempEntities._grenade_explosion),
        ((TempEvent.EXPLOSION1_BIG, TempEvent.EXPLOSION1_NP, TempEvent.EXPLOSION1,
          TempEvent.ROCKET_EXPLOSION, TempEvent.ROCKET_EXPLOSION_WATER,
          TempEvent.PLASMA_EXPLOSION),
         TempEntities._rocket_explosion),
        ((TempEvent.PLAIN_EXPLOSION,), TempEntities._plain_explosion),
        ((TempEvent.BFG_EXPLOSION,), TempEntities._bfg_explosion),
        ((TempEvent.BFG_LASER,), TempEntities._bfg_laser),
        ((TempEvent.PARASITE_ATTACK, TempEvent.MEDIC_CABLE_ATTACK), TempEntities._parasite_beam),
        ((TempEvent.GRAPPLE_CABLE,), TempEntities._grapple_cable),
        ((TempEvent.HEATBEAM, TempEvent.MONSTER_HEATBEAM), TempEntities._heat_beam),
        ((TempEvent.LIGHTNING,), TempEntities._lightning),
        ((TempEvent.BUBBLETRAIL, TempEvent.DEBUGTRAIL, TempEvent.BUBBLETRAIL2),
         TempEntities._trail),
        ((TempEvent.BFG_BIGEXPLOSION, TempEvent.BOSSTPORT, TempEvent.TRACKER_EXPLOSION,
          TempEvent.WIDOWSPLASH, TempEvent.TELEPORT_EFFECT, TempEvent.DBALL_GOAL),
         TempEntities._at_position),
        ((TempEvent.FLASHLIGHT,), TempEntities._flashlight),
        ((TempEvent.FORCEWALL,), TempEntities._forcewall),
        ((TempEvent.HEATBEAM_SPARKS, TempEvent.HEATBEAM_STEAM), TempEntities._heatbeam_steam),
        ((TempEvent.CHAINFIST_SMOKE,), TempEntities._chainfist_smoke),
        ((TempEvent.STEAM,), TempEntities._steam),
        ((TempEvent.WIDOWBEAMOUT,), TempEntities._widow_beam_out),
        ((TempEvent.NUKEBLAST,), TempEntities._nuke_blast),
    ) for kind in kinds},
}

