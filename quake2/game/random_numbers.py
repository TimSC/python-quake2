"""The game's random numbers, from its own generator (``game.random``),
as Yamagi's game/header/local.h's random() and crandom() macros.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from quake2.game.main import Game

def random(game: "Game") -> Any:
    """0 to 1, as the C's ((randk() & 0x7fff) / (float)0x7fff): a float32."""
    return (game.random.randk() & 0x7FFF) / np.float32(0x7FFF)


def crandom(game: "Game") -> Any:
    """-1 to 1."""
    return 2.0 * (random(game) - 0.5)
