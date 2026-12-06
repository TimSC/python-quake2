"""The item table (from Yamagi's g_items.c).

An item's index here is its index in the players' inventories, the item
configstrings and the save games, so the order is fixed. The table is apart
from items.py because it names the weapons' functions, and the weapons use the
item functions.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from quake2.game.edict import Edict
from quake2.game.item_flags import (
    ARMOR_BODY,
    ARMOR_COMBAT,
    ARMOR_JACKET,
    ARMOR_SHARD,
    IT_AMMO,
    IT_ARMOR,
    IT_INSTANT_USE,
    IT_KEY,
    IT_POWERUP,
    IT_STAY_COOP,
    IT_WEAPON,
    WEAP_BFG,
    WEAP_BLASTER,
    WEAP_CHAINGUN,
    WEAP_GRENADELAUNCHER,
    WEAP_GRENADES,
    WEAP_HYPERBLASTER,
    WEAP_MACHINEGUN,
    WEAP_RAILGUN,
    WEAP_ROCKETLAUNCHER,
    WEAP_SHOTGUN,
    WEAP_SUPERSHOTGUN,
    Ammo,
)
from quake2.game.items import (
    BODY_ARMOR,
    COMBAT_ARMOR,
    JACKET_ARMOR,
    ArmorInfo,
    Item,
    Pickup,
    Use,
    drop_ammo,
    drop_general,
    drop_power_armor,
    pickup_adrenaline,
    pickup_ammo,
    pickup_ancient_head,
    pickup_armor,
    pickup_bandolier,
    pickup_health,
    pickup_key,
    pickup_pack,
    pickup_power_armor,
    pickup_powerup,
    use_breather,
    use_envirosuit,
    use_invulnerability,
    use_power_armor,
    use_quad,
    use_silencer,
)
from quake2.game.player import weapon as p_weapon
from quake2.shared.effects import EF_GIB, EF_ROTATE

if TYPE_CHECKING:
    from quake2.game.main import Game



def _armor(classname: str, sound: str, model: str, icon: str, name: str,
           info: ArmorInfo | None, tag: int) -> Item:
    return Item(classname, pickup_armor, pickup_sound=sound,
                world_model=f"models/items/armor/{model}/tris.md2",
                world_model_flags=EF_ROTATE, icon=icon, pickup_name=name, count_width=3,
                flags=IT_ARMOR, info=info, tag=tag)


def _power_armor(classname: str, model: str, icon: str, name: str, precaches: str) -> Item:
    return Item(classname, pickup_power_armor, use_power_armor, drop_power_armor,
                pickup_sound="misc/ar3_pkup.wav",
                world_model=f"models/items/armor/{model}/tris.md2",
                world_model_flags=EF_ROTATE, icon=icon, pickup_name=name, quantity=60,
                flags=IT_ARMOR, precaches=precaches)


def _weapon(classname: str, think: Callable[["Game", Edict], None], model: str, view: str,
            icon: str, name: str, quantity: int, ammo: str, weapmodel: int,
            precaches: str) -> Item:
    return Item(classname, p_weapon.pickup_weapon, p_weapon.use_weapon, p_weapon.drop_weapon,
                think, "misc/w_pkup.wav", f"models/weapons/{model}/tris.md2", EF_ROTATE,
                f"models/weapons/{view}/tris.md2", icon, name, quantity=quantity, ammo=ammo,
                flags=IT_WEAPON | IT_STAY_COOP, weapmodel=weapmodel,
                precaches=precaches)


def _ammo(classname: str, model: str, icon: str, name: str, quantity: int, tag: int) -> Item:
    return Item(classname, pickup_ammo, drop=drop_ammo, pickup_sound="misc/am_pkup.wav",
                world_model=f"models/items/ammo/{model}/medium/tris.md2", icon=icon,
                pickup_name=name, count_width=3, quantity=quantity, flags=IT_AMMO, tag=tag)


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
                count_width=2, flags=IT_STAY_COOP | IT_KEY)


_INSTANT_POWERUP = IT_POWERUP | IT_INSTANT_USE
_AMMO = Ammo

ITEMS: tuple[Item, ...] = (
    Item(),  # index 0 is no item
    _armor("item_armor_body", "misc/ar1_pkup.wav", "body", "i_bodyarmor", "Body Armor",
           BODY_ARMOR, ARMOR_BODY),
    _armor("item_armor_combat", "misc/ar1_pkup.wav", "combat", "i_combatarmor", "Combat Armor",
           COMBAT_ARMOR, ARMOR_COMBAT),
    _armor("item_armor_jacket", "misc/ar1_pkup.wav", "jacket", "i_jacketarmor", "Jacket Armor",
           JACKET_ARMOR, ARMOR_JACKET),
    _armor("item_armor_shard", "misc/ar2_pkup.wav", "shard", "i_jacketarmor", "Armor Shard",
           None, ARMOR_SHARD),
    _power_armor("item_power_screen", "screen", "i_powerscreen", "Power Screen", ""),
    _power_armor("item_power_shield", "shield", "i_powershield", "Power Shield",
                 "misc/power2.wav misc/power1.wav"),
    # the blaster can't be picked up or dropped
    Item("weapon_blaster", None, p_weapon.use_weapon, None, p_weapon.weapon_blaster,
         "misc/w_pkup.wav", None, 0, "models/weapons/v_blast/tris.md2", "w_blaster", "Blaster",
         flags=IT_WEAPON | IT_STAY_COOP, weapmodel=WEAP_BLASTER,
         precaches="weapons/blastf1a.wav misc/lasfly.wav"),
    _weapon("weapon_shotgun", p_weapon.weapon_shotgun, "g_shotg", "v_shotg", "w_shotgun",
            "Shotgun", 1, "Shells", WEAP_SHOTGUN,
            "weapons/shotgf1b.wav weapons/shotgr1b.wav"),
    _weapon("weapon_supershotgun", p_weapon.weapon_supershotgun, "g_shotg2", "v_shotg2",
            "w_sshotgun", "Super Shotgun", 2, "Shells", WEAP_SUPERSHOTGUN,
            "weapons/sshotf1b.wav"),
    _weapon("weapon_machinegun", p_weapon.weapon_machinegun, "g_machn", "v_machn",
            "w_machinegun", "Machinegun", 1, "Bullets", WEAP_MACHINEGUN,
            "weapons/machgf1b.wav weapons/machgf2b.wav weapons/machgf3b.wav "
            "weapons/machgf4b.wav weapons/machgf5b.wav"),
    # the stray ` is the C's: that sound isn't precached
    _weapon("weapon_chaingun", p_weapon.weapon_chaingun, "g_chain", "v_chain", "w_chaingun",
            "Chaingun", 1, "Bullets", WEAP_CHAINGUN,
            "weapons/chngnu1a.wav weapons/chngnl1a.wav weapons/machgf3b.wav` "
            "weapons/chngnd1a.wav"),
    # the hand grenades are ammo and a weapon
    Item("ammo_grenades", pickup_ammo, p_weapon.use_weapon, drop_ammo, p_weapon.weapon_grenade,
         "misc/am_pkup.wav", "models/items/ammo/grenades/medium/tris.md2", 0,
         "models/weapons/v_handgr/tris.md2", "a_grenades", "Grenades", 3, 5, "grenades",
         IT_AMMO | IT_WEAPON, WEAP_GRENADES, None,
         _AMMO.GRENADES,
         "weapons/hgrent1a.wav weapons/hgrena1b.wav weapons/hgrenc1b.wav "
         "weapons/hgrenb1a.wav weapons/hgrenb2a.wav "),
    _weapon("weapon_grenadelauncher", p_weapon.weapon_grenadelauncher, "g_launch", "v_launch",
            "w_glauncher", "Grenade Launcher", 1, "Grenades", WEAP_GRENADELAUNCHER,
            "models/objects/grenade/tris.md2 weapons/grenlf1a.wav weapons/grenlr1b.wav "
            "weapons/grenlb1b.wav"),
    _weapon("weapon_rocketlauncher", p_weapon.weapon_rocketlauncher, "g_rocket", "v_rocket",
            "w_rlauncher", "Rocket Launcher", 1, "Rockets", WEAP_ROCKETLAUNCHER,
            "models/objects/rocket/tris.md2 weapons/rockfly.wav weapons/rocklf1a.wav "
            "weapons/rocklr1b.wav models/objects/debris2/tris.md2"),
    _weapon("weapon_hyperblaster", p_weapon.weapon_hyperblaster, "g_hyperb", "v_hyperb",
            "w_hyperblaster", "HyperBlaster", 1, "Cells", WEAP_HYPERBLASTER,
            "weapons/hyprbu1a.wav weapons/hyprbl1a.wav weapons/hyprbf1a.wav "
            "weapons/hyprbd1a.wav misc/lasfly.wav"),
    _weapon("weapon_railgun", p_weapon.weapon_railgun, "g_rail", "v_rail", "w_railgun",
            "Railgun", 1, "Slugs", WEAP_RAILGUN, "weapons/rg_hum.wav"),
    _weapon("weapon_bfg", p_weapon.weapon_bfg, "g_bfg", "v_bfg", "w_bfg", "BFG10K", 50, "Cells",
            WEAP_BFG,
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
             "Rebreather", 60, IT_STAY_COOP | _INSTANT_POWERUP, "items/airout.wav"),
    _powerup("item_enviro", pickup_powerup, use_envirosuit, "enviro", "p_envirosuit",
             "Environment Suit", 60, IT_STAY_COOP | _INSTANT_POWERUP, "items/airout.wav"),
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
