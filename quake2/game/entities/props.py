"""The map's props (Yamagi's g_misc.c): exploding barrels, the black hole,
the Easter eggs, the commander's body, banners, dead soldiers, the vipers and
their bomb, the Strogg ship, the satellite dish, and the gibs placed in the
maps. They keep their C names: the spawn table and the save games find them
by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

from quake2.game import combat, gibs, utils
from quake2.game.damage import GIB_METALLIC, GIB_ORGANIC, MOD_BARREL, MOD_BOMB
from quake2.game.edict import (
    DAMAGE_NO,
    DAMAGE_YES,
    DEAD_DEAD,
    FL_GODMODE,
    MOVETYPE_NONE,
    MOVETYPE_PUSH,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SOLID_NOT,
    SVF_DEADMONSTER,
    SVF_MONSTER,
    SVF_NOCLIENT,
    Edict,
)
from quake2.game.entities import trains
from quake2.game.monsters import common
from quake2.game.monsters import movement as m_move
from quake2.game.monsters.info import AI_GOOD_GUY, AI_NOSTEP
from quake2.game.random_numbers import crandom
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.effects import EF_GIB, EF_ROCKET, RF_FRAMELERP, RF_NOSHADOW, RF_TRANSLUCENT
from quake2.shared.game_api import ATTN_NORM, CHAN_BODY

if TYPE_CHECKING:
    from quake2.game.main import Game

# a dead soldier's pose: its frame by spawnflag (else frame 0, on its back)
DEADSOLDIER_FRAMES = ((2, 1), (4, 2), (8, 3), (16, 4), (32, 5))

# the props whose frames loop: the last frame to reach, and where they go
# back to
EASTERTANK_FRAMES = (293, 254)

EASTERCHICK_FRAMES = (247, 208)

EASTERCHICK2_FRAMES = (287, 248)

BLACKHOLE_FRAMES = (19, 0)


def _loop_frames(game: "Game", self: Edict, frames: tuple[int, int]) -> None:
    # on to the last frame, then back
    last, restart = frames
    if self.s.frame + 1 < last:
        self.s.frame += 1
    else:
        self.s.frame = restart
    self.nextthink = game.level.time + FRAMETIME


def _prop(game: "Game", ent: Edict, mins: tuple[int, int, int], maxs: tuple[int, int, int],
          model: str,
          solid: int = SOLID_BBOX) -> None:
    # a still model
    ent.movetype = MOVETYPE_NONE
    ent.solid = solid
    vectors.vector_set(ent.mins, *mins)
    vectors.vector_set(ent.maxs, *maxs)
    ent.s.modelindex = game.gi.modelindex(model)


def barrel_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                 surf: CollisionSurface | None) -> None:
    if not self or not other:
        return
    if not other.groundentity or other.groundentity is self:
        return
    v = [0, 0, 0]
    ratio = float(other.mass) / float(self.mass)
    vectors.vector_subtract(self.s.origin, other.s.origin, v)
    m_move.walk_move(game, self, utils.vector_to_yaw(v), 20 * ratio * FRAMETIME)


def _barrel_chunk(game: "Game", self: Edict, model: str, speed: float, org: Any) -> None:
    for i in range(3):
        org[i] = self.s.origin[i] + crandom(game) * self.size[i]
    gibs.throw_debris(game, self, model, speed, org)


def barrel_explode(game: "Game", self: Edict) -> None:
    if not self:
        return
    org = [0, 0, 0]
    save = [0, 0, 0]
    combat.deal_radius_damage(game, self, self.activator, self.dmg, None, self.dmg + 40,
                                MOD_BARREL)
    vectors.vector_copy(self.s.origin, save)
    vectors.vector_ma(self.absmin, 0.5, self.size, self.s.origin)
    # a few big chunks
    speed = 1.5 * float(self.dmg) / 200.0
    for _ in range(2):
        _barrel_chunk(game, self, "models/objects/debris1/tris.md2", speed, org)
    # the bottom corners
    speed = 1.75 * float(self.dmg) / 200.0
    for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
        vectors.vector_copy(self.absmin, org)
        if dx:
            org[0] += self.size[0]
        if dy:
            org[1] += self.size[1]
        gibs.throw_debris(game, self, "models/objects/debris3/tris.md2", speed, org)
    # a bunch of little chunks
    speed = 2 * self.dmg / 200
    for _ in range(8):
        _barrel_chunk(game, self, "models/objects/debris2/tris.md2", speed, org)
    vectors.vector_copy(save, self.s.origin)
    if self.groundentity:
        gibs.become_explosion2(game, self)
    else:
        gibs.become_explosion1(game, self)


def barrel_delay(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                 point: Any) -> None:
    if not self or not attacker:
        return
    self.takedamage = DAMAGE_NO
    self.nextthink = game.level.time + 2 * FRAMETIME
    self.think = barrel_explode
    self.activator = attacker


def spawn_misc_explobox(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        utils.free_edict(game, self)
        return
    for model in ("debris1", "debris2", "debris3"):
        game.gi.modelindex(f"models/objects/{model}/tris.md2")
    self.solid = SOLID_BBOX
    self.movetype = MOVETYPE_STEP
    self.model = "models/objects/barrels/tris.md2"
    self.s.modelindex = game.gi.modelindex(self.model)
    vectors.vector_set(self.mins, -16, -16, 0)
    vectors.vector_set(self.maxs, 16, 16, 40)
    if not self.mass:
        self.mass = 400
    if not self.health:
        self.health = 10
    if not self.dmg:
        self.dmg = 150
    self.die = barrel_delay
    self.takedamage = DAMAGE_YES
    self.monsterinfo.aiflags = AI_NOSTEP
    self.touch = barrel_touch
    self.think = common.drop_to_floor
    self.nextthink = game.level.time + 2 * FRAMETIME
    game.gi.linkentity(self)


def misc_blackhole_use(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if ent:
        utils.free_edict(game, ent)


def misc_blackhole_think(game: "Game", self: Edict) -> None:
    if self:
        _loop_frames(game, self, BLACKHOLE_FRAMES)


def misc_blackhole_transparent(game: "Game", ent: Edict) -> None:
    ent.s.renderfx = RF_TRANSLUCENT | RF_NOSHADOW
    ent.prethink = None
    game.gi.linkentity(ent)


def spawn_misc_blackhole(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    _prop(game, ent, (-64, -64, 0), (64, 64, 8), "models/objects/black/tris.md2", SOLID_NOT)
    ent.s.renderfx = RF_TRANSLUCENT
    ent.use = misc_blackhole_use
    ent.think = misc_blackhole_think
    ent.prethink = misc_blackhole_transparent
    ent.nextthink = game.level.time + 2 * FRAMETIME
    game.gi.linkentity(ent)


def misc_eastertank_think(game: "Game", self: Edict) -> None:
    if self:
        _loop_frames(game, self, EASTERTANK_FRAMES)


def _easter(game: "Game", ent: Edict, mins: tuple[int, int, int], model: str, frames: tuple[int,
                                                                                          int],
            think: Any) -> None:
    _prop(game, ent, mins, (32, 32, 32), model)
    ent.s.frame = frames[1]
    ent.think = think
    ent.nextthink = game.level.time + 2 * FRAMETIME
    game.gi.linkentity(ent)


def spawn_misc_eastertank(game: "Game", ent: Edict) -> None:
    if ent:
        _easter(game, ent, (-32, -32, -16), "models/monsters/tank/tris.md2", EASTERTANK_FRAMES,
                misc_eastertank_think)


def misc_easterchick_think(game: "Game", self: Edict) -> None:
    if self:
        _loop_frames(game, self, EASTERCHICK_FRAMES)


def spawn_misc_easterchick(game: "Game", ent: Edict) -> None:
    if ent:
        _easter(game, ent, (-32, -32, 0), "models/monsters/bitch/tris.md2", EASTERCHICK_FRAMES,
                misc_easterchick_think)


def misc_easterchick2_think(game: "Game", self: Edict) -> None:
    if self:
        _loop_frames(game, self, EASTERCHICK2_FRAMES)


def spawn_misc_easterchick2(game: "Game", ent: Edict) -> None:
    if ent:
        _easter(game, ent, (-32, -32, 0), "models/monsters/bitch/tris.md2", EASTERCHICK2_FRAMES,
                misc_easterchick2_think)


def commander_body_think(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.frame + 1 < 24:
        self.s.frame += 1
        self.nextthink = game.level.time + FRAMETIME
    else:
        self.nextthink = 0
    if self.s.frame == 22:
        game.gi.sound(self, CHAN_BODY, game.gi.soundindex("tank/thud.wav"), 1,
                      ATTN_NORM, 0)


def commander_body_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    self.think = commander_body_think
    self.nextthink = game.level.time + FRAMETIME
    game.gi.sound(self, CHAN_BODY, game.gi.soundindex("tank/pain.wav"), 1,
                  ATTN_NORM, 0)


def commander_body_drop(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_TOSS
    self.s.origin[2] += 2


def commander_body_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                       point: Any) -> None:
    """With g_commanderbody_nogod, Yamagi's: it can be gibbed."""
    if not self or self.health > self.gib_health:
        return
    game.gi.sound(self, CHAN_BODY, game.gi.soundindex("tank/pain.wav"), 1,
                  ATTN_NORM, 0)
    gibs.throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
    for _ in range(4):
        gibs.throw_gib(game, self, "models/objects/gibs/sm_metal/tris.md2", damage,
                       GIB_METALLIC)
    gibs.throw_gib(game, self, "models/objects/gibs/chest/tris.md2", damage, GIB_ORGANIC)
    gibs.throw_head(game, self, "models/objects/gibs/gear/tris.md2", damage, GIB_METALLIC)
    self.deadflag = DEAD_DEAD


def spawn_monster_commander_body(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_NONE
    self.solid = SOLID_BBOX
    self.model = "models/monsters/commandr/tris.md2"
    self.s.modelindex = game.gi.modelindex(self.model)
    vectors.vector_set(self.mins, -32, -32, 0)
    vectors.vector_set(self.maxs, 32, 32, 48)
    self.use = commander_body_use
    self.takedamage = DAMAGE_YES
    self.s.renderfx |= RF_FRAMELERP
    if game.g_commanderbody_nogod.value:
        self.deadflag = DEAD_DEAD
        self.svflags |= SVF_MONSTER | SVF_DEADMONSTER
        self.die = commander_body_die
    else:
        self.flags = FL_GODMODE
    game.gi.linkentity(self)
    game.gi.soundindex("tank/thud.wav")
    game.gi.soundindex("tank/pain.wav")
    self.think = commander_body_drop
    self.nextthink = game.level.time + 5 * FRAMETIME


def misc_banner_think(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.s.frame = (ent.s.frame + 1) % 16
    ent.nextthink = game.level.time + FRAMETIME


def spawn_misc_banner(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.movetype = MOVETYPE_NONE
    ent.solid = SOLID_NOT
    ent.s.modelindex = game.gi.modelindex("models/objects/banner/tris.md2")
    ent.s.frame = game.random.randk() % 16
    game.gi.linkentity(ent)
    ent.think = misc_banner_think
    ent.nextthink = game.level.time + FRAMETIME


def misc_deadsoldier_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                         point: Any) -> None:
    if not self or self.health > -80:
        return
    game.gi.sound(self, CHAN_BODY, game.gi.soundindex("misc/udeath.wav"), 1,
                  ATTN_NORM, 0)
    for _ in range(4):
        gibs.throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
    gibs.throw_head(game, self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)


def spawn_misc_deadsoldier(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if game.deathmatch.value:
        utils.free_edict(game, ent)
        return
    ent.movetype = MOVETYPE_NONE
    ent.solid = SOLID_BBOX
    ent.s.modelindex = game.gi.modelindex("models/deadbods/dude/tris.md2")
    ent.s.frame = next((frame for flag, frame in DEADSOLDIER_FRAMES if ent.spawnflags & flag),
                       0)
    vectors.vector_set(ent.mins, -16, -16, 0)
    vectors.vector_set(ent.maxs, 16, 16, 16)
    ent.deadflag = DEAD_DEAD
    ent.takedamage = DAMAGE_YES
    ent.svflags |= SVF_MONSTER | SVF_DEADMONSTER
    ent.die = misc_deadsoldier_die
    ent.monsterinfo.aiflags |= AI_GOOD_GUY
    game.gi.linkentity(ent)


def _trains() -> Any:

    return trains


def _flyby_use(game: "Game", self: Edict, other: Edict, activator: Edict) -> None:
    trains = _trains()
    self.svflags &= ~SVF_NOCLIENT
    self.use = trains.train_use
    trains.train_use(game, self, other, activator)


def misc_viper_use(game: "Game", self: Edict, other: Edict, activator: Edict) -> None:
    if self and other and activator:
        _flyby_use(game, self, other, activator)


def _flyby(game: "Game", ent: Edict, model: str, use: Any) -> None:
    if not ent.speed:
        ent.speed = 300
    ent.movetype = MOVETYPE_PUSH
    ent.solid = SOLID_NOT
    ent.s.modelindex = game.gi.modelindex(model)
    vectors.vector_set(ent.mins, -16, -16, 0)
    vectors.vector_set(ent.maxs, 16, 16, 32)
    ent.think = _trains().func_train_find
    ent.nextthink = game.level.time + FRAMETIME
    ent.use = use
    ent.svflags |= SVF_NOCLIENT
    ent.moveinfo.accel = ent.moveinfo.decel = ent.moveinfo.speed = ent.speed
    game.gi.linkentity(ent)


def spawn_misc_viper(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if not ent.target:
        game.gi.dprintf("misc_viper without a target at %s\n", utils.vtos(ent.absmin))
        utils.free_edict(game, ent)
        return
    _flyby(game, ent, "models/ships/viper/tris.md2", misc_viper_use)


def spawn_misc_bigviper(game: "Game", ent: Edict) -> None:
    """The big viper of Paul's intro, standing still."""
    _prop(game, ent, (-176, -120, -24), (176, 120, 72), "models/ships/bigviper/tris.md2")
    game.gi.linkentity(ent)


def misc_viper_bomb_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                          surf: CollisionSurface | None) -> None:
    if not self:
        return
    utils.use_targets(game, self, self.activator)
    self.s.origin[2] = self.absmin[2] + 1
    combat.deal_radius_damage(game, self, self, self.dmg, None, self.dmg + 40, MOD_BOMB)
    gibs.become_explosion2(game, self)


def misc_viper_bomb_prethink(game: "Game", self: Edict) -> None:
    """A falling bomb noses down and spins."""
    if not self:
        return
    v = [0, 0, 0]
    self.groundentity = None
    diff = self.timestamp - game.level.time
    if diff < -1.0:
        diff = -1.0
    vectors.vector_scale(self.moveinfo.dir, 1.0 + diff, v)
    v[2] = diff
    roll = self.s.angles[2]
    self.s.angles[:] = utils.vector_to_angles(v)
    self.s.angles[2] = roll + 10


def misc_viper_bomb_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self or not activator:
        return
    self.solid = SOLID_BBOX
    self.svflags &= ~SVF_NOCLIENT
    self.s.effects |= EF_ROCKET
    self.use = None
    self.movetype = MOVETYPE_TOSS
    self.prethink = misc_viper_bomb_prethink
    self.touch = misc_viper_bomb_touch
    self.activator = activator
    # it falls along the viper's way, at its speed
    viper = utils.find(game, None, "classname", "misc_viper")
    vectors.vector_scale(viper.moveinfo.dir, viper.moveinfo.speed, self.velocity)
    self.timestamp = game.level.time
    vectors.vector_copy(viper.moveinfo.dir, self.moveinfo.dir)


def spawn_misc_viper_bomb(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_NONE
    self.solid = SOLID_NOT
    vectors.vector_set(self.mins, -8, -8, -8)
    vectors.vector_set(self.maxs, 8, 8, 8)
    self.s.modelindex = game.gi.modelindex("models/objects/bomb/tris.md2")
    if not self.dmg:
        self.dmg = 1000
    self.use = misc_viper_bomb_use
    self.svflags |= SVF_NOCLIENT
    game.gi.linkentity(self)


def misc_strogg_ship_use(game: "Game", self: Edict, other: Edict, activator: Edict) -> None:
    if self and activator:
        _flyby_use(game, self, other, activator)


def spawn_misc_strogg_ship(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if not ent.target:
        game.gi.dprintf("%s without a target at %s\n", ent.classname, utils.vtos(ent.absmin))
        utils.free_edict(game, ent)
        return
    _flyby(game, ent, "models/ships/strogg1/tris.md2", misc_strogg_ship_use)


def misc_satellite_dish_think(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.s.frame += 1
    if self.s.frame < 38:
        self.nextthink = game.level.time + FRAMETIME


def misc_satellite_dish_use(game: "Game", self: Edict, other: Edict,
                            activator: Edict | None) -> None:
    if not self:
        return
    self.s.frame = 0
    self.think = misc_satellite_dish_think
    self.nextthink = game.level.time + FRAMETIME


def spawn_misc_satellite_dish(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    _prop(game, ent, (-64, -64, 0), (64, 64, 128), "models/objects/satellite/tris.md2")
    ent.use = misc_satellite_dish_use
    game.gi.linkentity(ent)


def _mine_light(game: "Game", ent: Edict, model: str) -> None:
    ent.movetype = MOVETYPE_NONE
    ent.solid = SOLID_BBOX
    ent.s.modelindex = game.gi.modelindex(model)
    game.gi.linkentity(ent)


def spawn_light_mine1(game: "Game", ent: Edict) -> None:
    if ent:
        _mine_light(game, ent, "models/objects/minelite/light1/tris.md2")


def spawn_light_mine2(game: "Game", ent: Edict) -> None:
    if ent:
        _mine_light(game, ent, "models/objects/minelite/light2/tris.md2")


def _misc_gib(game: "Game", ent: Edict, model: str) -> None:
    game.gi.setmodel(ent, model)
    ent.solid = SOLID_BBOX
    ent.s.effects |= EF_GIB
    ent.takedamage = DAMAGE_YES
    ent.die = gibs.gib_die
    ent.movetype = MOVETYPE_TOSS
    ent.svflags |= SVF_MONSTER
    ent.deadflag = DEAD_DEAD
    gibs.random_avelocity(game, ent, 200)
    ent.think = utils.free_edict
    ent.nextthink = game.level.time + 30
    game.gi.linkentity(ent)


def spawn_misc_gib_arm(game: "Game", ent: Edict) -> None:
    if ent:
        _misc_gib(game, ent, "models/objects/gibs/arm/tris.md2")


def spawn_misc_gib_leg(game: "Game", ent: Edict) -> None:
    if ent:
        _misc_gib(game, ent, "models/objects/gibs/leg/tris.md2")


def spawn_misc_gib_head(game: "Game", ent: Edict) -> None:
    if ent:
        _misc_gib(game, ent, "models/objects/gibs/head/tris.md2")
