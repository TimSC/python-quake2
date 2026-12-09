"""The players' commands (Yamagi's g_cmds.c): the inventory, the weapons,
the cheats (give, god, notarget, noclip, teleport, spawnentity, ...), the
scoreboard and help, chat with its flood protection, and the lists of
players and entities.

A command that isn't one is said aloud.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from quake2.game import chase, items, spawn, utils
from quake2.game.damage import MOD_SUICIDE
from quake2.game.edict import (
    ANIM_WAVE,
    FL_GODMODE,
    FL_NOTARGET,
    MOVETYPE_NOCLIP,
    MOVETYPE_WALK,
    Edict,
    GameClient,
)
from quake2.game.item_flags import IT_AMMO, IT_ARMOR, IT_POWERUP, IT_WEAPON
from quake2.game.player import death
from quake2.game.player import hud as p_hud
from quake2.game.player.frames import (
    FRAME_flip01,
    FRAME_flip12,
    FRAME_point01,
    FRAME_point12,
    FRAME_salute01,
    FRAME_salute11,
    FRAME_taunt01,
    FRAME_taunt17,
    FRAME_wave01,
    FRAME_wave11,
)
from quake2.shared import vectors
from quake2.shared.game_api import (
    DF_MODELTEAMS,
    DF_SKINTEAMS,
    PRINT_CHAT,
    PRINT_HIGH,
    STAT_FRAGS,
    STAT_PICKUP_ICON,
    STAT_PICKUP_STRING,
)
from quake2.shared.infostring import value_for_key
from quake2.shared.limits import CS_ITEMS
from quake2.shared.movement import PMF_DUCKED, PMF_TIME_TELEPORT
from quake2.shared.text import caseless_equal, parse_float, parse_int
from quake2.shared.vectors import ORIGIN, to_short

if TYPE_CHECKING:
    from quake2.game.main import Game

CHEATS_OFF = "You must run the server with '+set cheats 1' to enable this command.\n"
TEAM_SIZE = 512  # the C's buffers
SAY_MAX = 150  # a chat line, longer for malicious reasons
PLAYERS_MAX = 1280 - 100  # what fits in a packet
PLAYERLIST_MAX = 1400 - 50
FLOOD_MAX = "10"
# the waves: the frame before the first, the last frame, and what's printed
WAVES = (
    ("flipoff", FRAME_flip01, FRAME_flip12),
    ("salute", FRAME_salute01, FRAME_salute11),
    ("taunt", FRAME_taunt01, FRAME_taunt17),
    ("wave", FRAME_wave01, FRAME_wave11),
    ("point", FRAME_point01, FRAME_point12),
)
LIST_PREFIXES = {"ammo": "ammo_", "items": "item_", "keys": "key_", "monsters": "monster_",
                 "weapons": "weapon_"}
LISTENTITIES_USAGE = "Usage: listentities <all|ammo|items|keys|monsters|weapons>\n"


def _print(game: "Game", ent: Edict, text: str, *args: Any) -> None:
    game.gi.cprintf(ent, PRINT_HIGH, text, *args)


def _cheats_refused(game: "Game", ent: Edict) -> bool:
    # in multiplayer, the cheats need the cheats cvar
    if (game.deathmatch.value or game.coop.value) and not game.sv_cheats.value:
        _print(game, ent, CHEATS_OFF)
        return True
    return False


def client_team(game: "Game", ent: Edict) -> str:
    """A player's team: the model of its skin with DF_MODELTEAMS, else the
    skin (the whole skin when it has no model)."""
    if not ent or not ent.client:
        return ""
    value = value_for_key(ent.client.pers.userinfo, "skin")[:TEAM_SIZE - 1]
    slash = value.find("/")
    if slash < 0:
        return value
    if int(game.dmflags.value) & DF_MODELTEAMS:
        return value[:slash]
    # the C returns the skin after the slash, but compares the buffer: the
    # whole "model/skin"
    return value


def on_same_team(game: "Game", ent1: Edict, ent2: Edict) -> bool:
    if not ent1 or not ent2:
        return False
    if not int(game.dmflags.value) & (DF_MODELTEAMS | DF_SKINTEAMS):
        return False
    team = client_team(game, ent1)
    return team != "" and team == client_team(game, ent2)


def _select_item(game: "Game", client: GameClient, itflags: int, step: int) -> int:
    # the next (or previous) item in the inventory, from the selected one,
    # that can be used and has the flags; -1 if none
    count = len(game.items)
    selected = client.pers.selected_item
    for i in range(1, count + 1):
        index = (selected + step * i + count) % count
        if not client.pers.inventory[index]:
            continue
        item = game.items[index]
        if item.use and item.flags & itflags:
            return index
    return -1


def select_next_item(game: "Game", client: GameClient, itflags: int) -> int:
    return _select_item(game, client, itflags, 1)


def _select_next(game: "Game", ent: Edict, itflags: int) -> None:
    if not ent or not ent.client:
        return
    if ent.client.chase_target:
        chase.chase_next(game, ent)
        return
    ent.client.pers.selected_item = select_next_item(game, ent.client, itflags)


def _select_prev(game: "Game", ent: Edict, itflags: int) -> None:
    if not ent or not ent.client:
        return
    if ent.client.chase_target:
        chase.chase_prev(game, ent)
        return
    # as the C: any item, whatever the command's flags
    ent.client.pers.selected_item = _select_item(game, ent.client, -1, -1)


def validate_selected_item(game: "Game", client: GameClient) -> None:
    """The selected item, or the next one if it can't be used or has run out."""
    if not client:
        return
    selected = client.pers.selected_item
    item = items.get_item_by_index(game, selected)
    if not item or not item.use or not client.pers.inventory[selected]:
        client.pers.selected_item = select_next_item(game, client, -1)


def _give_item(game: "Game", ent: Edict, item: Any) -> None:
    # as a pickup
    it_ent = utils.spawn(game)
    it_ent.classname = item.classname
    items.spawn_item(game, it_ent, item)
    items.touch_item(game, it_ent, ent, None, None)
    if it_ent.inuse:
        utils.free_edict(game, it_ent)


def _pickups(game: "Game", flags: int) -> list[tuple[int, Any]]:
    return [(i, item) for i, item in enumerate(game.items)
            if item.pickup and item.flags & flags]


def _give_armor(game: "Game", ent: Edict) -> None:
    inventory = ent.client.pers.inventory
    for name in ("Jacket Armor", "Combat Armor"):
        item = items.find_item(game, name)
        if item:
            inventory[game.items.index(item)] = 0
    item = items.find_item(game, "Body Armor")
    if item:
        inventory[game.items.index(item)] = item.info.max_count


def cmd_give(game: "Game", ent: Edict) -> None:
    """give all, health [n], weapons, ammo, armor, Power Shield, or an item
    (ammo with a count)."""
    if not ent or _cheats_refused(game, ent):
        return
    gi = game.gi
    name = gi.args()
    give_all = caseless_equal(name, "all")
    inventory = ent.client.pers.inventory

    if give_all or caseless_equal(gi.argv(1), "health"):
        if gi.argc() == 3:
            ent.health = max(parse_int(gi.argv(2)), 1)
        else:
            ent.health = ent.max_health
        if not give_all:
            return
    if give_all or caseless_equal(name, "weapons"):
        for i, _ in _pickups(game, IT_WEAPON):
            inventory[i] += 1
        if not give_all:
            return
    if give_all or caseless_equal(name, "ammo"):
        for _, item in _pickups(game, IT_AMMO):
            items.add_ammo(game, ent, item, 1000)
        if not give_all:
            return
    if give_all or caseless_equal(name, "armor"):
        _give_armor(game, ent)
        if not give_all:
            return
    if give_all or caseless_equal(name, "Power Shield"):
        item = items.find_item(game, "Power Shield")
        if item:
            _give_item(game, ent, item)
        if not give_all:
            return
    if give_all:
        # everything else: one of each
        for i, item in enumerate(game.items):
            if item.pickup and not item.flags & (IT_ARMOR | IT_WEAPON | IT_AMMO):
                inventory[i] = 1
        return

    item = items.find_item(game, name) or items.find_item(game, gi.argv(1))
    if not item:
        _print(game, ent, "unknown item\n")
        return
    if not item.pickup:
        _print(game, ent, "non-pickup item\n")
        return
    index = game.items.index(item)
    if item.flags & IT_AMMO:
        if gi.argc() == 3:
            inventory[index] = parse_int(gi.argv(2))
        else:
            inventory[index] += item.quantity
    else:
        _give_item(game, ent, item)


def _toggle_flag(game: "Game", ent: Edict, flag: int, name: str) -> None:
    if not ent or _cheats_refused(game, ent):
        return
    ent.flags ^= flag
    _print(game, ent, f"{name} {'ON' if ent.flags & flag else 'OFF'}\n")


def cmd_noclip(game: "Game", ent: Edict) -> None:
    if not ent or _cheats_refused(game, ent):
        return
    if ent.movetype == MOVETYPE_NOCLIP:
        ent.movetype = MOVETYPE_WALK
        _print(game, ent, "noclip OFF\n")
    else:
        ent.movetype = MOVETYPE_NOCLIP
        _print(game, ent, "noclip ON\n")


def _inventory_item(game: "Game", ent: Edict, action: str, refusal: str) -> None:
    # use or drop an item by its name
    if not ent:
        return
    name = game.gi.args()
    item = items.find_item(game, name)
    if not item:
        _print(game, ent, "unknown item: %s\n", name)
        return
    if not getattr(item, action):
        _print(game, ent, refusal)
        return
    if not ent.client.pers.inventory[game.items.index(item)]:
        _print(game, ent, "Out of item: %s\n", name)
        return
    getattr(item, action)(game, ent, item)


def cmd_score(game: "Game", ent: Edict) -> None:
    """The scoreboard (in multiplayer), on and off."""
    if not ent:
        return
    client = ent.client
    client.showinventory = False
    client.showhelp = False
    if not game.deathmatch.value and not game.coop.value:
        return
    if client.showscores:
        client.showscores = False
        return
    client.showscores = True
    p_hud.deathmatch_scoreboard_message(game, ent, ent.enemy)
    game.gi.unicast(ent, True)


def cmd_help(game: "Game", ent: Edict) -> None:
    """The help computer, on and off; the scoreboard in deathmatch."""
    if not ent:
        return
    if game.deathmatch.value:
        cmd_score(game, ent)
        return
    client = ent.client
    client.showinventory = False
    client.showscores = False
    if client.showhelp:
        client.showhelp = False
        return
    client.showhelp = True
    client.pers.helpchanged = 0
    p_hud.help_computer_message(game, ent)
    game.gi.unicast(ent, True)


def cmd_inven(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    client = ent.client
    client.showscores = False
    client.showhelp = False
    if client.showinventory:
        client.showinventory = False
        return
    client.showinventory = True
    p_hud.inventory_message(game, ent)
    game.gi.unicast(ent, True)


def _selected_item(game: "Game", ent: Edict, action: str, none: str, refusal: str) -> None:
    # use or drop the selected item
    if not ent:
        return
    validate_selected_item(game, ent.client)
    if ent.client.pers.selected_item == -1:
        _print(game, ent, none)
        return
    item = game.items[ent.client.pers.selected_item]
    if not getattr(item, action):
        _print(game, ent, refusal)
        return
    getattr(item, action)(game, ent, item)


def _show_new_weapon(game: "Game", client: GameClient, time: float) -> None:
    # the weapon switched to, as a pickup's icon and name
    weapon = client.newweapon
    client.ps.stats[STAT_PICKUP_ICON] = game.gi.imageindex(weapon.icon)
    client.ps.stats[STAT_PICKUP_STRING] = CS_ITEMS + game.items.index(weapon)
    client.pickup_msg_time = game.level.time + time


def _cycle_weapon(game: "Game", ent: Edict, step: int) -> None:
    # weapnext and weapprev: from the weapon being switched to with
    # g_quick_weap, else the current one
    if not ent:
        return
    client = ent.client
    if game.g_quick_weap.value and client.newweapon:
        current = client.newweapon
    elif client.pers.weapon:
        current = client.pers.weapon
    else:
        return
    count = len(game.items)
    selected = game.items.index(current)
    for i in range(1, count + 1):
        index = (selected + step * i + count) % count
        if not client.pers.inventory[index]:
            continue
        item = game.items[index]
        if not item.use or not item.flags & IT_WEAPON:
            continue
        item.use(game, ent, item)
        if client.newweapon == item:
            if game.g_quick_weap.value:
                _show_new_weapon(game, client, 0.9)
            return


def cmd_weaplast(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    client = ent.client
    if not client.pers.weapon or not client.pers.lastweapon:
        return
    index = game.items.index(client.pers.lastweapon)
    if not client.pers.inventory[index]:
        return
    item = game.items[index]
    if item.use and item.flags & IT_WEAPON:
        item.use(game, ent, item)


def cmd_kill(game: "Game", ent: Edict) -> None:
    """Suicide, not within five seconds of a respawn, nor as a spectator."""
    if not ent:
        return
    if game.level.time - ent.client.respawn_time < 5 or ent.client.resp.spectator:
        return
    ent.flags &= ~FL_GODMODE
    ent.health = 0
    game.means_of_death = MOD_SUICIDE
    death.player_die(game, ent, ent, ent, 100000, ORIGIN)


def cmd_putaway(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.client.showscores = False
    ent.client.showhelp = False
    ent.client.showinventory = False


def cmd_players(game: "Game", ent: Edict) -> None:
    """The connected players, fewest frags first."""
    if not ent:
        return
    clients = game.persistent.clients
    connected = [i for i in range(int(game.maxclients.value)) if clients[i].pers.connected]
    connected.sort(key=lambda i: clients[i].ps.stats[STAT_FRAGS])
    text = ""
    for i in connected:
        line = f"{clients[i].ps.stats[STAT_FRAGS]:3d} {clients[i].pers.netname}\n"[:63]
        if len(line) + len(text) > PLAYERS_MAX:
            text += "...\n"
            break
        text += line
    _print(game, ent, "%s\n%i players\n", text, len(connected))


def cmd_wave(game: "Game", ent: Edict) -> None:
    """A gesture (0 to 4, else a point), not while ducked or doing something
    more important."""
    if not ent:
        return
    gesture = parse_int(game.gi.argv(1))
    client = ent.client
    if client.ps.pmove.pm_flags & PMF_DUCKED:
        return
    if client.anim_priority > ANIM_WAVE:
        return
    client.anim_priority = ANIM_WAVE
    name, first, last = WAVES[gesture] if 0 <= gesture < len(WAVES) else WAVES[-1]
    _print(game, ent, f"{name}\n")
    ent.s.frame = first - 1
    client.anim_end = last


def flooded(game: "Game", ent: Edict) -> bool:
    """In multiplayer, whether a player talks too much: more than
    flood_msgs lines in flood_persecond seconds silences them for
    flood_waitdelay."""
    if not ent:
        return False
    if not game.deathmatch.value and not game.coop.value:
        return False
    num_msgs = int(game.flood_msgs.value)
    if num_msgs <= 0:
        return False
    client = ent.client
    level = game.level
    size = len(client.flood_when)
    if num_msgs > size:
        game.gi.dprintf("flood_msgs lowered to max: 10\n")
        num_msgs = size
        game.gi.cvar_forceset("flood_msgs", FLOOD_MAX)
    if level.time < client.flood_locktill:
        _print(game, ent, "You can't talk for %d more seconds\n",
               int(client.flood_locktill - level.time))
        return True
    i = client.flood_whenhead - num_msgs + 1
    if i < 0:
        i += size
    since = level.time - client.flood_when[i]
    if client.flood_when[i] and since < game.flood_persecond.value:
        client.flood_locktill = level.time + game.flood_waitdelay.value
        game.gi.cprintf(ent, PRINT_CHAT, "Flood protection: You can't talk for %d seconds.\n",
                        int(game.flood_waitdelay.value))
        return True
    client.flood_whenhead = (client.flood_whenhead + 1) % size
    client.flood_when[client.flood_whenhead] = level.time
    return False


def cmd_say(game: "Game", ent: Edict, team: bool, arg0: bool) -> None:
    """Chat to everyone, or to the team (with teams): arg0 when the command
    itself is the start of the line."""
    if not ent:
        return
    gi = game.gi
    if gi.argc() < 2 and not arg0:
        return
    if flooded(game, ent):
        return
    if not int(game.dmflags.value) & (DF_MODELTEAMS | DF_SKINTEAMS):
        team = False
    name = ent.client.pers.netname
    text = f"({name}): " if team else f"{name}: "
    if arg0:
        text += f"{gi.argv(0)} {gi.args()}"
    else:
        words = gi.args()
        if words[0:1] == '"':
            words = words[1:-1]
        text += words
    text = text[:2047][:SAY_MAX] + "\n"
    if game.dedicated.value:
        gi.cprintf(None, PRINT_CHAT, "%s", text)
    for other in game.edicts[1:game.persistent.maxclients + 1]:
        if not other.inuse or not other.client:
            continue
        if team and not on_same_team(game, ent, other):
            continue
        gi.cprintf(other, PRINT_CHAT, "%s", text)


def cmd_playerlist(game: "Game", ent: Edict) -> None:
    """The players: time in the game, ping, score and name."""
    if not ent:
        return
    framenum = game.level.framenum
    text = ""
    for other in game.edicts[1:int(game.maxclients.value) + 1]:
        if not other.inuse:
            continue
        client = other.client
        frames = framenum - client.resp.enterframe
        spectator = " (spectator)" if client.resp.spectator else ""
        line = (f"{frames // 600:02d}:{frames % 600 // 10:02d} {client.ping:4d} "
                f"{client.resp.score:3d} {client.pers.netname}{spectator}\n")[:79]
        if len(text) + len(line) > PLAYERLIST_MAX:
            text += "And more...\n"
            _print(game, ent, "%s", text)
            return
        text += line
    _print(game, ent, "%s", text)


def cmd_teleport(game: "Game", ent: Edict) -> None:
    """teleport x y z [pitch yaw roll]: there, telefragging what's there,
    and looking that way when the angles are given (else the view keeps its
    angles)."""
    if not ent or _cheats_refused(game, ent):
        return
    gi = game.gi
    if gi.argc() not in (4, 7):
        _print(game, ent, "Usage: teleport x y z [pitch yaw roll]\n")
        return
    # unlinked, so it doesn't touch anything on the way (linkentity puts it
    # back in the first free slot)
    gi.unlinkentity(ent)
    ent.s.origin[0] = parse_float(gi.argv(1))
    ent.s.origin[1] = parse_float(gi.argv(2))
    ent.s.origin[2] = parse_float(gi.argv(3)) + 10.0
    # still, a moment, for the server and the clients to catch up
    vectors.vector_clear(ent.velocity)
    ent.client.ps.pmove.pm_time = 20
    ent.client.ps.pmove.pm_flags |= PMF_TIME_TELEPORT
    if gi.argc() == 7:
        # as a teleporter turns the view: the delta from the client's own
        # angles to the ones asked for
        client = ent.client
        for i in range(3):
            angle = parse_float(gi.argv(4 + i))
            client.ps.pmove.delta_angles[i] = to_short(
                vectors.angle_to_short(angle - client.resp.cmd_angles[i]))
    # the client works out the view angles again
    vectors.vector_clear(ent.s.angles)
    vectors.vector_clear(ent.client.ps.viewangles)
    vectors.vector_clear(ent.client.v_angle)
    utils.kill_box(game, ent)
    gi.linkentity(ent)


def cmd_spawnentity(game: "Game", ent: Edict) -> None:
    """spawnentity classname x y z [pitch yaw roll [flags]]."""
    if not ent or _cheats_refused(game, ent):
        return
    gi = game.gi
    argc = gi.argc()
    if argc < 5 or argc > 9:
        _print(game, ent, "Usage: spawnentity classname x y z <angle_x angle_y angle_z> <flags>\n")
        return
    spawned = utils.spawn(game)
    for i in range(3):
        spawned.s.origin[i] = parse_float(gi.argv(2 + i))
    if argc >= 8:
        for i in range(3):
            spawned.s.angles[i] = parse_float(gi.argv(5 + i))
    if argc >= 9:
        spawned.spawnflags = parse_int(gi.argv(8))
    spawned.classname = gi.argv(1)
    spawn.call_spawn(game, spawned)


def _spawn_at(game: "Game", classname: str, origin: Any) -> None:
    spawned = utils.spawn(game)
    spawned.s.origin[0] = origin[0]
    spawned.s.origin[1] = origin[1]
    spawned.s.origin[2] = origin[2]
    spawned.classname = classname
    spawn.call_spawn(game, spawned)
    game.gi.dprintf("Spawned entity at %f %f %f\n", origin[0], origin[1], origin[2])


def cmd_spawnonstart(game: "Game", ent: Edict) -> None:
    """spawnonstart classname: one at every player start."""
    if not ent or _cheats_refused(game, ent):
        return
    gi = game.gi
    if gi.argc() != 2:
        _print(game, ent, "Usage: spawnonstart classname\n")
        return
    for start in ("info_player_deathmatch", "info_player_coop", "info_player_start"):
        for spot in utils.find_all(game, "classname", start):
            _spawn_at(game, gi.argv(1), spot.s.origin)


def cmd_listentities(game: "Game", ent: Edict) -> None:
    """listentities all|ammo|items|keys|monsters|weapons: their class names
    and origins, to the server's console (the clients' could flood)."""
    gi = game.gi
    if _cheats_refused(game, ent):
        return
    if gi.argc() < 2:
        _print(game, ent, LISTENTITIES_USAGE)
        return
    everything = False
    prefixes = []
    for i in range(1, gi.argc()):
        arg = gi.argv(i)
        if caseless_equal(arg, "all"):
            everything = True
            continue
        kind = next((kind for kind in LIST_PREFIXES if caseless_equal(arg, kind)), None)
        if kind is None:
            _print(game, ent, LISTENTITIES_USAGE)
        else:
            prefixes.append(LIST_PREFIXES[kind])
    for other in game.edicts[:game.exports.num_edicts]:
        if not other.classname:
            continue
        if everything or any(other.classname.startswith(prefix) for prefix in prefixes):
            origin = other.s.origin
            gi.dprintf("%s: %f %f %f\n", other.classname, origin[0], origin[1], origin[2])


def _ammo_usage(weapon: Any) -> int:
    # the grenades use one each; the weapons' quantity is their use
    return 1 if weapon.flags & IT_AMMO else weapon.quantity


def _usable_weapon(game: "Game", client: GameClient, classname: str, fallbacks: list[Any]) -> Any:
    # the weapon by its class name if it can be switched to; else None,
    # remembering the first without ammo (fallbacks[0]) and the first not
    # had (fallbacks[1])
    weapon = items.find_item_by_classname(game, classname)
    if not weapon or not weapon.flags & IT_WEAPON or not weapon.use:
        return None
    inventory = client.pers.inventory
    if inventory[game.items.index(weapon)] <= 0:
        if not fallbacks[1]:
            fallbacks[1] = weapon
        return None
    if not weapon.ammo:
        return weapon
    ammo = items.find_item(game, weapon.ammo)
    if ammo:
        if inventory[game.items.index(ammo)] >= _ammo_usage(weapon):
            return weapon
        if not fallbacks[0]:
            fallbacks[0] = weapon
    return None


def cycle_weapon(game: "Game", ent: Edict) -> Any:
    """For cycleweap: the weapon after the current one in the command's
    list that can be switched to; else one without ammo, else one not had
    (for the message)."""
    if not ent or not ent.client:
        return None
    client = ent.client
    gi = game.gi
    num_weaps = gi.argc()
    if client.newweapon:
        current = client.newweapon.classname
    elif client.pers.weapon:
        current = client.pers.weapon.classname
    else:
        current = None
    i = 1
    if current:
        while i < num_weaps and not caseless_equal(current, gi.argv(i)):
            i += 1
        i += 1
        if i >= num_weaps:
            i = 1
    start = i
    fallbacks = [None, None]
    while True:
        classname = gi.argv(i)
        weapon = items.find_item_by_classname(game, classname)
        if weapon is not client.pers.weapon:
            found = _usable_weapon(game, client, classname, fallbacks)
            if found:
                return found
        i += 1
        if i >= num_weaps:
            i = 1
        if i == start:
            break
    return fallbacks[0] or fallbacks[1]


def _switch_to(game: "Game", ent: Edict, weapon: Any) -> bool:
    if ent.client.pers.inventory[game.items.index(weapon)] <= 0:
        _print(game, ent, "Out of item: %s\n", weapon.pickup_name)
        return False
    weapon.use(game, ent, weapon)
    return True


def cmd_cycleweap(game: "Game", ent: Edict) -> None:
    """cycleweap classname1 classname2 ...: the next of them that can be
    used."""
    if not ent:
        return
    num_weaps = game.gi.argc()
    if num_weaps <= 1:
        _print(game, ent, "Usage: cycleweap classname1 classname2 .. classnameN\n")
        return
    weapon = cycle_weapon(game, ent)
    if not weapon or not _switch_to(game, ent, weapon):
        return
    if num_weaps > 3 and ent.client.newweapon == weapon:
        _show_new_weapon(game, ent.client, 0.7)


def preferred_weapon(game: "Game", ent: Edict) -> Any:
    """For prefweap: the first weapon in the command's list that can be
    switched to; else one without ammo, else one not had."""
    if not ent or not ent.client:
        return None
    gi = game.gi
    fallbacks = [None, None]
    for i in range(1, gi.argc()):
        found = _usable_weapon(game, ent.client, gi.argv(i), fallbacks)
        if found:
            return found
    return fallbacks[0] or fallbacks[1]


def cmd_prefweap(game: "Game", ent: Edict) -> None:
    """prefweap classname1 classname2 ...: the first of them that can be
    used."""
    if not ent:
        return
    if game.gi.argc() <= 1:
        _print(game, ent, "Usage: prefweap classname1 classname2 .. classnameN\n")
        return
    weapon = preferred_weapon(game, ent)
    if weapon:
        _switch_to(game, ent, weapon)


# the commands still allowed in the intermission
ANYTIME: dict[str, Callable[["Game", Edict], None]] = {
    "players": cmd_players,
    "say": lambda game, ent: cmd_say(game, ent, False, False),
    "say_team": lambda game, ent: cmd_say(game, ent, True, False),
    "score": cmd_score,
    "help": cmd_help,
}
IN_GAME: dict[str, Callable[["Game", Edict], None]] = {
    "use": lambda game, ent: _inventory_item(game, ent, "use", "Item is not usable.\n"),
    "drop": lambda game, ent: _inventory_item(game, ent, "drop", "Item is not dropable.\n"),
    "give": cmd_give,
    "god": lambda game, ent: _toggle_flag(game, ent, FL_GODMODE, "godmode"),
    "notarget": lambda game, ent: _toggle_flag(game, ent, FL_NOTARGET, "notarget"),
    "noclip": cmd_noclip,
    "inven": cmd_inven,
    "invnext": lambda game, ent: _select_next(game, ent, -1),
    "invprev": lambda game, ent: _select_prev(game, ent, -1),
    "invnextw": lambda game, ent: _select_next(game, ent, IT_WEAPON),
    "invprevw": lambda game, ent: _select_prev(game, ent, IT_WEAPON),
    "invnextp": lambda game, ent: _select_next(game, ent, IT_POWERUP),
    "invprevp": lambda game, ent: _select_prev(game, ent, IT_POWERUP),
    "invuse": lambda game, ent: _selected_item(game, ent, "use", "No item to use.\n",
                                               "Item is not usable.\n"),
    "invdrop": lambda game, ent: _selected_item(game, ent, "drop", "No item to drop.\n",
                                                "Item is not dropable.\n"),
    "weapprev": lambda game, ent: _cycle_weapon(game, ent, -1),
    "weapnext": lambda game, ent: _cycle_weapon(game, ent, 1),
    "weaplast": cmd_weaplast,
    "kill": cmd_kill,
    "putaway": cmd_putaway,
    "wave": cmd_wave,
    "playerlist": cmd_playerlist,
    "teleport": cmd_teleport,
    "spawnentity": cmd_spawnentity,
    "spawnonstart": cmd_spawnonstart,
    "listentities": cmd_listentities,
    "cycleweap": cmd_cycleweap,
    "prefweap": cmd_prefweap,
}


def _command(table: dict[str, Callable[["Game", Edict], None]], name: str) -> Any:
    return next((run for key, run in table.items() if caseless_equal(name, key)), None)


def client_command(game: "Game", ent: Edict) -> None:
    """A player's command (not before it's in the game)."""
    if not ent or not ent.client:
        return
    name = game.gi.argv(0)
    run = _command(ANYTIME, name)
    if run:
        run(game, ent)
        return
    if game.level.intermissiontime:
        return
    run = _command(IN_GAME, name)
    if run:
        run(game, ent)
    else:
        cmd_say(game, ent, False, True)
