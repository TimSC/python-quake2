"""Muzzle flashes (Yamagi's cl_effects.c): the light and sound of a player's
weapon (svc_muzzleflash) and of a monster's (svc_muzzleflash2). Both are
tables: ``PLAYER_FLASHES`` by weapon, ``MONSTER_FLASHES`` by flash number.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from quake2.client import effects, state
from quake2.engine import printing, protocol
from quake2.shared import monster_flashes, rand, vectors
from quake2.shared.effects import (
    MZ_BFG,
    MZ_BLASTER,
    MZ_BLASTER2,
    MZ_BLUEHYPERBLASTER,
    MZ_CHAINGUN1,
    MZ_CHAINGUN2,
    MZ_CHAINGUN3,
    MZ_ETF_RIFLE,
    MZ_GRENADE,
    MZ_HEATBEAM,
    MZ_HYPERBLASTER,
    MZ_IONRIPPER,
    MZ_LOGIN,
    MZ_LOGOUT,
    MZ_MACHINEGUN,
    MZ_NUKE1,
    MZ_NUKE2,
    MZ_NUKE4,
    MZ_NUKE8,
    MZ_PHALANX,
    MZ_RAILGUN,
    MZ_RESPAWN,
    MZ_ROCKET,
    MZ_SHOTGUN,
    MZ_SHOTGUN2,
    MZ_SILENCED,
    MZ_SSHOTGUN,
    MZ_TRACKER,
)
from quake2.shared.game_api import ATTN_NONE, ATTN_NORM, CHAN_AUTO, CHAN_WEAPON
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET

if TYPE_CHECKING:
    from quake2.client.main import Client

# the highest monster flash number the client knows
MAX_MONSTER_FLASH = 210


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
    return ((sound, CHAN_WEAPON, 0),)


def _with_reload(fire: str, reload: str) -> tuple[FlashSound, ...]:
    return ((fire, CHAN_WEAPON, 0), (reload, CHAN_AUTO, 0.1))


_YELLOW = (1, 1, 0)

_LOGIN_SOUND = _weapon("weapons/grenlf1a.wav")

# MZ_*: the player's weapons (svc_muzzleflash)
PLAYER_FLASHES: dict[int, PlayerFlash] = {
    MZ_BLASTER: PlayerFlash(_YELLOW, _weapon("weapons/blastf1a.wav")),
    MZ_BLUEHYPERBLASTER: PlayerFlash((0, 0, 1), _weapon("weapons/hyprbf1a.wav")),
    MZ_HYPERBLASTER: PlayerFlash(_YELLOW, _weapon("weapons/hyprbf1a.wav")),
    MZ_MACHINEGUN: PlayerFlash(_YELLOW, _weapon(_machinegun_sound)),
    MZ_SHOTGUN: PlayerFlash(
        _YELLOW, _with_reload("weapons/shotgf1b.wav", "weapons/shotgr1b.wav")),
    MZ_SSHOTGUN: PlayerFlash(_YELLOW, _weapon("weapons/sshotf1b.wav")),
    MZ_CHAINGUN1: PlayerFlash((1, 0.25, 0), _weapon(_machinegun_sound), radius=200.0),
    MZ_CHAINGUN2: PlayerFlash(
        (1, 0.5, 0), ((_machinegun_sound, CHAN_WEAPON, 0),
                      (_machinegun_sound, CHAN_WEAPON, 0.05)),
        radius=225.0, duration=0.1),
    MZ_CHAINGUN3: PlayerFlash(
        _YELLOW, ((_machinegun_sound, CHAN_WEAPON, 0),
                  (_machinegun_sound, CHAN_WEAPON, 0.033),
                  (_machinegun_sound, CHAN_WEAPON, 0.066)),
        radius=250.0, duration=0.1),
    MZ_RAILGUN: PlayerFlash((0.5, 0.5, 1.0), _weapon("weapons/railgf1a.wav")),
    MZ_ROCKET: PlayerFlash(
        (1, 0.5, 0.2), _with_reload("weapons/rocklf1a.wav", "weapons/rocklr1b.wav")),
    MZ_GRENADE: PlayerFlash(
        (1, 0.5, 0), _with_reload("weapons/grenlf1a.wav", "weapons/grenlr1b.wav")),
    MZ_BFG: PlayerFlash((0, 1, 0), _weapon("weapons/bfg__f1y.wav")),
    MZ_LOGIN: PlayerFlash((0, 1, 0), _LOGIN_SOUND, duration=1, login=True),
    MZ_LOGOUT: PlayerFlash((1, 0, 0), _LOGIN_SOUND, duration=1, login=True),
    MZ_RESPAWN: PlayerFlash(_YELLOW, _LOGIN_SOUND, duration=1.0, login=True),
    MZ_PHALANX: PlayerFlash((1, 0.5, 0.5), _weapon("weapons/plasshot.wav")),
    MZ_IONRIPPER: PlayerFlash((1, 0.5, 0.5), _weapon("weapons/rippfire.wav")),
    MZ_ETF_RIFLE: PlayerFlash((0.9, 0.7, 0), _weapon("weapons/nail1.wav")),
    MZ_SHOTGUN2: PlayerFlash(_YELLOW, _weapon("weapons/shotg2.wav")),
    MZ_HEATBEAM: PlayerFlash(_YELLOW, duration=100),
    MZ_BLASTER2: PlayerFlash((0, 1, 0), _weapon("weapons/blastf1a.wav")),
    # negative lights darken
    MZ_TRACKER: PlayerFlash((-1, -1, -1), _weapon("weapons/disint2.wav")),
    MZ_NUKE1: PlayerFlash((1, 0, 0), duration=100),
    MZ_NUKE2: PlayerFlash(_YELLOW, duration=100),
    MZ_NUKE4: PlayerFlash((0, 0, 1), duration=100),
    MZ_NUKE8: PlayerFlash((0, 1, 1), duration=100),
}


@dataclass(frozen=True, slots=True)
class MonsterFlash:
    color: tuple[float, float, float]
    sound: str | Callable[[], str] | None = None
    attenuation: float = ATTN_NORM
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
         MonsterFlash(_YELLOW, "infantry/infatck1.wav", ATTN_NONE, **gun)),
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
    return {getattr(monster_flashes, "MZ2_" + name): kind
            for names, kind in groups for name in names.split()}


MONSTER_FLASHES = _monster_flashes()


class MuzzleFlashes:
    """The muzzle flashes the server sends: their lights and sounds."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client

    def add_muzzle_flash(self) -> None:
        """Reads svc_muzzleflash: a player's weapon fired (or they logged in or out)."""
        entity = self._read_entity("CL_AddMuzzleFlash")
        weapon = self.engine.net_message.read_byte()
        silenced = weapon & MZ_SILENCED
        weapon &= ~MZ_SILENCED
        player = self.client.alloc_entity(entity)
        if not player:
            return

        time = self.client.level.time
        light = self.client.dynamic_lights.alloc(entity, time)
        forward, right = effects.vector(), effects.vector()
        light.origin[:] = player.current.origin
        vectors.angle_vectors(player.current.angles, forward, right, None)
        vectors.vector_ma(light.origin, 18, forward, light.origin)
        vectors.vector_ma(light.origin, 16, right, light.origin)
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
            self.client.sound.start_sound(None, entity, channel, self.client.sound.register(name),
                                          volume,
                                 ATTN_NORM, offset)
        if kind.login:
            self.client.effects.logout_effect(player.current.origin, weapon)

    def add_monster_muzzle_flash(self) -> None:
        """Reads svc_muzzleflash2: a monster fired, from one of its flash points."""
        entity = self._read_entity("CL_AddMuzzleFlash2")
        flash_number = self.engine.net_message.read_byte()
        if flash_number > MAX_MONSTER_FLASH:
            printing.dprintf("%s: bad offset\n", "CL_AddMuzzleFlash2")
            return
        monster = self.client.alloc_entity(entity)
        if not monster:
            return

        # where the flash is, from the monster's flash point table
        forward, right = effects.vector(), effects.vector()
        vectors.angle_vectors(monster.current.angles, forward, right, None)
        offset = MONSTER_FLASH_OFFSET[flash_number]
        current = monster.current.origin
        origin = effects.vector()
        for i in range(3):
            origin[i] = current[i] + forward[i] * offset[0] + right[i] * offset[1] + (
                offset[2] if i == 2 else 0)

        time = self.client.level.time
        light = self.client.dynamic_lights.alloc(entity, time)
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
            self.client.particles.particle_effect(origin, vectors.ORIGIN, 0, 40)
        if kind.smoke:
            self.client.temp_entities.smoke_and_flash(origin)
        if kind.sound:
            name = kind.sound if isinstance(kind.sound, str) else kind.sound()
            self.client.sound.start_sound(None, entity, CHAN_WEAPON,
                                          self.client.sound.register(name), 1, kind.attenuation, 0)

    def _read_entity(self, caller: str) -> int:
        entity = self.engine.net_message.read_short()
        if entity < 1 or entity > state.MAX_CL_ENTNUM:
            printing.error(protocol.ERR_DROP, "%s: bad entity %d > %d\n", caller, entity,
                           state.MAX_CL_ENTNUM)
        return entity
