"""The engine object: the subsystems an engine owns, wired together.

It holds the cvars and the console commands so far; more subsystems move in
as they are reworked (see devdocs/pythonic_plan.md, step 3). The old modules
reach it through ``common.engine.engine`` until their callers are given the
engine directly.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from quake2.engine.commands import CommandSystem
from quake2.engine.cvars import CvarRegistry
from quake2.engine.frame_timing import FrameClock


@dataclass(slots=True)
class EngineHooks:
    """What the engine's subsystems need from the parts not yet reworked."""

    print_: Callable[[str], None]
    fatal_error: Callable[[str], None]
    server_running: Callable[[], bool]
    game_changed: Callable[[str], None]
    user_game_changed: Callable[[str], None]
    load_file: Callable[[str], bytes | None]
    milliseconds: Callable[[], int]
    forward_to_server: Callable[[], None]


class Engine:
    """An engine's cvars, commands and frame clock."""

    def __init__(self, hooks: EngineHooks) -> None:
        self.hooks = hooks
        self.clock = FrameClock()
        self.cvars = CvarRegistry(print_=hooks.print_, server_running=hooks.server_running,
                                  game_changed=hooks.game_changed,
                                  user_game_changed=hooks.user_game_changed)
        cvars = self.cvars
        self.commands = CommandSystem(
            print_=hooks.print_, error=hooks.fatal_error,
            cvar_string=cvars.string, cvar_command=cvars.command,
            cvar_names=lambda: [var.name for var in cvars.vars],
            load_file=hooks.load_file, milliseconds=hooks.milliseconds,
            forward_to_server=hooks.forward_to_server)

    def register_cvar_commands(self) -> None:
        """Clears the cvars, and adds their console commands (set, cvarlist, ...)."""
        self.cvars.clear()
        for name, command in self.cvars.commands().items():
            self.commands.add_command(
                name, lambda command=command: command(list(self.commands.argv)))


def _hooks() -> EngineHooks:
    # The parts of the engine not yet reworked, imported when called: they
    # import the modules that use this one.
    def print_(text: str) -> None:
        from quake2.engine import printing
        printing.printf(text)

    def fatal_error(text: str) -> None:
        from quake2.engine import printing, shared
        printing.error(shared.ERR_FATAL, text)

    def server_running() -> bool:
        from quake2.engine import printing
        return bool(printing.server_state())

    def game_changed(game: str) -> None:
        from quake2.engine import filesystem
        filesystem.fs.build_game_search_path(game)

    def user_game_changed(game: str) -> None:
        from quake2.engine import frame
        frame.state.user_given_game = game

    def load_file(name: str) -> bytes | None:
        from quake2.engine import filesystem
        length, data = filesystem.load_file(name)
        return None if data is None else bytes(data[:length])

    def milliseconds() -> int:
        from quake2.platform import system
        return system.milliseconds()

    def forward_to_server() -> None:
        from quake2.client import network
        network.forward_to_server()

    return EngineHooks(print_, fatal_error, server_running, game_changed, user_game_changed,
                       load_file, milliseconds, forward_to_server)


# The process's engine (a single one until the server and client take it as a
# parameter).
engine = Engine(_hooks())
