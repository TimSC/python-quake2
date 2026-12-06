"""The game's server commands (Yamagi's g_svcmds.c), run by the console's
``sv`` command: the IP filter list (``sv addip``, ``removeip``, ``listip``,
``writeip``) and ``sv test``.

A filter is an address of up to four numbers; each part that isn't 0 must
match. With ``filterban`` 1 (the default) the filtered addresses are banned,
with 0 they are the only ones let in.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from quake2.engine.shared import PRINT_HIGH
from quake2.engine.text import caseless_equal
from quake2.game.local import GAMEVERSION

if TYPE_CHECKING:
    from quake2.game.main import Game

MAX_IPFILTERS = 1024
FREE = 0xFFFFFFFF  # a removed filter's compare: its slot is free for the next addip


@dataclass(slots=True)
class IpFilter:
    # the address's bytes as a little-endian number, as the C's (unsigned *) cast
    mask: int = 0
    compare: int = 0


def _print(game: "Game", text: str) -> None:
    game.gi.cprintf(None, PRINT_HIGH, text)


def _parts(address: str) -> list[int]:
    """The numbers of a dotted address, up to four; each wraps to a byte as the
    C's. Stops at a ':' (the port)."""
    parts = []
    number = 0
    for char in address:
        if char.isdigit():
            number = number * 10 + int(char)
            continue
        parts.append(number & 0xFF)
        number = 0
        if char == ":" or len(parts) == 4:
            return parts
    parts.append(number & 0xFF)
    return parts[:4]


def _as_number(parts: list[int]) -> int:
    return int.from_bytes(bytes(parts).ljust(4, b"\0"), "little")


def _octets(number: int) -> bytes:
    return number.to_bytes(4, "little")


def string_to_filter(game: "Game", text: str) -> IpFilter | None:
    """A filter from its address, or None (and a message) if it's bad: each of
    up to four parts must start with a digit; one character, any, separates
    them."""
    parts = []
    rest = text
    while len(parts) < 4:
        digits = len(rest) - len(rest.lstrip("0123456789"))
        if not digits:
            _print(game, f"Bad filter address: {rest}\n")
            return None
        parts.append(int(rest[:digits]) & 0xFF)
        if digits == len(rest):
            break
        rest = rest[digits + 1 :]
    mask = [255 if part else 0 for part in parts]
    return IpFilter(_as_number(mask), _as_number(parts))


class IpFilterList:
    """The filters. Kept for the whole run of the game, as the C's statics: a
    new map keeps them."""

    def __init__(self) -> None:
        self.filters: list[IpFilter] = []

    def is_banned(self, game: "Game", address: str) -> bool:
        """Whether a client connecting from an address (the userinfo's "ip")
        is kept out."""
        number = _as_number(_parts(address))
        matched = any(number & f.mask == f.compare for f in self.filters)
        return matched == bool(game.filterban.value)

    def add(self, game: "Game", text: str) -> None:
        slot = next((f for f in self.filters if f.compare == FREE), None)
        if slot is None:
            if len(self.filters) == MAX_IPFILTERS:
                _print(game, "IP filter list is full\n")
                return
            slot = IpFilter()
            self.filters.append(slot)
        parsed = string_to_filter(game, text)
        if parsed is None:
            slot.compare = FREE
        else:
            slot.mask, slot.compare = parsed.mask, parsed.compare

    def remove(self, game: "Game", text: str) -> None:
        parsed = string_to_filter(game, text)
        if parsed is None:
            return
        for i, f in enumerate(self.filters):
            if f == parsed:
                del self.filters[i]
                _print(game, "Removed.\n")
                return
        _print(game, f"Didn't find {text}.\n")

    def list(self, game: "Game") -> None:
        _print(game, "Filter list:\n")
        for f in self.filters:
            _print(game, ".".join(f"{octet:3}" for octet in _octets(f.compare)) + "\n")

    def write(self, game: "Game") -> None:
        """Write the list as commands, to be exec'd, to listip.cfg in the
        game's directory (relative to the working directory, as Yamagi)."""
        game_dir = game.gi.cvar("game", "", 0)
        name = f"{game_dir.string or GAMEVERSION}/listip.cfg"
        _print(game, f"Writing {name}.\n")
        lines = [f"set filterban {int(game.filterban.value)}\n"]
        lines += [f"sv addip {'.'.join(map(str, _octets(f.compare)))}\n" for f in self.filters]
        try:
            with open(name, "wb") as file:
                file.write("".join(lines).encode())
        except OSError:
            _print(game, f"Couldn't open {name}\n")


ip_filters = IpFilterList()


def _with_address(game: "Game", command: str, usage: str) -> None:
    if game.gi.argc() < 3:
        _print(game, usage)
        return
    getattr(ip_filters, command)(game, game.gi.argv(2))


COMMANDS = {
    "test": lambda game: _print(game, "Svcmd_Test_f()\n"),
    "addip": lambda game: _with_address(game, "add", "Usage:  addip <ip-mask>\n"),
    "removeip": lambda game: _with_address(game, "remove", "Usage:  sv removeip <ip-mask>\n"),
    "listip": lambda game: ip_filters.list(game),
    "writeip": lambda game: ip_filters.write(game),
}


def server_command(game: "Game") -> None:
    """The game's part of the console's ``sv`` command."""
    cmd = game.gi.argv(1)
    for name, run in COMMANDS.items():
        if caseless_equal(cmd, name):
            run(game)
            return
    _print(game, f'Unknown server command "{cmd}"\n')
