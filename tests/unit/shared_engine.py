"""The engine the unit tests share: one for the test process, as the game
has one, with the printing sent to it (``conftest`` imports this first)."""

from quake2.engine import printing
from quake2.engine.engine import Engine

engine = Engine()
printing.install(engine.output)
