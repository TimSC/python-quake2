"""The player's view at the end of each server frame (Yamagi's
player/view.c): the view's bob, roll and kicks, the gun's sway, the screen
blends, falling damage, drowning and burning, the effects, footsteps and
sounds, and the model's animation frame.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat, items, utils
from quake2.game.damage import DAMAGE_NO_ARMOR, MOD_FALLING, MOD_LAVA, MOD_SLIME, MOD_WATER
from quake2.game.edict import (
    ANIM_BASIC,
    ANIM_DEATH,
    ANIM_JUMP,
    ANIM_PAIN,
    ANIM_REVERSE,
    ANIM_WAVE,
    DAMAGE_TIME,
    FALL_TIME,
    FL_GODMODE,
    FL_INWATER,
    MOVETYPE_NOCLIP,
    Edict,
    GameClient,
)
from quake2.game.item_flags import POWER_ARMOR_SCREEN, POWER_ARMOR_SHIELD
from quake2.game.monsters.info import PNOISE_SELF
from quake2.game.player import frames
from quake2.game.player import hud as p_hud
from quake2.game.player import weapon as p_weapon
from quake2.shared.contents import CONTENTS_LAVA, CONTENTS_SLIME, CONTENTS_SOLID, CONTENTS_WATER
from quake2.shared.effects import (
    EF_COLOR_SHELL,
    EF_PENT,
    EF_POWERSCREEN,
    EF_QUAD,
    RDF_UNDERWATER,
    RF_IR_VISIBLE,
    RF_SHELL_BLUE,
    RF_SHELL_GREEN,
    RF_SHELL_RED,
    EntityEvent,
)
from quake2.shared.game_api import (
    ATTN_NORM,
    ATTN_STATIC,
    CHAN_AUTO,
    CHAN_BODY,
    CHAN_ITEM,
    CHAN_VOICE,
    DF_NO_FALLING,
    STAT_FLASHES,
)
from quake2.shared.movement import PMF_DUCKED
from quake2.shared.vectors import (
    ORIGIN,
    PITCH,
    ROLL,
    YAW,
    angle_vectors,
    dot_product,
    vector_add,
    vector_ma,
    vector_normalize,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

PLAYER_MODEL = 255  # s.modelindex while the player is in the player model
POWER_COLOR = np.array([0.0, 1.0, 0.0], dtype=np.float32)  # absorbed by power armor
ARMOR_COLOR = np.array([1.0, 1.0, 1.0], dtype=np.float32)
BLOOD_COLOR = np.array([1.0, 0.0, 0.0], dtype=np.float32)
# the view is kept in the player's box
VIEW_OFFSET_MIN = np.array([-14, -14, -22], dtype=np.float32)
VIEW_OFFSET_MAX = np.array([14, 14, 30], dtype=np.float32)
# the screen's colour in a liquid (or a wall): the first contents that match
CONTENTS_BLENDS = (
    (CONTENTS_SOLID | CONTENTS_LAVA, (1.0, 0.3, 0.0, 0.6)),
    (CONTENTS_SLIME, (0.0, 0.1, 0.05, 0.6)),
    (CONTENTS_WATER, (0.5, 0.3, 0.2, 0.4)),
)
# the timed powerups' blends, the first running shown: its client field, the
# sound as it starts to fade, and the colour
POWERUP_BLENDS = (
    ("quad_framenum", "items/damage2.wav", (0, 0, 1, 0.08)),
    ("invincible_framenum", "items/protect2.wav", (1, 1, 0, 0.08)),
    ("enviro_framenum", "items/airout.wav", (0, 1, 0, 0.08)),
    ("breather_framenum", "items/airout.wav", (0.4, 1, 0.4, 0.04)),
)
FADE_FRAMES = 30  # a powerup flashes for its last three seconds
# the three standing pain animations, taken in turn
PAIN_ANIMATIONS = (
    (frames.FRAME_pain101, frames.FRAME_pain104),
    (frames.FRAME_pain201, frames.FRAME_pain204),
    (frames.FRAME_pain301, frames.FRAME_pain304),
)
LIQUIDS = CONTENTS_LAVA | CONTENTS_SLIME | CONTENTS_WATER


def add_blend(r: float, g: float, b: float, a: float, blend: Any) -> None:
    """Mixes a colour into the screen's blend, its alpha adding to the total."""
    if blend is None or a <= 0:
        return
    alpha = blend[3] + (1 - blend[3]) * a  # the new total
    old = blend[3] / alpha  # the old colour's share
    blend[0] = blend[0] * old + r * (1 - old)
    blend[1] = blend[1] * old + g * (1 - old)
    blend[2] = blend[2] * old + b * (1 - old)
    blend[3] = alpha


def _pain_level(health: int) -> int:
    """Which pain sound: *pain25 to *pain100."""
    return next((level for level in (25, 50, 75) if health < level), 100)


class PlayerView:
    """The C's file globals: the player whose frame is ending, its view
    vectors and the bob.

    As the C's, the bob step and the pain animation counter carry over from
    the last call, whichever player it was for: in the air the bob keeps its
    step, and the pain animations go round all the players.
    """

    def __init__(self) -> None:
        self.player: Any = None
        self.client: Any = None
        self.forward = np.zeros(3, dtype=np.float32)
        self.right = np.zeros(3, dtype=np.float32)
        self.up = np.zeros(3, dtype=np.float32)
        self.xyspeed = 0.0
        self.bob_move = 0.0
        self.bob_cycle = 0
        self.bob_fracsin = 0.0
        self.pain_animation = 0

    def calc_roll(self, game: "Game", velocity: Any) -> float:
        """The view's roll from moving sideways."""
        side = dot_product(velocity, self.right)
        sign = -1 if side < 0 else 1
        side = abs(side)
        value = float(game.sv_rollangle.value)
        speed = float(game.sv_rollspeed.value)
        side = side * value / speed if side < speed else value
        return side * sign

    def _start_pain_animation(self, player: Edict) -> None:
        client = player.client
        client.anim_priority = ANIM_PAIN
        if client.ps.pmove.pm_flags & PMF_DUCKED:
            player.s.frame = frames.FRAME_crpain1 - 1
            client.anim_end = frames.FRAME_crpain4
            return
        self.pain_animation = (self.pain_animation + 1) % 3
        first, last = PAIN_ANIMATIONS[self.pain_animation]
        player.s.frame = first - 1
        client.anim_end = last

    def damage_feedback(self, game: "Game", player: Edict) -> None:
        """The frame's damage: the status bar's flashes, the pain animation and
        sound, the red (or armor's) blend and the view's kick."""
        if player is None:
            return
        gi, level = game.gi, game.level
        # the death or gib sound, gathered up and played here
        if player.sounds:
            gi.sound(player, CHAN_VOICE, player.sounds, 1, ATTN_NORM, 0)
            player.sounds = 0
        client = player.client
        vulnerable = (not (player.flags & FL_GODMODE)
                      and client.invincible_framenum <= level.framenum)

        # the backgrounds behind the status numbers flash
        client.ps.stats[STAT_FLASHES] = 0
        if client.damage_blood:
            client.ps.stats[STAT_FLASHES] |= 1
        if client.damage_armor and vulnerable:
            client.ps.stats[STAT_FLASHES] |= 2

        count = client.damage_blood + client.damage_armor + client.damage_parmor
        if count == 0:
            return
        if client.anim_priority < ANIM_PAIN and player.s.modelindex == PLAYER_MODEL:
            self._start_pain_animation(player)

        real_count = count
        count = max(count, 10)  # always a visible effect

        if level.time > player.pain_debounce_time and vulnerable and player.health > 0:
            sound = 1 + (game.random.randk() & 1)
            player.pain_debounce_time = level.time + 0.7
            gi.sound(player, CHAN_VOICE,
                     gi.soundindex(f"*pain{_pain_level(player.health)}_{sound}.wav"),
                     1, ATTN_NORM, 0)

        # the blend's alpha follows the damage, not too saturated
        client.damage_alpha = max(client.damage_alpha, 0)
        client.damage_alpha += count * 0.01
        if client.damage_alpha < 0.2:
            client.damage_alpha = 0.2
        if client.damage_alpha > 0.6:
            client.damage_alpha = 0.6

        # its colour from how much each armor took
        color = np.zeros(3, dtype=np.float32)
        for taken, armor_color in ((client.damage_parmor, POWER_COLOR),
                                   (client.damage_armor, ARMOR_COLOR),
                                   (client.damage_blood, BLOOD_COLOR)):
            if taken:
                vector_ma(color, taken / real_count, armor_color, color)
        client.damage_blend[:] = color

        # the view's kick, away from the damage; none for a knockback of 0
        kick = abs(client.damage_knockback)
        if kick and player.health > 0:
            kick = kick * 100 / player.health
            if kick < count * 0.5:
                kick = count * 0.5
            if kick > 50:
                kick = 50
            away = client.damage_from - player.s.origin
            vector_normalize(away)
            client.v_dmg_roll = kick * dot_product(away, self.right) * 0.3
            client.v_dmg_pitch = kick * -dot_product(away, self.forward) * 0.3
            client.v_dmg_time = level.time + DAMAGE_TIME

        client.damage_blood = client.damage_armor = client.damage_parmor = 0
        client.damage_knockback = 0

    def _fall_ratio(self, game: "Game", client: GameClient) -> float:
        return max((client.fall_time - game.level.time) / FALL_TIME, 0)

    def calc_view_offset(self, game: "Game", ent: Edict) -> None:
        """The view's angles (kicks, bob, roll) and its offset from the origin."""
        client, level = ent.client, game.level
        angles = client.ps.kick_angles
        if ent.deadflag:
            # fixed, and no kicks
            angles[:] = 0
            client.ps.viewangles[ROLL] = 40
            client.ps.viewangles[PITCH] = -15
            client.ps.viewangles[YAW] = client.killer_yaw
        else:
            angles[:] = client.kick_angles  # the weapon's kick
            # the damage's kick, fading
            ratio = (client.v_dmg_time - level.time) / DAMAGE_TIME
            if ratio < 0:
                ratio = 0
                client.v_dmg_pitch = 0
                client.v_dmg_roll = 0
            angles[PITCH] += ratio * client.v_dmg_pitch
            angles[ROLL] += ratio * client.v_dmg_roll
            # a fall's kick
            angles[PITCH] += self._fall_ratio(game, client) * client.fall_value
            # moving
            run_pitch = float(game.run_pitch.value)
            angles[PITCH] += dot_product(ent.velocity, self.forward) * run_pitch
            angles[ROLL] += dot_product(ent.velocity, self.right) * float(game.run_roll.value)
            # the bob, six times as much crouching
            ducked = client.ps.pmove.pm_flags & PMF_DUCKED
            delta = self.bob_fracsin * float(game.bob_pitch.value) * self.xyspeed
            if ducked:
                delta *= 6
            angles[PITCH] += delta
            delta = self.bob_fracsin * float(game.bob_roll.value) * self.xyspeed
            if ducked:
                delta *= 6
            if self.bob_cycle & 1:
                delta = -delta
            angles[ROLL] += delta

        offset = np.zeros(3, dtype=np.float32)
        offset[2] += ent.viewheight
        offset[2] -= self._fall_ratio(game, client) * client.fall_value * 0.4
        offset[2] += min(self.bob_fracsin * self.xyspeed * float(game.bob_up.value), 6)
        vector_add(offset, client.kick_origin, offset)
        np.clip(offset, VIEW_OFFSET_MIN, VIEW_OFFSET_MAX, out=offset)
        client.ps.viewoffset[:] = offset

    def calc_gun_offset(self, game: "Game", ent: Edict) -> None:
        """The gun's sway: the bob, and lagging behind turns."""
        if ent is None:
            return
        if self.gun_held_still(game):
            ent.client.ps.gunangles[:] = 0
        else:
            self.sway_gun(game, ent)
        self.offset_gun(game, ent)

    @staticmethod
    def gun_held_still(game: "Game") -> bool:
        """g_gun_bob 0 stops the gun's bob and turn lag, to compare
        screenshots; like the cheat commands, it needs the cheats cvar in
        multiplayer."""
        return not game.g_gun_bob.value and utils.cheats_allowed(game)

    def sway_gun(self, game: "Game", ent: Edict) -> None:
        """The gun's bob as the player walks, and its lag behind turns."""
        gun = ent.client.ps.gunangles
        sway = self.xyspeed * self.bob_fracsin
        gun[ROLL] = sway * 0.005
        gun[YAW] = sway * 0.01
        if self.bob_cycle & 1:
            gun[ROLL] = -gun[ROLL]
            gun[YAW] = -gun[YAW]
        gun[PITCH] = sway * 0.005

        for axis in range(3):
            delta = ent.client.oldviewangles[axis] - ent.client.ps.viewangles[axis]
            if delta > 180:
                delta -= 360
            if delta < -180:
                delta += 360
            if delta > 45:
                delta = 45
            if delta < -45:
                delta = -45
            if axis == YAW:
                gun[ROLL] += 0.1 * delta
            gun[axis] += 0.2 * delta

    def offset_gun(self, game: "Game", ent: Edict) -> None:
        """The gun's position: gun_x, gun_y and gun_z, for developers."""
        offset = ent.client.ps.gunoffset
        offset[:] = 0
        for axis in range(3):
            offset[axis] += self.forward[axis] * float(game.gun_y.value)
            offset[axis] += self.right[axis] * float(game.gun_x.value)
            offset[axis] += self.up[axis] * (-float(game.gun_z.value))

    def calc_blend(self, game: "Game", ent: Edict) -> None:
        """The screen's colour: liquids, powerups, damage and pickups."""
        if ent is None:
            return
        gi, client, framenum = game.gi, ent.client, game.level.framenum
        blend = client.ps.blend
        blend[0] = blend[1] = blend[2] = blend[3] = 0

        view = np.zeros(3, dtype=np.float32)
        vector_add(ent.s.origin, client.ps.viewoffset, view)
        contents = gi.pointcontents(view)
        if contents & LIQUIDS:
            client.ps.rdflags |= RDF_UNDERWATER
        else:
            client.ps.rdflags &= ~RDF_UNDERWATER
        for liquid, color in CONTENTS_BLENDS:
            if contents & liquid:
                add_blend(*color, blend)
                break

        for field, sound, color in POWERUP_BLENDS:
            until = getattr(client, field)
            if until > framenum:
                remaining = int(until - framenum)
                if remaining == FADE_FRAMES:
                    gi.sound(ent, CHAN_ITEM, gi.soundindex(sound), 1, ATTN_NORM, 0)
                if remaining > FADE_FRAMES or (remaining & 4):
                    add_blend(*color, blend)
                break

        if client.damage_alpha > 0:
            add_blend(client.damage_blend[0], client.damage_blend[1], client.damage_blend[2],
                      client.damage_alpha, blend)
        if client.bonus_alpha > 0:
            add_blend(0.85, 0.7, 0.3, client.bonus_alpha, blend)
        # both fade
        client.damage_alpha -= 0.06
        if client.damage_alpha < 0:
            client.damage_alpha = 0
        client.bonus_alpha -= 0.1
        if client.bonus_alpha < 0:
            client.bonus_alpha = 0

    def falling_damage(self, game: "Game", ent: Edict) -> None:
        """Landing: a footstep, a short fall, or a hard one that hurts."""
        if ent is None or ent.s.modelindex != PLAYER_MODEL:
            return
        if ent.movetype == MOVETYPE_NOCLIP:
            return
        client = ent.client
        if (client.oldvelocity[2] < 0 and ent.velocity[2] > client.oldvelocity[2]
                and not ent.groundentity):
            delta = client.oldvelocity[2]
        else:
            if not ent.groundentity:
                return
            delta = ent.velocity[2] - client.oldvelocity[2]
        delta = delta * delta * 0.0001

        # never fully underwater
        if ent.waterlevel == 3:
            return
        if ent.waterlevel == 2:
            delta *= 0.25
        if ent.waterlevel == 1:
            delta *= 0.5
        if delta < 1:
            return
        if delta < 15:
            ent.s.event = EntityEvent.FOOTSTEP
            return

        client.fall_value = delta * 0.5
        if client.fall_value > 40:
            client.fall_value = 40
        client.fall_time = game.level.time + FALL_TIME
        if delta <= 30:
            ent.s.event = EntityEvent.FALLSHORT
            return
        if ent.health > 0:
            ent.s.event = EntityEvent.FALLFAR if delta >= 55 else EntityEvent.FALL
        ent.pain_debounce_time = game.level.time  # no normal pain sound
        damage = (delta - 30) / 2
        if damage < 1:
            damage = 1
        up = np.zeros(3, dtype=np.float32)
        up[:] = (0, 0, 1)
        if not int(game.deathmatch.value) or not (
                int(game.dmflags.value) & DF_NO_FALLING):
            world = game.edicts[0]
            combat.deal_damage(game, ent, world, world, up, ent.s.origin, ORIGIN, damage, 0, 0,
                               MOD_FALLING)

    def _sound(self, game: "Game", channel: int, name: str) -> None:
        gi = game.gi
        gi.sound(self.player, channel, gi.soundindex(name), 1, ATTN_NORM, 0)

    def _noise(self, game: "Game") -> None:
        p_weapon.player_noise(game, self.player, self.player.s.origin, PNOISE_SELF)

    def _hurt(self, game: "Game", damage: int, flags: int, means: int) -> None:
        # from the world (the port had the first player: in coop, a teammate)
        world = game.edicts[0]
        combat.deal_damage(game, self.player, world, world, ORIGIN, self.player.s.origin,
                           ORIGIN, damage, 0, flags, means)

    def world_effects(self, game: "Game") -> None:
        """Water: the splashes, gasps and drowning; lava and slime burn."""
        player, client, level = self.player, self.client, game.level
        if player.movetype == MOVETYPE_NOCLIP:
            player.air_finished = level.time + 12  # no air needed
            return
        waterlevel = player.waterlevel
        old_waterlevel = client.old_waterlevel
        client.old_waterlevel = waterlevel
        breather = client.breather_framenum > level.framenum
        envirosuit = client.enviro_framenum > level.framenum

        if not old_waterlevel and waterlevel:
            # in
            self._noise(game)
            if player.watertype & CONTENTS_LAVA:
                self._sound(game, CHAN_BODY, "player/lava_in.wav")
            elif player.watertype & (CONTENTS_SLIME | CONTENTS_WATER):
                self._sound(game, CHAN_BODY, "player/watr_in.wav")
            player.flags |= FL_INWATER
            # so the pain sound plays at once
            player.damage_debounce_time = level.time - 1
        if old_waterlevel and not waterlevel:
            # all the way out
            self._noise(game)
            self._sound(game, CHAN_BODY, "player/watr_out.wav")
            player.flags &= ~FL_INWATER
        if old_waterlevel != 3 and waterlevel == 3:
            self._sound(game, CHAN_BODY, "player/watr_un.wav")  # the head under
        if old_waterlevel == 3 and waterlevel != 3:
            # the head out
            if player.air_finished < level.time:
                self._sound(game, CHAN_VOICE, "player/gasp1.wav")
                self._noise(game)
            elif player.air_finished < level.time + 11:
                self._sound(game, CHAN_VOICE, "player/gasp2.wav")  # just surfacing

        if waterlevel == 3:
            if breather or envirosuit:
                # they give air
                player.air_finished = level.time + 10
                if int(client.breather_framenum - level.framenum) % 25 == 0:
                    self._sound(game, CHAN_AUTO,
                                "player/u_breath2.wav" if client.breather_sound
                                else "player/u_breath1.wav")
                    client.breather_sound ^= 1
                    self._noise(game)
            if player.air_finished < level.time and (
                    client.next_drown_time < level.time and player.health > 0):
                # drowning, more the longer under
                client.next_drown_time = level.time + 1
                player.dmg += 2
                if player.dmg > 15:
                    player.dmg = 15
                # a gurp, not the normal pain sound
                if player.health <= player.dmg:
                    self._sound(game, CHAN_VOICE, "player/drown1.wav")
                elif game.random.randk() & 1:
                    self._sound(game, CHAN_VOICE, "*gurp1.wav")
                else:
                    self._sound(game, CHAN_VOICE, "*gurp2.wav")
                player.pain_debounce_time = level.time
                self._hurt(game, player.dmg, DAMAGE_NO_ARMOR, MOD_WATER)
        else:
            player.air_finished = level.time + 12
            player.dmg = 2

        if not waterlevel or not player.watertype & (CONTENTS_LAVA | CONTENTS_SLIME):
            return
        if player.watertype & CONTENTS_LAVA:
            if (player.health > 0 and player.pain_debounce_time <= level.time
                    and client.invincible_framenum < level.framenum
                    and not (player.flags & FL_GODMODE)):
                self._sound(game, CHAN_VOICE,
                            "player/burn1.wav" if game.random.randk() & 1 else "player/burn2.wav")
                player.pain_debounce_time = level.time + 1
            # a third with the envirosuit
            self._hurt(game, (1 if envirosuit else 3) * waterlevel, 0, MOD_LAVA)
        if player.watertype & CONTENTS_SLIME and not envirosuit:
            self._hurt(game, 1 * waterlevel, 0, MOD_SLIME)  # none with the envirosuit

    def set_client_effects(self, game: "Game", ent: Edict) -> None:
        """The shells and glows: power armor, quad, invulnerability, god mode."""
        if ent is None:
            return
        ent.s.effects = 0
        ent.s.renderfx = RF_IR_VISIBLE
        level = game.level
        if ent.health <= 0 or level.intermissiontime:
            return
        if ent.powerarmor_time > level.time:
            armor = items.power_armor_type(game, ent)
            if armor == POWER_ARMOR_SCREEN:
                ent.s.effects |= EF_POWERSCREEN
            elif armor == POWER_ARMOR_SHIELD:
                ent.s.effects |= EF_COLOR_SHELL
                ent.s.renderfx |= RF_SHELL_GREEN
        for field, effect in (("quad_framenum", EF_QUAD),
                              ("invincible_framenum", EF_PENT)):
            # the C's int: the frame numbers are floats once a save is loaded
            # (gclient_t's are), and the blink tests the bits of the whole part
            remaining = int(getattr(ent.client, field) - level.framenum)
            if remaining > 0 and (remaining > FADE_FRAMES or (remaining & 4)):
                ent.s.effects |= effect
        if ent.flags & FL_GODMODE:
            # cheaters show
            ent.s.effects |= EF_COLOR_SHELL
            ent.s.renderfx |= RF_SHELL_RED | RF_SHELL_GREEN | RF_SHELL_BLUE

    def set_client_event(self, game: "Game", ent: Edict) -> None:
        """A footstep each bob cycle (g_footsteps: 1 running on the ground, 2 on
        the ground, 3 always)."""
        if ent is None or ent.s.event or ent.health <= 0:
            return
        footsteps = game.g_footsteps.value
        if footsteps == 1:
            stepping = ent.groundentity and self.xyspeed > 225
        elif footsteps == 2:
            stepping = ent.groundentity
        else:
            stepping = footsteps >= 3
        if stepping and int(self.client.bobtime + self.bob_move) != self.bob_cycle:
            ent.s.event = EntityEvent.FOOTSTEP

    def set_client_sound(self, game: "Game", ent: Edict) -> None:
        """The help beep, and the player's own sound: frying, a weapon's hum."""
        if ent is None:
            return
        gi, pers = game.gi, ent.client.pers
        if pers.game_helpchanged != game.persistent.helpchanged:
            pers.game_helpchanged = game.persistent.helpchanged
            pers.helpchanged = 1
        # the help beep, three times at most
        if pers.helpchanged and pers.helpchanged <= 3 and not (game.level.framenum & 63):
            pers.helpchanged += 1
            gi.sound(ent, CHAN_VOICE, gi.soundindex("misc/pc_up.wav"), 1,
                     ATTN_STATIC, 0)

        weapon = pers.weapon.classname if pers.weapon else ""
        if ent.waterlevel and ent.watertype & (CONTENTS_LAVA | CONTENTS_SLIME):
            ent.s.sound = game.snd_fry
        elif weapon == "weapon_railgun":
            ent.s.sound = gi.soundindex("weapons/rg_hum.wav")
        elif weapon == "weapon_bfg":
            ent.s.sound = gi.soundindex("weapons/bfg_hum.wav")
        elif ent.client.weapon_sound:
            ent.s.sound = ent.client.weapon_sound
        else:
            ent.s.sound = 0

    def set_client_frame(self, ent: Edict) -> None:
        """The model's animation: on with the one playing, or a new one for
        standing, running, crouching or jumping (as the C: the port finished
        an animation before a transition, and then stayed on its last
        frame)."""
        if ent is None or ent.s.modelindex != PLAYER_MODEL:
            return
        client = ent.client
        duck = bool(client.ps.pmove.pm_flags & PMF_DUCKED)
        run = bool(self.xyspeed)

        # standing to crouching, stopping to running or leaving the ground
        # start a new animation at once
        transition = ((duck != client.anim_duck and client.anim_priority < ANIM_DEATH)
                      or (run != client.anim_run and client.anim_priority == ANIM_BASIC)
                      or (not ent.groundentity and client.anim_priority <= ANIM_WAVE))
        if not transition:
            if client.anim_priority == ANIM_REVERSE:
                if ent.s.frame > client.anim_end:
                    ent.s.frame -= 1
                    return
            elif ent.s.frame < client.anim_end:
                ent.s.frame += 1  # on with the animation
                return
            if client.anim_priority == ANIM_DEATH:
                return  # it stays there
            if client.anim_priority == ANIM_JUMP:
                if not ent.groundentity:
                    return  # still in the air
                client.anim_priority = ANIM_WAVE  # landing
                ent.s.frame = frames.FRAME_jump3
                client.anim_end = frames.FRAME_jump6
                return
            # the animation is over: back to standing or running

        client.anim_priority = ANIM_BASIC
        client.anim_duck = duck
        client.anim_run = run
        if not ent.groundentity:
            client.anim_priority = ANIM_JUMP
            if ent.s.frame != frames.FRAME_jump2:
                ent.s.frame = frames.FRAME_jump1
            client.anim_end = frames.FRAME_jump2
        elif run:
            ent.s.frame, client.anim_end = (
                (frames.FRAME_crwalk1, frames.FRAME_crwalk6) if duck
                else (frames.FRAME_run1, frames.FRAME_run6))
        else:
            ent.s.frame, client.anim_end = (
                (frames.FRAME_crstnd01, frames.FRAME_crstnd19) if duck
                else (frames.FRAME_stand01, frames.FRAME_stand40))

    def _bob(self, ent: Edict) -> None:
        """The speed and the bob's cycle, for everything that bobs."""
        client = self.client
        self.xyspeed = math.sqrt(ent.velocity[0] * ent.velocity[0]
                                 + ent.velocity[1] * ent.velocity[1])
        if self.xyspeed < 5:
            self.bob_move = 0
            client.bobtime = 0  # from the cycle's start again
        elif ent.groundentity:
            # it only cycles on the ground
            if self.xyspeed > 210:
                self.bob_move = 0.25
            elif self.xyspeed > 100:
                self.bob_move = 0.125
            else:
                self.bob_move = 0.0625
        client.bobtime += self.bob_move
        bobtime = client.bobtime
        if client.ps.pmove.pm_flags & PMF_DUCKED:
            bobtime *= 4
        self.bob_cycle = int(bobtime)
        self.bob_fracsin = abs(math.sin(bobtime * math.pi))

    def _update_layouts(self, game: "Game", ent: Edict) -> None:
        """The scoreboard and help computer every 32 frames, the inventory each frame."""
        gi, client = game.gi, ent.client
        if not (game.level.framenum & 31):
            if client.showscores:
                p_hud.deathmatch_scoreboard_message(game, ent, ent.enemy)
                gi.unicast(ent, False)
            if client.showhelp:
                client.pers.helpchanged = 0
                p_hud.help_computer_message(game, ent)
                gi.unicast(ent, False)
        if client.showinventory:
            p_hud.inventory_message(game, ent)
            gi.unicast(ent, False)

    def end_server_frame(self, game: "Game", ent: Edict) -> None:
        """Sets the player's view and state to send, after every entity has run."""
        if ent is None:
            return
        self.player = ent
        client = self.client = ent.client

        # the origin or velocity may have changed since ClientThink
        for axis in range(3):
            client.ps.pmove.origin[axis] = ent.s.origin[axis] * 8.0
            client.ps.pmove.velocity[axis] = ent.velocity[axis] * 8.0

        # the end of the unit: no movement
        if game.level.intermissiontime:
            client.ps.blend[3] = 0
            client.ps.fov = 90
            p_hud.set_stats(game, ent)
            return

        angle_vectors(client.v_angle, self.forward, self.right, self.up)
        self.world_effects(game)

        # the model's angles from the view's
        if client.v_angle[PITCH] > 180:
            ent.s.angles[PITCH] = (-360 + client.v_angle[PITCH]) / 3
        else:
            ent.s.angles[PITCH] = client.v_angle[PITCH] / 3
        ent.s.angles[YAW] = client.v_angle[YAW]
        ent.s.angles[ROLL] = 0
        ent.s.angles[ROLL] = self.calc_roll(game, ent.velocity) * 4

        self._bob(ent)
        self.falling_damage(game, ent)
        self.damage_feedback(game, ent)
        self.calc_view_offset(game, ent)
        self.calc_gun_offset(game, ent)
        self.calc_blend(game, ent)

        # the chase cameras
        if client.resp.spectator:
            p_hud.set_spectator_stats(game, ent)
        else:
            p_hud.set_stats(game, ent)
        p_hud.check_chase_stats(game, ent)

        self.set_client_event(game, ent)
        self.set_client_effects(game, ent)
        self.set_client_sound(game, ent)
        self.set_client_frame(ent)

        client.oldvelocity[:] = ent.velocity
        client.oldviewangles[:] = client.ps.viewangles
        # the weapon's kicks are for one frame
        client.kick_origin[:] = 0
        client.kick_angles[:] = 0
        self._update_layouts(game, ent)


# Module state, as the game's, until the game's state is an object
view = PlayerView()
