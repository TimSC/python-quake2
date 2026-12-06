"""A monster's sounds: the indexes its spawn looks up (the C's statics), and
Yamagi's footsteps.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

from quake2.game.edict import Edict
from quake2.shared.game_api import ATTN_NORM, CHAN_BODY

if TYPE_CHECKING:
    from quake2.game.main import Game


class Sounds:
    """The sounds by name (``sounds.pain``), 0 until the spawn loads them."""

    def __init__(self, **paths: str) -> None:
        self._paths = paths
        self._indexes = dict.fromkeys(paths, 0)

    def load(self, game: "Game", *names: str) -> None:
        """Looks the sounds up, in the order given (all, in their order, if none):
        the order is the configstrings'."""
        for name in names or self._paths:
            self._indexes[name] = game.gi.soundindex(self._paths[name])

    def __getattr__(self, name: str) -> int:
        try:
            return self._indexes[name]
        except KeyError:
            raise AttributeError(name) from None


class Footsteps:
    """Yamagi's monster footsteps (g_monsterfootsteps): one of the sounds at
    random. They are looked up at the first step, so save games made before
    them still play them; a spawn looks them up again."""

    def __init__(self, *paths: str, volume: float = 1.0) -> None:
        self.paths = paths
        self.volume = volume
        self.indexes = [0] * len(paths)

    def reset(self) -> None:
        self.indexes = [0] * len(self.paths)

    def load(self, game: "Game") -> None:
        self.indexes = [game.gi.soundindex(path) for path in self.paths]

    def play(self, game: "Game", ent: Edict) -> None:
        if not game.g_monsterfootsteps.value:
            return
        if 0 in self.indexes:
            self.load(game)
        sound = self.indexes[game.random.randk() % len(self.indexes)]
        game.gi.sound(ent, CHAN_BODY, sound, self.volume, ATTN_NORM, 0)
