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
from typing import Any

import numpy as np

from client import cl_effects, cl_main, cl_particles, cl_view, ref
from client.sound import sound as sound_c
from client.vid import vid
from common import clientserver, movemsg, netchan
from common.header import common as common_h
from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c

TE = shared.temp_event_t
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


def _vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True, eq=False)
class Explosion:
    type: ExplosionType = ExplosionType.FREE
    ent: ref.Entity = field(default_factory=ref.Entity)
    frames: int = 0
    light: float = 0.0
    lightcolor: np.ndarray = field(default_factory=_vector)
    start: float = 0.0  # server time (ms)
    baseframe: int = 0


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
    ent: ref.Entity = field(default_factory=ref.Entity)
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


def _hand_multiplier() -> float:
    """1 for a right-handed gun, -1 left-handed, 0 centred."""
    hand = cl_main.client.cvars.hand
    if not hand:
        return 1.0
    return {1: -1.0, 2: 0.0}.get(hand.value, 1.0)


def _apply_beam_offset(offset: np.ndarray, hand: float, out: np.ndarray) -> None:
    cl = cl_main.cl
    shared_c.VectorMA(out, hand * offset[0], cl.v_right, out)
    shared_c.VectorMA(out, offset[1], cl.v_forward, out)
    shared_c.VectorMA(out, offset[2], cl.v_up, out)
    if hand == 0.0:
        shared_c.VectorMA(out, -1, cl.v_up, out)


def _gun_position(offset: np.ndarray, hand: float, out: np.ndarray) -> None:
    """Where the player's gun is, lerped as the view is, plus a beam's offset."""
    cl = cl_main.cl
    ps = cl.frame.player_state
    oldframe = cl.frames[(cl.frame.server_frame - 1) & common_h.UPDATE_MASK]
    if oldframe.server_frame != cl.frame.server_frame - 1 or not oldframe.valid:
        # the previous frame was dropped or invalid
        oldframe = cl.frame
    ops = oldframe.player_state
    for i in range(3):
        out[i] = (cl.refdef.vieworg[i] + ops.gunoffset[i]
                  + cl.lerpfrac * (ps.gunoffset[i] - ops.gunoffset[i]))
    _apply_beam_offset(offset, hand, out)


def _read_pos(msg: common_h.sizebuf_t) -> np.ndarray:
    pos = _vector()
    movemsg.MSG_ReadPos(msg, pos)
    return pos


def _read_dir(msg: common_h.sizebuf_t) -> np.ndarray:
    direction = _vector()
    movemsg.MSG_ReadDir(msg, direction)
    return direction


def _start_sound(pos: np.ndarray, sfx: Any, attenuation: float = shared.ATTN_NORM) -> None:
    sound_c.S_StartSound(pos, 0, 0, sfx, 1, attenuation, 0)


class TempEntities:
    """The running temporary effects, and the sounds and models they use."""

    def __init__(self) -> None:
        self.explosions = [Explosion() for _ in range(MAX_EXPLOSIONS)]
        self.beams = [Beam() for _ in range(MAX_BEAMS)]
        self.heat_beams = [Beam() for _ in range(MAX_BEAMS)]
        self.lasers = [Laser() for _ in range(MAX_LASERS)]
        self.sustains = [Sustain() for _ in range(MAX_SUSTAINS)]
        self.sounds: dict[str, Any] = dict.fromkeys(SOUNDS)
        self.footsteps: list[Any] = [None] * NUM_FOOTSTEPS
        self.models: dict[str, Any] = dict.fromkeys(MODELS)

    # --- loading and clearing

    def register_sounds(self) -> None:
        sounds = iter(SOUNDS.items())
        # the C's order: lightning and disrexp after the player's sounds
        for name, path in sounds:
            self.sounds[name] = sound_c.S_RegisterSound(path)
            if name == "watrexp":
                break
        for path in PRECACHED_SOUNDS:
            sound_c.S_RegisterSound(path)
        self.footsteps = [sound_c.S_RegisterSound(path) for path in FOOTSTEP_SOUNDS]
        for name, path in sounds:
            self.sounds[name] = sound_c.S_RegisterSound(path)

    def register_models(self) -> None:
        models = iter(MODELS.items())
        # the C's order: the precached models and pictures after powerscreen
        for name, path in models:
            self.models[name] = vid.R_RegisterModel(path)
            if name == "powerscreen":
                break
        for path in PRECACHED_MODELS:
            vid.R_RegisterModel(path)
        for pic in PRECACHED_PICS:
            vid.Draw_FindPic(pic)
        for name, path in models:
            self.models[name] = vid.R_RegisterModel(path)

    def clear_models(self) -> None:
        """Forgets the models (the renderer is restarting) and what draws them."""
        self.explosions[:] = [Explosion() for _ in range(MAX_EXPLOSIONS)]
        self.beams[:] = [Beam() for _ in range(MAX_BEAMS)]
        self.heat_beams[:] = [Beam() for _ in range(MAX_BEAMS)]
        self.models = dict.fromkeys(MODELS)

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
            time = cl_main.cl.time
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
        ex.start = cl_main.cl.frame.server_time - age
        ex.light = light
        ex.lightcolor[:] = color
        ex.ent.model = self.models[model]
        ex.frames = frames
        return ex

    def smoke_and_flash(self, origin: np.ndarray) -> None:
        self._explosion(origin, ExplosionType.MISC, shared.RF_TRANSLUCENT, "smoke", 4)
        self._explosion(origin, ExplosionType.FLASH, shared.RF_FULLBRIGHT, "flash", 2)

    def _fireball(self, pos: np.ndarray, model: str) -> Explosion:
        """A rocket or grenade explosion's fireball (``frames`` and ``baseframe`` to set)."""
        return self._explosion(pos, ExplosionType.POLY, shared.RF_FULLBRIGHT | shared.RF_NOSHADOW,
                               model, 0, 350, (1.0, 0.5, 0.5))

    def _beam_slot(self, beams: list[Beam], src: int, dest: int) -> tuple[Beam | None, bool]:
        """The beam between the same entities (and True), else a free one, else None."""
        for beam in beams:
            if (src < 0 or beam.entity == src) and (dest < 0 or beam.dest_entity == dest):
                return beam, True
        time = cl_main.cl.time
        for beam in beams:
            if not beam.model or beam.endtime < time:
                return beam, False
        clientserver.Com_Printf("beam list overflow!\n")
        return None, False

    @staticmethod
    def _set_beam(beam: Beam, src: int, dest: int, model: Any, start: np.ndarray,
                  end: np.ndarray, offset: np.ndarray | None, duration: int) -> None:
        beam.entity = src
        beam.dest_entity = dest
        beam.model = model
        beam.start[:] = start
        beam.end[:] = end
        beam.offset[:] = 0 if offset is None else offset
        beam.endtime = cl_main.cl.time + duration

    def _free_sustain(self) -> Sustain:
        """A free sustain slot, or a throwaway one when all are in use."""
        return next((s for s in self.sustains if s.id == 0), None) or Sustain()

    # --- parsing

    def parse(self) -> None:
        """Reads one svc_temp_entity from the message."""
        msg = netchan.net_message
        kind = movemsg.MSG_ReadByte(msg)
        handler = TEMP_ENTITIES.get(kind)
        if handler is None:
            clientserver.Com_Error(common_h.ERR_DROP, "CL_ParseTEnt: bad type")
            return
        handler(self, msg, kind)

    def _gunshot(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        if kind == TE.TE_GUNSHOT.value:
            cl_particles.particle_effect(pos, direction, 0, 40)
        else:
            cl_particles.particle_effect(pos, direction, 0xE0, 6)
        if kind == TE.TE_SPARKS.value:
            return
        self.smoke_and_flash(pos)
        # a ricochet now and then; each test rolls again, as the C does
        for i, name in enumerate(("ric1", "ric2", "ric3"), 1):
            if rand.randk() & 15 == i:
                _start_sound(pos, self.sounds[name])
                break

    def _power_sparks(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        color = 0xD0 if kind == TE.TE_SCREEN_SPARKS.value else 0xB0
        cl_particles.particle_effect(pos, direction, color, 40)
        if cl_main.client.cvars.limitsparksounds.value:
            # Many of these sounds in one frame (the super shotgun into a
            # brain's power screen) made OpenAL Soft before 0.19 turn every
            # other sound and the music down. Yamagi keeps its limit of 16
            # a frame behind this cvar, for old OpenALs and for players who
            # like it.
            cl_main.client.power_sounds += 1
            if cl_main.client.power_sounds >= 16:
                return
        _start_sound(pos, self.sounds["lashit"])

    def _shotgun(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        cl_particles.particle_effect(pos, direction, 0, 20)
        self.smoke_and_flash(pos)

    def _splash(self, msg: common_h.sizebuf_t, kind: int) -> None:
        count = movemsg.MSG_ReadByte(msg)
        pos, direction = _read_pos(msg), _read_dir(msg)
        splash = movemsg.MSG_ReadByte(msg)
        color = SPLASH_COLORS[splash] if 0 <= splash < len(SPLASH_COLORS) else 0x00
        cl_particles.particle_effect(pos, direction, color, count)
        if splash != shared.SPLASH_SPARKS:
            return
        if rand.randk() & 3 == 0:
            sound = "spark5"
        elif rand.randk() & 3 == 1:
            sound = "spark6"
        else:
            sound = "spark7"
        _start_sound(pos, self.sounds[sound], shared.ATTN_STATIC)

    def _counted_sparks(self, msg: common_h.sizebuf_t, kind: int) -> None:
        """Laser, welding and tunnel sparks: a count and color from the server."""
        count = movemsg.MSG_ReadByte(msg)
        pos, direction = _read_pos(msg), _read_dir(msg)
        color = movemsg.MSG_ReadByte(msg)
        if kind == TE.TE_TUNNEL_SPARKS.value:
            cl_particles.particle_effect3(pos, direction, color, count)
            return
        cl_particles.particle_effect2(pos, direction, color, count)
        if kind == TE.TE_WELDING_SPARKS.value:
            # the C's start is 0.1 ms back, not 100
            self._explosion(pos, ExplosionType.FLASH, shared.RF_BEAM, "flash", 2,
                            100 + (rand.randk() % 75), (1.0, 1.0, 0.3), age=0.1)

    def _blaster(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        cl_effects.blaster_particles(pos, direction)
        ex = self._explosion(pos, ExplosionType.MISC, 0, "explode", 4, 150, (1, 1, 0))
        ex.ent.angles[0], ex.ent.angles[1] = impact_angles(direction)
        _start_sound(pos, self.sounds["lashit"])

    def _blaster2(self, msg: common_h.sizebuf_t, kind: int) -> None:
        """The green blaster, and the flechette's impact."""
        pos, direction = _read_pos(msg), _read_dir(msg)
        blaster2 = kind == TE.TE_BLASTER2.value
        cl_effects.blaster_particles2(pos, direction, 0xD0 if blaster2 else 0x6)
        color = (0, 1, 0) if blaster2 else (0.19, 0.41, 0.75)
        ex = self._explosion(pos, ExplosionType.MISC, shared.RF_FULLBRIGHT | shared.RF_TRANSLUCENT,
                             "explode", 4, 150, color)
        ex.ent.angles[0], ex.ent.angles[1] = impact_angles(direction)
        ex.ent.skinnum = 1 if blaster2 else 2
        _start_sound(pos, self.sounds["lashit"])

    def _blue_hyperblaster(self, msg: common_h.sizebuf_t, kind: int) -> None:
        # the direction is sent as a position
        pos, direction = _read_pos(msg), _read_pos(msg)
        cl_effects.blaster_particles(pos, direction)

    def _railtrail(self, msg: common_h.sizebuf_t, kind: int) -> None:
        start, end = _read_pos(msg), _read_pos(msg)
        cl_effects.rail_trail(start, end)
        _start_sound(end, self.sounds["railg"])

    def _grenade_explosion(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos = _read_pos(msg)
        ex = self._fireball(pos, "explo4")
        ex.frames = 19
        ex.baseframe = 30
        ex.ent.angles[1] = rand.randk() % 360
        cl_effects.explosion_particles(pos)
        water = kind == TE.TE_GRENADE_EXPLOSION_WATER.value
        _start_sound(pos, self.sounds["watrexp" if water else "grenexp"])

    def _rocket_explosion(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos = _read_pos(msg)
        big = kind == TE.TE_EXPLOSION1_BIG.value
        ex = self._fireball(pos, "explo4")
        ex.ent.angles[1] = rand.randk() % 360
        if big:
            ex.ent.model = self.models["explo4_big"]
        if rand.frandk() < 0.5:
            ex.baseframe = 15
        ex.frames = 15
        if not big and kind != TE.TE_EXPLOSION1_NP.value:
            cl_effects.explosion_particles(pos)
        water = kind == TE.TE_ROCKET_EXPLOSION_WATER.value
        _start_sound(pos, self.sounds["watrexp" if water else "rockexp"])

    def _plain_explosion(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos = _read_pos(msg)
        ex = self._fireball(pos, "explo4")
        ex.ent.angles[1] = rand.randk() % 360
        if rand.frandk() < 0.5:
            ex.baseframe = 15
        ex.frames = 15
        _start_sound(pos, self.sounds["rockexp"])

    def _bfg_explosion(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos = _read_pos(msg)
        flags = shared.RF_FULLBRIGHT | shared.RF_NOSHADOW | shared.RF_TRANSLUCENT
        ex = self._explosion(pos, ExplosionType.POLY, flags, "bfg_explo", 4, 350, (0.0, 1.0, 0.0))
        ex.ent.alpha = 0.30

    def _bfg_laser(self, msg: common_h.sizebuf_t, kind: int) -> None:
        self._laser(msg, 0xD0D1D2D3)

    def _laser(self, msg: common_h.sizebuf_t, colors: int) -> None:
        """A laser beam for 100 ms, in one of the four colors packed in ``colors``."""
        start, end = _read_pos(msg), _read_pos(msg)
        time = cl_main.cl.time
        laser = next((laser for laser in self.lasers if laser.endtime < time), None)
        if laser is None:
            return
        laser.ent.flags = shared.RF_TRANSLUCENT | shared.RF_BEAM
        laser.ent.origin[:] = start
        laser.ent.oldorigin[:] = end
        laser.ent.alpha = min(max(cl_main.client.cvars.laseralpha.value, 0.0), 1.0)
        laser.ent.skinnum = (colors >> ((rand.randk() % 4) * 8)) & 0xFF
        laser.ent.model = None
        laser.ent.frame = 4  # the beam's width
        laser.endtime = time + 100

    def _beam(self, msg: common_h.sizebuf_t, model: str, with_offset: bool) -> None:
        ent = movemsg.MSG_ReadShort(msg)
        start, end = _read_pos(msg), _read_pos(msg)
        offset = _read_pos(msg) if with_offset else _vector()
        if not self.models[model]:
            return
        # replaces any beam from the same entity
        beam, _ = self._beam_slot(self.beams, ent, -1)
        if beam:
            self._set_beam(beam, ent, 0, self.models[model], start, end, offset, 200)

    def _parasite_beam(self, msg: common_h.sizebuf_t, kind: int) -> None:
        self._beam(msg, "parasite_segment", False)

    def _grapple_cable(self, msg: common_h.sizebuf_t, kind: int) -> None:
        self._beam(msg, "grapple_cable", True)

    def _heat_beam(self, msg: common_h.sizebuf_t, kind: int) -> None:
        ent = movemsg.MSG_ReadShort(msg)
        start, end = _read_pos(msg), _read_pos(msg)
        model = self.models["heatbeam"]
        if not model:
            return
        monster = kind == TE.TE_MONSTER_HEATBEAM.value
        offset = shared_c.vec3_origin if monster else PLAYER_HEATBEAM_OFFSET
        # one beam per entity; a new one lasts 100 ms, not 200, so a
        # player's beams don't pile up
        beam, reused = self._beam_slot(self.heat_beams, ent, -1)
        if beam:
            self._set_beam(beam, ent, 0, model, start, end, offset, 200 if reused else 100)

    def _lightning(self, msg: common_h.sizebuf_t, kind: int) -> None:
        src = movemsg.MSG_ReadShort(msg)
        if src < 0:
            clientserver.Com_Error(common_h.ERR_DROP, "%s: unexpected message end",
                                   "CL_ParseLightning")
        dest = movemsg.MSG_ReadShort(msg)
        if dest < 0:
            clientserver.Com_Error(common_h.ERR_DROP, "%s: unexpected message end",
                                   "CL_ParseLightning")
        start, end = _read_pos(msg), _read_pos(msg)
        model = self.models["lightning"]
        if model:
            # replaces any beam between the same two entities
            beam, _ = self._beam_slot(self.beams, src, dest)
            if beam:
                self._set_beam(beam, src, dest, model, start, end, None, 200)
        sound_c.S_StartSound(None, src, shared.CHAN_WEAPON, self.sounds["lightning"], 1,
                             shared.ATTN_NORM, 0)

    def _puff(self, msg: common_h.sizebuf_t, kind: int) -> None:
        """The impacts that are only a puff of particles (and maybe a sound)."""
        pos, direction = _read_pos(msg), _read_dir(msg)
        effect, color, count, sound = PUFFS[kind]
        effect(pos, direction, color, count)
        if sound:
            _start_sound(pos, self.sounds[sound])

    def _trail(self, msg: common_h.sizebuf_t, kind: int) -> None:
        start, end = _read_pos(msg), _read_pos(msg)
        if kind == TE.TE_BUBBLETRAIL.value:
            cl_effects.bubble_trail(start, end)
        elif kind == TE.TE_DEBUGTRAIL.value:
            cl_effects.debug_trail(start, end)
        else:
            cl_effects.bubble_trail2(start, end, 8)
            _start_sound(start, self.sounds["lashit"])

    def _at_position(self, msg: common_h.sizebuf_t, kind: int) -> None:
        """The effects that only need a position."""
        pos = _read_pos(msg)
        if kind == TE.TE_BFG_BIGEXPLOSION.value:
            cl_effects.bfg_explosion_particles(pos)
        elif kind == TE.TE_BOSSTPORT.value:
            # the boss teleporting to the station
            cl_effects.big_teleport_particles(pos)
            _start_sound(pos, sound_c.S_RegisterSound("misc/bigtele.wav"), shared.ATTN_NONE)
        elif kind == TE.TE_TRACKER_EXPLOSION.value:
            cl_effects.color_flash(pos, 0, 150, -1, -1, -1)
            cl_effects.color_explosion_particles(pos, 0, 1)
            _start_sound(pos, self.sounds["disrexp"])
        elif kind == TE.TE_WIDOWSPLASH.value:
            cl_effects.widow_splash(pos)
        else:  # TE_TELEPORT_EFFECT, TE_DBALL_GOAL
            cl_effects.teleport_particles(pos)

    def _flashlight(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos = _read_pos(msg)
        cl_effects.flashlight(movemsg.MSG_ReadShort(msg), pos)

    def _forcewall(self, msg: common_h.sizebuf_t, kind: int) -> None:
        start, end = _read_pos(msg), _read_pos(msg)
        cl_effects.force_wall(start, end, movemsg.MSG_ReadByte(msg))

    def _heatbeam_steam(self, msg: common_h.sizebuf_t, kind: int) -> None:
        pos, direction = _read_pos(msg), _read_dir(msg)
        if kind == TE.TE_HEATBEAM_SPARKS.value:
            cl_effects.particle_steam_effect(pos, direction, 8, 50, 60)
        else:
            cl_effects.particle_steam_effect(pos, direction, 0xE0, 20, 60)
        _start_sound(pos, self.sounds["lashit"])

    def _chainfist_smoke(self, msg: common_h.sizebuf_t, kind: int) -> None:
        up = np.array([0, 0, 1], dtype=np.float32)
        cl_effects.particle_smoke_effect(_read_pos(msg), up, 0, 20, 20)

    def _steam(self, msg: common_h.sizebuf_t, kind: int) -> None:
        sustain_id = movemsg.MSG_ReadShort(msg)
        if sustain_id == -1:
            # an instant effect
            count = movemsg.MSG_ReadByte(msg)
            pos, direction = _read_pos(msg), _read_dir(msg)
            color = movemsg.MSG_ReadByte(msg) & 0xFF
            magnitude = movemsg.MSG_ReadShort(msg)
            cl_effects.particle_steam_effect(pos, direction, color, count, magnitude)
            return
        s = self._free_sustain()
        s.id = sustain_id
        s.count = movemsg.MSG_ReadByte(msg)
        movemsg.MSG_ReadPos(msg, s.org)
        movemsg.MSG_ReadDir(msg, s.dir)
        s.color = movemsg.MSG_ReadByte(msg) & 0xFF
        s.magnitude = movemsg.MSG_ReadShort(msg)
        s.endtime = cl_main.cl.time + movemsg.MSG_ReadLong(msg)
        s.think = cl_effects.steam_sustain
        s.thinkinterval = 100
        s.nextthink = cl_main.cl.time

    def _widow_beam_out(self, msg: common_h.sizebuf_t, kind: int) -> None:
        sustain_id = movemsg.MSG_ReadShort(msg)
        s = self._free_sustain()
        s.id = sustain_id
        movemsg.MSG_ReadPos(msg, s.org)
        self._start_sustain(s, 2100, cl_effects.widow_beam_out)

    def _nuke_blast(self, msg: common_h.sizebuf_t, kind: int) -> None:
        s = self._free_sustain()
        s.id = 21000
        movemsg.MSG_ReadPos(msg, s.org)
        self._start_sustain(s, 1000, cl_effects.nuke_blast)

    @staticmethod
    def _start_sustain(s: Sustain, duration: int,
                       think: Callable[[Sustain], None]) -> None:
        """Starts a sustain that thinks every frame for ``duration`` ms."""
        s.endtime = cl_main.cl.time + duration
        s.think = think
        s.thinkinterval = 1
        s.nextthink = cl_main.cl.time

    # --- adding to the view

    def add_to_view(self) -> None:
        self._add_beams()
        self._add_heat_beams()
        self._add_explosions()
        self._add_lasers()
        self._run_sustains()

    def _add_beams(self) -> None:
        cl = cl_main.cl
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
                shared.VectorAdd(org, b.offset, org)
            else:
                shared.VectorAdd(b.start, b.offset, org)

            shared.VectorSubtract(b.end, org, dist)
            pitch, yaw = pitch_yaw(dist)
            d = shared_c.VectorNormalize(dist)
            if b.model is lightning:
                model_length = 35.0
                d -= 20.0  # so it doesn't end in the middle of the tesla
            else:
                model_length = 30.0
            _, step = beam_segments(d, model_length)

            ent = ref.Entity()
            if b.model is lightning and d <= model_length:
                # lightning shorter than its model is drawn from the end
                # back, so it goes through the target, not the tesla mine
                ent.origin[:] = b.end
                ent.model = b.model
                ent.flags = shared.RF_FULLBRIGHT
                ent.angles[0] = pitch
                ent.angles[1] = yaw
                ent.angles[2] = rand.randk() % 360
                cl_view.scene.add_entity(ent)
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
                cl_view.scene.add_entity(ent)
                shared_c.VectorMA(org, step, dist, org)
                d -= model_length

    def _add_heat_beams(self) -> None:
        cl = cl_main.cl
        dist = _vector()
        org = _vector()
        hand = _hand_multiplier()
        for b in self.heat_beams:
            if not b.model or b.endtime < cl.time:
                continue
            by_us = b.entity == cl.player_number + 1
            if by_us:
                _gun_position(b.offset, hand, org)
            else:
                org[:] = b.start

            shared.VectorSubtract(b.end, org, dist)
            if by_us:
                length = shared_c.VectorLength(dist)
                shared_c.VectorScale(cl.v_forward, length, dist)
                _apply_beam_offset(b.offset, hand, dist)
            pitch, yaw = pitch_yaw(dist)

            if by_us:
                frame = 1
                cl_effects.heatbeam(org, dist)  # the rings
            else:
                frame = 2
                cl_effects.monster_plasma_shell(org)

            # left-handed: RF_WEAPONMODEL mirrors the beam's start, so
            # start it on the right for the renderer to mirror to the left
            if by_us and hand == -1.0:
                _gun_position(b.offset, 1.0, org)
                shared.VectorSubtract(b.end, org, dist)
                length = shared_c.VectorLength(dist)
                shared_c.VectorScale(cl.v_forward, length, dist)
                _apply_beam_offset(b.offset, 1.0, dist)
                pitch, yaw = pitch_yaw(dist)

            d = shared_c.VectorNormalize(dist)
            model_length = 32.0
            _, step = beam_segments(d, model_length)
            ent = ref.Entity()
            ent.model = b.model
            ent.flags = shared.RF_FULLBRIGHT
            # DG: fix rogue heatbeam high FOV rendering
            if by_us and hand != 0.0:
                ent.flags |= shared.RF_WEAPONMODEL
            ent.angles[0] = -pitch
            ent.angles[1] = yaw + 180.0
            ent.angles[2] = cl.time % 360
            ent.frame = frame
            while d > 0:
                ent.origin[:] = org
                cl_view.scene.add_entity(ent)
                shared_c.VectorMA(org, step, dist, org)
                d -= model_length

    def _add_explosions(self) -> None:
        cl = cl_main.cl
        for ex in self.explosions:
            if ex.type == ExplosionType.FREE:
                continue
            frac = (cl.time - ex.start) / 100.0
            f = math.floor(frac)
            ent = ex.ent
            last = 1 if ex.type == ExplosionType.FLASH else ex.frames - 1
            # the C has no case for EXPLOSION, so it is never freed here
            if f >= last and ex.type != ExplosionType.EXPLOSION:
                ex.type = ExplosionType.FREE
                continue
            if ex.type == ExplosionType.MISC:
                ent.alpha = 1.0 - frac / (ex.frames - 1)
            elif ex.type == ExplosionType.FLASH:
                ent.alpha = 1.0
            elif ex.type == ExplosionType.POLY:
                ent.alpha = (16.0 - float(f)) / 16.0
                if f < 10:
                    ent.skinnum = max(f >> 1, 0)
                else:
                    ent.flags |= shared.RF_TRANSLUCENT
                    ent.skinnum = 5 if f < 13 else 6
            elif ex.type == ExplosionType.POLY2:
                ent.alpha = (5.0 - float(f)) / 5.0
                ent.skinnum = 0
                ent.flags |= shared.RF_TRANSLUCENT

            if ex.light:
                cl_view.scene.add_light(ent.origin, ex.light * ent.alpha, *ex.lightcolor)
            ent.oldorigin[:] = ent.origin
            f = max(f, 0)
            ent.frame = ex.baseframe + f + 1
            ent.oldframe = ex.baseframe + f
            ent.backlerp = 1.0 - cl.lerpfrac
            cl_view.scene.add_entity(ent)

    def _add_lasers(self) -> None:
        for laser in self.lasers:
            if laser.endtime >= cl_main.cl.time:
                cl_view.scene.add_entity(laser.ent)

    def _run_sustains(self) -> None:
        time = cl_main.cl.time
        for s in self.sustains:
            if not s.id:
                continue
            if s.endtime >= time and time >= s.nextthink:
                s.think(s)
            elif s.endtime < time:
                s.id = 0


# the puffs of TE_* that need only a position and direction:
# (effect, color, count, sound)
PUFFS: dict[int, tuple[Callable[..., None], int, int, str | None]] = {
    TE.TE_BLOOD.value: (cl_particles.particle_effect, 0xE8, 60, None),  # bullet hitting flesh
    TE.TE_GREENBLOOD.value: (cl_particles.particle_effect2, 0xDF, 30, None),
    TE.TE_MOREBLOOD.value: (cl_particles.particle_effect, 0xE8, 250, None),
    TE.TE_ELECTRIC_SPARKS.value: (cl_particles.particle_effect, 0x75, 40, "lashit"),
}

# each TE_* the server sends, and its handler
TEMP_ENTITIES: dict[int, Callable[[TempEntities, common_h.sizebuf_t, int], None]] = {
    **{kind: TempEntities._puff for kind in PUFFS},
    **{kind.value: handler for kinds, handler in (
        ((TE.TE_GUNSHOT, TE.TE_SPARKS, TE.TE_BULLET_SPARKS), TempEntities._gunshot),
        ((TE.TE_SCREEN_SPARKS, TE.TE_SHIELD_SPARKS), TempEntities._power_sparks),
        ((TE.TE_SHOTGUN,), TempEntities._shotgun),
        ((TE.TE_SPLASH,), TempEntities._splash),
        ((TE.TE_LASER_SPARKS, TE.TE_WELDING_SPARKS, TE.TE_TUNNEL_SPARKS),
         TempEntities._counted_sparks),
        ((TE.TE_BLUEHYPERBLASTER,), TempEntities._blue_hyperblaster),
        ((TE.TE_BLASTER,), TempEntities._blaster),
        ((TE.TE_BLASTER2, TE.TE_FLECHETTE), TempEntities._blaster2),
        ((TE.TE_RAILTRAIL,), TempEntities._railtrail),
        ((TE.TE_EXPLOSION2, TE.TE_GRENADE_EXPLOSION, TE.TE_GRENADE_EXPLOSION_WATER),
         TempEntities._grenade_explosion),
        ((TE.TE_EXPLOSION1_BIG, TE.TE_EXPLOSION1_NP, TE.TE_EXPLOSION1, TE.TE_ROCKET_EXPLOSION,
          TE.TE_ROCKET_EXPLOSION_WATER, TE.TE_PLASMA_EXPLOSION), TempEntities._rocket_explosion),
        ((TE.TE_PLAIN_EXPLOSION,), TempEntities._plain_explosion),
        ((TE.TE_BFG_EXPLOSION,), TempEntities._bfg_explosion),
        ((TE.TE_BFG_LASER,), TempEntities._bfg_laser),
        ((TE.TE_PARASITE_ATTACK, TE.TE_MEDIC_CABLE_ATTACK), TempEntities._parasite_beam),
        ((TE.TE_GRAPPLE_CABLE,), TempEntities._grapple_cable),
        ((TE.TE_HEATBEAM, TE.TE_MONSTER_HEATBEAM), TempEntities._heat_beam),
        ((TE.TE_LIGHTNING,), TempEntities._lightning),
        ((TE.TE_BUBBLETRAIL, TE.TE_DEBUGTRAIL, TE.TE_BUBBLETRAIL2), TempEntities._trail),
        ((TE.TE_BFG_BIGEXPLOSION, TE.TE_BOSSTPORT, TE.TE_TRACKER_EXPLOSION, TE.TE_WIDOWSPLASH,
          TE.TE_TELEPORT_EFFECT, TE.TE_DBALL_GOAL), TempEntities._at_position),
        ((TE.TE_FLASHLIGHT,), TempEntities._flashlight),
        ((TE.TE_FORCEWALL,), TempEntities._forcewall),
        ((TE.TE_HEATBEAM_SPARKS, TE.TE_HEATBEAM_STEAM), TempEntities._heatbeam_steam),
        ((TE.TE_CHAINFIST_SMOKE,), TempEntities._chainfist_smoke),
        ((TE.TE_STEAM,), TempEntities._steam),
        ((TE.TE_WIDOWBEAMOUT,), TempEntities._widow_beam_out),
        ((TE.TE_NUKEBLAST,), TempEntities._nuke_blast),
    ) for kind in kinds},
}

# the client's temporary entities (one client per process)
temp_entities = TempEntities()
