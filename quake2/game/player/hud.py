"""The player's HUD (Yamagi's player/hud.c): the status bar's numbers, the
deathmatch scoreboard, the help computer, the inventory, and moving the
players to the intermission.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

from quake2.game import items, utils
from quake2.game.api import SVC_INVENTORY, SVC_LAYOUT
from quake2.game.edict import CENTER_HANDED, FL_POWER_ARMOR, SOLID_NOT, Edict, GameClient
from quake2.game.item_flags import IT_KEY
from quake2.game.player import client as p_client
from quake2.game.state import SKILL_EASY, SKILL_HARD, SKILL_MEDIUM
from quake2.shared import text
from quake2.shared.effects import RDF_UNDERWATER
from quake2.shared.game_api import (
    ATTN_NORM,
    CHAN_ITEM,
    STAT_AMMO,
    STAT_AMMO_ICON,
    STAT_ARMOR,
    STAT_ARMOR_ICON,
    STAT_CHASE,
    STAT_FRAGS,
    STAT_HEALTH,
    STAT_HEALTH_ICON,
    STAT_HELPICON,
    STAT_LAYOUTS,
    STAT_PICKUP_ICON,
    STAT_PICKUP_STRING,
    STAT_SELECTED_ICON,
    STAT_SELECTED_ITEM,
    STAT_SPECTATOR,
    STAT_TIMER,
    STAT_TIMER_ICON,
)
from quake2.shared.limits import CS_PLAYERSKINS, MAX_ITEMS
from quake2.shared.movement import PmType

if TYPE_CHECKING:
    from quake2.game.main import Game

LAYOUT_SIZE = 1024  # the C's string buffers, the layouts cut to fit
SCOREBOARD_ROWS = 12  # in two columns of six
SKILL_NAMES = {SKILL_EASY: "easy", SKILL_MEDIUM: "medium", SKILL_HARD: "hard"}
# the timed powerups, the first one running shown: its client field and icon
POWERUP_TIMERS = (("quad_framenum", "p_quad"), ("invincible_framenum", "p_invulnerability"),
                  ("enviro_framenum", "p_envirosuit"), ("breather_framenum", "p_rebreather"))


def _deathmatch_or_coop(game: "Game") -> bool:
    return bool(int(game.deathmatch.value) or int(game.coop.value))


def _players(game: "Game") -> list[Edict]:
    """The players' edicts in use."""
    edicts = game.edicts
    return [edicts[1 + i] for i in range(int(game.maxclients.value)) if edicts[1 + i].inuse]


def move_client_to_intermission(game: "Game", ent: Edict) -> None:
    """Freezes the player at the intermission spot, with the scores up."""
    if ent is None:
        return
    level, client = game.level, ent.client
    if _deathmatch_or_coop(game):
        client.showscores = True
    ent.s.origin[:] = level.intermission_origin
    for axis in range(3):
        client.ps.pmove.origin[axis] = level.intermission_origin[axis] * 8
    client.ps.viewangles[:] = level.intermission_angle
    client.ps.pmove.pm_type = PmType.FREEZE
    client.ps.gunindex = 0
    client.ps.blend[3] = 0
    client.ps.rdflags &= ~RDF_UNDERWATER

    # the powerups end
    client.quad_framenum = client.invincible_framenum = 0
    client.breather_framenum = client.enviro_framenum = 0
    client.grenade_blew_up = False
    client.grenade_time = 0

    ent.viewheight = 0
    ent.s.modelindex = ent.s.modelindex2 = ent.s.modelindex3 = 0
    ent.s.effects = 0
    ent.s.sound = 0
    ent.solid = SOLID_NOT
    game.gi.linkentity(ent)

    if _deathmatch_or_coop(game):
        deathmatch_scoreboard_message(game, ent, None)
        game.gi.unicast(ent, True)


def _intermission_spot(game: "Game") -> Edict | None:
    def find(start: Edict | None, field: str, match: str) -> Edict | None:
        return utils.find(game, start, field, match)

    spot = find(None, "classname", "info_player_intermission")
    if not spot:
        # the map has none
        return (find(None, "classname", "info_player_start")
                or find(None, "classname", "info_player_deathmatch"))
    # one of the first four
    for _ in range(game.random.randk() & 3):
        spot = find(spot, "classname", "info_player_intermission")
        if not spot:  # round to the first
            spot = find(spot, "classname", "info_player_intermission")
    return spot


def begin_intermission(game: "Game", changelevel: Any) -> None:
    """A target_changelevel fired: the level ends."""
    if changelevel is None:
        return
    level = game.level
    if level.intermissiontime:
        return  # already
    game.persistent.autosaved = False

    for player in _players(game):
        if player.health <= 0:
            p_client.respawn(game, player)

    level.intermissiontime = level.time
    level.changemap = changelevel.map

    if changelevel.map and "*" in changelevel.map:
        # the end of a unit: in coop the keys go
        if int(game.coop.value):
            for player in _players(game):
                inventory = player.client.pers.inventory
                for index in range(len(game.items)):
                    if game.items[index].flags & IT_KEY:
                        inventory[index] = 0
                player.client.pers.power_cubes = 0
    elif not int(game.deathmatch.value):
        level.exitintermission = 1  # on to the next level at once
        return
    level.exitintermission = 0

    spot = _intermission_spot(game)
    level.intermission_origin[:] = spot.s.origin
    level.intermission_angle[:] = spot.s.angles
    # in fact1 the intermission spot is in an area portal, which flickers
    if text.caseless_equal(level.mapname, "fact1"):
        level.intermission_origin[:] = (1037.0, 1100.0, 222.0)

    for player in _players(game):
        move_client_to_intermission(game, player)


def _add_to_layout(layout: str, entry: str) -> str | None:
    """The layout with entry added; None if it doesn't fit."""
    return layout + entry if len(layout) + len(entry) <= LAYOUT_SIZE else None


def deathmatch_scoreboard_message(game: "Game", ent: Edict, killer: Edict | None) -> None:
    """Writes the scoreboard: the best twelve, with tags for ent and its killer."""
    persistent, edicts = game.persistent, game.edicts
    playing = [i for i in range(persistent.maxclients)
               if edicts[1 + i].inuse and not persistent.clients[i].resp.spectator]
    # highest first; equal scores in slot order, as the C's insertion
    ranked = sorted(playing, key=lambda i: -persistent.clients[i].resp.score)

    layout = ""
    for row, slot in enumerate(ranked[:SCOREBOARD_ROWS]):
        client, player = persistent.clients[slot], edicts[1 + slot]
        x = 160 if row >= 6 else 0
        y = 32 + 32 * (row % 6)
        tag = "tag1" if player is ent else "tag2" if player is killer else None
        if tag:
            added = _add_to_layout(layout, f"xv {x + 32} yv {y} picn {tag} ")
            if added is None:
                break
            layout = added
        minutes = (game.level.framenum - client.resp.enterframe) // 600
        # %i in the C's: whole numbers
        score, ping = int(client.resp.score), int(client.ping)
        added = _add_to_layout(layout, f"client {x} {y} {slot} {score} {ping} {int(minutes)} ")
        if added is None:
            break
        layout = added

    game.gi.write_byte(SVC_LAYOUT)
    game.gi.write_string(layout)


def help_computer_message(game: "Game", ent: Edict) -> None:
    """Writes the help computer: the skill, the goals and the level's counts."""
    if ent is None:
        return
    level, persistent = game.level, game.persistent
    skill = SKILL_NAMES.get(game.skill.value, "hard+")
    # %i in the C's: whole numbers
    kills, monsters = int(level.killed_monsters), int(level.total_monsters)
    goals = f"{int(level.found_goals)}/{int(level.total_goals)}"
    secrets = f"{int(level.found_secrets)}/{int(level.total_secrets)}"
    layout = (
        "xv 32 yv 8 picn help "  # the background
        f'xv 202 yv 12 string2 "{skill}" '
        f'xv 0 yv 24 cstring2 "{level.level_name}" '
        f'xv 0 yv 54 cstring2 "{persistent.helpmessage1}" '
        f'xv 0 yv 110 cstring2 "{persistent.helpmessage2}" '
        'xv 50 yv 164 string2 " kills     goals    secrets" '
        f'xv 50 yv 172 string2 "{kills:3d}/{monsters:3d}     {goals}       {secrets}" '
    )[:LAYOUT_SIZE - 1]
    game.gi.write_byte(SVC_LAYOUT)
    game.gi.write_string(layout)


def inventory_message(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    game.gi.write_byte(SVC_INVENTORY)
    for count in ent.client.pers.inventory[:MAX_ITEMS]:
        game.gi.write_short(count)


def _set_selected_item_stats(game: "Game", client: GameClient) -> None:
    selected = client.pers.selected_item
    item = items.get_item_by_index(game, selected)
    if selected <= 0 or selected >= len(game.items):
        selected = -1
    client.ps.stats[STAT_SELECTED_ITEM] = selected
    client.ps.stats[STAT_SELECTED_ICON] = (
        game.gi.imageindex(item.icon) if item and item.icon else 0)


def _layouts(client: GameClient, scores: bool) -> int:
    """The layout bits: 1 the scores (or help), 2 the inventory."""
    bits = 1 if scores else 0
    if client.showinventory and client.pers.health > 0:
        bits |= 2
    return bits


def _set_armor_stats(game: "Game", ent: Edict) -> None:
    gi, stats = game.gi, ent.client.ps.stats
    cells = 0
    power_armor = items.power_armor_type(game, ent)
    if power_armor:
        cells = ent.client.pers.inventory[game.items.index(items.find_item(game, "cells"))]
        if cells == 0:
            # out of cells for the power armor
            ent.flags &= ~FL_POWER_ARMOR
            gi.sound(ent, CHAN_ITEM, gi.soundindex("misc/power2.wav"), 1,
                     ATTN_NORM, 0)
            power_armor = 0
    index = items.armor_index(game, ent)
    if power_armor and (not index or (game.level.framenum & 8)):
        # flashing between the power armor and the other armor
        stats[STAT_ARMOR_ICON] = gi.imageindex("i_powershield")
        stats[STAT_ARMOR] = cells
    elif index:
        stats[STAT_ARMOR_ICON] = gi.imageindex(items.get_item_by_index(game, index).icon)
        stats[STAT_ARMOR] = ent.client.pers.inventory[index]
    else:
        stats[STAT_ARMOR_ICON] = 0
        stats[STAT_ARMOR] = 0


def _help_icon(game: "Game", client: GameClient) -> int:
    """The help icon flashing for new help, else the weapon's when the gun isn't shown."""
    gi, level = game.gi, game.level
    if client.pers.helpchanged and (level.framenum & 8):
        return gi.imageindex("i_help")
    if (client.pers.hand == CENTER_HANDED or client.ps.fov > 91) and client.pers.weapon:
        if gi.cvar("cl_gun", "2", 0).value != 2:
            return gi.imageindex(client.pers.weapon.icon)
    return 0


def set_stats(game: "Game", ent: Edict) -> None:
    """The status bar's numbers and icons for this frame."""
    if ent is None:
        return
    gi, level, client = game.gi, game.level, ent.client
    stats = client.ps.stats

    stats[STAT_HEALTH_ICON] = level.pic_health
    stats[STAT_HEALTH] = max(ent.health, -99)

    if not client.ammo_index:
        stats[STAT_AMMO_ICON] = 0
        stats[STAT_AMMO] = 0
    else:
        stats[STAT_AMMO_ICON] = gi.imageindex(game.items[client.ammo_index].icon)
        stats[STAT_AMMO] = client.pers.inventory[client.ammo_index]

    _set_armor_stats(game, ent)

    if level.time > client.pickup_msg_time:
        stats[STAT_PICKUP_ICON] = 0
        stats[STAT_PICKUP_STRING] = 0

    stats[STAT_TIMER_ICON] = 0
    stats[STAT_TIMER] = 0
    for field, icon in POWERUP_TIMERS:
        until = getattr(client, field)
        if until > level.framenum:
            stats[STAT_TIMER_ICON] = gi.imageindex(icon)
            stats[STAT_TIMER] = (until - level.framenum) // 10
            break

    _set_selected_item_stats(game, client)

    if int(game.deathmatch.value):
        scores = bool(client.pers.health <= 0 or level.intermissiontime or client.showscores)
    else:
        scores = bool(client.showscores or client.showhelp)
    stats[STAT_LAYOUTS] = _layouts(client, scores)
    stats[STAT_FRAGS] = client.resp.score
    stats[STAT_HELPICON] = _help_icon(game, client)
    stats[STAT_SPECTATOR] = 0


def check_chase_stats(game: "Game", ent: Edict) -> None:
    """The spectators chasing ent see its status bar."""
    if ent is None:
        return
    for player in game.edicts[1:int(game.maxclients.value) + 1]:
        client = player.client
        if not player.inuse or client.chase_target is not ent:
            continue
        client.ps.stats = list(ent.client.ps.stats)
        set_spectator_stats(game, player)


def set_spectator_stats(game: "Game", ent: Edict) -> None:
    if ent is None:
        return
    client = ent.client
    if not client.chase_target:
        set_stats(game, ent)
    client.ps.stats[STAT_SPECTATOR] = 1
    # a spectator's layouts are its own
    scores = bool(client.pers.health <= 0 or game.level.intermissiontime
                  or client.showscores)
    client.ps.stats[STAT_LAYOUTS] = _layouts(client, scores)
    target = client.chase_target
    if target and target.inuse:
        client.ps.stats[STAT_CHASE] = (
            CS_PLAYERSKINS + game.edicts.index(target) - 1)
    else:
        client.ps.stats[STAT_CHASE] = 0
