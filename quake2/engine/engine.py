"""The engine object: the subsystems an engine owns, wired together.

It holds the cvars, the console commands and the frame clock, and makes the
other subsystems (the file system, the collision model, the network, ...)
when first used. The modules reach it through ``quake2.engine.engine.engine``
until their callers are given the engine directly.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from quake2.engine.commands import CommandSystem
from quake2.engine.cvars import CvarRegistry
from quake2.engine.frame_timing import FrameClock

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.collision import CollisionModel
    from quake2.engine.command_line import CommandLine
    from quake2.engine.filesystem import EngineFileSystem
    from quake2.engine.frame import FrameCvars, FrameState, MainLoop
    from quake2.engine.messages import SizeBuffer
    from quake2.engine.netchan import Netchan
    from quake2.engine.player_movement import PlayerMovement
    from quake2.engine.printing import ConsoleOutput
    from quake2.engine.zone import Zone
    from quake2.platform.network import Network
    from quake2.platform.system import Platform
    from quake2.server.main import Server
    from quake2.shared.rand import Kiss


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
    """An engine's cvars, commands, frame clock and subsystems."""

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

    # The subsystems below are made when first used: their modules import this
    # one (for the cvars and commands), so they can't be made with it.

    @functools.cached_property
    def collision(self) -> CollisionModel:
        """The server's map, which a local client shares, as the C's globals
        (Yamagi's CM_ functions)."""
        from quake2.engine.collision import CollisionModel

        return CollisionModel(self)

    @functools.cached_property
    def net_message(self) -> SizeBuffer:
        """The packet the client or the server last read: one for the process,
        as the C's (each reads its packets in turn)."""
        from quake2.engine import protocol
        from quake2.engine.messages import SizeBuffer

        message = SizeBuffer()
        message.maxsize = protocol.MAX_MSGLEN
        return message

    @functools.cached_property
    def memory(self) -> Zone:
        """The game's tagged allocations (Yamagi's Z_ functions)."""
        from quake2.engine.zone import Zone

        return Zone()

    @functools.cached_property
    def filesystem(self) -> EngineFileSystem:
        """The search path, the game directory and the open files."""
        from quake2.engine.filesystem import EngineFileSystem

        return EngineFileSystem(self)

    @functools.cached_property
    def frame_cvars(self) -> FrameCvars:
        """The main loop's cvars."""
        from quake2.engine.frame import FrameCvars

        return FrameCvars()

    @functools.cached_property
    def loop(self) -> MainLoop:
        """The start-up and the frames."""
        from quake2.engine.frame import MainLoop

        return MainLoop(self)

    @functools.cached_property
    def netchan(self) -> Netchan:
        """The network channels' sending and receiving, and where the last
        packet came from."""
        from quake2.engine.netchan import Netchan

        return Netchan(self)

    @functools.cached_property
    def movement(self) -> PlayerMovement:
        """The player's movement, which the client and the server take
        turns with."""
        from quake2.engine.player_movement import PlayerMovement

        return PlayerMovement(self)

    @functools.cached_property
    def frame_state(self) -> FrameState:
        """The main loop's state: the time, the game asked for, host_speeds'."""
        from quake2.engine.frame import FrameState

        return FrameState()

    @functools.cached_property
    def command_line(self) -> CommandLine:
        """The command line, as the program was given it."""
        from quake2.engine.command_line import CommandLine

        return CommandLine()

    @functools.cached_property
    def output(self) -> ConsoleOutput:
        """Where printing goes: the console, stdout, the log and redirects."""
        from quake2.engine.printing import ConsoleOutput

        return ConsoleOutput(self)

    @functools.cached_property
    def random(self) -> Kiss:
        """The engine's random numbers (Yamagi's KISS generator)."""
        from quake2.shared import rand

        return rand.generator()

    @functools.cached_property
    def network(self) -> Network:
        """The sockets and the loopback."""
        from quake2.platform.network import Network

        return Network(self)

    @functools.cached_property
    def platform(self) -> Platform:
        """The platform layer's state: the config directory, stdin, the clock."""
        from quake2.platform.system import Platform

        return Platform()

    # The client and the server the engine runs: the process's (Yamagi's
    # engine is linked with one of each). Reached here, so the engine's
    # modules don't import theirs.

    @functools.cached_property
    def client(self) -> Client:
        """The client: started, run each frame and told of errors and game
        changes."""
        from quake2.client import main

        return main.client

    @functools.cached_property
    def server(self) -> Server:
        """The server: started, run each frame and shut down on errors."""
        from quake2.server import main

        return main.server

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
        from quake2.engine import printing
        from quake2.engine.protocol import ERR_FATAL
        printing.error(ERR_FATAL, text)

    def server_running() -> bool:
        from quake2.engine import printing
        return bool(printing.server_state())

    def game_changed(game: str) -> None:
        engine.filesystem.build_game_search_path(game)

    def user_game_changed(game: str) -> None:
        engine.frame_state.user_given_game = game

    def load_file(name: str) -> bytes | None:
        from quake2.engine import filesystem
        length, data = filesystem.load_file(name)
        return None if data is None else bytes(data[:length])

    def milliseconds() -> int:
        from quake2.platform import system
        return system.milliseconds()

    def forward_to_server() -> None:
        engine.client.connection.forward_to_server()

    return EngineHooks(print_, fatal_error, server_running, game_changed, user_game_changed,
                       load_file, milliseconds, forward_to_server)


# The process's engine (a single one until the server and client take it as a
# parameter).
engine = Engine(_hooks())
