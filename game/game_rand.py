"""
Q2PORT: the game's own copy of common/shared/rand.py.

Yamagi builds the game library with its own copy of rand.c (Game-Source
in CMakeLists.txt), so the game's KISS generator is separate from the
engine's: GetGameAPI seeds the game's, frame.c seeds the engine's, and
neither draws from the other. Python imports a module once, so this loads
rand.py a second time, as the game's copy. The game imports it as `rand`:

	from game.game_rand import rand
"""
from __future__ import annotations

import importlib.util
import os

_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
	"common", "shared", "rand.py")
_spec = importlib.util.spec_from_file_location("game.game_rand.rand", _path)
rand = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rand)


def reset():
	"""A freshly loaded library's statics: all zero (rand.c's QARY, j,
	carry, xs and cng), as Sys_GetGameAPI gives after Sys_UnloadGame."""
	rand.QARY[:] = 0
	rand.j = 0
	rand.carry = 0
	rand.xs = 0
	rand.cng = 0
