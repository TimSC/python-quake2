"""The monsters' animations as data (the C's mframe_t and mmove_t).

A move is a run of the model's frames. Each frame has the AI function that
moves the monster that frame (with its distance) and a think, the move a
function to call when it ends. The moves are named in the save games, so they
keep their C names (``soldier_move_run``, ...).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from quake2.game.edict import Edict

if TYPE_CHECKING:
    from quake2.game.main import Game

AiFunction = Callable[["Game", Any, float], None]
Think = Callable[["Game", Edict], None]


@dataclass(slots=True, frozen=True)
class Frame:
    ai: AiFunction | None
    dist: float = 0
    think: Think | None = None


@dataclass(slots=True, eq=False)
class Move:
    """Frames first_frame to last_frame of the model, then end. Compared by
    identity: the save games find a move by its name."""

    first_frame: int
    last_frame: int
    frames: list[Frame]
    end: Think | None = None


def frames(ai: AiFunction | None, *dists: float, count: int = 0,
           think: Mapping[int, Think] | None = None) -> list[Frame]:
    """Frames with one AI function: a distance each (padded with 0 to count),
    and the thinks by the frame's index."""
    padded = list(dists) + [0] * (count - len(dists))
    thinks = think or {}
    return [Frame(ai, dist, thinks.get(index)) for index, dist in enumerate(padded)]
