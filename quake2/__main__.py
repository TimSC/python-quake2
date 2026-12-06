"""``python -m quake2``: starts the game with Yamagi Quake II's command line."""

import sys

from quake2.engine.engine import Engine
from quake2.platform import system

# only when run: importing this module (as tests/check_static does) mustn't
# start the game
if __name__ == "__main__":
    sys.exit(system.main(Engine()))
