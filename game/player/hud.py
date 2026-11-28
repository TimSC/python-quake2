"""The player's HUD (Yamagi's player/hud.c): the status bar's numbers, the
deathmatch scoreboard, the help computer, the inventory, and moving the
players to the intermission.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c
from game import g_items, g_main, g_utils
from game.header import local
from game.header.game import solid_t
from game.player import client as p_client

LAYOUT_SIZE = 1024  # the C's string buffers, the layouts cut to fit
SCOREBOARD_ROWS = 12  # in two columns of six
SKILL_NAMES = {local.SKILL_EASY: "easy", local.SKILL_MEDIUM: "medium", local.SKILL_HARD: "hard"}
# the timed powerups, the first one running shown: its client field and icon
POWERUP_TIMERS = (("quad_framenum", "p_quad"), ("invincible_framenum", "p_invulnerability"),
                  ("enviro_framenum", "p_envirosuit"), ("breather_framenum", "p_rebreather"))


def _deathmatch_or_coop() -> bool:
    return bool(int(g_main.deathmatch.value) or int(g_main.coop.value))


def _players() -> list[Any]:
    """The players' edicts in use."""
    edicts = g_main.g_edicts
    return [edicts[1 + i] for i in range(int(g_main.maxclients.value)) if edicts[1 + i].inuse]


def move_client_to_intermission(ent: Any) -> None:
    """Freezes the player at the intermission spot, with the scores up."""
    if ent is None:
        return
    level, client = g_main.level, ent.client
    if _deathmatch_or_coop():
        client.showscores = True
    ent.s.origin[:] = level.intermission_origin
    for axis in range(3):
        client.ps.pmove.origin[axis] = level.intermission_origin[axis] * 8
    client.ps.viewangles[:] = level.intermission_angle
    client.ps.pmove.pm_type = shared.pmtype_t.PM_FREEZE.value
    client.ps.gunindex = 0
    client.ps.blend[3] = 0
    client.ps.rdflags &= ~shared.RDF_UNDERWATER

    # the powerups end
    client.quad_framenum = client.invincible_framenum = 0
    client.breather_framenum = client.enviro_framenum = 0
    client.grenade_blew_up = False
    client.grenade_time = 0

    ent.viewheight = 0
    ent.s.modelindex = ent.s.modelindex2 = ent.s.modelindex3 = 0
    ent.s.effects = 0
    ent.s.sound = 0
    ent.solid = solid_t.SOLID_NOT.value
    g_main.gi.linkentity(ent)

    if _deathmatch_or_coop():
        deathmatch_scoreboard_message(ent, None)
        g_main.gi.unicast(ent, True)


def _intermission_spot() -> Any:
    find = g_utils.G_Find
    spot = find(None, "classname", "info_player_intermission")
    if not spot:
        # the map has none
        return (find(None, "classname", "info_player_start")
                or find(None, "classname", "info_player_deathmatch"))
    # one of the first four
    for _ in range(rand.randk() & 3):
        spot = find(spot, "classname", "info_player_intermission")
        if not spot:  # round to the first
            spot = find(spot, "classname", "info_player_intermission")
    return spot


def begin_intermission(changelevel: Any) -> None:
    """A target_changelevel fired: the level ends."""
    if changelevel is None:
        return
    level = g_main.level
    if level.intermissiontime:
        return  # already
    g_main.game.autosaved = False

    for player in _players():
        if player.health <= 0:
            p_client.respawn(player)

    level.intermissiontime = level.time
    level.changemap = changelevel.map

    if changelevel.map and "*" in changelevel.map:
        # the end of a unit: in coop the keys go
        if int(g_main.coop.value):
            for player in _players():
                inventory = player.client.pers.inventory
                for index in range(g_items.itemlist_len):
                    if g_items.itemlist[index].flags & local.IT_KEY:
                        inventory[index] = 0
                player.client.pers.power_cubes = 0
    elif not int(g_main.deathmatch.value):
        level.exitintermission = 1  # on to the next level at once
        return
    level.exitintermission = 0

    spot = _intermission_spot()
    level.intermission_origin[:] = spot.s.origin
    level.intermission_angle[:] = spot.s.angles
    # in fact1 the intermission spot is in an area portal, which flickers
    if not shared_c.Q_stricmp(level.mapname, "fact1"):
        level.intermission_origin[:] = (1037.0, 1100.0, 222.0)

    for player in _players():
        move_client_to_intermission(player)


def _add_to_layout(layout: str, entry: str) -> str | None:
    """The layout with entry added; None if it doesn't fit."""
    return layout + entry if len(layout) + len(entry) <= LAYOUT_SIZE else None


def deathmatch_scoreboard_message(ent: Any, killer: Any) -> None:
    """Writes the scoreboard: the best twelve, with tags for ent and its killer."""
    game, edicts = g_main.game, g_main.g_edicts
    playing = [i for i in range(game.maxclients)
               if edicts[1 + i].inuse and not game.clients[i].resp.spectator]
    # highest first; equal scores in slot order, as the C's insertion
    ranked = sorted(playing, key=lambda i: -game.clients[i].resp.score)

    layout = ""
    for row, slot in enumerate(ranked[:SCOREBOARD_ROWS]):
        client, player = game.clients[slot], edicts[1 + slot]
        x = 160 if row >= 6 else 0
        y = 32 + 32 * (row % 6)
        tag = "tag1" if player is ent else "tag2" if player is killer else None
        if tag:
            added = _add_to_layout(layout, f"xv {x + 32} yv {y} picn {tag} ")
            if added is None:
                break
            layout = added
        minutes = (g_main.level.framenum - client.resp.enterframe) // 600
        # %i in the C's: whole numbers
        score, ping = int(client.resp.score), int(client.ping)
        added = _add_to_layout(layout, f"client {x} {y} {slot} {score} {ping} {int(minutes)} ")
        if added is None:
            break
        layout = added

    g_main.gi.WriteByte(local.svc_layout)
    g_main.gi.WriteString(layout)


def help_computer_message(ent: Any) -> None:
    """Writes the help computer: the skill, the goals and the level's counts."""
    if ent is None:
        return
    level, game = g_main.level, g_main.game
    skill = SKILL_NAMES.get(g_main.skill.value, "hard+")
    # %i in the C's: whole numbers
    kills, monsters = int(level.killed_monsters), int(level.total_monsters)
    goals = f"{int(level.found_goals)}/{int(level.total_goals)}"
    secrets = f"{int(level.found_secrets)}/{int(level.total_secrets)}"
    layout = (
        "xv 32 yv 8 picn help "  # the background
        f'xv 202 yv 12 string2 "{skill}" '
        f'xv 0 yv 24 cstring2 "{level.level_name}" '
        f'xv 0 yv 54 cstring2 "{game.helpmessage1}" '
        f'xv 0 yv 110 cstring2 "{game.helpmessage2}" '
        'xv 50 yv 164 string2 " kills     goals    secrets" '
        f'xv 50 yv 172 string2 "{kills:3d}/{monsters:3d}     {goals}       {secrets}" '
    )[:LAYOUT_SIZE - 1]
    g_main.gi.WriteByte(local.svc_layout)
    g_main.gi.WriteString(layout)


def inventory_message(ent: Any) -> None:
    if ent is None:
        return
    g_main.gi.WriteByte(local.svc_inventory)
    for count in ent.client.pers.inventory[:shared.MAX_ITEMS]:
        g_main.gi.WriteShort(count)


def _set_selected_item_stats(client: Any) -> None:
    selected = client.pers.selected_item
    item = g_items.GetItemByIndex(selected)
    if selected <= 0 or selected >= g_items.itemlist_len:
        selected = -1
    client.ps.stats[shared.STAT_SELECTED_ITEM] = selected
    client.ps.stats[shared.STAT_SELECTED_ICON] = (
        g_main.gi.imageindex(item.icon) if item and item.icon else 0)


def _layouts(client: Any, scores: bool) -> int:
    """The layout bits: 1 the scores (or help), 2 the inventory."""
    bits = 1 if scores else 0
    if client.showinventory and client.pers.health > 0:
        bits |= 2
    return bits


def _set_armor_stats(ent: Any) -> None:
    gi, stats = g_main.gi, ent.client.ps.stats
    cells = 0
    power_armor = g_items.PowerArmorType(ent)
    if power_armor:
        cells = ent.client.pers.inventory[local.ITEM_INDEX(g_items.FindItem("cells"))]
        if cells == 0:
            # out of cells for the power armor
            ent.flags &= ~local.FL_POWER_ARMOR
            gi.sound(ent, shared.CHAN_ITEM, gi.soundindex("misc/power2.wav"), 1,
                     shared.ATTN_NORM, 0)
            power_armor = 0
    index = g_items.ArmorIndex(ent)
    if power_armor and (not index or (g_main.level.framenum & 8)):
        # flashing between the power armor and the other armor
        stats[shared.STAT_ARMOR_ICON] = gi.imageindex("i_powershield")
        stats[shared.STAT_ARMOR] = cells
    elif index:
        stats[shared.STAT_ARMOR_ICON] = gi.imageindex(g_items.GetItemByIndex(index).icon)
        stats[shared.STAT_ARMOR] = ent.client.pers.inventory[index]
    else:
        stats[shared.STAT_ARMOR_ICON] = 0
        stats[shared.STAT_ARMOR] = 0


def _help_icon(client: Any) -> int:
    """The help icon flashing for new help, else the weapon's when the gun isn't shown."""
    gi, level = g_main.gi, g_main.level
    if client.pers.helpchanged and (level.framenum & 8):
        return gi.imageindex("i_help")
    if (client.pers.hand == local.CENTER_HANDED or client.ps.fov > 91) and client.pers.weapon:
        if gi.cvar("cl_gun", "2", 0).value != 2:
            return gi.imageindex(client.pers.weapon.icon)
    return 0


def set_stats(ent: Any) -> None:
    """The status bar's numbers and icons for this frame."""
    if ent is None:
        return
    gi, level, client = g_main.gi, g_main.level, ent.client
    stats = client.ps.stats

    stats[shared.STAT_HEALTH_ICON] = level.pic_health
    stats[shared.STAT_HEALTH] = max(ent.health, -99)

    if not client.ammo_index:
        stats[shared.STAT_AMMO_ICON] = 0
        stats[shared.STAT_AMMO] = 0
    else:
        stats[shared.STAT_AMMO_ICON] = gi.imageindex(g_items.itemlist[client.ammo_index].icon)
        stats[shared.STAT_AMMO] = client.pers.inventory[client.ammo_index]

    _set_armor_stats(ent)

    if level.time > client.pickup_msg_time:
        stats[shared.STAT_PICKUP_ICON] = 0
        stats[shared.STAT_PICKUP_STRING] = 0

    stats[shared.STAT_TIMER_ICON] = 0
    stats[shared.STAT_TIMER] = 0
    for field, icon in POWERUP_TIMERS:
        until = getattr(client, field)
        if until > level.framenum:
            stats[shared.STAT_TIMER_ICON] = gi.imageindex(icon)
            stats[shared.STAT_TIMER] = (until - level.framenum) // 10
            break

    _set_selected_item_stats(client)

    if int(g_main.deathmatch.value):
        scores = bool(client.pers.health <= 0 or level.intermissiontime or client.showscores)
    else:
        scores = bool(client.showscores or client.showhelp)
    stats[shared.STAT_LAYOUTS] = _layouts(client, scores)
    stats[shared.STAT_FRAGS] = client.resp.score
    stats[shared.STAT_HELPICON] = _help_icon(client)
    stats[shared.STAT_SPECTATOR] = 0


def check_chase_stats(ent: Any) -> None:
    """The spectators chasing ent see its status bar."""
    if ent is None:
        return
    for player in g_main.g_edicts[1:int(g_main.maxclients.value) + 1]:
        client = player.client
        if not player.inuse or client.chase_target is not ent:
            continue
        client.ps.stats = list(ent.client.ps.stats)
        set_spectator_stats(player)


def set_spectator_stats(ent: Any) -> None:
    if ent is None:
        return
    client = ent.client
    if not client.chase_target:
        set_stats(ent)
    client.ps.stats[shared.STAT_SPECTATOR] = 1
    # a spectator's layouts are its own
    scores = bool(client.pers.health <= 0 or g_main.level.intermissiontime
                  or client.showscores)
    client.ps.stats[shared.STAT_LAYOUTS] = _layouts(client, scores)
    target = client.chase_target
    if target and target.inuse:
        client.ps.stats[shared.STAT_CHASE] = (
            shared.CS_PLAYERSKINS + g_main.g_edicts.index(target) - 1)
    else:
        client.ps.stats[shared.STAT_CHASE] = 0
