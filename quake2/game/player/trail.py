"""The player's trail (Yamagi's player/trail.c): the last spots the player
stood on, which a monster that has lost sight of them follows. There's no
trail in deathmatch.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np

from quake2.game import utils
from quake2.game.edict import Edict
from quake2.game.monsters import ai

if TYPE_CHECKING:
    from quake2.game.main import Game

TRAIL_LENGTH = 8  # a power of 2: the indices wrap with a mask


def _next(index: int) -> int:
    return (index + 1) & (TRAIL_LENGTH - 1)


def _previous(index: int) -> int:
    return (index - 1) & (TRAIL_LENGTH - 1)


class PlayerTrail:
    """A ring of marker entities, the oldest at ``head``."""

    def __init__(self) -> None:
        self.markers: list[Edict | None] = [None] * TRAIL_LENGTH
        self.head = 0
        self.active = False

    def init(self, game: "Game") -> None:
        """Spawns the markers, at each level's start."""
        if int(game.deathmatch.value):
            return
        for index in range(TRAIL_LENGTH):
            marker = self.markers[index] = utils.spawn(game)
            marker.classname = "player_trail"
        self.head = 0
        self.active = True

    def add(self, game: "Game", spot: np.ndarray) -> None:
        """Drops the oldest marker at spot, facing away from the one before."""
        if not self.active:
            return
        marker = self.markers[self.head]
        marker.s.origin[:] = spot
        marker.timestamp = game.level.time
        previous = self.markers[_previous(self.head)]
        marker.s.angles[1] = utils.vector_to_yaw(spot - previous.s.origin)
        self.head = _next(self.head)

    def _first_newer(self, monster: Edict) -> int:
        """The oldest marker dropped after the monster last reached one."""
        index = self.head
        for _ in range(TRAIL_LENGTH):
            if self.markers[index].timestamp > monster.monsterinfo.trail_time:
                break
            index = _next(index)
        return index

    def pick_first(self, game: "Game", monster: Edict) -> Edict | None:
        """The marker to head for: that one or the one before, if the monster
        can see it."""
        if monster is None or not self.active:
            return None
        index = self._first_newer(monster)
        if ai.visible(game, monster, self.markers[index]):
            return self.markers[index]
        if ai.visible(game, monster, self.markers[_previous(index)]):
            return self.markers[_previous(index)]
        return self.markers[index]

    def pick_next(self, monster: Edict) -> Edict | None:
        if monster is None or not self.active:
            return None
        return self.markers[self._first_newer(monster)]

    def last_spot(self) -> Edict:
        return self.markers[_previous(self.head)]


# Module state, as the game's, until the game's state is an object
trail = PlayerTrail()
