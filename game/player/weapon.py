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
from typing import Any

import numpy as np

from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c
from game import g_items, g_main, g_utils, g_weapon
from game.header import local
from game.header.game import SVF_NOCLIENT
from game.monster.misc import player as frames

# a player's two noises: its own (jumping, pain, firing) and where its shots hit
PLAYER_NOISE_SELF = 0
PLAYER_NOISE_IMPACT = 1
PLAYER_MODEL = 255  # s.modelindex while the player is in the player model
MULTICAST_PVS = shared.multicast_t.MULTICAST_PVS.value
USHRT_MAX = 0xFFFF

GRENADE_TIMER = 3.0
GRENADE_MINSPEED = 400
GRENADE_MAXSPEED = 800

READY = local.weaponstate_t.WEAPON_READY
ACTIVATING = local.weaponstate_t.WEAPON_ACTIVATING
DROPPING = local.weaponstate_t.WEAPON_DROPPING
FIRING = local.weaponstate_t.WEAPON_FIRING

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
        shared.VectorSet(out, *values)
    return out


def _infinite_ammo() -> bool:
    return bool(int(g_main.dmflags.value) & shared.DF_INFINITE_AMMO)


def _use_ammo(ent: Any, count: int) -> None:
    if not _infinite_ammo():
        ent.client.pers.inventory[ent.client.ammo_index] -= count


def _ducked(ent: Any) -> bool:
    return bool(ent.client.ps.pmove.pm_flags & shared.PMF_DUCKED)


def _attack_animation(ent: Any, back: int = 1) -> None:
    """The player model's attack, from back frames before its first."""
    client = ent.client
    client.anim_priority = local.ANIM_ATTACK
    if _ducked(ent):
        ent.s.frame = frames.FRAME_crattak1 - back
        client.anim_end = frames.FRAME_crattak9
    else:
        ent.s.frame = frames.FRAME_attack1 - back
        client.anim_end = frames.FRAME_attack8


def _muzzle_flash(ent: Any, flash: int) -> None:
    gi = g_main.gi
    gi.WriteByte(local.svc_muzzleflash)
    gi.WriteShort(g_main.g_edicts.index(ent))
    gi.WriteByte(flash | firing.silenced)
    gi.multicast(ent.s.origin, MULTICAST_PVS)


def _no_ammo(ent: Any) -> None:
    """The click, at most once a second, and a change to a weapon with ammo."""
    level = g_main.level
    if level.time >= ent.pain_debounce_time:
        g_main.gi.sound(ent, shared.CHAN_VOICE, g_main.gi.soundindex("weapons/noammo.wav"), 1,
                        shared.ATTN_NORM, 0)
        ent.pain_debounce_time = level.time + 1
    no_ammo_weapon_change(ent)


def _kick_back(ent: Any, forward: np.ndarray, amount: float) -> None:
    shared_c.VectorScale(forward, -amount, ent.client.kick_origin)
    ent.client.kick_angles[0] = -amount


def project_source(ent: Any, distance: np.ndarray, forward: np.ndarray, right: np.ndarray,
                   result: np.ndarray) -> None:
    """Where a shot starts: distance from the player, mirrored for the left
    hand, centred for the centre; with aimfix, aimed at what the crosshair is on."""
    client = ent.client
    if not client:
        return
    offset = np.zeros(3, dtype=np.float32)
    shared.VectorCopy(distance, offset)
    if client.pers.hand == local.LEFT_HANDED:
        offset[1] *= -1
    elif client.pers.hand == local.CENTER_HANDED:
        offset[1] = 0
    result[:] = g_utils.project_source(ent.s.origin, offset, forward, right)

    # Berserker's fix: the projectile hits exactly where the scope points
    if g_main.aimfix.value:
        start = _vec(ent.s.origin[0], ent.s.origin[1], ent.s.origin[2] + ent.viewheight)
        end = np.zeros(3, dtype=np.float32)
        shared_c.VectorMA(start, 8192, forward, end)
        trace = g_main.gi.trace(start, None, None, end, ent, shared.MASK_SHOT)
        if trace.fraction < 1:
            shared.VectorSubtract(trace.endpos, result, forward)
            shared_c.VectorNormalize(forward)


def _aim(ent: Any, x: float, y: float, z: float,
         angles: Any = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The shot's forward, right and start, from the view angles (or angles)
    and the offset x, y and z below the eyes."""
    forward, right, start = _vec(), _vec(), _vec()
    shared_c.AngleVectors(ent.client.v_angle if angles is None else angles, forward, right, None)
    project_source(ent, _vec(x, y, ent.viewheight - z), forward, right, start)
    return forward, right, start


# The noises monsters move to when they can't see the player

def _spawn_noise(who: Any, kind: int) -> Any:
    if who is None:
        return None
    noise = g_utils.spawn_optional()
    if not noise:
        return None
    noise.classname = "player_noise"
    noise.spawnflags = kind
    shared.VectorSet(noise.mins, -8, -8, -8)
    shared.VectorSet(noise.maxs, 8, 8, 8)
    noise.owner = who
    noise.svflags = SVF_NOCLIENT
    return noise


def _verify_noises(who: Any) -> None:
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
    for index in range(1 + g_main.game.maxclients, g_main.glob.num_edicts):
        noise = g_main.g_edicts[index]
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
    who.mynoise = self_noise or _spawn_noise(who, PLAYER_NOISE_SELF)
    who.mynoise2 = impact_noise or _spawn_noise(who, PLAYER_NOISE_IMPACT)


def player_noise(who: Any, where: Any, kind: int) -> None:
    """A noise at where (PNOISE_SELF, PNOISE_WEAPON or PNOISE_IMPACT) for the
    monsters to hear; not in deathmatch."""
    if who is None or not who.client:
        return
    if kind == local.PNOISE_WEAPON and who.client.silencer_shots:
        who.client.silencer_shots -= 1
        return
    if g_main.deathmatch.value or who.flags & local.FL_NOTARGET:
        return
    _verify_noises(who)
    level = g_main.level
    if kind in (local.PNOISE_SELF, local.PNOISE_WEAPON):
        if level.framenum <= level.sound_entity_framenum + 3 or not who.mynoise:
            return
        noise = level.sound_entity = who.mynoise
        level.sound_entity_framenum = level.framenum
    else:
        if level.framenum <= level.sound2_entity_framenum + 3 or not who.mynoise2:
            return
        noise = level.sound2_entity = who.mynoise2
        level.sound2_entity_framenum = level.framenum
    shared.VectorCopy(where, noise.s.origin)
    shared.VectorSubtract(where, noise.maxs, noise.absmin)
    shared.VectorAdd(where, noise.maxs, noise.absmax)
    noise.last_sound_time = level.time
    g_main.gi.linkentity(noise)


# Picking up, using, dropping and changing weapons

def pickup_weapon(ent: Any, other: Any) -> bool:
    """A weapon item touched: the weapon and its ammo; whether it was taken."""
    if ent is None or other is None:
        return False
    dmflags = int(g_main.dmflags.value)
    pers = other.client.pers
    index = local.ITEM_INDEX(ent.item)
    if (dmflags & shared.DF_WEAPONS_STAY or g_main.coop.value) and pers.inventory[index]:
        if not (ent.spawnflags & (local.DROPPED_ITEM | local.DROPPED_PLAYER_ITEM)) and (
                not g_main.coop_pickup_weapons.value or ent.flags & local.FL_COOP_TAKEN):
            return False  # leave the weapon for others
    pers.inventory[index] += 1

    if not ent.spawnflags & local.DROPPED_ITEM:
        ammo = g_items.find_item(ent.item.ammo)
        g_items.add_ammo(other, ammo, 1000 if dmflags & shared.DF_INFINITE_AMMO else ammo.quantity)
        if not ent.spawnflags & local.DROPPED_PLAYER_ITEM:
            if g_main.deathmatch.value:
                if dmflags & shared.DF_WEAPONS_STAY:
                    ent.flags |= local.FL_RESPAWN
                else:
                    g_items.set_respawn(ent, 30)
            if g_main.coop.value:
                ent.flags |= local.FL_RESPAWN | local.FL_COOP_TAKEN

    if (pers.weapon != ent.item and pers.inventory[index] == 1
            and (not g_main.deathmatch.value or pers.weapon == g_items.find_item("blaster"))):
        other.client.newweapon = ent.item
    return True


def _pain_animation(ent: Any, reverse: bool) -> None:
    """The player model's pain animation, played backwards when changing weapon."""
    client = ent.client
    first, last = ((frames.FRAME_crpain1, frames.FRAME_crpain4) if _ducked(ent)
                   else (frames.FRAME_pain301, frames.FRAME_pain304))
    if reverse:
        client.anim_priority = local.ANIM_REVERSE
        ent.s.frame, client.anim_end = last + 1, first
    else:
        client.anim_priority = local.ANIM_PAIN
        ent.s.frame, client.anim_end = first, last


def change_weapon(ent: Any) -> None:
    """Takes up the new weapon (newweapon; none when dead)."""
    if ent is None:
        return
    client = ent.client
    if client.grenade_time:
        # a held grenade is thrown
        client.grenade_time = g_main.level.time
        client.weapon_sound = 0
        weapon_grenade_fire(ent, False)
        client.grenade_time = 0

    client.pers.lastweapon = client.pers.weapon
    client.pers.weapon = client.newweapon
    client.newweapon = None
    client.machinegun_shots = 0

    # the weapon others see
    if ent.s.modelindex == PLAYER_MODEL:
        weapon_model = (client.pers.weapon.weapmodel & 0xFF) << 8 if client.pers.weapon else 0
        ent.s.skinnum = (g_main.g_edicts.index(ent) - 1) | weapon_model

    client.ammo_index = g_items.weapon_ammo_index(client.pers.weapon)
    if not client.pers.weapon:
        client.ps.gunindex = 0  # dead
        return
    client.weaponstate = ACTIVATING
    client.ps.gunframe = 0
    client.ps.gunindex = g_main.gi.modelindex(client.pers.weapon.view_model)
    _pain_animation(ent, reverse=False)


def no_ammo_weapon_change(ent: Any) -> None:
    inventory = ent.client.pers.inventory
    for ammo, weapon, needed in NO_AMMO_CHANGES:
        count = inventory[local.ITEM_INDEX(g_items.find_item(ammo))]
        if (count > 1 if needed == 2 else count) and inventory[
                local.ITEM_INDEX(g_items.find_item(weapon))]:
            ent.client.newweapon = g_items.find_item(weapon)
            return
    ent.client.newweapon = g_items.find_item("blaster")


def think_weapon(ent: Any) -> None:
    """Runs the player's weapon for the frame; a dead player's is put away."""
    if ent is None:
        return
    client = ent.client
    if ent.health < 1:
        client.newweapon = None
        change_weapon(ent)
    weapon = client.pers.weapon
    if weapon and weapon.weaponthink:
        firing.quad = client.quad_framenum > g_main.level.framenum
        firing.silenced = shared.MZ_SILENCED if client.silencer_shots else 0
        weapon.weaponthink(ent)


def use_weapon(ent: Any, item: Any) -> None:
    """Changes to the weapon, if there's the ammo for it."""
    if ent is None or item is None or item == ent.client.pers.weapon:
        return
    if item.ammo and not g_main.g_select_empty.value and not item.flags & local.IT_AMMO:
        ammo = g_items.find_item(item.ammo)
        count = ent.client.pers.inventory[local.ITEM_INDEX(ammo)]
        if not count:
            g_main.gi.cprintf(ent, shared.PRINT_HIGH,
                              f"No {ammo.pickup_name} for {item.pickup_name}.\n")
            return
        if count < item.quantity:
            g_main.gi.cprintf(ent, shared.PRINT_HIGH,
                              f"Not enough {ammo.pickup_name} for {item.pickup_name}.\n")
            return
    ent.client.newweapon = item  # changed to when the current one is down


def drop_weapon(ent: Any, item: Any) -> None:
    if ent is None or item is None or int(g_main.dmflags.value) & shared.DF_WEAPONS_STAY:
        return
    index = local.ITEM_INDEX(item)
    client = ent.client
    if item in (client.pers.weapon, client.newweapon) and client.pers.inventory[index] == 1:
        g_main.gi.cprintf(ent, shared.PRINT_HIGH, "Can't drop current weapon\n")
        return
    g_items.drop_item(ent, item)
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


def _change_speed() -> int:
    """g_swap_speed: how many frames a weapon change moves on at a time."""
    speed = g_main.g_swap_speed.value
    return (int(speed) if speed < USHRT_MAX else 1) if speed > 1 else 1


def weapon_generic(ent: Any, weapon: WeaponFrames, fire: Callable[[Any], None]) -> None:
    if ent is None or not weapon.fire_frames or not fire:
        return
    fire_first = weapon.activate_last + 1
    idle_first = weapon.fire_last + 1
    deactivate_first = weapon.idle_last + 1
    deactivate_last = weapon.deactivate_last
    speed = _change_speed()
    if ent.deadflag or ent.s.modelindex != PLAYER_MODEL:
        return  # VWep animations break the corpses
    client = ent.client
    ps = client.ps

    if client.weaponstate == DROPPING:
        if ps.gunframe >= deactivate_last - speed + 1:
            change_weapon(ent)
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
        if (client.latched_buttons | client.buttons) & shared.BUTTON_ATTACK:
            client.latched_buttons &= ~shared.BUTTON_ATTACK
            if (not client.ammo_index
                    or client.pers.inventory[client.ammo_index] >= client.pers.weapon.quantity):
                ps.gunframe = fire_first
                client.weaponstate = FIRING
                _attack_animation(ent)
            else:
                _no_ammo(ent)
            # on to the firing, this frame
        else:
            if ps.gunframe == weapon.idle_last:
                ps.gunframe = idle_first
                return
            if ps.gunframe in weapon.pause_frames and rand.randk() & 15:
                return
            ps.gunframe += 1
            return

    if client.weaponstate == FIRING:
        if ps.gunframe in weapon.fire_frames:
            if client.quad_framenum > g_main.level.framenum:
                g_main.gi.sound(ent, shared.CHAN_ITEM, g_main.gi.soundindex("items/damage3.wav"),
                                1, shared.ATTN_NORM, 0)
            fire(ent)
        else:
            ps.gunframe += 1
        if ps.gunframe == idle_first + 1:
            client.weaponstate = READY


# The hand grenade

def weapon_grenade_fire(ent: Any, held: bool) -> None:
    """Throws the grenade; held: it goes off in the hand."""
    if ent is None:
        return
    damage = 125
    radius = damage + 40
    if firing.quad:
        damage *= 4
        g_main.gi.sound(ent, shared.CHAN_ITEM, g_main.gi.soundindex("items/damage3.wav"), 1,
                        shared.ATTN_NORM, 0)
    forward, _right, start = _aim(ent, 8, 8, 8)
    client = ent.client
    timer = client.grenade_time - g_main.level.time
    speed = GRENADE_MINSPEED + (GRENADE_TIMER - timer) * (
        (GRENADE_MAXSPEED - GRENADE_MINSPEED) / GRENADE_TIMER)
    g_weapon.fire_grenade2(ent, start, forward, damage, speed, timer, radius, held)
    _use_ammo(ent, 1)
    client.grenade_time = g_main.level.time + 1.0

    if ent.deadflag or ent.s.modelindex != PLAYER_MODEL or ent.health <= 0:
        return
    if _ducked(ent):
        client.anim_priority = local.ANIM_ATTACK
        ent.s.frame = frames.FRAME_crattak1 - 1
        client.anim_end = frames.FRAME_crattak3
    else:
        client.anim_priority = local.ANIM_REVERSE
        ent.s.frame = frames.FRAME_wave08
        client.anim_end = frames.FRAME_wave01


GRENADE_PAUSE_FRAMES = (29, 34, 39, 48)


def weapon_grenade(ent: Any) -> None:
    """The hand grenade: held while the attack is, and thrown on its release."""
    if ent is None:
        return
    client, level = ent.client, g_main.level
    ps = client.ps
    if client.newweapon and client.weaponstate == READY:
        change_weapon(ent)
        return
    if client.weaponstate == ACTIVATING:
        client.weaponstate = READY
        ps.gunframe = 16
        return

    if client.weaponstate == READY:
        if (client.latched_buttons | client.buttons) & shared.BUTTON_ATTACK:
            client.latched_buttons &= ~shared.BUTTON_ATTACK
            if client.pers.inventory[client.ammo_index]:
                ps.gunframe = 1
                client.weaponstate = FIRING
                client.grenade_time = 0
            else:
                _no_ammo(ent)
            return
        if ps.gunframe in GRENADE_PAUSE_FRAMES and rand.randk() & 15:
            return
        ps.gunframe += 1
        if ps.gunframe > 48:
            ps.gunframe = 16
        return

    if client.weaponstate != FIRING:
        return
    if ps.gunframe == 5:
        g_main.gi.sound(ent, shared.CHAN_WEAPON, g_main.gi.soundindex("weapons/hgrena1b.wav"), 1,
                        shared.ATTN_NORM, 0)
    if ps.gunframe == 11:
        if not client.grenade_time:
            client.grenade_time = level.time + GRENADE_TIMER + 0.2
            client.weapon_sound = g_main.gi.soundindex("weapons/hgrenc1b.wav")
        # held too long: it goes off in the hand
        if not client.grenade_blew_up and level.time >= client.grenade_time:
            client.weapon_sound = 0
            weapon_grenade_fire(ent, True)
            client.grenade_blew_up = True
        if client.buttons & shared.BUTTON_ATTACK:
            return
        if client.grenade_blew_up:
            if level.time < client.grenade_time:
                return
            ps.gunframe = 15
            client.grenade_blew_up = False
    if ps.gunframe == 12:
        client.weapon_sound = 0
        weapon_grenade_fire(ent, False)
    if ps.gunframe == 15 and level.time < client.grenade_time:
        return
    ps.gunframe += 1
    if ps.gunframe == 16:
        client.grenade_time = 0
        client.weaponstate = READY


# The weapons' firing

def grenade_launcher_fire(ent: Any) -> None:
    if ent is None:
        return
    damage = 120
    radius = damage + 40
    if firing.quad:
        damage *= 4
    forward, _right, start = _aim(ent, 8, 8, 8)
    _kick_back(ent, forward, 2)
    ent.client.kick_angles[0] = -1
    g_weapon.fire_grenade(ent, start, forward, damage, 600, 2.5, radius)
    _muzzle_flash(ent, shared.MZ_GRENADE)
    ent.client.ps.gunframe += 1
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 1)


def rocket_launcher_fire(ent: Any) -> None:
    if ent is None:
        return
    damage = 100 + int(local.random() * 20.0)
    radius_damage = 120
    damage_radius = 120
    if firing.quad:
        damage *= 4
        radius_damage *= 4
    # the kick from the view, before aimfix turns forward
    forward, right, start = _vec(), _vec(), _vec()
    shared_c.AngleVectors(ent.client.v_angle, forward, right, None)
    _kick_back(ent, forward, 2)
    ent.client.kick_angles[0] = -1
    project_source(ent, _vec(8, 8, ent.viewheight - 8), forward, right, start)
    g_weapon.fire_rocket(ent, start, forward, damage, 650, damage_radius, radius_damage)
    _muzzle_flash(ent, shared.MZ_ROCKET)
    ent.client.ps.gunframe += 1
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 1)


def blaster_fire(ent: Any, offset: Any, damage: int, hyper: bool, effect: int) -> None:
    """A blaster bolt, from the gun's muzzle moved by offset (the hyperblaster's turns)."""
    if ent is None:
        return
    if firing.quad:
        damage *= 4
    forward, right, start = _vec(), _vec(), _vec()
    shared_c.AngleVectors(ent.client.v_angle, forward, right, None)
    muzzle = _vec(24, 8, ent.viewheight - 8)
    shared.VectorAdd(muzzle, offset, muzzle)
    project_source(ent, muzzle, forward, right, start)
    _kick_back(ent, forward, 2)
    ent.client.kick_angles[0] = -1
    g_weapon.fire_blaster(ent, start, forward, damage, 1000, effect, hyper)
    _muzzle_flash(ent, shared.MZ_HYPERBLASTER if hyper else shared.MZ_BLASTER)
    player_noise(ent, start, local.PNOISE_WEAPON)


def _blaster_fire(ent: Any) -> None:
    if ent is None:
        return
    blaster_fire(ent, shared_c.vec3_origin, 15 if g_main.deathmatch.value else 10, False,
                 shared.EF_BLASTER)
    ent.client.ps.gunframe += 1


def hyperblaster_fire(ent: Any) -> None:
    """A bolt each frame while the attack is held, from the turning barrels."""
    if ent is None:
        return
    client, ps = ent.client, ent.client.ps
    client.weapon_sound = g_main.gi.soundindex("weapons/hyprbl1a.wav")
    if not client.buttons & shared.BUTTON_ATTACK:
        ps.gunframe += 1
    else:
        if not client.pers.inventory[client.ammo_index]:
            _no_ammo(ent)
        else:
            rotation = (ps.gunframe - 5) * 2 * math.pi / 6
            offset = np.zeros(3, dtype=np.float32)
            offset[0] = -4 * math.sin(rotation)
            offset[1] = 0
            offset[2] = 4 * math.cos(rotation)
            effect = shared.EF_HYPERBLASTER if ps.gunframe in (6, 9) else 0
            blaster_fire(ent, offset, 15 if g_main.deathmatch.value else 20, True, effect)
            _use_ammo(ent, 1)
            _attack_animation(ent)
        ps.gunframe += 1
        if ps.gunframe == 12 and client.pers.inventory[client.ammo_index]:
            ps.gunframe = 6
    if ps.gunframe == 12:
        g_main.gi.sound(ent, shared.CHAN_AUTO, g_main.gi.soundindex("weapons/hyprbd1a.wav"), 1,
                        shared.ATTN_NORM, 0)
        client.weapon_sound = 0


def machinegun_fire(ent: Any) -> None:
    """A bullet a frame while the attack is held, climbing in single player."""
    if ent is None:
        return
    client, ps = ent.client, ent.client.ps
    damage = 8
    kick = 2
    if not client.buttons & shared.BUTTON_ATTACK:
        client.machinegun_shots = 0
        ps.gunframe += 1
        return
    ps.gunframe = 4 if ps.gunframe == 5 else 5
    if client.pers.inventory[client.ammo_index] < 1:
        ps.gunframe = 6
        _no_ammo(ent)
        return
    if firing.quad:
        damage *= 4
        kick *= 4
    # in the C's order: the random numbers are drawn in it
    for axis in (1, 2):
        client.kick_origin[axis] = local.crandom() * 0.35
        client.kick_angles[axis] = local.crandom() * 0.7
    client.kick_origin[0] = local.crandom() * 0.35
    client.kick_angles[0] = client.machinegun_shots * -1.5
    # the gun climbs
    if not (g_main.deathmatch.value or g_main.g_machinegun_norecoil.value):
        client.machinegun_shots = min(client.machinegun_shots + 1, 9)

    angles = _vec()
    shared.VectorAdd(client.v_angle, client.kick_angles, angles)
    forward, _right, start = _aim(ent, 0, 8, 8, angles)
    g_weapon.fire_bullet(ent, start, forward, damage, kick, local.DEFAULT_BULLET_HSPREAD,
                         local.DEFAULT_BULLET_VSPREAD, local.MOD_MACHINEGUN)
    _muzzle_flash(ent, shared.MZ_MACHINEGUN)
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 1)
    _attack_animation(ent, int(local.random() + 0.25))


def chaingun_fire(ent: Any) -> None:
    """Spins up, then one, two or three bullets a frame; spins down on release."""
    if ent is None:
        return
    client, ps = ent.client, ent.client.ps
    gi = g_main.gi
    damage = 6 if g_main.deathmatch.value else 8
    kick = 2
    attack = client.buttons & shared.BUTTON_ATTACK
    if ps.gunframe == 5:
        gi.sound(ent, shared.CHAN_AUTO, gi.soundindex("weapons/chngnu1a.wav"), 1,
                 shared.ATTN_IDLE, 0)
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
        gi.sound(ent, shared.CHAN_AUTO, gi.soundindex("weapons/chngnd1a.wav"), 1,
                 shared.ATTN_IDLE, 0)
    else:
        client.weapon_sound = gi.soundindex("weapons/chngnl1a.wav")
    _attack_animation(ent, ps.gunframe & 1)

    if ps.gunframe <= 9:
        shots = 1
    elif ps.gunframe <= 14:
        shots = 2 if attack else 1
    else:
        shots = 3
    shots = min(shots, client.pers.inventory[client.ammo_index])
    if not shots:
        _no_ammo(ent)
        return
    if firing.quad:
        damage *= 4
        kick *= 4
    for axis in range(3):
        client.kick_origin[axis] = local.crandom() * 0.35
        client.kick_angles[axis] = local.crandom() * 0.7

    forward, right, up, start = _vec(), _vec(), _vec(), _vec()
    for _ in range(shots):
        shared_c.AngleVectors(client.v_angle, forward, right, up)
        side = 7 + local.crandom() * 4
        height = local.crandom() * 4
        project_source(ent, _vec(0, side, height + ent.viewheight - 8), forward, right, start)
        g_weapon.fire_bullet(ent, start, forward, damage, kick, local.DEFAULT_BULLET_HSPREAD,
                             local.DEFAULT_BULLET_VSPREAD, local.MOD_CHAINGUN)
    _muzzle_flash(ent, shared.MZ_CHAINGUN1 + shots - 1)
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, shots)


def shotgun_fire(ent: Any) -> None:
    if ent is None:
        return
    if ent.client.ps.gunframe == 9:
        ent.client.ps.gunframe += 1
        return
    damage = 4
    kick = 8
    forward, right = _vec(), _vec()
    shared_c.AngleVectors(ent.client.v_angle, forward, right, None)
    _kick_back(ent, forward, 2)
    start = _vec()
    project_source(ent, _vec(0, 8, ent.viewheight - 8), forward, right, start)
    if firing.quad:
        damage *= 4
        kick *= 4
    count = (local.DEFAULT_DEATHMATCH_SHOTGUN_COUNT if g_main.deathmatch.value
             else local.DEFAULT_SHOTGUN_COUNT)
    g_weapon.fire_shotgun(ent, start, forward, damage, kick, 500, 500, count, local.MOD_SHOTGUN)
    _muzzle_flash(ent, shared.MZ_SHOTGUN)
    ent.client.ps.gunframe += 1
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 1)


def supershotgun_fire(ent: Any) -> None:
    """Both barrels, five degrees either side."""
    if ent is None:
        return
    client = ent.client
    damage = 6
    kick = 12
    forward, right = _vec(), _vec()
    shared_c.AngleVectors(client.v_angle, forward, right, None)
    _kick_back(ent, forward, 2)
    start = _vec()
    offset = _vec(0, 8, ent.viewheight - 8)
    project_source(ent, offset, forward, right, start)
    if firing.quad:
        damage *= 4
        kick *= 4
    barrel = _vec()
    barrel[shared.PITCH] = client.v_angle[shared.PITCH]
    barrel[shared.ROLL] = client.v_angle[shared.ROLL]
    for turn in (-5, 5):
        barrel[shared.YAW] = client.v_angle[shared.YAW] + turn
        shared_c.AngleVectors(barrel, forward, None, None)
        if g_main.aimfix.value:
            shared_c.AngleVectors(barrel, forward, right, None)
            _kick_back(ent, forward, 2)
            shared.VectorSet(offset, 0, 8, ent.viewheight - 8)
            project_source(ent, offset, forward, right, start)
        g_weapon.fire_shotgun(ent, start, forward, damage, kick, local.DEFAULT_SHOTGUN_HSPREAD,
                              local.DEFAULT_SHOTGUN_VSPREAD, local.DEFAULT_SSHOTGUN_COUNT // 2,
                              local.MOD_SSHOTGUN)
    _muzzle_flash(ent, shared.MZ_SSHOTGUN)
    client.ps.gunframe += 1
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 2)


def railgun_fire(ent: Any) -> None:
    if ent is None:
        return
    damage, kick = (100, 200) if g_main.deathmatch.value else (150, 250)
    if firing.quad:
        damage *= 4
        kick *= 4
    forward, right = _vec(), _vec()
    shared_c.AngleVectors(ent.client.v_angle, forward, right, None)
    _kick_back(ent, forward, 3)
    start = _vec()
    project_source(ent, _vec(0, 7, ent.viewheight - 8), forward, right, start)
    g_weapon.fire_rail(ent, start, forward, damage, kick)
    _muzzle_flash(ent, shared.MZ_RAILGUN)
    ent.client.ps.gunframe += 1
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 1)


def bfg_fire(ent: Any) -> None:
    """The flash on frame 9, the blast on 17 (if there are still 50 cells)."""
    if ent is None:
        return
    client = ent.client
    damage = 200 if g_main.deathmatch.value else 500
    damage_radius = 1000
    if client.ps.gunframe == 9:
        _forward, _right, start = _aim(ent, 8, 8, 8)
        _muzzle_flash(ent, shared.MZ_BFG)
        client.ps.gunframe += 1
        player_noise(ent, start, local.PNOISE_WEAPON)
        return
    # power armor hits can take cells during the windup
    if client.pers.inventory[client.ammo_index] < 50:
        client.ps.gunframe += 1
        return
    if firing.quad:
        damage *= 4
    forward, right = _vec(), _vec()
    shared_c.AngleVectors(client.v_angle, forward, right, None)
    shared_c.VectorScale(forward, -2, client.kick_origin)
    # a big pitch kick, an inverse fall
    client.v_dmg_pitch = -40
    client.v_dmg_roll = local.crandom() * 8
    client.v_dmg_time = g_main.level.time + local.DAMAGE_TIME
    start = _vec()
    project_source(ent, _vec(8, 8, ent.viewheight - 8), forward, right, start)
    g_weapon.fire_bfg(ent, start, forward, damage, 400, damage_radius)
    client.ps.gunframe += 1
    player_noise(ent, start, local.PNOISE_WEAPON)
    _use_ammo(ent, 50)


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


def _weapon(frames_: WeaponFrames, fire: Callable[[Any], None],
            name: str) -> Callable[[Any], None]:
    def think(ent: Any) -> None:
        if ent is not None:
            weapon_generic(ent, frames_, fire)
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
