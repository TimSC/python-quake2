"""The engine object: the subsystems an engine owns, wired together.

It holds the cvars, the console commands and the frame clock, and makes the
other subsystems (the file system, the collision model, the network, ...)
when first used. The program makes one (``platform.system.main``) and passes
it to the server and the client, which pass it to their parts.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from quake2.engine import printing, protocol
from quake2.engine.collision import CollisionModel
from quake2.engine.command_line import CommandLine
from quake2.engine.commands import CommandSystem
from quake2.engine.cvars import CvarRegistry
from quake2.engine.filesystem import EngineFileSystem
from quake2.engine.frame import FrameCvars, FrameState, MainLoop
from quake2.engine.frame_timing import FrameClock
from quake2.engine.messages import SizeBuffer
from quake2.engine.netchan import Netchan
from quake2.engine.player_movement import PlayerMovement
from quake2.engine.printing import ConsoleOutput
from quake2.engine.protocol import ERR_FATAL
from quake2.engine.zone import Zone
from quake2.platform import system
from quake2.platform.network import Network
from quake2.shared import rand
from quake2.shared.rand import Kiss

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.server.main import Server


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

    def __init__(self, hooks: EngineHooks | None = None) -> None:
        """The hooks are the engine's own (the printing, the file system, the
        client) unless a test gives its own."""
        if hooks is None:
            hooks = _hooks(self)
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

    # The subsystems below are made when first used, so a test that needs only
    # the cvars and the commands makes only those.

    @functools.cached_property
    def collision(self) -> CollisionModel:
        """The server's map, which a local client shares, as the C's globals
        (Yamagi's CM_ functions)."""
        return CollisionModel(self)

    @functools.cached_property
    def net_message(self) -> SizeBuffer:
        """The packet the client or the server last read: one for the process,
        as the C's (each reads its packets in turn)."""

        message = SizeBuffer()
        message.maxsize = protocol.MAX_MSGLEN
        return message

    @functools.cached_property
    def memory(self) -> Zone:
        """The game's tagged allocations (Yamagi's Z_ functions)."""
        return Zone()

    @functools.cached_property
    def filesystem(self) -> EngineFileSystem:
        """The search path, the game directory and the open files."""
        return EngineFileSystem(self)

    @functools.cached_property
    def frame_cvars(self) -> FrameCvars:
        """The main loop's cvars."""
        return FrameCvars()

    @functools.cached_property
    def loop(self) -> MainLoop:
        """The start-up and the frames."""
        return MainLoop(self)

    @functools.cached_property
    def netchan(self) -> Netchan:
        """The network channels' sending and receiving, and where the last
        packet came from."""
        return Netchan(self)

    @functools.cached_property
    def movement(self) -> PlayerMovement:
        """The player's movement, which the client and the server take
        turns with."""

        return PlayerMovement(self)

    @functools.cached_property
    def frame_state(self) -> FrameState:
        """The main loop's state: the time, the game asked for, host_speeds'."""
        return FrameState()

    @functools.cached_property
    def command_line(self) -> CommandLine:
        """The command line, as the program was given it."""
        return CommandLine()

    @functools.cached_property
    def output(self) -> ConsoleOutput:
        """Where printing goes: the console, stdout, the log and redirects."""
        return ConsoleOutput(self)

    @functools.cached_property
    def random(self) -> Kiss:
        """The engine's random numbers (Yamagi's KISS generator)."""

        return rand.generator()

    @functools.cached_property
    def network(self) -> Network:
        """The sockets and the loopback."""
        return Network(self)

    # The client and the server the engine runs (Yamagi's engine is linked
    # with one of each). Made here, so the engine's modules don't import
    # theirs.

    @functools.cached_property
    def client(self) -> Client:
        """The client: started, run each frame and told of errors and game
        changes."""
        from quake2.client.main import Client

        return Client(self)

    @functools.cached_property
    def server(self) -> Server:
        """The server: started, run each frame and shut down on errors."""
        from quake2.server.main import Server

        return Server(self)

    def register_cvar_commands(self) -> None:
        """Clears the cvars, and adds their console commands (set, cvarlist, ...)."""
        self.cvars.clear()
        for name, command in self.cvars.commands().items():
            self.commands.add_command(
                name, lambda command=command: command(list(self.commands.argv)))


def _hooks(engine: Engine) -> EngineHooks:
    # What the cvars and the commands need from the rest of the engine.
    def print_(text: str) -> None:
        printing.printf(text)

    def fatal_error(text: str) -> None:
        printing.error(ERR_FATAL, text)

    def server_running() -> bool:
        return bool(engine.frame_state.server_state)

    def game_changed(game: str) -> None:
        engine.filesystem.build_game_search_path(game)

    def user_game_changed(game: str) -> None:
        engine.frame_state.user_given_game = game

    def load_file(name: str) -> bytes | None:
        length, data = engine.filesystem.load_file(name)
        return None if data is None else bytes(data[:length])

    def milliseconds() -> int:
        return system.milliseconds()

    def forward_to_server() -> None:
        engine.client.connection.forward_to_server()

    return EngineHooks(print_, fatal_error, server_running, game_changed, user_game_changed,
                       load_file, milliseconds, forward_to_server)

