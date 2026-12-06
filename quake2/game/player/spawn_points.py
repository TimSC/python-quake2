"""The players' spawn points (from Yamagi's player/client.c): the spot
entities, the coop fixes for the original maps, and choosing where a
player starts.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import utils
from quake2.game.edict import Edict
from quake2.game.entities import misc
from quake2.game.player import client
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.game_api import DF_SPAWN_FARTHEST
from quake2.shared.text import caseless_equal

if TYPE_CHECKING:
    from quake2.game.main import Game

# the maps whose coop spots need fixing: the gross hack's
COOP_SPOT_FIX_MAPS = ("jail2", "jail4", "mintro", "mine1", "mine2", "mine3", "mine4", "lab",
                      "boss1", "fact1", "fact3", "waste1", "biggun", "space", "command",
                      "power2", "strike", "city2")
# maps with no unnamed info_player_start: (map, the spot to copy one from)
UNNAMED_SPAWNS = (("mine1", "mintro"), ("mine2", "mine1"), ("mine3", "mine2a"),
                  ("mine4", "mine3"), ("power2", "power1"), ("waste1", "power2"),
                  ("waste2", "waste1"), ("city2", "city2NL"))


def fix_coop_spots(game: "Game", self: Edict) -> None:
    """Gives a coop spot the name of the start it's by (an ugly fix of some maps)."""
    if self is None:
        return
    spot = None
    while True:
        spot = utils.find(game, spot, "classname", "info_player_start")
        if not spot:
            return
        if not spot.targetname:
            continue
        if vectors.vector_length(self.s.origin - spot.s.origin) < 550:
            if not self.targetname or not caseless_equal(self.targetname, spot.targetname):
                self.targetname = spot.targetname
            return


def create_coop_spots(game: "Game", self: Edict) -> None:
    """Security has no coop spots: three by the jail."""
    if self is None or not client.mapname_is(game, "security"):
        return
    for x in (188 - 64, 188 + 64, 188 + 128):
        spot = utils.spawn(game)
        spot.classname = "info_player_coop"
        spot.s.origin[0] = x
        spot.s.origin[1] = -164
        spot.s.origin[2] = 80
        spot.targetname = "jail3"
        spot.s.angles[1] = 90


def _create_unnamed_spawnpoint(game: "Game", self: Edict, mapname: str, spotname: str) -> None:
    if not client.mapname_is(game, mapname):
        return
    if not self.targetname or not caseless_equal(self.targetname, spotname):
        return
    spot = utils.spawn_optional(game)
    if not spot:
        return
    spot.classname = "info_player_start"
    vectors.vector_copy(self.s.origin, spot.s.origin)
    spot.s.angles[1] = self.s.angles[1]


def create_unnamed_spawn(game: "Game", self: Edict) -> None:
    """Some maps have no unnamed start, where a map loaded from the console
    starts the player: one where the previous map's would put them."""
    if self is None:
        return
    for mapname, spotname in UNNAMED_SPAWNS:
        _create_unnamed_spawnpoint(game, self, mapname, spotname)


def spawn_info_player_start(game: "Game", self: Edict) -> None:
    """QUAKED info_player_start (1 0 0) (-16 -16 -24) (16 16 32): a level's start."""
    if self is None:
        return
    self.think = create_unnamed_spawn
    self.nextthink = game.level.time + FRAMETIME
    if game.coop.value and client.mapname_is(game, "security"):
        self.think = create_coop_spots  # one of the gross, ugly, disgusting hacks
        self.nextthink = game.level.time + FRAMETIME


def spawn_info_player_deathmatch(game: "Game", self: Edict) -> None:
    """QUAKED info_player_deathmatch (1 0 1) (-16 -16 -24) (16 16 32)."""
    if self is None:
        return
    if not int(game.deathmatch.value):
        utils.free_edict(game, self)
        return
    misc.spawn_misc_teleporter_dest(game, self)


def spawn_info_player_coop(game: "Game", self: Edict) -> None:
    """QUAKED info_player_coop (1 0 1) (-16 -16 -24) (16 16 32)."""
    if self is None:
        return
    if not int(game.coop.value):
        utils.free_edict(game, self)
        return
    if any(client.mapname_is(game, name) for name in COOP_SPOT_FIX_MAPS):
        self.think = fix_coop_spots
        self.nextthink = game.level.time + FRAMETIME


def spawn_info_player_intermission(game: "Game", self: Edict) -> None:
    """QUAKED info_player_intermission (1 0 1) (-16 -16 -24) (16 16 32)."""


def players_range_from_spot(game: "Game", spot: Edict) -> float:
    """The distance to the nearest living player."""
    if spot is None:
        return 0.0
    best = 9999999
    for player in client.player_edicts(game):
        if not player.inuse or player.health <= 0:
            continue
        distance = vectors.vector_length(spot.s.origin - player.s.origin)
        if distance < best:
            best = distance
    return best


def _deathmatch_spots(game: "Game", spot: Edict | None = None) -> Edict | None:
    return utils.find(game, spot, "classname", "info_player_deathmatch")


def select_random_deathmatch_spawn_point(game: "Game") -> Edict | None:
    """A random spot, but not the two nearest a player (with more than two)."""
    spot = spot1 = spot2 = None
    range1 = range2 = 99999
    count = 0
    while (spot := _deathmatch_spots(game, spot)):
        count += 1
        distance = players_range_from_spot(game, spot)
        if distance < range1:
            range1, spot1 = distance, spot
        elif distance < range2:
            range2, spot2 = distance, spot
    if not count:
        return None
    if count <= 2:
        spot1 = spot2 = None
    else:
        count -= bool(spot1) + bool(spot2)

    selection = game.random.randk() % count
    spot = None
    # the C's do { ... } while (selection--): the port stopped a spot early,
    # and could pick one of the two nearest
    while True:
        spot = _deathmatch_spots(game, spot)
        if spot is spot1 or spot is spot2:
            selection += 1
        if selection == 0:
            return spot
        selection -= 1


def select_farthest_deathmatch_spawn_point(game: "Game") -> Edict | None:
    best_spot = None
    best_distance = 0
    spot = None
    while (spot := _deathmatch_spots(game, spot)):
        distance = players_range_from_spot(game, spot)
        if distance > best_distance:
            best_spot, best_distance = spot, distance
    # a player on every spot: someone gets telefragged
    return best_spot or _deathmatch_spots(game)


def select_deathmatch_spawn_point(game: "Game") -> Edict | None:
    if int(game.dmflags.value) & DF_SPAWN_FARTHEST:
        return select_farthest_deathmatch_spawn_point(game)
    return select_random_deathmatch_spawn_point(game)


def select_coop_spawn_point(game: "Game", ent: Edict) -> Edict | None:
    """The nth coop spot named for the spawn point, for the nth player; the
    first player takes the normal start."""
    if ent is None:
        return None
    index = client.number(game, ent) - 1
    if not index:
        return None
    spot = None
    while True:  # four coop spots by each spawn point, it's assumed
        spot = utils.find(game, spot, "classname", "info_player_coop")
        if not spot:
            return None
        if caseless_equal(game.persistent.spawnpoint, spot.targetname or ""):
            index -= 1
            if not index:
                return spot


def _single_player_start(game: "Game") -> Edict | None:
    """The start named for the spawn point (an unnamed one without a spawn point)."""
    spawnpoint = game.persistent.spawnpoint
    spot = None
    while (spot := utils.find(game, spot, "classname", "info_player_start")):
        if not spawnpoint and not spot.targetname:
            return spot
        if spawnpoint and spot.targetname and caseless_equal(spawnpoint, spot.targetname):
            return spot
    if not spawnpoint:
        # no unnamed one: any
        spot = utils.find(game, None, "classname", "info_player_start")
    if not spot:
        game.gi.error(f"Couldn't find spawn point {spawnpoint}\n")
    return spot


def select_spawn_point(game: "Game", ent: Edict, origin: Any, angles: Any) -> None:
    vectors.vector_clear(origin)
    vectors.vector_clear(angles)
    if ent is None:
        return
    spot = None
    if int(game.deathmatch.value):
        spot = select_deathmatch_spawn_point(game)
    elif int(game.coop.value):
        spot = select_coop_spawn_point(game, ent)
    if not spot:
        spot = _single_player_start(game)
        if not spot:
            return

    # In coop, with no coop spot found (a map's bug, or a map loaded from
    # the console), one within 550 units
    if game.coop.value:
        index = game.persistent.clients.index(ent.client)
        if caseless_equal(spot.classname, "info_player_start") and index != 0:
            counter = 0
            while counter < 3:
                # FIXME: as in the C, the search starts again each pass, so
                # this never ends if the first coop spot is 550 or more away
                coop_spot = utils.find(game, None, "classname", "info_player_coop")
                if not coop_spot:
                    break
                distance = np.zeros(3, dtype=np.float32)
                vectors.vector_subtract(coop_spot.s.origin, spot.s.origin, distance)
                if vectors.vector_length(distance) < 550:
                    if index == counter:
                        spot = coop_spot
                        break
                    counter += 1

    vectors.vector_copy(spot.s.origin, origin)
    origin[2] += 9
    vectors.vector_copy(spot.s.angles, angles)
