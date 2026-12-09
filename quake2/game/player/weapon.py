"""The player's weapons (Yamagi's player/weapon.c): picking them up, using,
dropping and changing them, each weapon's animation and firing, and the
noises that let monsters hear the player.

A weapon's think (``weapon_blaster``, ...) runs each frame while it's the
player's, through ``think_weapon``; most share ``weapon_generic``, which
takes the weapon up, idles, fires on its fire frames and puts it away.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import items, shots, utils
from quake2.game.api import SVC_MUZZLEFLASH
from quake2.game.damage import (
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    DEFAULT_DEATHMATCH_SHOTGUN_COUNT,
    DEFAULT_SHOTGUN_COUNT,
    DEFAULT_SHOTGUN_HSPREAD,
    DEFAULT_SHOTGUN_VSPREAD,
    DEFAULT_SSHOTGUN_COUNT,
    MOD_CHAINGUN,
    MOD_MACHINEGUN,
    MOD_SHOTGUN,
    MOD_SSHOTGUN,
)
from quake2.game.edict import (
    ANIM_ATTACK,
    ANIM_PAIN,
    ANIM_REVERSE,
    CENTER_HANDED,
    DAMAGE_TIME,
    FL_COOP_TAKEN,
    FL_NOTARGET,
    FL_RESPAWN,
    LEFT_HANDED,
    SVF_NOCLIENT,
    Edict,
)
from quake2.game.item_flags import DROPPED_ITEM, DROPPED_PLAYER_ITEM, IT_AMMO, WeaponState
from quake2.game.monsters.info import PNOISE_SELF, PNOISE_WEAPON
from quake2.game.player import frames
from quake2.game.random_numbers import crandom, random
from quake2.shared import vectors
from quake2.shared.contents import MASK_SHOT
from quake2.shared.effects import (
    EF_BLASTER,
    EF_HYPERBLASTER,
    MZ_BFG,
    MZ_BLASTER,
    MZ_CHAINGUN1,
    MZ_GRENADE,
    MZ_HYPERBLASTER,
    MZ_MACHINEGUN,
    MZ_RAILGUN,
    MZ_ROCKET,
    MZ_SHOTGUN,
    MZ_SILENCED,
    MZ_SSHOTGUN,
)
from quake2.shared.game_api import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_ITEM,
    CHAN_VOICE,
    CHAN_WEAPON,
    DF_INFINITE_AMMO,
    DF_WEAPONS_STAY,
    PRINT_HIGH,
    Multicast,
)
from quake2.shared.movement import BUTTON_ATTACK, PMF_DUCKED
from quake2.shared.vectors import PITCH, ROLL, YAW

if TYPE_CHECKING:
    from quake2.game.main import Game

# a player's two noises: its own (jumping, pain, firing) and where its shots hit
PLAYER_NOISE_SELF = 0
PLAYER_NOISE_IMPACT = 1
PLAYER_MODEL = 255  # s.modelindex while the player is in the player model
USHRT_MAX = 0xFFFF

GRENADE_TIMER = 3.0
GRENADE_MINSPEED = 400
GRENADE_MAXSPEED = 800

READY = WeaponState.READY
ACTIVATING = WeaponState.ACTIVATING
DROPPING = WeaponState.DROPPING
FIRING = WeaponState.FIRING

# what to change to without ammo, the first the player has both of: the
# ammo, the weapon, and the ammo it needs (2: more than one)
NO_AMMO_CHANGES = (
    ("slugs", "railgun", 1), ("cells", "hyperblaster", 1), ("bullets", "chaingun", 1),
    ("bullets", "machinegun", 1), ("shells", "super shotgun", 2), ("shells", "shotgun", 1),
)


@dataclass(slots=True)
class Firing:
    """Set by think_weapon for the weapon firing this frame."""

    quad: bool = False
    silenced: int = 0  # MZ_SILENCED, or'd into the muzzle flash


firing = Firing()


def _vec(*values: float) -> np.ndarray:
    out = np.zeros(3, dtype=np.float32)
    if values:
        vectors.vector_set(out, *values)
    return out


def _infinite_ammo(game: "Game") -> bool:
    return bool(int(game.dmflags.value) & DF_INFINITE_AMMO)


def _use_ammo(game: "Game", ent: Edict, count: int) -> None:
    if not _infinite_ammo(game):
        ent.client.pers.inventory[ent.client.ammo_index] -= count


def _ducked(ent: Edict) -> bool:
    return bool(ent.client.ps.pmove.pm_flags & PMF_DUCKED)


def _attack_animation(ent: Edict, back: int = 1) -> None:
    """The player model's attack, from back frames before its first."""
    client = ent.client
    client.anim_priority = ANIM_ATTACK
    if _ducked(ent):
        ent.s.frame = frames.FRAME_crattak1 - back
        client.anim_end = frames.FRAME_crattak9
    else:
        ent.s.frame = frames.FRAME_attack1 - back
        client.anim_end = frames.FRAME_attack8


def _muzzle_flash(game: "Game", ent: Edict, flash: int) -> None:
    gi = game.gi
    gi.write_byte(SVC_MUZZLEFLASH)
    gi.write_short(game.edicts.index(ent))
    gi.write_byte(flash | firing.silenced)
    gi.multicast(ent.s.origin, Multicast.PVS)


def _no_ammo(game: "Game", ent: Edict) -> None:
    """The click, at most once a second, and a change to a weapon with ammo."""
    level = game.level
    if level.time >= ent.pain_debounce_time:
        game.gi.sound(ent, CHAN_VOICE, game.gi.soundindex("weapons/noammo.wav"),
                      1,
                      ATTN_NORM, 0)
        ent.pain_debounce_time = level.time + 1
    no_ammo_weapon_change(game, ent)


def _kick_back(ent: Edict, forward: np.ndarray, amount: float) -> None:
    vectors.vector_scale(forward, -amount, ent.client.kick_origin)
    ent.client.kick_angles[0] = -amount


def project_source(game: "Game", ent: Edict, distance: np.ndarray, forward: np.ndarray,
                   right: np.ndarray,
                   result: np.ndarray) -> None:
    """Where a shot starts: distance from the player, mirrored for the left
    hand, centred for the centre; with aimfix, aimed at what the crosshair is on."""
    client = ent.client
    if not client:
        return
    offset = np.zeros(3, dtype=np.float32)
    vectors.vector_copy(distance, offset)
    if client.pers.hand == LEFT_HANDED:
        offset[1] *= -1
    elif client.pers.hand == CENTER_HANDED:
        offset[1] = 0
    result[:] = utils.project_source(ent.s.origin, offset, forward, right)

    # Berserker's fix: the projectile hits exactly where the scope points
    if game.aimfix.value:
        start = _vec(ent.s.origin[0], ent.s.origin[1], ent.s.origin[2] + ent.viewheight)
        end = np.zeros(3, dtype=np.float32)
        vectors.vector_ma(start, 8192, forward, end)
        trace = game.gi.trace(start, None, None, end, ent, MASK_SHOT)
        if trace.fraction < 1:
            vectors.vector_subtract(trace.endpos, result, forward)
            vectors.vector_normalize(forward)


def _aim(game: "Game", ent: Edict, x: float, y: float, z: float,
         angles: Any = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The shot's forward, right and start, from the view angles (or angles)
    and the offset x, y and z below the eyes."""
    forward, right, start = _vec(), _vec(), _vec()
    vectors.angle_vectors(ent.client.v_angle if angles is None else angles, forward, right, None)
    project_source(game, ent, _vec(x, y, ent.viewheight - z), forward, right, start)
    return forward, right, start


# The noises monsters move to when they can't see the player

def _spawn_noise(game: "Game", who: Edict, kind: int) -> Edict | None:
    if who is None:
        return None
    noise = utils.spawn_optional(game)
    if not noise:
        return None
    noise.classname = "player_noise"
    noise.spawnflags = kind
    vectors.vector_set(noise.mins, -8, -8, -8)
    vectors.vector_set(noise.maxs, 8, 8, 8)
    noise.owner = who
    noise.svflags = SVF_NOCLIENT
    return noise


def _verify_noises(game: "Game", who: Edict) -> None:
    """The player's two noise entities, found again (after a load) or made."""
    if who is None:
        return
    self_noise, impact_noise = who.mynoise, who.mynoise2
    if self_noise and not self_noise.inuse:
        self_noise = None
    if impact_noise and not impact_noise.inuse:
        impact_noise = None
    if self_noise and impact_noise:
        return
    for index in range(1 + game.persistent.maxclients, game.exports.num_edicts):
        noise = game.edicts[index]
        if not noise.inuse or noise.classname != "player_noise":
            continue
        if noise.owner and noise.owner != who:
            continue
        noise.owner = who
        if not impact_noise and (noise.spawnflags == PLAYER_NOISE_IMPACT or self_noise):
            impact_noise = noise
        else:
            self_noise = noise
        if self_noise and impact_noise:
            break
    who.mynoise = self_noise or _spawn_noise(game, who, PLAYER_NOISE_SELF)
    who.mynoise2 = impact_noise or _spawn_noise(game, who, PLAYER_NOISE_IMPACT)


def player_noise(game: "Game", who: Edict, where: Any, kind: int) -> None:
    """A noise at where (PNOISE_SELF, PNOISE_WEAPON or PNOISE_IMPACT) for the
    monsters to hear; not in deathmatch."""
    if who is None or not who.client:
        return
    if kind == PNOISE_WEAPON and who.client.silencer_shots:
        who.client.silencer_shots -= 1
        return
    if game.deathmatch.value or who.flags & FL_NOTARGET:
        return
    _verify_noises(game, who)
    level = game.level
    if kind in (PNOISE_SELF, PNOISE_WEAPON):
        if level.framenum <= level.sound_entity_framenum + 3 or not who.mynoise:
            return
        noise = level.sound_entity = who.mynoise
        level.sound_entity_framenum = level.framenum
    else:
        if level.framenum <= level.sound2_entity_framenum + 3 or not who.mynoise2:
            return
        noise = level.sound2_entity = who.mynoise2
        level.sound2_entity_framenum = level.framenum
    vectors.vector_copy(where, noise.s.origin)
    vectors.vector_subtract(where, noise.maxs, noise.absmin)
    vectors.vector_add(where, noise.maxs, noise.absmax)
    noise.last_sound_time = level.time
    game.gi.linkentity(noise)


# Picking up, using, dropping and changing weapons

def pickup_weapon(game: "Game", ent: Edict, other: Edict) -> bool:
    """A weapon item touched: the weapon and its ammo; whether it was taken."""
    if ent is None or other is None:
        return False
    dmflags = int(game.dmflags.value)
    pers = other.client.pers
    index = game.items.index(ent.item)
    if (dmflags & DF_WEAPONS_STAY or game.coop.value) and pers.inventory[index]:
        if not (ent.spawnflags & (DROPPED_ITEM | DROPPED_PLAYER_ITEM)) and (
                not game.coop_pickup_weapons.value or ent.flags & FL_COOP_TAKEN):
            return False  # leave the weapon for others
    pers.inventory[index] += 1

    if not ent.spawnflags & DROPPED_ITEM:
        ammo = items.find_item(game, ent.item.ammo)
        count = 1000 if dmflags & DF_INFINITE_AMMO else ammo.quantity
        items.add_ammo(game, other, ammo, count)
        if not ent.spawnflags & DROPPED_PLAYER_ITEM:
            if game.deathmatch.value:
                if dmflags & DF_WEAPONS_STAY:
                    ent.flags |= FL_RESPAWN
                else:
                    items.set_respawn(game, ent, 30)
            if game.coop.value:
                ent.flags |= FL_RESPAWN | FL_COOP_TAKEN

    if (pers.weapon != ent.item and pers.inventory[index] == 1
        and (not game.deathmatch.value or pers.weapon == items.find_item(game, "blaster"))):
        other.client.newweapon = ent.item
    return True


def _pain_animation(ent: Edict, reverse: bool) -> None:
    """The player model's pain animation, played backwards when changing weapon."""
    client = ent.client
    first, last = ((frames.FRAME_crpain1, frames.FRAME_crpain4) if _ducked(ent)
                   else (frames.FRAME_pain301, frames.FRAME_pain304))
    if reverse:
        client.anim_priority = ANIM_REVERSE
        ent.s.frame, client.anim_end = last + 1, first
    else:
        client.anim_priority = ANIM_PAIN
        ent.s.frame, client.anim_end = first, last


def change_weapon(game: "Game", ent: Edict) -> None:
    """Takes up the new weapon (newweapon; none when dead)."""
    if ent is None:
        return
    client = ent.client
    if client.grenade_time:
        # a held grenade is thrown
        client.grenade_time = game.level.time
        client.weapon_sound = 0
        weapon_grenade_fire(game, ent, False)
        client.grenade_time = 0

    client.pers.lastweapon = client.pers.weapon
    client.pers.weapon = client.newweapon
    client.newweapon = None
    client.machinegun_shots = 0

    # the weapon others see
    if ent.s.modelindex == PLAYER_MODEL:
        weapon_model = (client.pers.weapon.weapmodel & 0xFF) << 8 if client.pers.weapon else 0
        ent.s.skinnum = (game.edicts.index(ent) - 1) | weapon_model

    client.ammo_index = items.weapon_ammo_index(game, client.pers.weapon)
    if not client.pers.weapon:
        client.ps.gunindex = 0  # dead
        return
    client.weaponstate = ACTIVATING
    client.ps.gunframe = 0
    client.ps.gunindex = game.gi.modelindex(client.pers.weapon.view_model)
    _pain_animation(ent, reverse=False)


def no_ammo_weapon_change(game: "Game", ent: Edict) -> None:
    inventory = ent.client.pers.inventory
    for ammo, weapon, needed in NO_AMMO_CHANGES:
        count = inventory[game.items.index(items.find_item(game, ammo))]
        if (count > 1 if needed == 2 else count) and inventory[
                game.items.index(items.find_item(game, weapon))]:
            ent.client.newweapon = items.find_item(game, weapon)
            return
    ent.client.newweapon = items.find_item(game, "blaster")


def think_weapon(game: "Game", ent: Edict) -> None:
    """Runs the player's weapon for the frame; a dead player's is put away."""
    if ent is None:
        return
    client = ent.client
    if ent.health < 1:
        client.newweapon = None
        change_weapon(game, ent)
    weapon = client.pers.weapon
    if weapon and weapon.weaponthink:
        firing.quad = client.quad_framenum > game.level.framenum
        firing.silenced = MZ_SILENCED if client.silencer_shots else 0
        weapon.weaponthink(game, ent)


def use_weapon(game: "Game", ent: Edict, item: Any) -> None:
    """Changes to the weapon, if there's the ammo for it."""
    if ent is None or item is None or item == ent.client.pers.weapon:
        return
    if item.ammo and not game.g_select_empty.value and not item.flags & IT_AMMO:
        ammo = items.find_item(game, item.ammo)
        count = ent.client.pers.inventory[game.items.index(ammo)]
        if not count:
            game.gi.cprintf(ent, PRINT_HIGH,
                            f"No {ammo.pickup_name} for {item.pickup_name}.\n")
            return
        if count < item.quantity:
            game.gi.cprintf(ent, PRINT_HIGH,
                            f"Not enough {ammo.pickup_name} for {item.pickup_name}.\n")
            return
    ent.client.newweapon = item  # changed to when the current one is down


def drop_weapon(game: "Game", ent: Edict, item: Any) -> None:
    if ent is None or item is None or int(game.dmflags.value) & DF_WEAPONS_STAY:
        return
    index = game.items.index(item)
    client = ent.client
    if item in (client.pers.weapon, client.newweapon) and client.pers.inventory[index] == 1:
        game.gi.cprintf(ent, PRINT_HIGH, "Can't drop current weapon\n")
        return
    items.drop_item(game, ent, item)
    client.pers.inventory[index] -= 1


# The generic weapon: up, idle, firing, down

@dataclass(slots=True, frozen=True)
class WeaponFrames:
    """A view model's frames: the last of taking it up, firing, idling and
    putting it away (each run on from the one before), the idle frames that
    may pause, and the frames that fire."""

    activate_last: int
    fire_last: int
    idle_last: int
    deactivate_last: int
    pause_frames: tuple[int, ...]
    fire_frames: tuple[int, ...]


def _change_speed(game: "Game") -> int:
    """g_swap_speed: how many frames a weapon change moves on at a time."""
    speed = game.g_swap_speed.value
    return (int(speed) if speed < USHRT_MAX else 1) if speed > 1 else 1


def idle_held(game: "Game") -> bool:
    """g_gun_idle 0 holds a ready weapon on its first idle frame, to compare
    screenshots; like the cheat commands, it needs the cheats cvar in
    multiplayer."""
    return not game.g_gun_idle.value and utils.cheats_allowed(game)


def weapon_generic(game: "Game", ent: Edict, weapon: WeaponFrames,
                   fire: Callable[["Game", Edict], None]) -> None:
    if ent is None or not weapon.fire_frames or not fire:
        return
    fire_first = weapon.activate_last + 1
    idle_first = weapon.fire_last + 1
    deactivate_first = weapon.idle_last + 1
    deactivate_last = weapon.deactivate_last
    speed = _change_speed(game)
    if ent.deadflag or ent.s.modelindex != PLAYER_MODEL:
        return  # VWep animations break the corpses
    client = ent.client
    ps = client.ps

    if client.weaponstate == DROPPING:
        if ps.gunframe >= deactivate_last - speed + 1:
            change_weapon(game, ent)
            return
        if deactivate_last - deactivate_first >= 4 * speed:
            # the model's animation four frames before the end (at speed 1)
            remainder = (deactivate_last - ps.gunframe) & 0xFFFF
            if 3 * speed < remainder <= 4 * speed:
                _pain_animation(ent, reverse=True)
        ps.gunframe += speed
        return

    if client.weaponstate == ACTIVATING:
        if ps.gunframe >= weapon.activate_last - speed + 1:
            client.weaponstate = READY
            ps.gunframe = idle_first
            return
        ps.gunframe += speed
        return

    if client.newweapon and client.weaponstate != FIRING:
        client.weaponstate = DROPPING
        ps.gunframe = deactivate_first
        if deactivate_last - deactivate_first < 4 * speed:
            _pain_animation(ent, reverse=True)
        return

    if client.weaponstate == READY:
        if (client.latched_buttons | client.buttons) & BUTTON_ATTACK:
            client.latched_buttons &= ~BUTTON_ATTACK
            if (not client.ammo_index
                    or client.pers.inventory[client.ammo_index] >= client.pers.weapon.quantity):
                ps.gunframe = fire_first
                client.weaponstate = FIRING
                _attack_animation(ent)
            else:
                _no_ammo(game, ent)
            # on to the firing, this frame
        else:
            if idle_held(game):
                ps.gunframe = idle_first
                return
            if ps.gunframe == weapon.idle_last:
                ps.gunframe = idle_first
                return
            if ps.gunframe in weapon.pause_frames and game.random.randk() & 15:
                return
            ps.gunframe += 1
            return

    if client.weaponstate == FIRING:
        if ps.gunframe in weapon.fire_frames:
            if client.quad_framenum > game.level.framenum:
                game.gi.sound(ent, CHAN_ITEM,
                              game.gi.soundindex("items/damage3.wav"),
                              1, ATTN_NORM, 0)
            fire(game, ent)
        else:
            ps.gunframe += 1
        if ps.gunframe == idle_first + 1:
            client.weaponstate = READY


# The hand grenade

def weapon_grenade_fire(game: "Game", ent: Edict, held: bool) -> None:
    """Throws the grenade; held: it goes off in the hand."""
    if ent is None:
        return
    damage = 125
    radius = damage + 40
    if firing.quad:
        damage *= 4
        game.gi.sound(ent, CHAN_ITEM, game.gi.soundindex("items/damage3.wav"), 1,
                      ATTN_NORM, 0)
    forward, _right, start = _aim(game, ent, 8, 8, 8)
    client = ent.client
    timer = client.grenade_time - game.level.time
    speed = GRENADE_MINSPEED + (GRENADE_TIMER - timer) * (
        (GRENADE_MAXSPEED - GRENADE_MINSPEED) / GRENADE_TIMER)
    shots.fire_grenade2(game, ent, start, forward, damage, speed, timer, radius, held)
    _use_ammo(game, ent, 1)
    client.grenade_time = game.level.time + 1.0

    if ent.deadflag or ent.s.modelindex != PLAYER_MODEL or ent.health <= 0:
        return
    if _ducked(ent):
        client.anim_priority = ANIM_ATTACK
        ent.s.frame = frames.FRAME_crattak1 - 1
        client.anim_end = frames.FRAME_crattak3
    else:
        client.anim_priority = ANIM_REVERSE
        ent.s.frame = frames.FRAME_wave08
        client.anim_end = frames.FRAME_wave01


GRENADE_PAUSE_FRAMES = (29, 34, 39, 48)


def weapon_grenade(game: "Game", ent: Edict) -> None:
    """The hand grenade: held while the attack is, and thrown on its release."""
    if ent is None:
        return
    client, level = ent.client, game.level
    ps = client.ps
    if client.newweapon and client.weaponstate == READY:
        change_weapon(game, ent)
        return
    if client.weaponstate == ACTIVATING:
        client.weaponstate = READY
        ps.gunframe = 16
        return

    if client.weaponstate == READY:
        if (client.latched_buttons | client.buttons) & BUTTON_ATTACK:
            client.latched_buttons &= ~BUTTON_ATTACK
            if client.pers.inventory[client.ammo_index]:
                ps.gunframe = 1
                client.weaponstate = FIRING
                client.grenade_time = 0
            else:
                _no_ammo(game, ent)
            return
        if idle_held(game):
            ps.gunframe = 16
            return
        if ps.gunframe in GRENADE_PAUSE_FRAMES and game.random.randk() & 15:
            return
        ps.gunframe += 1
        if ps.gunframe > 48:
            ps.gunframe = 16
        return

    if client.weaponstate != FIRING:
        return
    if ps.gunframe == 5:
        game.gi.sound(ent, CHAN_WEAPON,
                      game.gi.soundindex("weapons/hgrena1b.wav"), 1,
                      ATTN_NORM, 0)
    if ps.gunframe == 11:
        if not client.grenade_time:
            client.grenade_time = level.time + GRENADE_TIMER + 0.2
            client.weapon_sound = game.gi.soundindex("weapons/hgrenc1b.wav")
        # held too long: it goes off in the hand
        if not client.grenade_blew_up and level.time >= client.grenade_time:
            client.weapon_sound = 0
            weapon_grenade_fire(game, ent, True)
            client.grenade_blew_up = True
        if client.buttons & BUTTON_ATTACK:
            return
        if client.grenade_blew_up:
            if level.time < client.grenade_time:
                return
            ps.gunframe = 15
            client.grenade_blew_up = False
    if ps.gunframe == 12:
        client.weapon_sound = 0
        weapon_grenade_fire(game, ent, False)
    if ps.gunframe == 15 and level.time < client.grenade_time:
        return
    ps.gunframe += 1
    if ps.gunframe == 16:
        client.grenade_time = 0
        client.weaponstate = READY


# The weapons' firing

def grenade_launcher_fire(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    damage = 120
    radius = damage + 40
    if firing.quad:
        damage *= 4
    forward, _right, start = _aim(game, ent, 8, 8, 8)
    _kick_back(ent, forward, 2)
    ent.client.kick_angles[0] = -1
    shots.fire_grenade(game, ent, start, forward, damage, 600, 2.5, radius)
    _muzzle_flash(game, ent, MZ_GRENADE)
    ent.client.ps.gunframe += 1
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 1)


def rocket_launcher_fire(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    damage = 100 + int(random(game) * 20.0)
    radius_damage = 120
    damage_radius = 120
    if firing.quad:
        damage *= 4
        radius_damage *= 4
    # the kick from the view, before aimfix turns forward
    forward, right, start = _vec(), _vec(), _vec()
    vectors.angle_vectors(ent.client.v_angle, forward, right, None)
    _kick_back(ent, forward, 2)
    ent.client.kick_angles[0] = -1
    project_source(game, ent, _vec(8, 8, ent.viewheight - 8), forward, right, start)
    shots.fire_rocket(game, ent, start, forward, damage, 650, damage_radius, radius_damage)
    _muzzle_flash(game, ent, MZ_ROCKET)
    ent.client.ps.gunframe += 1
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 1)


def blaster_fire(game: "Game", ent: Edict, offset: Any, damage: int, hyper: bool,
                 effect: int) -> None:
    """A blaster bolt, from the gun's muzzle moved by offset (the hyperblaster's turns)."""
    if ent is None:
        return
    if firing.quad:
        damage *= 4
    forward, right, start = _vec(), _vec(), _vec()
    vectors.angle_vectors(ent.client.v_angle, forward, right, None)
    muzzle = _vec(24, 8, ent.viewheight - 8)
    vectors.vector_add(muzzle, offset, muzzle)
    project_source(game, ent, muzzle, forward, right, start)
    _kick_back(ent, forward, 2)
    ent.client.kick_angles[0] = -1
    shots.fire_blaster(game, ent, start, forward, damage, 1000, effect, hyper)
    _muzzle_flash(game, ent, MZ_HYPERBLASTER if hyper else MZ_BLASTER)
    player_noise(game, ent, start, PNOISE_WEAPON)


def _blaster_fire(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    blaster_fire(game, ent, vectors.ORIGIN, 15 if game.deathmatch.value else 10, False,
                 EF_BLASTER)
    ent.client.ps.gunframe += 1


def hyperblaster_fire(game: "Game", ent: Edict) -> None:
    """A bolt each frame while the attack is held, from the turning barrels."""
    if ent is None:
        return
    client, ps = ent.client, ent.client.ps
    client.weapon_sound = game.gi.soundindex("weapons/hyprbl1a.wav")
    if not client.buttons & BUTTON_ATTACK:
        ps.gunframe += 1
    else:
        if not client.pers.inventory[client.ammo_index]:
            _no_ammo(game, ent)
        else:
            rotation = (ps.gunframe - 5) * 2 * math.pi / 6
            offset = np.zeros(3, dtype=np.float32)
            offset[0] = -4 * math.sin(rotation)
            offset[1] = 0
            offset[2] = 4 * math.cos(rotation)
            effect = EF_HYPERBLASTER if ps.gunframe in (6, 9) else 0
            blaster_fire(game, ent, offset, 15 if game.deathmatch.value else 20, True, effect)
            _use_ammo(game, ent, 1)
            _attack_animation(ent)
        ps.gunframe += 1
        if ps.gunframe == 12 and client.pers.inventory[client.ammo_index]:
            ps.gunframe = 6
    if ps.gunframe == 12:
        game.gi.sound(ent, CHAN_AUTO, game.gi.soundindex("weapons/hyprbd1a.wav"),
                      1,
                      ATTN_NORM, 0)
        client.weapon_sound = 0


def machinegun_fire(game: "Game", ent: Edict) -> None:
    """A bullet a frame while the attack is held, climbing in single player."""
    if ent is None:
        return
    client, ps = ent.client, ent.client.ps
    damage = 8
    kick = 2
    if not client.buttons & BUTTON_ATTACK:
        client.machinegun_shots = 0
        ps.gunframe += 1
        return
    ps.gunframe = 4 if ps.gunframe == 5 else 5
    if client.pers.inventory[client.ammo_index] < 1:
        ps.gunframe = 6
        _no_ammo(game, ent)
        return
    if firing.quad:
        damage *= 4
        kick *= 4
    # in the C's order: the random numbers are drawn in it
    for axis in (1, 2):
        client.kick_origin[axis] = crandom(game) * 0.35
        client.kick_angles[axis] = crandom(game) * 0.7
    client.kick_origin[0] = crandom(game) * 0.35
    client.kick_angles[0] = client.machinegun_shots * -1.5
    # the gun climbs
    if not (game.deathmatch.value or game.g_machinegun_norecoil.value):
        client.machinegun_shots = min(client.machinegun_shots + 1, 9)

    angles = _vec()
    vectors.vector_add(client.v_angle, client.kick_angles, angles)
    forward, _right, start = _aim(game, ent, 0, 8, 8, angles)
    shots.fire_bullet(game, ent, start, forward, damage, kick, DEFAULT_BULLET_HSPREAD,
                      DEFAULT_BULLET_VSPREAD, MOD_MACHINEGUN)
    _muzzle_flash(game, ent, MZ_MACHINEGUN)
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 1)
    _attack_animation(ent, int(random(game) + 0.25))


def chaingun_fire(game: "Game", ent: Edict) -> None:
    """Spins up, then one, two or three bullets a frame; spins down on release."""
    if ent is None:
        return
    client, ps = ent.client, ent.client.ps
    gi = game.gi
    damage = 6 if game.deathmatch.value else 8
    kick = 2
    attack = client.buttons & BUTTON_ATTACK
    if ps.gunframe == 5:
        gi.sound(ent, CHAN_AUTO, gi.soundindex("weapons/chngnu1a.wav"), 1,
                 ATTN_IDLE, 0)
    if ps.gunframe == 14 and not attack:
        ps.gunframe = 32
        client.weapon_sound = 0
        return
    if ps.gunframe == 21 and attack and client.pers.inventory[client.ammo_index]:
        ps.gunframe = 15
    else:
        ps.gunframe += 1
    if ps.gunframe == 22:
        client.weapon_sound = 0
        gi.sound(ent, CHAN_AUTO, gi.soundindex("weapons/chngnd1a.wav"), 1,
                 ATTN_IDLE, 0)
    else:
        client.weapon_sound = gi.soundindex("weapons/chngnl1a.wav")
    _attack_animation(ent, ps.gunframe & 1)

    if ps.gunframe <= 9:
        count = 1
    elif ps.gunframe <= 14:
        count = 2 if attack else 1
    else:
        count = 3
    count = min(count, client.pers.inventory[client.ammo_index])
    if not count:
        _no_ammo(game, ent)
        return
    if firing.quad:
        damage *= 4
        kick *= 4
    for axis in range(3):
        client.kick_origin[axis] = crandom(game) * 0.35
        client.kick_angles[axis] = crandom(game) * 0.7

    forward, right, up, start = _vec(), _vec(), _vec(), _vec()
    for _ in range(count):
        vectors.angle_vectors(client.v_angle, forward, right, up)
        side = 7 + crandom(game) * 4
        height = crandom(game) * 4
        project_source(game, ent, _vec(0, side, height + ent.viewheight - 8), forward, right,
                       start)
        shots.fire_bullet(game, ent, start, forward, damage, kick, DEFAULT_BULLET_HSPREAD,
                          DEFAULT_BULLET_VSPREAD, MOD_CHAINGUN)
    _muzzle_flash(game, ent, MZ_CHAINGUN1 + count - 1)
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, count)


def shotgun_fire(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    if ent.client.ps.gunframe == 9:
        ent.client.ps.gunframe += 1
        return
    damage = 4
    kick = 8
    forward, right = _vec(), _vec()
    vectors.angle_vectors(ent.client.v_angle, forward, right, None)
    _kick_back(ent, forward, 2)
    start = _vec()
    project_source(game, ent, _vec(0, 8, ent.viewheight - 8), forward, right, start)
    if firing.quad:
        damage *= 4
        kick *= 4
    count = (DEFAULT_DEATHMATCH_SHOTGUN_COUNT if game.deathmatch.value
             else DEFAULT_SHOTGUN_COUNT)
    shots.fire_shotgun(game, ent, start, forward, damage, kick, 500, 500, count,
                       MOD_SHOTGUN)
    _muzzle_flash(game, ent, MZ_SHOTGUN)
    ent.client.ps.gunframe += 1
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 1)


def supershotgun_fire(game: "Game", ent: Edict) -> None:
    """Both barrels, five degrees either side."""
    if ent is None:
        return
    client = ent.client
    damage = 6
    kick = 12
    forward, right = _vec(), _vec()
    vectors.angle_vectors(client.v_angle, forward, right, None)
    _kick_back(ent, forward, 2)
    start = _vec()
    offset = _vec(0, 8, ent.viewheight - 8)
    project_source(game, ent, offset, forward, right, start)
    if firing.quad:
        damage *= 4
        kick *= 4
    barrel = _vec()
    barrel[PITCH] = client.v_angle[PITCH]
    barrel[ROLL] = client.v_angle[ROLL]
    for turn in (-5, 5):
        barrel[YAW] = client.v_angle[YAW] + turn
        vectors.angle_vectors(barrel, forward, None, None)
        if game.aimfix.value:
            vectors.angle_vectors(barrel, forward, right, None)
            _kick_back(ent, forward, 2)
            vectors.vector_set(offset, 0, 8, ent.viewheight - 8)
            project_source(game, ent, offset, forward, right, start)
        shots.fire_shotgun(game, ent, start, forward, damage, kick,
                           DEFAULT_SHOTGUN_HSPREAD,
                           DEFAULT_SHOTGUN_VSPREAD, DEFAULT_SSHOTGUN_COUNT // 2,
                           MOD_SSHOTGUN)
    _muzzle_flash(game, ent, MZ_SSHOTGUN)
    client.ps.gunframe += 1
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 2)


def railgun_fire(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    damage, kick = (100, 200) if game.deathmatch.value else (150, 250)
    if firing.quad:
        damage *= 4
        kick *= 4
    forward, right = _vec(), _vec()
    vectors.angle_vectors(ent.client.v_angle, forward, right, None)
    _kick_back(ent, forward, 3)
    start = _vec()
    project_source(game, ent, _vec(0, 7, ent.viewheight - 8), forward, right, start)
    shots.fire_rail(game, ent, start, forward, damage, kick)
    _muzzle_flash(game, ent, MZ_RAILGUN)
    ent.client.ps.gunframe += 1
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 1)


def bfg_fire(game: "Game", ent: Edict) -> None:
    """The flash on frame 9, the blast on 17 (if there are still 50 cells)."""
    if ent is None:
        return
    client = ent.client
    damage = 200 if game.deathmatch.value else 500
    damage_radius = 1000
    if client.ps.gunframe == 9:
        _forward, _right, start = _aim(game, ent, 8, 8, 8)
        _muzzle_flash(game, ent, MZ_BFG)
        client.ps.gunframe += 1
        player_noise(game, ent, start, PNOISE_WEAPON)
        return
    # power armor hits can take cells during the windup
    if client.pers.inventory[client.ammo_index] < 50:
        client.ps.gunframe += 1
        return
    if firing.quad:
        damage *= 4
    forward, right = _vec(), _vec()
    vectors.angle_vectors(client.v_angle, forward, right, None)
    vectors.vector_scale(forward, -2, client.kick_origin)
    # a big pitch kick, an inverse fall
    client.v_dmg_pitch = -40
    client.v_dmg_roll = crandom(game) * 8
    client.v_dmg_time = game.level.time + DAMAGE_TIME
    start = _vec()
    project_source(game, ent, _vec(8, 8, ent.viewheight - 8), forward, right, start)
    shots.fire_bfg(game, ent, start, forward, damage, 400, damage_radius)
    client.ps.gunframe += 1
    player_noise(game, ent, start, PNOISE_WEAPON)
    _use_ammo(game, ent, 50)


# The weapons' thinks, the items' weaponthink: their frames and firing
BLASTER = WeaponFrames(4, 8, 52, 55, (19, 32), (5,))
SHOTGUN = WeaponFrames(7, 18, 36, 39, (22, 28, 34), (8, 9))
SUPERSHOTGUN = WeaponFrames(6, 17, 57, 61, (29, 42, 57), (7,))
MACHINEGUN = WeaponFrames(3, 5, 45, 49, (23, 45), (4, 5))
CHAINGUN = WeaponFrames(4, 31, 61, 64, (38, 43, 51, 61), tuple(range(5, 22)))
GRENADE_LAUNCHER = WeaponFrames(5, 16, 59, 64, (34, 51, 59), (6,))
ROCKET_LAUNCHER = WeaponFrames(4, 12, 50, 54, (25, 33, 42, 50), (5,))
HYPERBLASTER = WeaponFrames(5, 20, 49, 53, (), (6, 7, 8, 9, 10, 11))
RAILGUN = WeaponFrames(3, 18, 56, 61, (56,), (4,))
BFG = WeaponFrames(8, 32, 55, 58, (39, 45, 50, 55), (9, 17))


def _weapon(frames_: WeaponFrames, fire: Callable[["Game", Edict], None],
            name: str) -> Callable[["Game", Edict], None]:
    def think(game: "Game", ent: Edict) -> None:
        if ent is not None:
            weapon_generic(game, ent, frames_, fire)
    think.__name__ = think.__qualname__ = name
    return think


weapon_blaster = _weapon(BLASTER, _blaster_fire, "weapon_blaster")
weapon_shotgun = _weapon(SHOTGUN, shotgun_fire, "weapon_shotgun")
weapon_supershotgun = _weapon(SUPERSHOTGUN, supershotgun_fire, "weapon_supershotgun")
weapon_machinegun = _weapon(MACHINEGUN, machinegun_fire, "weapon_machinegun")
weapon_chaingun = _weapon(CHAINGUN, chaingun_fire, "weapon_chaingun")
weapon_grenadelauncher = _weapon(GRENADE_LAUNCHER, grenade_launcher_fire,
                                 "weapon_grenadelauncher")
weapon_rocketlauncher = _weapon(ROCKET_LAUNCHER, rocket_launcher_fire, "weapon_rocketlauncher")
weapon_hyperblaster = _weapon(HYPERBLASTER, hyperblaster_fire, "weapon_hyperblaster")
weapon_railgun = _weapon(RAILGUN, railgun_fire, "weapon_railgun")
weapon_bfg = _weapon(BFG, bfg_fire, "weapon_bfg")
