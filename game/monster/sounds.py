"""A monster's sounds: the indexes its spawn looks up (the C's statics), and
Yamagi's footsteps.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from common.header import shared
from common.shared import rand
from game import g_main


class Sounds:
    """The sounds by name (``sounds.pain``), 0 until the spawn loads them."""

    def __init__(self, **paths: str) -> None:
        self._paths = paths
        self._indexes = dict.fromkeys(paths, 0)

    def load(self, *names: str) -> None:
        """Looks the sounds up, in the order given (all, in their order, if none):
        the order is the configstrings'."""
        for name in names or self._paths:
            self._indexes[name] = g_main.gi.soundindex(self._paths[name])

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

    def load(self) -> None:
        self.indexes = [g_main.gi.soundindex(path) for path in self.paths]

    def play(self, ent: Any) -> None:
        if not g_main.g_monsterfootsteps.value:
            return
        if 0 in self.indexes:
            self.load()
        sound = self.indexes[rand.randk() % len(self.indexes)]
        g_main.gi.sound(ent, shared.CHAN_BODY, sound, self.volume, shared.ATTN_NORM, 0)
