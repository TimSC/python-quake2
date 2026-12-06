"""The items (Yamagi's g_items.c): the item table, picking items up, using and
dropping them, and spawning them in the map.

An item's index in the table is the index in the players' inventories, the
item configstrings and the save games, so the table's order is fixed.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import commands, local, utils
from quake2.game.edict import SOLID_BBOX, SOLID_NOT, SOLID_TRIGGER, SVF_NOCLIENT
from quake2.game.player import weapon as p_weapon
from quake2.shared import vectors
from quake2.shared.contents import CONTENTS_SOLID, MASK_SOLID
from quake2.shared.effects import EF_GIB, EF_ROTATE, RF_GLOW, EntityEvent
from quake2.shared.game_api import (
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_ITEM,
    DF_INFINITE_AMMO,
    DF_INSTANT_ITEMS,
    DF_NO_ARMOR,
    DF_NO_HEALTH,
    DF_NO_ITEMS,
    PRINT_HIGH,
    STAT_PICKUP_ICON,
    STAT_PICKUP_STRING,
    STAT_SELECTED_ITEM,
)
from quake2.shared.limits import CS_ITEMS, MAX_QPATH

if TYPE_CHECKING:
    from quake2.game.main import Game

# a health item's style
HEALTH_IGNORE_MAX = 1  # health above the maximum (the stimpack, the megahealth)
HEALTH_TIMED = 2  # the megahealth: the extra wears off, and the item respawns after

POWERUP_FRAMES = 300  # 30 seconds
QUAD_SOUND = "items/damage.wav"


@dataclass(slots=True)
class ArmorInfo:
    base_count: int
    max_count: int
    normal_protection: float
    energy_protection: float
    armor: int


JACKET_ARMOR = ArmorInfo(25, 50, 0.30, 0.00, local.ARMOR_JACKET)
COMBAT_ARMOR = ArmorInfo(50, 100, 0.60, 0.30, local.ARMOR_COMBAT)
BODY_ARMOR = ArmorInfo(100, 200, 0.80, 0.60, local.ARMOR_BODY)

# the callbacks: an item's pickup returns whether it was taken
Pickup = Callable[["Game", Any, Any], bool]
Use = Callable[["Game", Any, "Item"], None]


@dataclass(slots=True, eq=False)
class Item:
    """An item. Compared by identity: the inventories find an item by its place
    in the table."""

    classname: str | None = None
    pickup: Pickup | None = None
    use: Use | None = None
    drop: Use | None = None
    weaponthink: Callable[["Game", Any], None] | None = None
    pickup_sound: str | None = None
    world_model: str | None = None
    world_model_flags: int = 0
    view_model: str | None = None
    icon: str | None = None
    pickup_name: str | None = None
    count_width: int = 0
    quantity: int = 0
    ammo: str | None = None
    flags: int = 0
    weapmodel: int = 0
    info: ArmorInfo | None = None
    tag: int = 0
    precaches: str = ""


class ItemList:
    """The game's copy of the item table (a game can change its items: coop
    takes away dropping the ones that stay), and the indexes looked up once a
    level."""

    def __init__(self) -> None:
        self.items: list[Item] = []
        self._by_name: dict[str, Item] = {}
        self._by_classname: dict[str, Item] = {}
        self.jacket_armor = 0
        self.combat_armor = 0
        self.body_armor = 0
        self.power_screen = 0
        self.power_shield = 0
        # a dropped quad's time left, for the quad's use as it's picked up
        self.quad_drop_timeout = 0
        self.reset()

    def reset(self) -> None:
        """Copies the table, at the game's start."""
        self.items = [copy.copy(item) for item in ITEMS]
        self._by_name, self._by_classname = {}, {}
        for item in self.items:
            if item.pickup_name:
                self._by_name.setdefault(item.pickup_name.lower(), item)
            if item.classname:
                self._by_classname.setdefault(item.classname.lower(), item)

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, index: int) -> Item:
        return self.items[index]

    def __iter__(self) -> Iterator[Item]:
        return iter(self.items)

    def index(self, item: Item) -> int:
        return self.items.index(item)

    def find(self, pickup_name: str | None) -> Item | None:
        """The item by its pickup name, in any case."""
        return None if pickup_name is None else self._by_name.get(pickup_name.lower())

    def find_by_classname(self, classname: str | None) -> Item | None:
        return None if classname is None else self._by_classname.get(classname.lower())


def get_item_by_index(game: "Game", index: int) -> Item | None:
    if index <= 0 or index >= len(game.items):
        return None
    return game.items[index]


def find_item(game: "Game", pickup_name: str | None) -> Item | None:
    return game.items.find(pickup_name)


def find_item_by_classname(game: "Game", classname: str | None) -> Item | None:
    return game.items.find_by_classname(classname)


def weapon_ammo_index(game: "Game", weapon: Item | None) -> int:
    """The inventory index of a weapon's ammo, 0 for none."""
    if weapon and weapon.ammo:
        ammo = find_item(game, weapon.ammo)
        if ammo:
            return local.item_index(game, ammo)
    return 0


def _deathmatch(game: "Game") -> bool:
    return bool(game.deathmatch.value)


def _inventory(ent: Any) -> list[int]:
    return ent.client.pers.inventory


def do_respawn(game: "Game", ent: Any) -> None:
    """Brings a taken item back; of a team of items, one at random."""
    if not ent:
        return
    if ent.team:
        team = []
        member = ent.teammaster
        while member:
            team.append(member)
            member = member.chain
        ent = team[game.random.randk() % len(team)]
    ent.svflags &= ~SVF_NOCLIENT
    ent.solid = SOLID_TRIGGER
    game.gi.linkentity(ent)
    ent.s.event = EntityEvent.ITEM_RESPAWN  # the respawn effect


def set_respawn(game: "Game", ent: Any, delay: float) -> None:
    """Hides a taken item until it respawns, in deathmatch."""
    if not ent:
        return
    ent.flags |= local.FL_RESPAWN
    ent.svflags |= SVF_NOCLIENT
    ent.solid = SOLID_NOT
    ent.nextthink = game.level.time + delay
    ent.think = do_respawn
    game.gi.linkentity(ent)


def _respawn_unless_dropped(game: "Game", ent: Any, delay: float) -> None:
    if not (ent.spawnflags & local.DROPPED_ITEM) and _deathmatch(game):
        set_respawn(game, ent, delay)


# the pickups


def pickup_powerup(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    index = local.item_index(game, ent.item)
    quantity = _inventory(other)[index]
    skill = game.skill.value
    # how many a player may carry: any on easy, two on medium, one on hard
    if (skill == local.SKILL_MEDIUM and quantity >= 2) or (
            skill >= local.SKILL_HARD and quantity >= 1):
        return False
    if game.coop.value and ent.item.flags & local.IT_STAY_COOP and quantity > 0:
        return False
    _inventory(other)[index] += 1
    _respawn_unless_dropped(game, ent, ent.item.quantity)
    return True


def pickup_adrenaline(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    if not _deathmatch(game):
        other.max_health += 1
    if other.health < other.max_health:
        other.health = other.max_health
    _respawn_unless_dropped(game, ent, ent.item.quantity)
    return True


def pickup_ancient_head(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    other.max_health += 2
    _respawn_unless_dropped(game, ent, ent.item.quantity)
    return True


# the most of each ammo a player carries with a bandolier and a pack, and the
# ammo each comes with: its pickup name, the maximum's field, and the maxima
BANDOLIER = (("Bullets", "max_bullets", 250), ("Shells", "max_shells", 150),
             ("Cells", "max_cells", 250), ("Slugs", "max_slugs", 75))
BANDOLIER_AMMO = ("Bullets", "Shells")
PACK = (("Bullets", "max_bullets", 300), ("Shells", "max_shells", 200),
        ("Rockets", "max_rockets", 100), ("Grenades", "max_grenades", 100),
        ("Cells", "max_cells", 300), ("Slugs", "max_slugs", 100))
PACK_AMMO = ("Bullets", "Shells", "Cells", "Grenades", "Rockets", "Slugs")
# an ammo's tag to its maximum's field
AMMO_MAXIMUMS = {
    local.Ammo.BULLETS: "max_bullets",
    local.Ammo.SHELLS: "max_shells",
    local.Ammo.ROCKETS: "max_rockets",
    local.Ammo.GRENADES: "max_grenades",
    local.Ammo.CELLS: "max_cells",
    local.Ammo.SLUGS: "max_slugs",
}
MAXIMUM_FIELDS = {name: field for name, field, _ in PACK}


def _raise_ammo_limits(game: "Game", ent: Any, other: Any, limits: tuple,
                       ammo: tuple[str, ...]) -> bool:
    pers = other.client.pers
    for _, field, limit in limits:
        if getattr(pers, field) < limit:
            setattr(pers, field, limit)
    for name in ammo:
        item = find_item(game, name)
        if item:
            index = local.item_index(game, item)
            pers.inventory[index] = min(pers.inventory[index] + item.quantity,
                                        getattr(pers, MAXIMUM_FIELDS[name]))
    _respawn_unless_dropped(game, ent, ent.item.quantity)
    return True


def pickup_bandolier(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    return _raise_ammo_limits(game, ent, other, BANDOLIER, BANDOLIER_AMMO)


def pickup_pack(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    return _raise_ammo_limits(game, ent, other, PACK, PACK_AMMO)


def pickup_key(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    inventory, index = _inventory(other), local.item_index(game, ent.item)
    if game.coop.value:
        # in coop each player takes one of each key, and each power cube once
        if ent.classname == "key_power_cube":
            cube = (ent.spawnflags & 0x0000FF00) >> 8
            if other.client.pers.power_cubes & cube:
                return False
            inventory[index] += 1
            other.client.pers.power_cubes |= cube
        else:
            if inventory[index]:
                return False
            inventory[index] = 1
        return True
    inventory[index] += 1
    return True


def add_ammo(game: "Game", ent: Any, item: Item | None, count: int) -> bool:
    """Adds ammo up to the player's maximum; False if they were full."""
    if not ent or not item or not ent.client:
        return False
    field = AMMO_MAXIMUMS.get(item.tag)
    if field is None:
        return False
    maximum = getattr(ent.client.pers, field)
    inventory, index = _inventory(ent), local.item_index(game, item)
    if inventory[index] == maximum:
        return False
    inventory[index] = min(inventory[index] + count, maximum)
    return True


def pickup_ammo(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    weapon = ent.item.flags & local.IT_WEAPON  # the hand grenades
    if weapon and int(game.dmflags.value) & DF_INFINITE_AMMO:
        count = 1000
    elif ent.count:
        count = ent.count
    else:
        count = ent.item.quantity
    old_count = _inventory(other)[local.item_index(game, ent.item)]
    if not add_ammo(game, other, ent.item, count):
        return False
    if weapon and not old_count:
        pers = other.client.pers
        blaster = find_item(game, "blaster")
        if pers.weapon != ent.item and (not _deathmatch(game) or pers.weapon == blaster):
            other.client.newweapon = ent.item
    dropped = ent.spawnflags & (local.DROPPED_ITEM | local.DROPPED_PLAYER_ITEM)
    if not dropped and _deathmatch(game):
        set_respawn(game, ent, 30)
    return True


def pickup_health(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    capped = not ent.style & HEALTH_IGNORE_MAX
    if capped and other.health >= other.max_health:
        return False
    other.health += ent.count
    if capped and other.health > other.max_health:
        other.health = other.max_health
    if ent.style & HEALTH_TIMED:
        # the megahealth stays hidden while it wears off (mega_health_think)
        ent.think = mega_health_think
        ent.nextthink = game.level.time + 5
        ent.owner = other
        ent.flags |= local.FL_RESPAWN
        ent.svflags |= SVF_NOCLIENT
        ent.solid = SOLID_NOT
    else:
        _respawn_unless_dropped(game, ent, 30)
    return True


def mega_health_think(game: "Game", self: Any) -> None:
    """Takes a point of the megahealth's extra health a second, then respawns
    the item (in deathmatch)."""
    if not self:
        return
    if self.owner.health > self.owner.max_health:
        self.nextthink = game.level.time + 1
        self.owner.health -= 1
        return
    if not (self.spawnflags & local.DROPPED_ITEM) and _deathmatch(game):
        set_respawn(game, self, 20)
    else:
        utils.free_edict(game, self)


def armor_index(game: "Game", ent: Any) -> int:
    """The inventory index of the armor the player wears, 0 for none."""
    if not ent or not ent.client:
        return 0
    inventory = _inventory(ent)
    for index in (game.items.jacket_armor, game.items.combat_armor, game.items.body_armor):
        if inventory[index] > 0:
            return index
    return 0


def _armor_info(game: "Game", index: int) -> ArmorInfo:
    if index == game.items.jacket_armor:
        return JACKET_ARMOR
    if index == game.items.combat_armor:
        return COMBAT_ARMOR
    return BODY_ARMOR


def pickup_armor(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    inventory = _inventory(other)
    new_info = ent.item.info
    old_index = armor_index(game, other)
    if ent.item.tag == local.ARMOR_SHARD:
        # a shard adds to the armor worn (to jacket armor if none)
        if not old_index:
            inventory[game.items.jacket_armor] = 2
        else:
            inventory[old_index] += 2
    elif not old_index:
        inventory[local.item_index(game, ent.item)] = new_info.base_count
    else:
        # the better armor is kept, with what the other is worth in it
        old_info = _armor_info(game, old_index)
        if new_info.normal_protection > old_info.normal_protection:
            salvage = old_info.normal_protection / new_info.normal_protection
            new_count = min(new_info.base_count + salvage * inventory[old_index],
                            new_info.max_count)
            inventory[old_index] = 0
            inventory[local.item_index(game, ent.item)] = new_count
        else:
            salvage = new_info.normal_protection / old_info.normal_protection
            new_count = min(inventory[old_index] + salvage * new_info.base_count,
                            old_info.max_count)
            if inventory[old_index] >= new_count:
                return False  # already full
            inventory[old_index] = new_count
    _respawn_unless_dropped(game, ent, 20)
    return True


def power_armor_type(game: "Game", ent: Any) -> int:
    """The power armor switched on: the shield before the screen."""
    if not ent or not ent.client or not (ent.flags & local.FL_POWER_ARMOR):
        return local.POWER_ARMOR_NONE
    if _inventory(ent)[game.items.power_shield] > 0:
        return local.POWER_ARMOR_SHIELD
    if _inventory(ent)[game.items.power_screen] > 0:
        return local.POWER_ARMOR_SCREEN
    return local.POWER_ARMOR_NONE


def pickup_power_armor(game: "Game", ent: Any, other: Any) -> bool:
    if not ent or not other:
        return False
    index = local.item_index(game, ent.item)
    quantity = _inventory(other)[index]
    _inventory(other)[index] += 1
    if _deathmatch(game):
        if not (ent.spawnflags & local.DROPPED_ITEM):
            set_respawn(game, ent, ent.item.quantity)
        if not quantity:  # switched on, in deathmatch, if it's the first
            ent.item.use(game, other, ent.item)
    return True


# the uses


def _use_up(game: "Game", ent: Any, item: Item) -> None:
    _inventory(ent)[local.item_index(game, item)] -= 1
    commands.validate_selected_item(game, ent.client)


def _extend(game: "Game", client: Any, timer: str, frames: int) -> None:
    """Adds to a powerup's time left, or starts it."""
    framenum = game.level.framenum
    current = getattr(client, timer)
    setattr(client, timer, current + frames if current > framenum else framenum + frames)


def use_quad(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item or not ent.client:
        return
    _use_up(game, ent, item)
    # a dropped quad keeps the time it had left
    timeout, game.items.quad_drop_timeout = game.items.quad_drop_timeout or POWERUP_FRAMES, 0
    _extend(game, ent.client, "quad_framenum", timeout)
    game.gi.sound(ent, CHAN_ITEM, game.gi.soundindex(QUAD_SOUND), 1,
                  ATTN_NORM, 0)


def use_breather(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item or not ent.client:
        return
    _use_up(game, ent, item)
    _extend(game, ent.client, "breather_framenum", POWERUP_FRAMES)


def use_envirosuit(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item or not ent.client:
        return
    _use_up(game, ent, item)
    _extend(game, ent.client, "enviro_framenum", POWERUP_FRAMES)


def use_invulnerability(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item:
        return
    _use_up(game, ent, item)
    _extend(game, ent.client, "invincible_framenum", POWERUP_FRAMES)
    game.gi.sound(ent, CHAN_ITEM, game.gi.soundindex("items/protect.wav"), 1,
                  ATTN_NORM, 0)


def use_silencer(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item:
        return
    _use_up(game, ent, item)
    ent.client.silencer_shots += 30


def use_power_armor(game: "Game", ent: Any, item: Item) -> None:
    """Switches the power armor on or off."""
    if not ent or not item:
        return
    gi = game.gi
    if ent.flags & local.FL_POWER_ARMOR:
        ent.flags &= ~local.FL_POWER_ARMOR
        gi.sound(ent, CHAN_AUTO, gi.soundindex("misc/power2.wav"), 1, ATTN_NORM, 0)
    else:
        if not _inventory(ent)[local.item_index(game, find_item(game, "cells"))]:
            gi.cprintf(ent, PRINT_HIGH, "No cells for power armor.\n")
            return
        ent.flags |= local.FL_POWER_ARMOR
        gi.sound(ent, CHAN_AUTO, gi.soundindex("misc/power1.wav"), 1, ATTN_NORM, 0)


# the drops


def drop_general(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item:
        return
    drop_item(game, ent, item)
    _use_up(game, ent, item)


def drop_ammo(game: "Game", ent: Any, item: Item) -> None:
    """Drops a box of the ammo, or what's left if less."""
    if not ent or not item:
        return
    inventory, index = _inventory(ent), local.item_index(game, item)
    dropped = drop_item(game, ent, item)
    dropped.count = min(inventory[index], item.quantity)
    weapon = ent.client.pers.weapon
    grenades = local.Ammo.GRENADES
    if (weapon and weapon.tag == grenades and item.tag == grenades
            and inventory[index] - dropped.count <= 0):
        game.gi.cprintf(ent, PRINT_HIGH, "Can't drop current weapon\n")
        utils.free_edict(game, dropped)
        return
    inventory[index] -= dropped.count
    commands.validate_selected_item(game, ent.client)


def drop_power_armor(game: "Game", ent: Any, item: Item) -> None:
    if not ent or not item:
        return
    if ent.flags & local.FL_POWER_ARMOR and _inventory(ent)[local.item_index(game, item)] == 1:
        use_power_armor(game, ent, item)  # off, with the last one
    drop_general(game, ent, item)


# touching, dropping and spawning items

HEALTH_SOUNDS = {2: "items/s_health.wav", 10: "items/n_health.wav", 25: "items/l_health.wav"}
MEGA_HEALTH_SOUND = "items/m_health.wav"


def _pickup_sound(ent: Any) -> str | None:
    if ent.item.pickup == pickup_health:
        return HEALTH_SOUNDS.get(ent.count, MEGA_HEALTH_SOUND)
    return ent.item.pickup_sound


def touch_item(game: "Game", ent: Any, other: Any, plane: Any, surf: Any) -> None:
    if not ent or not other or not other.client:
        return
    if other.health < 1 or not ent.item.pickup:
        return  # the dead can't pick up, and some items can't be
    gi, level, item = game.gi, game.level, ent.item
    taken = item.pickup(game, ent, other)
    if taken:
        client = other.client
        client.bonus_alpha = 0.25  # the flash
        client.ps.stats[STAT_PICKUP_ICON] = gi.imageindex(item.icon)
        client.ps.stats[STAT_PICKUP_STRING] = CS_ITEMS + local.item_index(game, item)
        client.pickup_msg_time = level.time + 3.0
        if item.use:
            client.pers.selected_item = client.ps.stats[STAT_SELECTED_ITEM] = (
                local.item_index(game, item))
        sound = _pickup_sound(ent)
        if sound:
            gi.sound(other, CHAN_ITEM, gi.soundindex(sound), 1, ATTN_NORM, 0)
        # used at once if it's so (after the pickup sound, so its sound wins):
        # with instant items, and a quad a player dropped
        if _deathmatch(game):
            dropped_quad = item.use == use_quad and ent.spawnflags & local.DROPPED_PLAYER_ITEM
            if (int(game.dmflags.value) & DF_INSTANT_ITEMS
                    and item.flags & local.IT_INSTANT_USE) or dropped_quad:
                if dropped_quad:
                    # the frames it had left; the C truncates
                    game.items.quad_drop_timeout = int(
                        (ent.nextthink - level.time) / local.FRAMETIME)
                if item.use:
                    item.use(game, other, item)
    if not (ent.spawnflags & local.ITEM_TARGETS_USED):
        utils.use_targets(game, ent, other)
        ent.spawnflags |= local.ITEM_TARGETS_USED
    if not taken:
        return
    # the items that stay in coop stay, unless dropped
    if not (game.coop.value and item.flags & local.IT_STAY_COOP) or (
            ent.spawnflags & (local.DROPPED_ITEM | local.DROPPED_PLAYER_ITEM)):
        if ent.flags & local.FL_RESPAWN:
            ent.flags &= ~local.FL_RESPAWN
        else:
            utils.free_edict(game, ent)


def drop_temp_touch(game: "Game", ent: Any, other: Any, plane: Any, surf: Any) -> None:
    """A dropped item's touch for its first second: not by who dropped it."""
    if not ent or not other or other == ent.owner:
        return
    touch_item(game, ent, other, plane, surf)


def drop_make_touchable(game: "Game", ent: Any) -> None:
    if not ent:
        return
    ent.touch = touch_item
    if _deathmatch(game):  # dropped items go after 30 seconds
        ent.nextthink = game.level.time + 29
        ent.think = utils.free_edict


def drop_item(game: "Game", ent: Any, item: Item | None) -> Any:
    """Tosses an item out in front of the player (or the monster)."""
    if not ent or not item:
        return None
    gi = game.gi
    dropped = utils.spawn(game)
    dropped.classname = item.classname
    dropped.item = item
    dropped.spawnflags = local.DROPPED_ITEM
    dropped.s.effects = item.world_model_flags
    dropped.s.renderfx = RF_GLOW
    if game.random.frandk() > 0.5:
        dropped.s.angles[1] += game.random.frandk() * 45
    else:
        dropped.s.angles[1] -= game.random.frandk() * 45
    dropped.mins[:] = (-16, -16, -16)
    dropped.maxs[:] = (16, 16, 16)
    gi.setmodel(dropped, item.world_model)
    dropped.solid = SOLID_TRIGGER
    dropped.movetype = local.MOVETYPE_TOSS
    dropped.touch = drop_temp_touch
    dropped.owner = ent
    forward = np.zeros(3, dtype=np.float32)
    right = np.zeros(3, dtype=np.float32)
    if ent.client:
        vectors.angle_vectors(ent.client.v_angle, forward, right, None)
        offset = np.array((24, 0, -16), dtype=np.float32)
        dropped.s.origin[:] = utils.project_source(ent.s.origin, offset, forward, right)
        trace = gi.trace(ent.s.origin, dropped.mins, dropped.maxs, dropped.s.origin, ent,
                         CONTENTS_SOLID)
        dropped.s.origin[:] = trace.endpos
    else:
        vectors.angle_vectors(ent.s.angles, forward, right, None)
        dropped.s.origin[:] = ent.s.origin
    dropped.velocity[:] = forward * np.float32(100)
    dropped.velocity[2] = 300
    dropped.think = drop_make_touchable
    dropped.nextthink = game.level.time + 1
    gi.linkentity(dropped)
    return dropped


def use_item(game: "Game", ent: Any, other: Any, activator: Any) -> None:
    """Shows an item spawned by a trigger (ITEM_TRIGGER_SPAWN)."""
    if not ent:
        return
    ent.svflags &= ~SVF_NOCLIENT
    ent.use = None
    if ent.spawnflags & local.ITEM_NO_TOUCH:
        ent.solid = SOLID_BBOX
        ent.touch = None
    else:
        ent.solid = SOLID_TRIGGER
        ent.touch = touch_item
    game.gi.linkentity(ent)


def droptofloor(game: "Game", ent: Any) -> None:
    """An item's first think: it drops onto the floor."""
    if not ent:
        return
    gi, level = game.gi, game.level
    ent.mins[:] = (-15, -15, -15)
    ent.maxs[:] = (15, 15, 15)
    gi.setmodel(ent, ent.model if ent.model else ent.item.world_model)
    ent.solid = SOLID_TRIGGER
    ent.movetype = local.MOVETYPE_TOSS
    ent.touch = touch_item
    dest = ent.s.origin + np.array((0, 0, -128), dtype=np.float32)
    trace = gi.trace(ent.s.origin, ent.mins, ent.maxs, dest, ent, MASK_SOLID)
    if trace.startsolid:
        gi.dprintf("%s: %s startsolid at %s\n", "droptofloor", ent.classname,
                   utils.vtos(ent.s.origin))
        utils.free_edict(game, ent)
        return
    ent.s.origin[:] = trace.endpos
    if ent.team:
        # a team of items shows one of them at a time, the first by the master
        ent.flags &= ~local.FL_TEAMSLAVE
        ent.chain = ent.teamchain
        ent.teamchain = None
        ent.svflags |= SVF_NOCLIENT
        ent.solid = SOLID_NOT
        if ent == ent.teammaster:
            ent.nextthink = level.time + local.FRAMETIME
            ent.think = do_respawn
    if ent.spawnflags & local.ITEM_NO_TOUCH:
        ent.solid = SOLID_BBOX
        ent.touch = None
        ent.s.effects &= ~EF_ROTATE
        ent.s.renderfx &= ~RF_GLOW
    if ent.spawnflags & local.ITEM_TRIGGER_SPAWN:
        ent.svflags |= SVF_NOCLIENT
        ent.solid = SOLID_NOT
        ent.use = use_item
    gi.linkentity(ent)


def _precache_names(precaches: str) -> list[str]:
    """The C's parse: names separated by single spaces, a trailing one ends it."""
    if not precaches:
        return []
    names = precaches.split(" ")
    if precaches.endswith(" "):
        names.pop()
    return names


def precache_item(game: "Game", item: Item | None) -> None:
    """Loads what an item shows and plays, and its ammo's."""
    if not item:
        return
    gi = game.gi
    if item.pickup_sound:
        gi.soundindex(item.pickup_sound)
    if item.world_model:
        gi.modelindex(item.world_model)
    if item.view_model:
        gi.modelindex(item.view_model)
    if item.icon:
        gi.imageindex(item.icon)
    if item.ammo:
        ammo = find_item(game, item.ammo)
        if ammo != item:
            precache_item(game, ammo)
    for name in _precache_names(item.precaches):
        if len(name) >= MAX_QPATH or len(name) < 5:
            gi.error("PrecacheItem: %s has bad precache string", item.classname)
            return
        if name.endswith(("md2", "sp2")):
            gi.modelindex(name)
        elif name.endswith("wav"):
            gi.soundindex(name)
        if name.endswith("pcx"):
            gi.imageindex(name)


def spawn_item(game: "Game", ent: Any, item: Item | None) -> None:
    """Sets up an item from the map; it drops to the floor two frames later."""
    if not ent or not item:
        return
    precache_item(game, item)
    if ent.spawnflags and ent.classname != "key_power_cube":
        ent.spawnflags = 0
        game.gi.dprintf("%s at %s has invalid spawnflags set\n", ent.classname,
                        utils.vtos(ent.s.origin))
    # deathmatch's flags take some away
    if _deathmatch(game):
        dmflags = int(game.dmflags.value)
        removed = (
            (dmflags & DF_NO_ARMOR and item.pickup in (pickup_armor, pickup_power_armor))
            or (dmflags & DF_NO_ITEMS and item.pickup == pickup_powerup)
            or (dmflags & DF_NO_HEALTH
                and item.pickup in (pickup_health, pickup_adrenaline, pickup_ancient_head))
            # as the C, exactly IT_AMMO: the hand grenades stay
            or (dmflags & DF_INFINITE_AMMO
                and (item.flags == local.IT_AMMO or ent.classname == "weapon_bfg")))
        if removed:
            utils.free_edict(game, ent)
            return
    if game.coop.value and not (ent.spawnflags & local.ITEM_NO_TOUCH) and (
            ent.classname == "key_power_cube"):
        # each power cube of the level gets its own bit, for the players' tally
        ent.spawnflags |= 1 << (8 + game.level.power_cubes)
        game.level.power_cubes += 1
    if game.coop.value and item.flags & local.IT_STAY_COOP:
        item.drop = None  # the items that stay in coop can't be dropped
    ent.item = item
    ent.nextthink = game.level.time + 2 * local.FRAMETIME  # after the other solids
    ent.think = droptofloor
    ent.s.effects = item.world_model_flags
    ent.s.renderfx = RF_GLOW
    if ent.model:
        game.gi.modelindex(ent.model)


def set_item_names(game: "Game") -> None:
    """Sends the items' names to the clients, and finds the armors (worldspawn)."""
    for index, item in enumerate(game.items):
        game.gi.configstring(CS_ITEMS + index, item.pickup_name)
    index_of = lambda name: local.item_index(game, find_item(game, name))  # noqa: E731
    game.items.jacket_armor = index_of("Jacket Armor")
    game.items.combat_armor = index_of("Combat Armor")
    game.items.body_armor = index_of("Body Armor")
    game.items.power_screen = index_of("Power Screen")
    game.items.power_shield = index_of("Power Shield")


# the health items' spawns: their model, health, style and sound
HEALTH_ITEMS = {
    "item_health": ("models/items/healing/medium/tris.md2", 10, 0),
    "item_health_small": ("models/items/healing/stimpack/tris.md2", 2, HEALTH_IGNORE_MAX),
    "item_health_large": ("models/items/healing/large/tris.md2", 25, 0),
    "item_health_mega": ("models/items/mega_h/tris.md2", 100,
                         HEALTH_IGNORE_MAX | HEALTH_TIMED),
}


def _spawn_health(game: "Game", self: Any, classname: str) -> None:
    if not self:
        return
    if _deathmatch(game) and int(game.dmflags.value) & DF_NO_HEALTH:
        utils.free_edict(game, self)
        return
    model, count, style = HEALTH_ITEMS[classname]
    self.model = model
    self.count = count
    spawn_item(game, self, find_item(game, "Health"))
    if style:
        self.style = style
    game.gi.soundindex(HEALTH_SOUNDS.get(count, MEGA_HEALTH_SOUND))


# the spawn functions keep their C names: the spawn table finds them by name


def spawn_item_health(game: "Game", self: Any) -> None:
    _spawn_health(game, self, "item_health")


def spawn_item_health_small(game: "Game", self: Any) -> None:
    _spawn_health(game, self, "item_health_small")


def spawn_item_health_large(game: "Game", self: Any) -> None:
    _spawn_health(game, self, "item_health_large")


def spawn_item_health_mega(game: "Game", self: Any) -> None:
    _spawn_health(game, self, "item_health_mega")


# the item table


def _armor(classname: str, sound: str, model: str, icon: str, name: str,
           info: ArmorInfo | None, tag: int) -> Item:
    return Item(classname, pickup_armor, pickup_sound=sound,
                world_model=f"models/items/armor/{model}/tris.md2",
                world_model_flags=EF_ROTATE, icon=icon, pickup_name=name, count_width=3,
                flags=local.IT_ARMOR, info=info, tag=tag)


def _power_armor(classname: str, model: str, icon: str, name: str, precaches: str) -> Item:
    return Item(classname, pickup_power_armor, use_power_armor, drop_power_armor,
                pickup_sound="misc/ar3_pkup.wav",
                world_model=f"models/items/armor/{model}/tris.md2",
                world_model_flags=EF_ROTATE, icon=icon, pickup_name=name, quantity=60,
                flags=local.IT_ARMOR, precaches=precaches)


def _weapon(classname: str, think: Callable[["Game", Any], None], model: str, view: str, icon: str,
            name: str, quantity: int, ammo: str, weapmodel: int, precaches: str) -> Item:
    return Item(classname, p_weapon.pickup_weapon, p_weapon.use_weapon, p_weapon.drop_weapon,
                think, "misc/w_pkup.wav", f"models/weapons/{model}/tris.md2", EF_ROTATE,
                f"models/weapons/{view}/tris.md2", icon, name, quantity=quantity, ammo=ammo,
                flags=local.IT_WEAPON | local.IT_STAY_COOP, weapmodel=weapmodel,
                precaches=precaches)


def _ammo(classname: str, model: str, icon: str, name: str, quantity: int, tag: int) -> Item:
    return Item(classname, pickup_ammo, drop=drop_ammo, pickup_sound="misc/am_pkup.wav",
                world_model=f"models/items/ammo/{model}/medium/tris.md2", icon=icon,
                pickup_name=name, count_width=3, quantity=quantity, flags=local.IT_AMMO, tag=tag)


def _powerup(classname: str, pickup: Pickup, use: Use | None, model: str, icon: str, name: str,
             quantity: int, flags: int, precaches: str = "") -> Item:
    return Item(classname, pickup, use, drop_general if use else None,
                pickup_sound="items/pkup.wav", world_model=f"models/items/{model}/tris.md2",
                world_model_flags=EF_ROTATE, icon=icon, pickup_name=name, count_width=2,
                quantity=quantity, flags=flags, precaches=precaches)


def _key(classname: str, model: str, icon: str, name: str,
         effects: int = EF_ROTATE) -> Item:
    return Item(classname, pickup_key, drop=drop_general, pickup_sound="items/pkup.wav",
                world_model=model, world_model_flags=effects, icon=icon, pickup_name=name,
                count_width=2, flags=local.IT_STAY_COOP | local.IT_KEY)


_INSTANT_POWERUP = local.IT_POWERUP | local.IT_INSTANT_USE
_AMMO = local.Ammo

ITEMS: tuple[Item, ...] = (
    Item(),  # index 0 is no item
    _armor("item_armor_body", "misc/ar1_pkup.wav", "body", "i_bodyarmor", "Body Armor",
           BODY_ARMOR, local.ARMOR_BODY),
    _armor("item_armor_combat", "misc/ar1_pkup.wav", "combat", "i_combatarmor", "Combat Armor",
           COMBAT_ARMOR, local.ARMOR_COMBAT),
    _armor("item_armor_jacket", "misc/ar1_pkup.wav", "jacket", "i_jacketarmor", "Jacket Armor",
           JACKET_ARMOR, local.ARMOR_JACKET),
    _armor("item_armor_shard", "misc/ar2_pkup.wav", "shard", "i_jacketarmor", "Armor Shard",
           None, local.ARMOR_SHARD),
    _power_armor("item_power_screen", "screen", "i_powerscreen", "Power Screen", ""),
    _power_armor("item_power_shield", "shield", "i_powershield", "Power Shield",
                 "misc/power2.wav misc/power1.wav"),
    # the blaster can't be picked up or dropped
    Item("weapon_blaster", None, p_weapon.use_weapon, None, p_weapon.weapon_blaster,
         "misc/w_pkup.wav", None, 0, "models/weapons/v_blast/tris.md2", "w_blaster", "Blaster",
         flags=local.IT_WEAPON | local.IT_STAY_COOP, weapmodel=local.WEAP_BLASTER,
         precaches="weapons/blastf1a.wav misc/lasfly.wav"),
    _weapon("weapon_shotgun", p_weapon.weapon_shotgun, "g_shotg", "v_shotg", "w_shotgun",
            "Shotgun", 1, "Shells", local.WEAP_SHOTGUN,
            "weapons/shotgf1b.wav weapons/shotgr1b.wav"),
    _weapon("weapon_supershotgun", p_weapon.weapon_supershotgun, "g_shotg2", "v_shotg2",
            "w_sshotgun", "Super Shotgun", 2, "Shells", local.WEAP_SUPERSHOTGUN,
            "weapons/sshotf1b.wav"),
    _weapon("weapon_machinegun", p_weapon.weapon_machinegun, "g_machn", "v_machn",
            "w_machinegun", "Machinegun", 1, "Bullets", local.WEAP_MACHINEGUN,
            "weapons/machgf1b.wav weapons/machgf2b.wav weapons/machgf3b.wav "
            "weapons/machgf4b.wav weapons/machgf5b.wav"),
    # the stray ` is the C's: that sound isn't precached
    _weapon("weapon_chaingun", p_weapon.weapon_chaingun, "g_chain", "v_chain", "w_chaingun",
            "Chaingun", 1, "Bullets", local.WEAP_CHAINGUN,
            "weapons/chngnu1a.wav weapons/chngnl1a.wav weapons/machgf3b.wav` "
            "weapons/chngnd1a.wav"),
    # the hand grenades are ammo and a weapon
    Item("ammo_grenades", pickup_ammo, p_weapon.use_weapon, drop_ammo, p_weapon.weapon_grenade,
         "misc/am_pkup.wav", "models/items/ammo/grenades/medium/tris.md2", 0,
         "models/weapons/v_handgr/tris.md2", "a_grenades", "Grenades", 3, 5, "grenades",
         local.IT_AMMO | local.IT_WEAPON, local.WEAP_GRENADES, None,
         _AMMO.GRENADES,
         "weapons/hgrent1a.wav weapons/hgrena1b.wav weapons/hgrenc1b.wav "
         "weapons/hgrenb1a.wav weapons/hgrenb2a.wav "),
    _weapon("weapon_grenadelauncher", p_weapon.weapon_grenadelauncher, "g_launch", "v_launch",
            "w_glauncher", "Grenade Launcher", 1, "Grenades", local.WEAP_GRENADELAUNCHER,
            "models/objects/grenade/tris.md2 weapons/grenlf1a.wav weapons/grenlr1b.wav "
            "weapons/grenlb1b.wav"),
    _weapon("weapon_rocketlauncher", p_weapon.weapon_rocketlauncher, "g_rocket", "v_rocket",
            "w_rlauncher", "Rocket Launcher", 1, "Rockets", local.WEAP_ROCKETLAUNCHER,
            "models/objects/rocket/tris.md2 weapons/rockfly.wav weapons/rocklf1a.wav "
            "weapons/rocklr1b.wav models/objects/debris2/tris.md2"),
    _weapon("weapon_hyperblaster", p_weapon.weapon_hyperblaster, "g_hyperb", "v_hyperb",
            "w_hyperblaster", "HyperBlaster", 1, "Cells", local.WEAP_HYPERBLASTER,
            "weapons/hyprbu1a.wav weapons/hyprbl1a.wav weapons/hyprbf1a.wav "
            "weapons/hyprbd1a.wav misc/lasfly.wav"),
    _weapon("weapon_railgun", p_weapon.weapon_railgun, "g_rail", "v_rail", "w_railgun",
            "Railgun", 1, "Slugs", local.WEAP_RAILGUN, "weapons/rg_hum.wav"),
    _weapon("weapon_bfg", p_weapon.weapon_bfg, "g_bfg", "v_bfg", "w_bfg", "BFG10K", 50, "Cells",
            local.WEAP_BFG,
            "sprites/s_bfg1.sp2 sprites/s_bfg2.sp2 sprites/s_bfg3.sp2 weapons/bfg__f1y.wav "
            "weapons/bfg__l1a.wav weapons/bfg__x1b.wav weapons/bfg_hum.wav"),
    _ammo("ammo_shells", "shells", "a_shells", "Shells", 10, _AMMO.SHELLS),
    _ammo("ammo_bullets", "bullets", "a_bullets", "Bullets", 50, _AMMO.BULLETS),
    _ammo("ammo_cells", "cells", "a_cells", "Cells", 50, _AMMO.CELLS),
    _ammo("ammo_rockets", "rockets", "a_rockets", "Rockets", 5, _AMMO.ROCKETS),
    _ammo("ammo_slugs", "slugs", "a_slugs", "Slugs", 10, _AMMO.SLUGS),
    _powerup("item_quad", pickup_powerup, use_quad, "quaddama", "p_quad", "Quad Damage", 60,
             _INSTANT_POWERUP, "items/damage.wav items/damage2.wav items/damage3.wav"),
    _powerup("item_invulnerability", pickup_powerup, use_invulnerability, "invulner",
             "p_invulnerability", "Invulnerability", 300, _INSTANT_POWERUP,
             "items/protect.wav items/protect2.wav items/protect4.wav"),
    _powerup("item_silencer", pickup_powerup, use_silencer, "silencer", "p_silencer",
             "Silencer", 60, _INSTANT_POWERUP),
    _powerup("item_breather", pickup_powerup, use_breather, "breather", "p_rebreather",
             "Rebreather", 60, local.IT_STAY_COOP | _INSTANT_POWERUP, "items/airout.wav"),
    _powerup("item_enviro", pickup_powerup, use_envirosuit, "enviro", "p_envirosuit",
             "Environment Suit", 60, local.IT_STAY_COOP | _INSTANT_POWERUP, "items/airout.wav"),
    _powerup("item_ancient_head", pickup_ancient_head, None, "c_head", "i_fixme",
             "Ancient Head", 60, 0),
    _powerup("item_adrenaline", pickup_adrenaline, None, "adrenal", "p_adrenaline",
             "Adrenaline", 60, 0),
    _powerup("item_bandolier", pickup_bandolier, None, "band", "p_bandolier", "Bandolier", 60,
             0),
    _powerup("item_pack", pickup_pack, None, "pack", "i_pack", "Ammo Pack", 180, 0),
    _key("key_data_cd", "models/items/keys/data_cd/tris.md2", "k_datacd", "Data CD"),
    _key("key_power_cube", "models/items/keys/power/tris.md2", "k_powercube", "Power Cube"),
    _key("key_pyramid", "models/items/keys/pyramid/tris.md2", "k_pyramid", "Pyramid Key"),
    _key("key_data_spinner", "models/items/keys/spinner/tris.md2", "k_dataspin",
         "Data Spinner"),
    _key("key_pass", "models/items/keys/pass/tris.md2", "k_security", "Security Pass"),
    _key("key_blue_key", "models/items/keys/key/tris.md2", "k_bluekey", "Blue Key"),
    _key("key_red_key", "models/items/keys/red_key/tris.md2", "k_redkey", "Red Key"),
    _key("key_commander_head", "models/monsters/commandr/head/tris.md2", "k_comhead",
         "Commander's Head", EF_GIB),
    _key("key_airstrike_target", "models/items/keys/target/tris.md2", "i_airstrike",
         "Airstrike Marker"),
    # the health items share one, with no class: their spawns set the model
    Item(None, pickup_health, pickup_sound="items/pkup.wav", icon="i_health",
         pickup_name="Health", count_width=3,
         precaches="items/s_health.wav items/n_health.wav items/l_health.wav "
                   "items/m_health.wav"),
)
