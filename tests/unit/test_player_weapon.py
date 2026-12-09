"""The player's weapons: the generic weapon's states and changing weapons."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.movement import BUTTON_ATTACK
from quake2.game import main
from quake2.game.edict import ANIM_ATTACK
from quake2.game.player import weapon as p_weapon

ITEMS = {name: SimpleNamespace(name=name) for name in (
    "slugs", "railgun", "cells", "hyperblaster", "bullets", "chaingun", "machinegun",
    "shells", "super shotgun", "shotgun", "blaster")}
INDEX = {name: i for i, name in enumerate(ITEMS)}


@pytest.fixture
def game(monkeypatch):
    sounds = []
    monkeypatch.setattr(main.game, "level", SimpleNamespace(time=10.0, framenum=100),
                        raising=False)
    monkeypatch.setattr(main.game, "g_swap_speed", SimpleNamespace(value=1),
                        raising=False)
    for name, value in (("g_gun_idle", 1), ("deathmatch", 0), ("coop", 0), ("sv_cheats", 0)):
        monkeypatch.setattr(main.game, name, SimpleNamespace(value=value), raising=False)
    monkeypatch.setattr(main.game, "gi", SimpleNamespace(
        sound=lambda ent, channel, sound, *a: sounds.append(sound),
        soundindex=lambda name: name, modelindex=lambda name: name,
        cprintf=lambda ent, level, text: sounds.append(text)), raising=False)
    monkeypatch.setattr(p_weapon.items, "find_item", lambda game, name: ITEMS[name])
    monkeypatch.setattr(main.game, "items", SimpleNamespace(index=lambda item: INDEX[item.name]))
    return SimpleNamespace(sounds=sounds)


def player(inventory=None, state=p_weapon.READY, gunframe=0):
    counts = [0] * len(ITEMS)
    for name, count in (inventory or {}).items():
        counts[INDEX[name]] = count
    client = SimpleNamespace(
        weaponstate=state, newweapon=None, latched_buttons=0, buttons=0, ammo_index=0,
        quad_framenum=0, anim_priority=0, anim_end=0,
        pers=SimpleNamespace(inventory=counts, weapon=SimpleNamespace(quantity=1)),
        ps=SimpleNamespace(gunframe=gunframe, pmove=SimpleNamespace(pm_flags=0)))
    return SimpleNamespace(client=client, deadflag=0, s=SimpleNamespace(modelindex=255, frame=0),
                           pain_debounce_time=0.0)


FRAMES = p_weapon.WeaponFrames(4, 8, 52, 55, (19, 32), (5,))


def run(ent, times=1):
    fired = []
    for _ in range(times):
        p_weapon.weapon_generic(main.game, ent, FRAMES,
                                lambda game, e: (fired.append(e.client.ps.gunframe),
                                                 setattr(e.client.ps, "gunframe",
                                                         e.client.ps.gunframe + 1)))
    return fired


def test_taking_up_then_idling(game):
    ent = player(state=p_weapon.ACTIVATING)
    run(ent, 4)
    assert (ent.client.ps.gunframe, ent.client.weaponstate) == (4, p_weapon.ACTIVATING)
    run(ent)
    assert (ent.client.ps.gunframe, ent.client.weaponstate) == (9, p_weapon.READY)
    ent.client.ps.gunframe = 52
    run(ent)
    assert ent.client.ps.gunframe == 9  # the idle loops


def test_firing_on_the_attack(game):
    ent = player(gunframe=9)
    ent.client.buttons = BUTTON_ATTACK
    # to the first fire frame (activate_last + 1, 5), and fired in the same frame
    assert run(ent) == [5]
    assert (ent.client.ps.gunframe, ent.client.weaponstate) == (6, p_weapon.FIRING)
    assert ent.client.anim_priority == ANIM_ATTACK
    ent.client.ps.gunframe = 5
    assert run(ent) == [5]
    ent.client.ps.gunframe = 9
    run(ent)
    assert ent.client.weaponstate == p_weapon.READY  # back to idle after the fire frames


def test_no_ammo_clicks_and_changes(game):
    ent = player({"bullets": 10, "machinegun": 1, "shells": 1, "super shotgun": 1})
    ent.client.ammo_index = INDEX["cells"]
    ent.client.pers.weapon.quantity = 1
    ent.client.buttons = BUTTON_ATTACK
    run(ent)
    assert game.sounds == ["weapons/noammo.wav"]
    # the super shotgun needs two shells: the machinegun before it
    assert ent.client.newweapon is ITEMS["machinegun"]


@pytest.mark.parametrize(("inventory", "weapon"), [
    ({"slugs": 1, "railgun": 1, "cells": 5, "hyperblaster": 1}, "railgun"),
    ({"shells": 2, "super shotgun": 1, "shotgun": 1}, "super shotgun"),
    ({"shells": 1, "super shotgun": 1, "shotgun": 1}, "shotgun"),
    ({}, "blaster"),
])
def test_no_ammo_weapon_change(game, inventory, weapon):
    ent = player(inventory)
    p_weapon.no_ammo_weapon_change(main.game, ent)
    assert ent.client.newweapon is ITEMS[weapon]


def test_putting_away_changes_weapon(game, monkeypatch):
    changed = []
    monkeypatch.setattr(p_weapon, "change_weapon", lambda game, x: changed.append(x))
    ent = player()
    ent.client.newweapon = ITEMS["shotgun"]
    run(ent)
    assert (ent.client.weaponstate, ent.client.ps.gunframe) == (p_weapon.DROPPING, 53)
    run(ent, 2)
    assert changed == [] and ent.client.ps.gunframe == 55
    run(ent)
    assert changed == [ent]  # once the last frame is shown


@pytest.mark.parametrize(("cvars", "held"), [
    ({}, True),                                   # single player: always allowed
    ({"deathmatch": 1}, False),                   # multiplayer needs cheats
    ({"deathmatch": 1, "sv_cheats": 1}, True),
])
def test_g_gun_idle_0_holds_the_first_idle_frame_where_cheats_are_allowed(
        game, monkeypatch, cvars, held):
    for name, value in ({"g_gun_idle": 0} | cvars).items():
        monkeypatch.setattr(main.game, name, SimpleNamespace(value=value))
    ent = player(gunframe=12)
    run(ent, 3)
    assert ent.client.ps.gunframe == (9 if held else 15)


def test_g_gun_idle_0_holds_the_grenade_too(game, monkeypatch):
    monkeypatch.setattr(main.game, "g_gun_idle", SimpleNamespace(value=0))
    ent = player(gunframe=20)
    p_weapon.weapon_grenade(main.game, ent)
    assert ent.client.ps.gunframe == 16
