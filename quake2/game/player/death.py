"""A player's death (from Yamagi's player/client.c): the obituaries, the
dropped weapon, the death animations, and the bodies left behind in coop
and deathmatch.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

from quake2.game import (
    commands,
    edict,
    gibs,
    items,
    utils,
)
from quake2.game.damage import (
    GIB_ORGANIC,
    MOD_BARREL,
    MOD_BFG_BLAST,
    MOD_BFG_EFFECT,
    MOD_BFG_LASER,
    MOD_BLASTER,
    MOD_BOMB,
    MOD_CHAINGUN,
    MOD_CRUSH,
    MOD_EXIT,
    MOD_EXPLOSIVE,
    MOD_FALLING,
    MOD_FRIENDLY_FIRE,
    MOD_G_SPLASH,
    MOD_GRENADE,
    MOD_HANDGRENADE,
    MOD_HELD_GRENADE,
    MOD_HG_SPLASH,
    MOD_HYPERBLASTER,
    MOD_LAVA,
    MOD_MACHINEGUN,
    MOD_R_SPLASH,
    MOD_RAILGUN,
    MOD_ROCKET,
    MOD_SHOTGUN,
    MOD_SLIME,
    MOD_SPLASH,
    MOD_SSHOTGUN,
    MOD_SUICIDE,
    MOD_TARGET_BLASTER,
    MOD_TARGET_LASER,
    MOD_TELEFRAG,
    MOD_TRIGGER_HURT,
    MOD_WATER,
)
from quake2.game.edict import (
    ANIM_DEATH,
    DAMAGE_NO,
    DAMAGE_YES,
    DEAD_DEAD,
    FL_POWER_ARMOR,
    MOVETYPE_TOSS,
    Edict,
)
from quake2.game.item_flags import DROPPED_PLAYER_ITEM, IT_KEY
from quake2.game.player import client, frames
from quake2.game.state import BODY_QUEUE_SIZE, FRAMETIME
from quake2.shared import vectors
from quake2.shared.game_api import ATTN_NORM, CHAN_BODY, DF_QUAD_DROP, PRINT_MEDIUM
from quake2.shared.infostring import value_for_key
from quake2.shared.movement import PMF_DUCKED, PmType
from quake2.shared.vectors import YAW

if TYPE_CHECKING:
    from quake2.game.main import Game

GIB_HEALTH = -40  # under it a body gibs
GIB_MODEL = "models/objects/gibs/sm_meat/tris.md2"


class DeathAnimations:
    """The C's file static: the standing death animation to play next,
    which goes round all players."""

    def __init__(self) -> None:
        self.next = 0


death_animations = DeathAnimations()
# the obituaries for deaths no player caused
WORLD_DEATHS = {
    MOD_SUICIDE: "suicides", MOD_FALLING: "cratered",
    MOD_CRUSH: "was squished", MOD_WATER: "sank like a rock",
    MOD_SLIME: "melted", MOD_LAVA: "does a back flip into the lava",
    MOD_EXPLOSIVE: "blew up", MOD_BARREL: "blew up",
    MOD_EXIT: "found a way out", MOD_TARGET_LASER: "saw the light",
    MOD_TARGET_BLASTER: "got blasted", MOD_BOMB: "was in the wrong place",
    MOD_SPLASH: "was in the wrong place", MOD_TRIGGER_HURT: "was in the wrong place",
}
# killing oneself: the message, with the pronoun's three forms
SUICIDES = {
    MOD_HG_SPLASH: "tripped on {} own grenade",
    MOD_G_SPLASH: "tripped on {} own grenade",
    MOD_R_SPLASH: "blew {}self up",
}
PRONOUNS = {"tripped on {} own grenade": ("its", "her", "his"),
            "blew {}self up": ("it", "her", "him"), "killed {}self": ("it", "her", "him")}
# killed by a player: (message, what follows the killer's name)
KILLS = {
    MOD_BLASTER: ("was blasted by", ""), MOD_SHOTGUN: ("was gunned down by", ""),
    MOD_SSHOTGUN: ("was blown away by", "'s super shotgun"),
    MOD_MACHINEGUN: ("was machinegunned by", ""),
    MOD_CHAINGUN: ("was cut in half by", "'s chaingun"),
    MOD_GRENADE: ("was popped by", "'s grenade"),
    MOD_G_SPLASH: ("was shredded by", "'s shrapnel"),
    MOD_ROCKET: ("ate", "'s rocket"), MOD_R_SPLASH: ("almost dodged", "'s rocket"),
    MOD_HYPERBLASTER: ("was melted by", "'s hyperblaster"),
    MOD_RAILGUN: ("was railed by", ""),
    MOD_BFG_LASER: ("saw the pretty lights from", "'s BFG"),
    MOD_BFG_BLAST: ("was disintegrated by", "'s BFG blast"),
    MOD_BFG_EFFECT: ("couldn't hide from", "'s BFG"),
    MOD_HANDGRENADE: ("caught", "'s handgrenade"),
    MOD_HG_SPLASH: ("didn't see", "'s handgrenade"),
    MOD_HELD_GRENADE: ("feels", "'s pain"),
    MOD_TELEFRAG: ("tried to invade", "'s personal space"),
}
# the standing death animations, taken in turn
DEATH_ANIMATIONS = ((frames.FRAME_death101, frames.FRAME_death106),
                    (frames.FRAME_death201, frames.FRAME_death206),
                    (frames.FRAME_death301, frames.FRAME_death308))


def player_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    """The pain is the view's, at the frame's end (damage_feedback)."""


def _gender(ent: Edict) -> str:
    return value_for_key(ent.client.pers.userinfo, "gender")


def is_female(ent: Edict) -> bool:
    if ent is None or not ent.client:
        return False
    gender = _gender(ent)
    return "crakhor" in gender or gender[:1] in ("f", "F")


def is_neutral(ent: Edict) -> bool:
    if ent is None or not ent.client:
        return False
    gender = _gender(ent)
    return "crakhor" not in gender and gender[:1] not in ("f", "F", "m", "M")


def _pronoun(ent: Edict, message: str) -> str:
    neutral, female, male = PRONOUNS[message]
    return message.format(neutral if is_neutral(ent) else female if is_female(ent) else male)


def client_obituary(game: "Game", self: Edict, inflictor: Edict, attacker: Edict | None) -> None:
    """Who killed whom, to everyone, and the frags (in coop and deathmatch)."""
    gi = game.gi
    deathmatch = int(game.deathmatch.value)
    if int(game.coop.value) and attacker and attacker.client:
        game.means_of_death |= MOD_FRIENDLY_FIRE

    if deathmatch or int(game.coop.value):
        friendly_fire = bool(game.means_of_death & MOD_FRIENDLY_FIRE)
        mod = game.means_of_death & ~MOD_FRIENDLY_FIRE
        message = WORLD_DEATHS.get(mod)
        if attacker == self:
            if mod == MOD_HELD_GRENADE:
                message = "tried to put the pin back in"
            elif mod == MOD_BFG_BLAST:
                message = "should have used a smaller gun"
            else:
                message = _pronoun(self, SUICIDES.get(mod, "killed {}self"))
        if message:
            gi.bprintf(PRINT_MEDIUM, f"{self.client.pers.netname} {message}.\n")
            if deathmatch:
                self.client.resp.score -= 1
            self.enemy = None
            return

        self.enemy = attacker
        if attacker and attacker.client and mod in KILLS:
            message, after = KILLS[mod]
            gi.bprintf(PRINT_MEDIUM, f"{self.client.pers.netname} {message} "
                       f"{attacker.client.pers.netname}{after}\n")
            if deathmatch:
                attacker.client.resp.score += -1 if friendly_fire else 1
            return

    gi.bprintf(PRINT_MEDIUM, f"{self.client.pers.netname} died.\n")
    if deathmatch:
        self.client.resp.score -= 1


def toss_client_weapon(game: "Game", self: Edict) -> None:
    """In deathmatch the dead drop their weapon, and the quad (DF_QUAD_DROP)."""
    if self is None or not int(game.deathmatch.value):
        return
    client, level = self.client, game.level
    item = client.pers.weapon
    if not client.pers.inventory[client.ammo_index]:
        item = None
    if item and item.pickup_name == "Blaster":
        item = None
    quad = bool(int(game.dmflags.value) & DF_QUAD_DROP) and (
        client.quad_framenum > level.framenum + 10)
    spread = 22.5 if item and quad else 0.0  # the two apart
    if item:
        client.v_angle[YAW] -= spread
        drop = items.drop_item(game, self, item)
        client.v_angle[YAW] += spread
        drop.spawnflags = DROPPED_PLAYER_ITEM
    if quad:
        client.v_angle[YAW] += spread
        drop = items.drop_item(game, self, items.find_item_by_classname(game, "item_quad"))
        client.v_angle[YAW] -= spread
        drop.spawnflags |= DROPPED_PLAYER_ITEM
        drop.touch = items.touch_item
        drop.nextthink = level.time + (client.quad_framenum - level.framenum) * FRAMETIME
        drop.think = utils.free_edict


def look_at_killer(game: "Game", self: Edict, inflictor: Edict | None,
                   attacker: Edict | None) -> None:
    """Turns the dead player's view to the killer (or what killed them)."""
    if self is None:
        return
    world = game.edicts[0]
    if attacker and attacker is not world and attacker is not self:
        direction = attacker.s.origin - self.s.origin
    elif inflictor and inflictor is not world and inflictor is not self:
        direction = inflictor.s.origin - self.s.origin
    else:
        self.client.killer_yaw = self.s.angles[YAW]
        return
    if direction[0]:
        self.client.killer_yaw = 180.0 / math.pi * math.atan2(direction[1], direction[0])
    else:
        self.client.killer_yaw = 0
        if direction[1] > 0:
            self.client.killer_yaw = 90
        elif direction[1] < 0:
            self.client.killer_yaw = -90
    if self.client.killer_yaw < 0:
        self.client.killer_yaw += 360


def player_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
               point: Any) -> None:
    if self is None or inflictor is None or attacker is None:
        return
    client, gi = self.client, game.gi
    vectors.vector_clear(self.avelocity)
    self.takedamage = DAMAGE_YES
    self.movetype = MOVETYPE_TOSS
    self.s.modelindex2 = 0  # the weapon model goes
    self.s.angles[0] = 0
    self.s.angles[2] = 0
    self.s.sound = 0
    client.weapon_sound = 0
    self.maxs[2] = -8
    self.svflags |= edict.SVF_DEADMONSTER

    if not self.deadflag:
        client.respawn_time = game.level.time + 1.0
        look_at_killer(game, self, inflictor, attacker)
        client.ps.pmove.pm_type = PmType.DEAD
        client_obituary(game, self, inflictor, attacker)
        toss_client_weapon(game, self)
        if int(game.deathmatch.value):
            commands.cmd_help(game, self)  # the scores
        # the inventory goes; in coop the keys are kept for the respawn
        for index in range(len(game.items)):
            if int(game.coop.value) and game.items[index].flags & IT_KEY:
                client.resp.coop_respawn.inventory[index] = client.pers.inventory[index]
            client.pers.inventory[index] = 0

    # and the powerups
    client.quad_framenum = client.invincible_framenum = 0
    client.breather_framenum = client.enviro_framenum = 0
    self.flags &= ~FL_POWER_ARMOR

    if self.health < GIB_HEALTH:
        # the sound is played at the frame's end
        self.sounds = gi.soundindex("misc/udeath.wav")
        for _ in range(4):
            gibs.throw_gib(game, self, GIB_MODEL, damage, GIB_ORGANIC)
        gibs.throw_client_head(game, self, damage)
        self.takedamage = DAMAGE_NO
    elif not self.deadflag:
        death_animations.next = (death_animations.next + 1) % 3
        client.anim_priority = ANIM_DEATH
        if client.ps.pmove.pm_flags & PMF_DUCKED:
            self.s.frame = frames.FRAME_crdeath1 - 1
            client.anim_end = frames.FRAME_crdeath5
        else:
            first, last = DEATH_ANIMATIONS[death_animations.next]
            self.s.frame = first - 1
            client.anim_end = last
        if not self.sounds:
            self.sounds = gi.soundindex(f"*death{game.random.randk() % 4 + 1}.wav")

    self.deadflag = DEAD_DEAD
    gi.linkentity(self)


def init_body_queue(game: "Game") -> None:
    if game.deathmatch.value or game.coop.value:
        game.level.body_que = 0
        for _ in range(BODY_QUEUE_SIZE):
            utils.spawn(game).classname = "bodyque"


def body_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
             point: Any) -> None:
    if self is None or self.health >= GIB_HEALTH:
        return
    gi = game.gi
    gi.sound(self, CHAN_BODY, gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
    for _ in range(4):
        gibs.throw_gib(game, self, GIB_MODEL, damage, GIB_ORGANIC)
    self.s.origin[2] -= 48
    gibs.throw_client_head(game, self, damage)
    self.takedamage = DAMAGE_NO


def copy_to_body_queue(game: "Game", ent: Edict) -> None:
    """Leaves the player's body behind, in the next of the queue's bodies."""
    level = game.level
    body = game.edicts[int(game.maxclients.value) + level.body_que + 1]
    level.body_que = (level.body_que + 1) % BODY_QUEUE_SIZE
    game.gi.unlinkentity(ent)
    game.gi.unlinkentity(body)
    # a copy, as the C's struct assignment: the port shared the player's,
    # so the body moved with the respawned player (and renumbered it)
    body.s.copy_from(ent.s)
    body.s.number = client.number(game, body)
    body.svflags = ent.svflags
    for field in ("mins", "maxs", "absmin", "absmax", "size"):
        vectors.vector_copy(getattr(ent, field), getattr(body, field))
    body.solid = ent.solid
    body.clipmask = ent.clipmask
    body.owner = ent.owner
    body.movetype = ent.movetype
    body.die = body_die
    body.takedamage = DAMAGE_YES
    game.gi.linkentity(body)
