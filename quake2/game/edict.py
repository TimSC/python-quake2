"""What the server and the game share (Yamagi's game/header/game.h): the
entity, the client, the server flags and the solid types.

The server reads the fields of an entity up to ``owner`` and of a client up
to ``ping``; the rest are the game's. An entity and a client are reused (a
slot in the edict list, a client slot), so ``clear`` sets them back to a
fresh one in place, as the C's memset.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from enum import IntEnum
from typing import Any

import numpy as np

from quake2.game import local
from quake2.shared.game_api import EntityState, PlayerState
from quake2.shared.movement import PmoveState

# edict.svflags
SVF_NOCLIENT = 0x00000001  # not sent to clients, even with effects
SVF_DEADMONSTER = 0x00000002  # collides as CONTENTS_DEADMONSTER
SVF_MONSTER = 0x00000004  # collides as CONTENTS_MONSTER


class Solid(IntEnum):
    """edict.solid."""

    NOT = 0  # no interaction with other objects
    TRIGGER = 1  # only touch when inside, after moving
    BBOX = 2  # touch on edge
    BSP = 3  # bsp clip, touch on edge


SOLID_NOT = Solid.NOT.value
SOLID_TRIGGER = Solid.TRIGGER.value
SOLID_BBOX = Solid.BBOX.value
SOLID_BSP = Solid.BSP.value

MAX_ENT_CLUSTERS = 16


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


class Link:
    """An entity's link in the server's area lists."""

    def __init__(self) -> None:
        self.prev: Link | None = None
        self.next: Link | None = None
        self.owner: Any = None  # the entity this link is in (the C's STRUCT_FROM_LINK)


class GameClient:
    """A player's state: the server's (ps, ping), then the game's."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.ps = PlayerState()  # sent to the client
        self.ping: int = 0

        # the game's
        self.pers = local.ClientPersistent()
        self.resp = local.ClientRespawn()
        self.old_pmove = PmoveState()  # for changes outside the pmove

        self.showscores = False
        self.showinventory = False
        self.showhelp = False
        self.showhelpicon = False

        self.ammo_index: int = 0

        self.buttons: int = 0
        self.oldbuttons: int = 0
        self.latched_buttons: int = 0

        self.weapon_thunk = False

        self.newweapon: Any = None

        # the damage of a whole frame, so that a shotgun blast gives one big
        # kick
        self.damage_armor: int = 0
        self.damage_parmor: int = 0
        self.damage_blood: int = 0
        self.damage_knockback: int = 0
        self.damage_from = _vec3()

        self.killer_yaw: float = 0.0  # dead, looking at the killer

        self.weaponstate = local.WeaponState.READY
        self.kick_angles = _vec3()  # weapon kicks
        self.kick_origin = _vec3()
        self.v_dmg_roll: float = 0.0
        self.v_dmg_pitch: float = 0.0
        self.v_dmg_time: float = 0.0  # damage kicks
        self.fall_time: float = 0.0
        self.fall_value: float = 0.0  # for the view's drop on a fall
        self.damage_alpha: float = 0.0
        self.bonus_alpha: float = 0.0
        self.damage_blend = _vec3()
        self.v_angle = _vec3()  # aiming direction
        self.bobtime: float = 0.0  # so leaving the ground doesn't change it
        self.oldviewangles = _vec3()
        self.oldvelocity = _vec3()

        self.next_drown_time: float = 0.0
        self.old_waterlevel: int = 0
        self.breather_sound: int = 0

        self.machinegun_shots: int = 0  # for the weapon's raising

        # animation
        self.anim_end: int = 0
        self.anim_priority: int = 0
        self.anim_duck = False
        self.anim_run = False

        # powerup timers
        self.quad_framenum: float = 0.0
        self.invincible_framenum: float = 0.0
        self.breather_framenum: float = 0.0
        self.enviro_framenum: float = 0.0

        self.powerarmor_type: int = 0  # none, screen, shield
        self.powerarmor_time: float = 0.0

        self.grenade_blew_up = False
        self.grenade_time: float = 0.0
        self.silencer_shots: int = 0
        self.weapon_sound: int = 0

        self.pickup_msg_time: float = 0.0

        # flood control
        self.flood_locktill: float = 0.0  # locked from talking
        self.flood_when: list[float] = [0.0] * 10  # when messages were said
        self.flood_whenhead: int = 0  # the newest in flood_when

        self.respawn_time: float = 0.0  # can respawn after it

        self.chase_target: Any = None  # the player chased
        self.update_chase = False  # the chase needs an update


class Edict:
    """An entity: the server's fields (to owner), then the game's."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.s = EntityState()
        self.client: GameClient | None = None  # a player's, None until a slot is given
        self.inuse = False
        self.linkcount: int = 0
        self.area = Link()  # linked to a division node or leaf
        self.num_clusters: int = 0  # if -1, the headnode instead
        self.clusternums: list[int] = [0] * MAX_ENT_CLUSTERS
        self.headnode: int = 0  # unused while num_clusters isn't -1
        self.areanum: int = 0
        self.areanum2: int = 0
        self.svflags: int = 0
        self.mins = _vec3()
        self.maxs = _vec3()
        self.absmin = _vec3()
        self.absmax = _vec3()
        self.size = _vec3()
        self.solid: int = SOLID_NOT
        self.clipmask: int = 0
        self.owner: Edict | None = None

        # the game's
        self.movetype: int = 0
        self.flags: int = 0

        self.model: str | None = None
        self.freetime: float = 0.0  # when it was freed

        self.message: str | None = None
        self.classname: str | None = None
        self.spawnflags: int = 0

        self.timestamp: float = 0.0

        self.angle: float = 0.0  # the editors': -1 up, -2 down
        self.target: str | None = None
        self.targetname: str | None = None
        self.killtarget: str | None = None
        self.team: str | None = None
        self.pathtarget: str | None = None
        self.deathtarget: str | None = None
        self.combattarget: str | None = None
        self.target_ent: Edict | None = None

        self.speed: float = 0.0
        self.accel: float = 0.0
        self.decel: float = 0.0
        self.movedir = _vec3()
        self.pos1 = _vec3()
        self.pos2 = _vec3()

        self.velocity = _vec3()
        self.avelocity = _vec3()
        self.mass: int = 0
        self.air_finished: float = 0.0
        self.gravity: float = 1.0  # a multiplier of the world's

        self.goalentity: Edict | None = None
        self.movetarget: Edict | None = None
        self.yaw_speed: float = 0.0
        self.ideal_yaw: float = 0.0

        self.nextthink: float = 0.0
        self.prethink: Callable[..., Any] | None = None
        self.think: Callable[..., Any] | None = None
        self.blocked: Callable[..., Any] | None = None
        self.touch: Callable[..., Any] | None = None
        self.use: Callable[..., Any] | None = None
        self.pain: Callable[..., Any] | None = None
        self.die: Callable[..., Any] | None = None

        self.touch_debounce_time: float = 0.0
        self.pain_debounce_time: float = 0.0
        self.damage_debounce_time: float = 0.0
        self.fly_sound_debounce_time: float = 0.0
        self.last_move_time: float = 0.0

        self.health: int = 0
        self.max_health: int = 0
        self.gib_health: int = 0
        self.deadflag: int = local.DEAD_NO
        self.show_hostile = False

        self.powerarmor_time: float = 0.0

        self.map: str | None = None  # a target_changelevel's

        self.viewheight: int = 0  # the eyes' height above the origin
        self.takedamage: int = 0
        self.dmg: int = 0
        self.radius_dmg: int = 0
        self.dmg_radius: float = 0.0
        self.sounds: int = 0
        self.count: int = 0

        self.chain: Edict | None = None
        self.enemy: Edict | None = None
        self.oldenemy: Edict | None = None
        self.activator: Edict | None = None
        self.groundentity: Edict | None = None
        self.groundentity_linkcount: int = 0
        self.teamchain: Edict | None = None
        self.teammaster: Edict | None = None

        self.mynoise: Edict | None = None  # a player's
        self.mynoise2: Edict | None = None

        self.noise_index: int = 0
        self.noise_index2: int = 0
        self.volume: float = 0.0
        self.attenuation: float = 0.0

        # timing
        self.wait: float = 0.0
        self.delay: float = 0.0  # before firing targets
        self.random: float = 0.0

        self.last_sound_time: float = 0.0

        self.watertype: int = 0
        self.waterlevel: int = 0

        self.move_origin = _vec3()
        self.move_angles = _vec3()

        self.light_level: int = 0

        self.style: int = 0  # also an area portal's number

        self.item: Any = None  # for bonus items

        self.moveinfo = local.MoveInfo()
        self.monsterinfo = local.MonsterInfo()
