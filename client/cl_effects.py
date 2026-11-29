"""The client's particle effects, muzzle flashes and entity events (Yamagi's cl_effects.c).

Most functions here make particles from ``cl_particles.particles``; each
stops early when the pool runs out. The trails walk from ``start`` to
``end`` a fixed spacing at a time, as the C does, including how the C
counts its steps (see ``_countdown``). The muzzle flashes of players and
monsters are tables (``PLAYER_FLASHES``, ``MONSTER_FLASHES``).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import numpy as np

from client import cl_lights, cl_main, cl_particles, cl_tempentities
from client.header import client as client_h
from client.sound import sound as sound_c
from common import clientserver, movemsg, netchan
from common.header import common as common_h
from common.header import shared
from common.shared import flash, rand
from common.shared import shared as shared_c

GRAVITY = cl_particles.GRAVITY
INSTANT = cl_particles.INSTANT
# the colors of the teleport, widow and BFG-like bursts
BURST_COLORS = (2 * 8, 13 * 8, 21 * 8, 18 * 8)
NUKE_COLORS = (110, 112, 114, 116)
# the highest monster flash number the client knows
MAX_MONSTER_FLASH = 210


def _vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


def _trail_start(start: np.ndarray, end: np.ndarray,
                 spacing: float) -> tuple[np.ndarray, np.ndarray, Any]:
    """A trail's first point, its step (``spacing`` along it) and its length."""
    move = _vector()
    move[:] = start
    vec = _vector()
    shared.VectorSubtract(end, start, vec)
    length = shared_c.VectorNormalize(vec)
    shared_c.VectorScale(vec, spacing, vec)
    return move, vec, length


def _countdown(length: Any, step: float, whole: bool = False) -> Iterator[None]:
    """The passes of the C's ``while (len > 0) { len -= step; ... }``.

    ``whole`` is for the C's ``int len``: the length is cut to a whole
    number first, and after each step again, so a step under 1 still takes
    away 1.
    """
    if whole:
        length = int(length)
        while length > 0:
            length = int(length - step)
            yield
    else:
        while length > 0:
            length -= step
            yield


def normal_vectors(forward: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two unit vectors at right angles to ``forward`` (unit) and each other."""
    right = _vector()
    up = _vector()
    # this rotation and negation guarantees a vector not colinear with forward
    right[1] = -forward[0]
    right[2] = forward[1]
    right[0] = forward[2]
    d = shared.DotProduct(right, forward)
    shared_c.VectorMA(right, -d, forward, right)
    shared_c.VectorNormalize(right)
    shared_c.CrossProduct(right, forward, up)
    return right, up


def _random_direction() -> np.ndarray:
    direction = _vector()
    direction[0] = rand.crandk()
    direction[1] = rand.crandk()
    direction[2] = rand.crandk()
    shared_c.VectorNormalize(direction)
    return direction


# --- muzzle flashes


def _machinegun_sound() -> str:
    return f"weapons/machgf{(rand.randk() % 5) + 1}b.wav"


def _tank_machinegun_sound() -> str:
    return f"tank/tnkatk2{chr(97 + rand.randk() % 5)}.wav"


# a sound: its name (or a function picking one), channel and time offset
FlashSound = tuple[str | Callable[[], str], int, float]


@dataclass(frozen=True, slots=True)
class PlayerFlash:
    color: tuple[float, float, float]
    sounds: tuple[FlashSound, ...] = ()
    radius: float | None = None  # replaces the light's radius, plus up to 31
    duration: float = 0  # how much longer than a frame the light lasts (ms)
    login: bool = False  # logins, logouts and respawns: full volume, and particles


def _weapon(sound: str | Callable[[], str]) -> tuple[FlashSound, ...]:
    return ((sound, shared.CHAN_WEAPON, 0),)


def _with_reload(fire: str, reload: str) -> tuple[FlashSound, ...]:
    return ((fire, shared.CHAN_WEAPON, 0), (reload, shared.CHAN_AUTO, 0.1))


_YELLOW = (1, 1, 0)
_LOGIN_SOUND = _weapon("weapons/grenlf1a.wav")

# MZ_*: the player's weapons (svc_muzzleflash)
PLAYER_FLASHES: dict[int, PlayerFlash] = {
    shared.MZ_BLASTER: PlayerFlash(_YELLOW, _weapon("weapons/blastf1a.wav")),
    shared.MZ_BLUEHYPERBLASTER: PlayerFlash((0, 0, 1), _weapon("weapons/hyprbf1a.wav")),
    shared.MZ_HYPERBLASTER: PlayerFlash(_YELLOW, _weapon("weapons/hyprbf1a.wav")),
    shared.MZ_MACHINEGUN: PlayerFlash(_YELLOW, _weapon(_machinegun_sound)),
    shared.MZ_SHOTGUN: PlayerFlash(
        _YELLOW, _with_reload("weapons/shotgf1b.wav", "weapons/shotgr1b.wav")),
    shared.MZ_SSHOTGUN: PlayerFlash(_YELLOW, _weapon("weapons/sshotf1b.wav")),
    shared.MZ_CHAINGUN1: PlayerFlash((1, 0.25, 0), _weapon(_machinegun_sound), radius=200.0),
    shared.MZ_CHAINGUN2: PlayerFlash(
        (1, 0.5, 0), ((_machinegun_sound, shared.CHAN_WEAPON, 0),
                      (_machinegun_sound, shared.CHAN_WEAPON, 0.05)),
        radius=225.0, duration=0.1),
    shared.MZ_CHAINGUN3: PlayerFlash(
        _YELLOW, ((_machinegun_sound, shared.CHAN_WEAPON, 0),
                  (_machinegun_sound, shared.CHAN_WEAPON, 0.033),
                  (_machinegun_sound, shared.CHAN_WEAPON, 0.066)),
        radius=250.0, duration=0.1),
    shared.MZ_RAILGUN: PlayerFlash((0.5, 0.5, 1.0), _weapon("weapons/railgf1a.wav")),
    shared.MZ_ROCKET: PlayerFlash(
        (1, 0.5, 0.2), _with_reload("weapons/rocklf1a.wav", "weapons/rocklr1b.wav")),
    shared.MZ_GRENADE: PlayerFlash(
        (1, 0.5, 0), _with_reload("weapons/grenlf1a.wav", "weapons/grenlr1b.wav")),
    shared.MZ_BFG: PlayerFlash((0, 1, 0), _weapon("weapons/bfg__f1y.wav")),
    shared.MZ_LOGIN: PlayerFlash((0, 1, 0), _LOGIN_SOUND, duration=1, login=True),
    shared.MZ_LOGOUT: PlayerFlash((1, 0, 0), _LOGIN_SOUND, duration=1, login=True),
    shared.MZ_RESPAWN: PlayerFlash(_YELLOW, _LOGIN_SOUND, duration=1.0, login=True),
    shared.MZ_PHALANX: PlayerFlash((1, 0.5, 0.5), _weapon("weapons/plasshot.wav")),
    shared.MZ_IONRIPPER: PlayerFlash((1, 0.5, 0.5), _weapon("weapons/rippfire.wav")),
    shared.MZ_ETF_RIFLE: PlayerFlash((0.9, 0.7, 0), _weapon("weapons/nail1.wav")),
    shared.MZ_SHOTGUN2: PlayerFlash(_YELLOW, _weapon("weapons/shotg2.wav")),
    shared.MZ_HEATBEAM: PlayerFlash(_YELLOW, duration=100),
    shared.MZ_BLASTER2: PlayerFlash((0, 1, 0), _weapon("weapons/blastf1a.wav")),
    # negative lights darken
    shared.MZ_TRACKER: PlayerFlash((-1, -1, -1), _weapon("weapons/disint2.wav")),
    shared.MZ_NUKE1: PlayerFlash((1, 0, 0), duration=100),
    shared.MZ_NUKE2: PlayerFlash(_YELLOW, duration=100),
    shared.MZ_NUKE4: PlayerFlash((0, 0, 1), duration=100),
    shared.MZ_NUKE8: PlayerFlash((0, 1, 1), duration=100),
}


def _read_entity(caller: str) -> int:
    entity = movemsg.MSG_ReadShort(netchan.net_message)
    if entity < 1 or entity > client_h.MAX_CL_ENTNUM:
        clientserver.Com_Error(common_h.ERR_DROP, "%s: bad entity %d > %d\n", caller, entity,
                               client_h.MAX_CL_ENTNUM)
    return entity


def add_muzzle_flash() -> None:
    """Reads svc_muzzleflash: a player's weapon fired (or they logged in or out)."""
    entity = _read_entity("CL_AddMuzzleFlash")
    weapon = movemsg.MSG_ReadByte(netchan.net_message)
    silenced = weapon & shared.MZ_SILENCED
    weapon &= ~shared.MZ_SILENCED
    player = cl_main.client.alloc_entity(entity)
    if not player:
        return

    time = cl_main.cl.time
    light = cl_lights.dynamic_lights.alloc(entity, time)
    forward, right = _vector(), _vector()
    light.origin[:] = player.current.origin
    shared_c.AngleVectors(player.current.angles, forward, right, None)
    shared_c.VectorMA(light.origin, 18, forward, light.origin)
    shared_c.VectorMA(light.origin, 16, right, light.origin)
    light.radius = (100.0 if silenced else 200.0) + (rand.randk() & 31)
    light.minlight = 32
    light.die = time

    kind = PLAYER_FLASHES.get(weapon)
    if kind is None:
        return
    if kind.radius is not None:
        light.radius = kind.radius + (rand.randk() & 31)
    light.color[:] = kind.color
    if kind.duration:
        light.die = time + kind.duration
    volume = 1 if kind.login or not silenced else 0.2
    for sound, channel, offset in kind.sounds:
        name = sound if isinstance(sound, str) else sound()
        sound_c.S_StartSound(None, entity, channel, sound_c.S_RegisterSound(name), volume,
                             shared.ATTN_NORM, offset)
    if kind.login:
        logout_effect(player.current.origin, weapon)


@dataclass(frozen=True, slots=True)
class MonsterFlash:
    color: tuple[float, float, float]
    sound: str | Callable[[], str] | None = None
    attenuation: float = shared.ATTN_NORM
    puff: bool = False  # a puff of particles
    smoke: bool = False  # smoke and a flash
    radius: tuple[float, int] | None = None  # replaces the light's: base + (rand & mask)
    duration: float = 0


def _monster_flashes() -> dict[int, MonsterFlash]:
    gun = {"puff": True, "smoke": True}
    orange = (1, 0.5, 0.2)
    # the MZ2_* names (without MZ2_) of each kind of flash
    groups: list[tuple[str, MonsterFlash]] = [
        (("INFANTRY_MACHINEGUN_1 INFANTRY_MACHINEGUN_2 INFANTRY_MACHINEGUN_3 "
          "INFANTRY_MACHINEGUN_4 INFANTRY_MACHINEGUN_5 INFANTRY_MACHINEGUN_6 "
          "INFANTRY_MACHINEGUN_7 INFANTRY_MACHINEGUN_8 INFANTRY_MACHINEGUN_9 "
          "INFANTRY_MACHINEGUN_10 INFANTRY_MACHINEGUN_11 INFANTRY_MACHINEGUN_12 "
          "INFANTRY_MACHINEGUN_13"),
         MonsterFlash(_YELLOW, "infantry/infatck1.wav", **gun)),
        (("SOLDIER_MACHINEGUN_1 SOLDIER_MACHINEGUN_2 SOLDIER_MACHINEGUN_3 "
          "SOLDIER_MACHINEGUN_4 SOLDIER_MACHINEGUN_5 SOLDIER_MACHINEGUN_6 "
          "SOLDIER_MACHINEGUN_7 SOLDIER_MACHINEGUN_8"),
         MonsterFlash(_YELLOW, "soldier/solatck3.wav", **gun)),
        (("GUNNER_MACHINEGUN_1 GUNNER_MACHINEGUN_2 GUNNER_MACHINEGUN_3 GUNNER_MACHINEGUN_4 "
          "GUNNER_MACHINEGUN_5 GUNNER_MACHINEGUN_6 GUNNER_MACHINEGUN_7 GUNNER_MACHINEGUN_8"),
         MonsterFlash(_YELLOW, "gunner/gunatck2.wav", **gun)),
        (("ACTOR_MACHINEGUN_1 SUPERTANK_MACHINEGUN_1 SUPERTANK_MACHINEGUN_2 "
          "SUPERTANK_MACHINEGUN_3 SUPERTANK_MACHINEGUN_4 SUPERTANK_MACHINEGUN_5 "
          "SUPERTANK_MACHINEGUN_6 TURRET_MACHINEGUN"),
         MonsterFlash(_YELLOW, "infantry/infatck1.wav", **gun)),
        (("BOSS2_MACHINEGUN_L1 BOSS2_MACHINEGUN_L2 BOSS2_MACHINEGUN_L3 BOSS2_MACHINEGUN_L4 "
          "BOSS2_MACHINEGUN_L5 CARRIER_MACHINEGUN_L1 CARRIER_MACHINEGUN_L2"),
         MonsterFlash(_YELLOW, "infantry/infatck1.wav", shared.ATTN_NONE, **gun)),
        (("SOLDIER_BLASTER_1 SOLDIER_BLASTER_2 SOLDIER_BLASTER_3 SOLDIER_BLASTER_4 "
          "SOLDIER_BLASTER_5 SOLDIER_BLASTER_6 SOLDIER_BLASTER_7 SOLDIER_BLASTER_8 "
          "TURRET_BLASTER"),
         MonsterFlash(_YELLOW, "soldier/solatck2.wav")),
        ("FLYER_BLASTER_1 FLYER_BLASTER_2",
         MonsterFlash(_YELLOW, "flyer/flyatck3.wav")),
        ("MEDIC_BLASTER_1",
         MonsterFlash(_YELLOW, "medic/medatck1.wav")),
        ("HOVER_BLASTER_1",
         MonsterFlash(_YELLOW, "hover/hovatck1.wav")),
        ("FLOAT_BLASTER_1",
         MonsterFlash(_YELLOW, "floater/fltatck1.wav")),
        (("SOLDIER_SHOTGUN_1 SOLDIER_SHOTGUN_2 SOLDIER_SHOTGUN_3 SOLDIER_SHOTGUN_4 "
          "SOLDIER_SHOTGUN_5 SOLDIER_SHOTGUN_6 SOLDIER_SHOTGUN_7 SOLDIER_SHOTGUN_8"),
         MonsterFlash(_YELLOW, "soldier/solatck1.wav", smoke=True)),
        ("TANK_BLASTER_1 TANK_BLASTER_2 TANK_BLASTER_3",
         MonsterFlash(_YELLOW, "tank/tnkatck3.wav")),
        (("TANK_MACHINEGUN_1 TANK_MACHINEGUN_2 TANK_MACHINEGUN_3 TANK_MACHINEGUN_4 "
          "TANK_MACHINEGUN_5 TANK_MACHINEGUN_6 TANK_MACHINEGUN_7 TANK_MACHINEGUN_8 "
          "TANK_MACHINEGUN_9 TANK_MACHINEGUN_10 TANK_MACHINEGUN_11 TANK_MACHINEGUN_12 "
          "TANK_MACHINEGUN_13 TANK_MACHINEGUN_14 TANK_MACHINEGUN_15 TANK_MACHINEGUN_16 "
          "TANK_MACHINEGUN_17 TANK_MACHINEGUN_18 TANK_MACHINEGUN_19"),
         MonsterFlash(_YELLOW, _tank_machinegun_sound, **gun)),
        ("CHICK_ROCKET_1 TURRET_ROCKET",
         MonsterFlash(orange, "chick/chkatck2.wav")),
        ("TANK_ROCKET_1 TANK_ROCKET_2 TANK_ROCKET_3",
         MonsterFlash(orange, "tank/tnkatck1.wav")),
        (("SUPERTANK_ROCKET_1 SUPERTANK_ROCKET_2 SUPERTANK_ROCKET_3 BOSS2_ROCKET_1 "
          "BOSS2_ROCKET_2 BOSS2_ROCKET_3 BOSS2_ROCKET_4 CARRIER_ROCKET_1"),
         MonsterFlash(orange, "tank/rocket.wav")),
        ("GUNNER_GRENADE_1 GUNNER_GRENADE_2 GUNNER_GRENADE_3 GUNNER_GRENADE_4",
         MonsterFlash((1, 0.5, 0), "gunner/gunatck3.wav")),
        ("GLADIATOR_RAILGUN_1 CARRIER_RAILGUN WIDOW_RAIL",
         MonsterFlash((0.5, 0.5, 1.0))),
        ("MAKRON_BFG",
         MonsterFlash((0.5, 1, 0.5))),
        (("MAKRON_BLASTER_1 MAKRON_BLASTER_2 MAKRON_BLASTER_3 MAKRON_BLASTER_4 "
          "MAKRON_BLASTER_5 MAKRON_BLASTER_6 MAKRON_BLASTER_7 MAKRON_BLASTER_8 "
          "MAKRON_BLASTER_9 MAKRON_BLASTER_10 MAKRON_BLASTER_11 MAKRON_BLASTER_12 "
          "MAKRON_BLASTER_13 MAKRON_BLASTER_14 MAKRON_BLASTER_15 MAKRON_BLASTER_16 "
          "MAKRON_BLASTER_17"),
         MonsterFlash(_YELLOW, "makron/blaster.wav")),
        (("JORG_MACHINEGUN_L1 JORG_MACHINEGUN_L2 JORG_MACHINEGUN_L3 JORG_MACHINEGUN_L4 "
          "JORG_MACHINEGUN_L5 JORG_MACHINEGUN_L6"),
         MonsterFlash(_YELLOW, "boss3/xfire.wav", **gun)),
        (("JORG_MACHINEGUN_R1 JORG_MACHINEGUN_R2 JORG_MACHINEGUN_R3 JORG_MACHINEGUN_R4 "
          "JORG_MACHINEGUN_R5 JORG_MACHINEGUN_R6"),
         MonsterFlash(_YELLOW, **gun)),
        ("JORG_BFG_1",
         MonsterFlash((0.5, 1, 0.5))),
        (("BOSS2_MACHINEGUN_R1 BOSS2_MACHINEGUN_R2 BOSS2_MACHINEGUN_R3 BOSS2_MACHINEGUN_R4 "
          "BOSS2_MACHINEGUN_R5 CARRIER_MACHINEGUN_R1 CARRIER_MACHINEGUN_R2"),
         MonsterFlash(_YELLOW, **gun)),
        (("STALKER_BLASTER DAEDALUS_BLASTER MEDIC_BLASTER_2 WIDOW_BLASTER "
          "WIDOW_BLASTER_SWEEP1 WIDOW_BLASTER_SWEEP2 WIDOW_BLASTER_SWEEP3 "
          "WIDOW_BLASTER_SWEEP4 WIDOW_BLASTER_SWEEP5 WIDOW_BLASTER_SWEEP6 "
          "WIDOW_BLASTER_SWEEP7 WIDOW_BLASTER_SWEEP8 WIDOW_BLASTER_SWEEP9 WIDOW_BLASTER_100 "
          "WIDOW_BLASTER_90 WIDOW_BLASTER_80 WIDOW_BLASTER_70 WIDOW_BLASTER_60 "
          "WIDOW_BLASTER_50 WIDOW_BLASTER_40 WIDOW_BLASTER_30 WIDOW_BLASTER_20 "
          "WIDOW_BLASTER_10 WIDOW_BLASTER_0 WIDOW_BLASTER_10L WIDOW_BLASTER_20L "
          "WIDOW_BLASTER_30L WIDOW_BLASTER_40L WIDOW_BLASTER_50L WIDOW_BLASTER_60L "
          "WIDOW_BLASTER_70L WIDOW_RUN_1 WIDOW_RUN_2 WIDOW_RUN_3 WIDOW_RUN_4 WIDOW_RUN_5 "
          "WIDOW_RUN_6 WIDOW_RUN_7 WIDOW_RUN_8"),
         MonsterFlash((0, 1, 0), "tank/tnkatck3.wav")),
        ("WIDOW_DISRUPTOR",
         MonsterFlash((-1, -1, -1), "weapons/disint2.wav")),
        (("WIDOW_PLASMABEAM WIDOW2_BEAMER_1 WIDOW2_BEAMER_2 WIDOW2_BEAMER_3 WIDOW2_BEAMER_4 "
          "WIDOW2_BEAMER_5 WIDOW2_BEAM_SWEEP_1 WIDOW2_BEAM_SWEEP_2 WIDOW2_BEAM_SWEEP_3 "
          "WIDOW2_BEAM_SWEEP_4 WIDOW2_BEAM_SWEEP_5 WIDOW2_BEAM_SWEEP_6 WIDOW2_BEAM_SWEEP_7 "
          "WIDOW2_BEAM_SWEEP_8 WIDOW2_BEAM_SWEEP_9 WIDOW2_BEAM_SWEEP_10 "
          "WIDOW2_BEAM_SWEEP_11"),
         MonsterFlash(_YELLOW, radius=(300.0, 100), duration=200)),
    ]
    return {getattr(shared, "MZ2_" + name): kind
            for names, kind in groups for name in names.split()}


def add_monster_muzzle_flash() -> None:
    """Reads svc_muzzleflash2: a monster fired, from one of its flash points."""
    entity = _read_entity("CL_AddMuzzleFlash2")
    flash_number = movemsg.MSG_ReadByte(netchan.net_message)
    if flash_number > MAX_MONSTER_FLASH:
        clientserver.Com_DPrintf("%s: bad offset\n", "CL_AddMuzzleFlash2")
        return
    monster = cl_main.client.alloc_entity(entity)
    if not monster:
        return

    # where the flash is, from the monster's flash point table
    forward, right = _vector(), _vector()
    shared_c.AngleVectors(monster.current.angles, forward, right, None)
    offset = flash.MONSTER_FLASH_OFFSET[flash_number]
    current = monster.current.origin
    origin = _vector()
    for i in range(3):
        origin[i] = current[i] + forward[i] * offset[0] + right[i] * offset[1] + (
            offset[2] if i == 2 else 0)

    time = cl_main.cl.time
    light = cl_lights.dynamic_lights.alloc(entity, time)
    light.origin[:] = origin
    light.radius = 200.0 + (rand.randk() & 31)
    light.minlight = 32
    light.die = time
    kind = MONSTER_FLASHES.get(flash_number)
    if kind is None:
        return
    if kind.radius is not None:
        base, mask = kind.radius
        light.radius = base + (rand.randk() & mask)
    light.color[:] = kind.color
    if kind.duration:
        light.die = time + kind.duration
    if kind.puff:
        cl_particles.particle_effect(origin, shared_c.vec3_origin, 0, 40)
    if kind.smoke:
        cl_tempentities.temp_entities.smoke_and_flash(origin)
    if kind.sound:
        name = kind.sound if isinstance(kind.sound, str) else kind.sound()
        sound_c.S_StartSound(None, entity, shared.CHAN_WEAPON, sound_c.S_RegisterSound(name), 1,
                             kind.attenuation, 0)


# --- bursts


def teleporter_particles(ent: shared.entity_state_t) -> None:
    """The sparkles rising from a teleporter pad."""
    time = cl_main.cl.time
    for _ in range(8):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = 0xDB
        for j in range(2):
            p.org[j] = ent.origin[j] - 16 + (rand.randk() & 31)
            p.vel[j] = rand.crandk() * 14
        p.org[2] = ent.origin[2] - 8 + (rand.randk() & 7)
        p.vel[2] = 80 + (rand.randk() & 7)
        p.accel[0] = p.accel[1] = 0
        p.accel[2] = -GRAVITY
        p.alpha = 1.0
        p.alphavel = -0.5


def logout_effect(org: np.ndarray, kind: int) -> None:
    """A player logging in (green), out (red) or respawning (yellow)."""
    colors = {shared.MZ_LOGIN: 0xD0, shared.MZ_LOGOUT: 0x40}
    time = cl_main.cl.time
    for _ in range(500):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = colors.get(kind, 0xE0) + (rand.randk() & 7)
        p.org[0] = org[0] - 16 + rand.frandk() * 32
        p.org[1] = org[1] - 16 + rand.frandk() * 32
        p.org[2] = org[2] - 24 + rand.frandk() * 56
        for j in range(3):
            p.vel[j] = rand.crandk() * 20
        p.accel[0] = p.accel[1] = 0
        p.accel[2] = -GRAVITY
        p.alpha = 1.0
        p.alphavel = -1.0 / (1.0 + rand.frandk() * 0.3)


def item_respawn_particles(org: np.ndarray) -> None:
    time = cl_main.cl.time
    for _ in range(64):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = 0xD4 + (rand.randk() & 3)
        p.org[0] = org[0] + rand.crandk() * 8
        p.org[1] = org[1] + rand.crandk() * 8
        p.org[2] = org[2] + rand.crandk() * 8
        for j in range(3):
            p.vel[j] = rand.crandk() * 8
        p.accel[0] = p.accel[1] = 0
        p.accel[2] = -GRAVITY * 0.2
        p.alpha = 1.0
        p.alphavel = -1.0 / (1.0 + rand.frandk() * 0.3)


def _explosion_burst(org: np.ndarray, color: int, count: int, color_run: int | None,
                     speed: int, fade: float, fade_time: float, fade_spread: float) -> None:
    """Particles flung from ``org`` in every direction, then falling."""
    time = cl_main.cl.time
    for _ in range(count):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = color + (rand.randk() & 7 if color_run is None else rand.randk() % color_run)
        for j in range(3):
            p.org[j] = org[j] + ((rand.randk() % 32) - 16)
            p.vel[j] = (rand.randk() % (2 * speed)) - speed
        p.accel[0] = p.accel[1] = 0
        p.accel[2] = -GRAVITY
        p.alpha = 1.0
        p.alphavel = -fade / (fade_time + rand.frandk() * fade_spread)


def explosion_particles(org: np.ndarray) -> None:
    _explosion_burst(org, 0xE0, 256, None, 192, 0.8, 0.5, 0.3)


def bfg_explosion_particles(org: np.ndarray) -> None:
    _explosion_burst(org, 0xD0, 256, None, 192, 0.8, 0.5, 0.3)


def color_explosion_particles(org: np.ndarray, color: int, run: int) -> None:
    _explosion_burst(org, color, 128, run, 128, 0.4, 0.6, 0.2)


def big_teleport_particles(org: np.ndarray) -> None:
    """A boss teleporting: a ring of particles drawn in, rising."""
    time = cl_main.cl.time
    for _ in range(4096):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = BURST_COLORS[rand.randk() & 3]
        angle = math.pi * 2 * (rand.randk() & 1023) / 1023.0
        dist = rand.randk() & 31
        p.org[0] = org[0] + math.cos(angle) * dist
        p.vel[0] = math.cos(angle) * (70 + (rand.randk() & 63))
        p.accel[0] = -math.cos(angle) * 100
        p.org[1] = org[1] + math.sin(angle) * dist
        p.vel[1] = math.sin(angle) * (70 + (rand.randk() & 63))
        p.accel[1] = -math.sin(angle) * 100
        p.org[2] = org[2] + 8 + (rand.randk() % 90)
        p.vel[2] = -100 + (rand.randk() & 31)
        p.accel[2] = GRAVITY * 4
        p.alpha = 1.0
        p.alphavel = -0.3 / (0.5 + rand.frandk() * 0.3)


def blaster_particles(org: np.ndarray, direction: np.ndarray) -> None:
    """A blaster bolt's impact puff."""
    blaster_particles2(org, direction, 0xE0)


def blaster_particles2(org: np.ndarray, direction: np.ndarray, color: int) -> None:
    """A blaster impact puff in eight shades of ``color``."""
    time = cl_main.cl.time
    for _ in range(40):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = color + (rand.randk() & 7)
        d = rand.randk() & 15
        for j in range(3):
            p.org[j] = org[j] + ((rand.randk() & 7) - 4) + d * direction[j]
            p.vel[j] = direction[j] * 30 + rand.crandk() * 40
        p.accel[0] = p.accel[1] = 0
        p.accel[2] = -GRAVITY
        p.alpha = 1.0
        p.alphavel = -1.0 / (0.5 + rand.frandk() * 0.3)


def teleport_particles(org: np.ndarray) -> None:
    """A player teleporting: a box of particles bursting out."""
    time = cl_main.cl.time
    direction = _vector()
    for i in range(-16, 16 + 1, 4):
        for j in range(-16, 16 + 1, 4):
            for k in range(-16, 32 + 1, 4):
                p = cl_particles.particles.new()
                if p is None:
                    return
                p.time = time
                p.color = 7 + (rand.randk() & 7)
                p.alpha = 1.0
                p.alphavel = -1.0 / (0.3 + (rand.randk() & 7) * 0.02)
                p.org[0] = org[0] + i + (rand.randk() & 3)
                p.org[1] = org[1] + j + (rand.randk() & 3)
                p.org[2] = org[2] + k + (rand.randk() & 3)
                direction[0] = j * 8.0
                direction[1] = i * 8.0
                direction[2] = k * 8.0
                shared_c.VectorNormalize(direction)
                shared_c.VectorScale(direction, 50 + (rand.randk() & 63), p.vel)
                p.accel[0] = p.accel[1] = 0
                p.accel[2] = -GRAVITY


def widow_splash(org: np.ndarray) -> None:
    time = cl_main.cl.time
    for _ in range(256):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = BURST_COLORS[rand.randk() & 3]
        direction = _random_direction()
        shared_c.VectorMA(org, 45.0, direction, p.org)
        shared_c.VectorMA(shared_c.vec3_origin, 40.0, direction, p.vel)
        p.accel[0] = p.accel[1] = 0
        p.alpha = 1.0
        p.alphavel = -0.8 / (0.5 + rand.frandk() * 0.3)


def _shell(origin: np.ndarray, count: int, radius: float,
           color: int | Callable[[], int]) -> None:
    """A sphere of particles around ``origin``, drawn for one frame."""
    time = cl_main.cl.time
    for _ in range(count):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = INSTANT
        p.color = color if isinstance(color, int) else color()
        shared_c.VectorMA(origin, radius, _random_direction(), p.org)


def tracker_shell(origin: np.ndarray) -> None:
    _shell(origin, 300, 40, 0)


def monster_plasma_shell(origin: np.ndarray) -> None:
    _shell(origin, 40, 10, 0xE0)


def widow_beam_out(sustain: "cl_tempentities.Sustain") -> None:
    """The widow's beam out: a sphere growing over 2.1 seconds."""
    ratio = 1.0 - ((sustain.endtime - cl_main.cl.time) / 2100.0)
    _shell(sustain.org, 300, 45.0 * ratio, lambda: BURST_COLORS[rand.randk() & 3])


def nuke_blast(sustain: "cl_tempentities.Sustain") -> None:
    """The nuke: a sphere growing over a second."""
    ratio = 1.0 - ((sustain.endtime - cl_main.cl.time) / 1000.0)
    _shell(sustain.org, 700, 200.0 * ratio, lambda: NUKE_COLORS[rand.randk() & 3])


def _plume(org: np.ndarray, direction: np.ndarray, color: int, count: int, magnitude: int,
           gravity: float) -> None:
    """Particles blown along ``direction``, spreading."""
    right, up = normal_vectors(direction)
    time = cl_main.cl.time
    for _ in range(count):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.color = color + (rand.randk() & 7)
        for j in range(3):
            p.org[j] = org[j] + magnitude * 0.1 * rand.crandk()
        shared_c.VectorScale(direction, magnitude, p.vel)
        d = rand.crandk() * magnitude / 3
        shared_c.VectorMA(p.vel, d, right, p.vel)
        d = rand.crandk() * magnitude / 3
        shared_c.VectorMA(p.vel, d, up, p.vel)
        p.accel[0] = p.accel[1] = 0
        p.accel[2] = gravity
        p.alpha = 1.0
        p.alphavel = -1.0 / (0.5 + rand.frandk() * 0.3)


def particle_steam_effect(org: np.ndarray, direction: np.ndarray, color: int, count: int,
                          magnitude: int) -> None:
    _plume(org, direction, color, count, magnitude, -GRAVITY / 2)


def particle_smoke_effect(org: np.ndarray, direction: np.ndarray, color: int, count: int,
                          magnitude: int) -> None:
    """Like steam, but without gravity."""
    _plume(org, direction, color, count, magnitude, 0)


def steam_sustain(sustain: "cl_tempentities.Sustain") -> None:
    """A steam jet's puff, every ``thinkinterval``."""
    direction = _vector()
    direction[:] = sustain.dir
    _plume(sustain.org, direction, sustain.color, sustain.count, sustain.magnitude,
           -GRAVITY / 2)
    sustain.nextthink += sustain.thinkinterval


# --- trails


def blaster_trail(start: np.ndarray, end: np.ndarray) -> None:
    _blaster_trail(start, end, 0xE0, whole=True)


def blaster_trail2(start: np.ndarray, end: np.ndarray) -> None:
    """The green blaster's trail; its particles keep the color of their last use, as in
    the C, whose length here is a float."""
    _blaster_trail(start, end, None, whole=False)


def _blaster_trail(start: np.ndarray, end: np.ndarray, color: int | None,
                   whole: bool) -> None:
    move, vec, length = _trail_start(start, end, 5)
    time = cl_main.cl.time
    for _ in _countdown(length, 5, whole=whole):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = -1.0 / (0.3 + rand.frandk() * 0.2)
        if color is not None:
            p.color = color
        for j in range(3):
            p.org[j] = move[j] + rand.crandk()
            p.vel[j] = rand.crandk() * 5
            p.accel[j] = 0
        move += vec


def flag_trail(start: np.ndarray, end: np.ndarray, color: int) -> None:
    _flag_trail(start, end, color, whole=True)


def tag_trail(start: np.ndarray, end: np.ndarray, color: int) -> None:
    """The tag token's trail: a flag trail with one more particle at the end."""
    _flag_trail(start, end, color, whole=False, to_end=True)


def _flag_trail(start: np.ndarray, end: np.ndarray, color: int, whole: bool,
                to_end: bool = False) -> None:
    move, vec, length = _trail_start(start, end, 5)
    time = cl_main.cl.time
    if to_end:
        # the C's `while (len >= 0)`
        steps = 0
        while length >= 0:
            length -= 5
            steps += 1
        passes: Iterator[Any] = iter(range(steps))
    else:
        passes = _countdown(length, 5, whole=whole)
    for _ in passes:
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = -1.0 / (0.8 + rand.frandk() * 0.2)
        p.color = color
        for j in range(3):
            p.org[j] = move[j] + rand.crandk() * 16
            p.vel[j] = rand.crandk() * 5
            p.accel[j] = 0
        move += vec


def diminishing_trail(start: np.ndarray, end: np.ndarray, old: client_h.ClientEntity,
                      flags: int) -> None:
    """A gib's blood, or a grenade's or rocket's smoke, thinning out as it flies."""
    move, vec, length = _trail_start(start, end, 0.5)
    time = cl_main.cl.time
    if old.trail_count > 900:
        orgscale, velscale = 4, 15
    elif old.trail_count > 800:
        orgscale, velscale = 2, 10
    else:
        orgscale, velscale = 1, 5

    for _ in _countdown(length, 0.5, whole=True):
        if cl_particles.particles.full():
            return
        # fewer particles as it flies
        if (rand.randk() & 1023) < old.trail_count:
            p = cl_particles.particles.new()
            p.accel[:] = 0
            p.time = time
            if flags & (shared.EF_GIB | shared.EF_GREENGIB):
                p.alpha = 1.0
                p.alphavel = -1.0 / (1 + rand.frandk() * 0.4)
                base = 0xE8 if flags & shared.EF_GIB else 0xDB
                p.color = base + (rand.randk() & 7)
                for j in range(3):
                    p.org[j] = move[j] + rand.crandk() * orgscale
                    p.vel[j] = rand.crandk() * velscale
                    p.accel[j] = 0
                p.vel[2] -= GRAVITY
            else:
                p.alpha = 1.0
                p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
                p.color = 4 + (rand.randk() & 7)
                for j in range(3):
                    p.org[j] = move[j] + rand.crandk() * orgscale
                    p.vel[j] = rand.crandk() * velscale
                p.accel[2] = 20
        old.trail_count = max(old.trail_count - 5, 100)
        move += vec


def rocket_trail(start: np.ndarray, end: np.ndarray, old: client_h.ClientEntity) -> None:
    """A rocket's smoke and fire."""
    diminishing_trail(start, end, old, shared.EF_ROCKET)
    move, vec, length = _trail_start(start, end, 1)
    time = cl_main.cl.time
    for _ in _countdown(length, 1, whole=True):
        if cl_particles.particles.full():
            return
        if (rand.randk() & 7) == 0:
            p = cl_particles.particles.new()
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
            p.color = 0xDC + (rand.randk() & 3)
            for j in range(3):
                p.org[j] = move[j] + rand.crandk() * 5
                p.vel[j] = rand.crandk() * 20
            p.accel[2] = -GRAVITY
        move += vec


def rail_trail(start: np.ndarray, end: np.ndarray) -> None:
    """The railgun's spiral and its core."""
    move = _vector()
    move[:] = start
    vec = _vector()
    shared.VectorSubtract(end, start, vec)
    length = int(shared_c.VectorNormalize(vec))
    right, up = normal_vectors(vec)
    time = cl_main.cl.time
    direction = _vector()
    for i in range(length):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.accel[:] = 0
        d = i * 0.1
        shared_c.VectorScale(right, math.cos(d), direction)
        shared_c.VectorMA(direction, math.sin(d), up, direction)
        p.alpha = 1.0
        p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
        p.color = 0x74 + (rand.randk() & 7)
        for j in range(3):
            p.org[j] = move[j] + direction[j] * 3
            p.vel[j] = direction[j] * 6
        move += vec

    # the core
    spacing = 0.75
    shared_c.VectorScale(vec, spacing, vec)
    move[:] = start
    for _ in _countdown(length, spacing, whole=True):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = time
        p.accel[:] = 0
        p.alpha = 1.0
        p.alphavel = -1.0 / (0.6 + rand.frandk() * 0.2)
        p.color = 0x0 + (rand.randk() & 15)
        for j in range(3):
            p.org[j] = move[j] + rand.crandk() * 3
            p.vel[j] = rand.crandk() * 3
            p.accel[j] = 0
        move += vec


def ionripper_trail(start: np.ndarray, end: np.ndarray) -> None:
    """The ionripper's trail, its particles flung left and right in turn."""
    move, vec, length = _trail_start(start, end, 5)
    time = cl_main.cl.time
    left = False
    for _ in _countdown(length, 5, whole=True):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 0.5
        p.alphavel = -1.0 / (0.3 + rand.frandk() * 0.2)
        p.color = 0xE4 + (rand.randk() & 3)
        for j in range(3):
            p.org[j] = move[j]
            p.accel[j] = 0
        p.vel[0] = 10 if left else -10
        left = not left
        p.vel[1] = 0
        p.vel[2] = 0
        move += vec


def bubble_trail(start: np.ndarray, end: np.ndarray) -> None:
    """Bubbles every 32 units."""
    move, vec, length = _trail_start(start, end, 32)
    time = cl_main.cl.time
    for _ in range(0, int(length), 32):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
        p.color = 4 + (rand.randk() & 7)
        for j in range(3):
            p.org[j] = move[j] + rand.crandk() * 2
            p.vel[j] = rand.crandk() * 5
        p.vel[2] += 6
        move += vec


def bubble_trail2(start: np.ndarray, end: np.ndarray, spacing: int) -> None:
    """Bubbles every ``spacing`` units, rising faster."""
    move, vec, length = _trail_start(start, end, spacing)
    time = cl_main.cl.time
    # the C's int i < float len
    for _ in range(0, math.ceil(length), spacing):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = -1.0 / (1 + rand.frandk() * 0.1)
        p.color = 4 + (rand.randk() & 7)
        for j in range(3):
            p.org[j] = move[j] + rand.crandk() * 2
            p.vel[j] = rand.crandk() * 10
        p.org[2] -= 4
        p.vel[2] += 20
        move += vec


def debug_trail(start: np.ndarray, end: np.ndarray) -> None:
    """A line of long-lived particles, for debugging."""
    move, vec, length = _trail_start(start, end, 3)
    for _ in _countdown(length, 3):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.time = cl_main.cl.time
        p.accel[:] = 0
        p.vel[:] = 0
        p.alpha = 1.0
        p.alphavel = -0.1
        p.color = 0x74 + (rand.randk() & 7)
        p.org[:] = move
        move += vec


def force_wall(start: np.ndarray, end: np.ndarray, color: int) -> None:
    move, vec, length = _trail_start(start, end, 4)
    time = cl_main.cl.time
    for _ in _countdown(length, 4):
        if cl_particles.particles.full():
            return
        if rand.frandk() > 0.3:
            p = cl_particles.particles.new()
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (3.0 + rand.frandk() * 0.5)
            p.color = color
            for j in range(3):
                p.org[j] = move[j] + rand.crandk() * 3
                p.accel[j] = 0
            p.vel[0] = 0
            p.vel[1] = 0
            p.vel[2] = -40 - (rand.crandk() * 10)
        move += vec


def tracker_trail(start: np.ndarray, end: np.ndarray, color: int) -> None:
    """The tracker's trail, a wave along its path."""
    move, vec, length = _trail_start(start, end, 1)
    forward = _vector()
    forward[:] = vec
    angle_dir = _vector()
    right, up = _vector(), _vector()
    shared_c.AngleVectors2(forward, angle_dir)
    shared_c.AngleVectors(angle_dir, forward, right, up)
    shared_c.VectorScale(vec, 3, vec)
    time = cl_main.cl.time
    for _ in _countdown(length, 3):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = -2.0
        p.color = color
        dist = shared.DotProduct(move, forward)
        shared_c.VectorMA(move, 8 * math.cos(dist), up, p.org)
        for j in range(3):
            p.vel[j] = 0
            p.accel[j] = 0
        p.vel[2] = 5
        move += vec


def heatbeam(start: np.ndarray, forward: np.ndarray) -> None:
    """The rings around the player's heat beam."""
    end = _vector()
    shared_c.VectorMA(start, 4096, forward, end)
    move = _vector()
    move[:] = start
    vec = _vector()
    shared.VectorSubtract(end, start, vec)
    length = shared_c.VectorNormalize(vec)
    right = _vector()
    up = _vector()
    right[:] = cl_main.cl.v_right
    up[:] = cl_main.cl.v_up
    shared_c.VectorMA(move, -0.5, right, move)
    shared_c.VectorMA(move, -0.5, up, move)
    time = cl_main.cl.time
    ltime = cl_main.cl.time / 1000.0
    step = 32.0
    start_pt = math.fmod(ltime * 96.0, step)
    shared_c.VectorMA(move, start_pt, vec, move)
    shared_c.VectorScale(vec, step, vec)
    rstep = math.pi / 10.0
    direction = _vector()
    i = start_pt
    while i < length:
        if i > step * 5:
            # no rings after the fifth
            break
        rot = 0
        while rot < math.pi * 2:
            p = cl_particles.particles.new()
            if p is None:
                return
            p.time = time
            p.accel[:] = 0
            variance = 0.5
            c = math.cos(rot) * variance
            s = math.sin(rot) * variance
            # trimmed near the start, so it looks like it starts at the origin
            if i < 10:
                shared_c.VectorScale(right, c * (i / 10.0), direction)
                shared_c.VectorMA(direction, s * (i / 10.0), up, direction)
            else:
                shared_c.VectorScale(right, c, direction)
                shared_c.VectorMA(direction, s, up, direction)
            p.alpha = 0.5
            p.alphavel = -1000.0
            p.color = 223 - (rand.randk() & 7)
            for j in range(3):
                p.org[j] = move[j] + direction[j] * 3
                p.vel[j] = 0
            rot += rstep
        move += vec
        i += step


# --- entities' effects


# the rotation speeds of the fly and BFG particles, seeded from the shared
# random sequence the first time they are needed, as the C does
_avelocities = np.zeros((common_h.NUMVERTEXNORMALS, 3), dtype=np.float32)


def _seed_avelocities() -> None:
    if not _avelocities[0][0]:
        for i in range(common_h.NUMVERTEXNORMALS):
            _avelocities[i][0] = (rand.randk() & 255) * 0.01
            _avelocities[i][1] = (rand.randk() & 255) * 0.01
            _avelocities[i][2] = (rand.randk() & 255) * 0.01


def _orbit(i: int, ltime: float) -> np.ndarray:
    """The direction particle ``i`` of an orbiting swarm faces at ``ltime`` (seconds)."""
    forward = _vector()
    angle = ltime * _avelocities[i][0]
    sy = math.sin(angle)
    cy = math.cos(angle)
    angle = ltime * _avelocities[i][1]
    sp = math.sin(angle)
    cp = math.cos(angle)
    forward[0] = cp * cy
    forward[1] = cp * sy
    forward[2] = -sp
    return forward


def _orbit_particle(origin: np.ndarray, i: int, ltime: float, forward: np.ndarray,
                    time: float) -> cl_particles.Particle | None:
    p = cl_particles.particles.new()
    if p is None:
        return None
    p.time = time
    dist = math.sin(ltime + i) * 64
    for j in range(3):
        p.org[j] = origin[j] + movemsg.bytedirs[i][j] * dist + forward[j] * 16
    p.vel[:] = 0
    p.accel[:] = 0
    return p


def fly_particles(origin: np.ndarray, count: int) -> None:
    """The flies around a corpse."""
    time = cl_main.cl.time
    count = min(count, common_h.NUMVERTEXNORMALS)
    _seed_avelocities()
    ltime = time / 1000.0
    for i in range(0, count, 2):
        p = _orbit_particle(origin, i, ltime, _orbit(i, ltime), time)
        if p is None:
            return
        p.color = 0
        p.colorvel = 0
        p.alpha = 1
        p.alphavel = -100


def fly_effect(ent: client_h.ClientEntity, origin: np.ndarray) -> None:
    """The flies come in over 20 seconds, stay, and go over the last 20 of a minute."""
    time = cl_main.cl.time
    if ent.fly_stop_time < time:
        starttime = time
        ent.fly_stop_time = time + 60000
    else:
        starttime = ent.fly_stop_time - 60000
    n = time - starttime
    if n < 20000:
        count = int(n * 162 / 20000.0)
    else:
        n = ent.fly_stop_time - time
        count = int(n * 162 / 20000.0) if n < 20000 else 162
    fly_particles(origin, count)


def bfg_particles(ent: Any) -> None:
    """The swarm around a BFG ball."""
    time = cl_main.cl.time
    _seed_avelocities()
    ltime = time / 1000.0
    v = _vector()
    for i in range(common_h.NUMVERTEXNORMALS):
        p = _orbit_particle(ent.origin, i, ltime, _orbit(i, ltime), time)
        if p is None:
            return
        shared.VectorSubtract(p.org, ent.origin, v)
        dist = shared_c.VectorLength(v) / 90.0
        p.color = math.floor(0xD0 + dist * 7)
        p.colorvel = 0
        p.alpha = 1.0 - dist
        p.alphavel = -100


def trap_particles(ent: Any) -> None:
    """The trap's rising column, and its burst."""
    time = cl_main.cl.time
    ent.origin[2] -= 14
    start = _vector()
    end = _vector()
    start[:] = ent.origin
    end[:] = ent.origin
    end[2] += 64
    move, vec, length = _trail_start(start, end, 5)
    for _ in _countdown(length, 5, whole=True):
        p = cl_particles.particles.new()
        if p is None:
            return
        p.accel[:] = 0
        p.time = time
        p.alpha = 1.0
        p.alphavel = -1.0 / (0.3 + rand.frandk() * 0.2)
        p.color = 0xE0
        for j in range(3):
            p.org[j] = move[j] + rand.crandk()
            p.vel[j] = rand.crandk() * 15
            p.accel[j] = 0
        p.accel[2] = GRAVITY
        move += vec

    ent.origin[2] += 14
    org = _vector()
    org[:] = ent.origin
    direction = _vector()
    for i in range(-2, 2 + 1, 4):
        for j in range(-2, 2 + 1, 4):
            for k in range(-2, 4 + 1, 4):
                p = cl_particles.particles.new()
                if p is None:
                    return
                p.time = time
                p.color = 0xE0 + (rand.randk() & 3)
                p.alpha = 1.0
                p.alphavel = -1.0 / (0.3 + (rand.randk() & 7) * 0.02)
                p.org[0] = org[0] + i + ((rand.randk() & 23) * rand.crandk())
                p.org[1] = org[1] + j + ((rand.randk() & 23) * rand.crandk())
                p.org[2] = org[2] + k + ((rand.randk() & 23) * rand.crandk())
                direction[0] = j * 8.0
                direction[1] = i * 8.0
                direction[2] = k * 8.0
                shared_c.VectorNormalize(direction)
                shared_c.VectorScale(direction, 50 + (rand.randk() & 63), p.vel)
                p.accel[0] = p.accel[1] = 0
                p.accel[2] = -GRAVITY


# --- lights


def flashlight(entity: int, pos: np.ndarray) -> None:
    color_flash(pos, entity, 400, 1, 1, 1)


def color_flash(pos: np.ndarray, entity: int, intensity: float, r: float, g: float,
                b: float) -> None:
    """A flash of light for 100 ms."""
    light = cl_lights.dynamic_lights.alloc(entity, cl_main.cl.time)
    light.origin[:] = pos
    light.radius = intensity
    light.minlight = 250
    light.die = cl_main.cl.time + 100
    light.color[:] = (r, g, b)


# --- entity events


def _event_sound(ent: shared.entity_state_t, name: str, channel: int,
                 attenuation: float) -> None:
    sound_c.S_StartSound(None, ent.number, channel, sound_c.S_RegisterSound(name), 1,
                         attenuation, 0)


def entity_event(ent: shared.entity_state_t) -> None:
    """The sound (and particles) of an event on an entity this frame."""
    event = shared.entity_event_t
    if ent.event == event.EV_ITEM_RESPAWN.value:
        _event_sound(ent, "items/respawn1.wav", shared.CHAN_WEAPON, shared.ATTN_IDLE)
        item_respawn_particles(ent.origin)
    elif ent.event == event.EV_PLAYER_TELEPORT.value:
        _event_sound(ent, "misc/tele1.wav", shared.CHAN_WEAPON, shared.ATTN_IDLE)
        teleport_particles(ent.origin)
    elif ent.event == event.EV_FOOTSTEP.value:
        if cl_main.client.cvars.footsteps.value:
            sound_c.S_StartSound(None, ent.number, shared.CHAN_BODY,
                                 cl_tempentities.temp_entities.random_footstep(), 1,
                                 shared.ATTN_NORM, 0)
    elif ent.event == event.EV_FALLSHORT.value:
        _event_sound(ent, "player/land1.wav", shared.CHAN_AUTO, shared.ATTN_NORM)
    elif ent.event == event.EV_FALL.value:
        # `*` is the player model's own sound
        _event_sound(ent, "*fall2.wav", shared.CHAN_AUTO, shared.ATTN_NORM)
    elif ent.event == event.EV_FALLFAR.value:
        _event_sound(ent, "*fall1.wav", shared.CHAN_AUTO, shared.ATTN_NORM)


def clear_effects() -> None:
    cl_particles.particles.clear()
    cl_lights.dynamic_lights.clear()
    cl_lights.light_styles.clear()


MONSTER_FLASHES = _monster_flashes()
