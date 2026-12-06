"""The game's server commands (Yamagi's g_svcmds.c), run by the console's
``sv`` command: the IP filter list (``sv addip``, ``removeip``, ``listip``,
``writeip``) and ``sv test``.

A filter is an address of up to four numbers; each part that isn't 0 must
match. With ``filterban`` 1 (the default) the filtered addresses are banned,
with 0 they are the only ones let in.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass

from quake2.engine.shared import PRINT_HIGH
from quake2.engine.text import caseless_equal
from quake2.game import main
from quake2.game.local import GAMEVERSION

MAX_IPFILTERS = 1024
FREE = 0xFFFFFFFF  # a removed filter's compare: its slot is free for the next addip


@dataclass(slots=True)
class IpFilter:
    # the address's bytes as a little-endian number, as the C's (unsigned *) cast
    mask: int = 0
    compare: int = 0


def _print(text: str) -> None:
    main.game.gi.cprintf(None, PRINT_HIGH, text)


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


def string_to_filter(text: str) -> IpFilter | None:
    """A filter from its address, or None (and a message) if it's bad: each of
    up to four parts must start with a digit; one character, any, separates
    them."""
    parts = []
    rest = text
    while len(parts) < 4:
        digits = len(rest) - len(rest.lstrip("0123456789"))
        if not digits:
            _print(f"Bad filter address: {rest}\n")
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

    def is_banned(self, address: str) -> bool:
        """Whether a client connecting from an address (the userinfo's "ip")
        is kept out."""
        number = _as_number(_parts(address))
        matched = any(number & f.mask == f.compare for f in self.filters)
        return matched == bool(main.game.filterban.value)

    def add(self, text: str) -> None:
        slot = next((f for f in self.filters if f.compare == FREE), None)
        if slot is None:
            if len(self.filters) == MAX_IPFILTERS:
                _print("IP filter list is full\n")
                return
            slot = IpFilter()
            self.filters.append(slot)
        parsed = string_to_filter(text)
        if parsed is None:
            slot.compare = FREE
        else:
            slot.mask, slot.compare = parsed.mask, parsed.compare

    def remove(self, text: str) -> None:
        parsed = string_to_filter(text)
        if parsed is None:
            return
        for i, f in enumerate(self.filters):
            if f == parsed:
                del self.filters[i]
                _print("Removed.\n")
                return
        _print(f"Didn't find {text}.\n")

    def list(self) -> None:
        _print("Filter list:\n")
        for f in self.filters:
            _print(".".join(f"{octet:3}" for octet in _octets(f.compare)) + "\n")

    def write(self) -> None:
        """Write the list as commands, to be exec'd, to listip.cfg in the
        game's directory (relative to the working directory, as Yamagi)."""
        game = main.game.gi.cvar("game", "", 0)
        name = f"{game.string or GAMEVERSION}/listip.cfg"
        _print(f"Writing {name}.\n")
        lines = [f"set filterban {int(main.game.filterban.value)}\n"]
        lines += [f"sv addip {'.'.join(map(str, _octets(f.compare)))}\n" for f in self.filters]
        try:
            with open(name, "wb") as file:
                file.write("".join(lines).encode())
        except OSError:
            _print(f"Couldn't open {name}\n")


ip_filters = IpFilterList()


def _with_address(command: str, usage: str) -> None:
    if main.game.gi.argc() < 3:
        _print(usage)
        return
    getattr(ip_filters, command)(main.game.gi.argv(2))


COMMANDS = {
    "test": lambda: _print("Svcmd_Test_f()\n"),
    "addip": lambda: _with_address("add", "Usage:  addip <ip-mask>\n"),
    "removeip": lambda: _with_address("remove", "Usage:  sv removeip <ip-mask>\n"),
    "listip": lambda: ip_filters.list(),
    "writeip": lambda: ip_filters.write(),
}


def server_command() -> None:
    """The game's part of the console's ``sv`` command."""
    cmd = main.game.gi.argv(1)
    for name, run in COMMANDS.items():
        if caseless_equal(cmd, name):
            run()
            return
    _print(f'Unknown server command "{cmd}"\n')
