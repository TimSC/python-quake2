"""Connectionless server packets (Yamagi's sv_conless.c).

A connectionless packet starts with four 0xff bytes instead of a channel
sequence. Its text is one command line: a server browser's ``info`` or
``status``, a client's ``getchallenge`` and ``connect``, ``ping``/``ack``,
or ``rcon``. Clients already in the game can still send them.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from quake2.engine import printing, protocol
from quake2.platform import network
from quake2.server import state
from quake2.shared import infostring, rand
from quake2.shared.infostring import MAX_INFO_STRING
from quake2.shared.text import parse_int

if TYPE_CHECKING:
    from quake2.server.main import Server

PROTOCOL_VERSION = protocol.PROTOCOL_VERSION
INFO_REPLY_SIZE = 64  # the C's char string[64]
RCON_COMMAND_SIZE = 1024  # the C's char remaining[1024]


@dataclass(slots=True)
class Request:
    """One connectionless packet: where it came from and its arguments."""

    adr: protocol.NetAddress
    args: list[str]
    line: str  # the whole command line
    packet_text: str  # the packet after the 0xff marker, up to a NUL
    netchan: Any = None  # the channel to reply through

    def arg(self, i: int) -> str:
        return self.args[i] if i < len(self.args) else ""

    def int_arg(self, i: int) -> int:
        """An argument as a number, as the C's strtol(): 0 if it isn't one."""
        return parse_int(self.arg(i))

    def reply(self, text: str) -> None:
        self.netchan.out_of_band_print(protocol.NetSource.SERVER, self.adr, text)


def info_line(hostname: str, mapname: str, clients: int, maxclients: int) -> str:
    """The reply to a server browser's ``info``, as the C's 64 byte sprintf."""
    line = f"{hostname:>16} {mapname:>8} {clients:2}/{maxclients:2}\n"
    return line[:INFO_REPLY_SIZE - 1]


def find_challenge(challenges: list, adr, same_address: Callable) -> int | None:
    """The index of the challenge given to adr, if there is one."""
    for i, ch in enumerate(challenges):
        if same_address(adr, ch.adr):
            return i
    return None


def issue_challenge(challenges: list, adr, now: int, same_address: Callable,
                    new_number: Callable[[], int]) -> int:
    """The challenge number for adr: its old one, or a new one in the oldest slot."""
    i = find_challenge(challenges, adr, same_address)
    if i is None:
        i = min(range(len(challenges)), key=lambda k: challenges[k].time)
        if challenges[i].time >= 0x7fffffff:
            i = 0  # the C only takes a slot older than 0x7fffffff
        challenges[i].challenge = new_number() & 0x7fff
        challenges[i].adr = adr
        challenges[i].time = now
    return challenges[i].challenge


def check_challenge(challenges: list, adr, challenge: int, same_address: Callable) -> str | None:
    """Why a connect with this challenge is refused, or None if it is good."""
    i = find_challenge(challenges, adr, same_address)
    if i is None:
        return "No challenge for address."
    if challenges[i].challenge != challenge:
        return "Bad challenge."
    return None


def rcon_command(args: list[str]) -> str:
    """The command an rcon packet runs: its arguments after the password."""
    text = "".join(arg + " " for arg in args[2:])
    return text[:RCON_COMMAND_SIZE - 1]


def _ack(req: Request) -> None:
    printing.printf(f"Ping acknowledge from {network.address_to_string(req.adr)}\n")


def _ping(req: Request) -> None:
    req.reply("ack")


class Connectionless:
    """The packets sent to the server outside a connection: pings, status
    and info requests, challenges, connects and remote commands."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server
        # the packets, by their first word
        self.commands: dict[str, Callable[[Request], None]] = {
            "ping": _ping,
            "ack": _ack,
            "status": self._status,
            "info": self._info,
            "getchallenge": self._get_challenge,
            "connect": self._direct_connect,
            "rcon": self._remote_command,
        }

    def packet(self) -> None:
        """Handles the connectionless packet in net_message, from net_from."""
        msg = self.engine.net_message
        msg.begin_reading()
        msg.read_long()  # the -1 marker

        line = msg.read_string_line()
        self.engine.commands.tokenize(line, False)
        args = [self.engine.commands.arg(i) for i in range(self.engine.commands.argc())]

        # the packet as the C string rcon prints; untrusted, so latin-1
        packet_text = bytes(msg.data[4:msg.cursize]).split(b"\0", 1)[0].decode("latin-1")
        req = Request(self.engine.netchan.net_from, args, line, packet_text,
                      self.engine.netchan)

        name = req.arg(0)
        printing.dprintf(f"Packet {network.address_to_string(req.adr)} : {name}\n")

        handler = self.commands.get(name)
        if handler is None:
            who = network.address_to_string(req.adr)
            printing.printf(f"bad connectionless packet from {who}:\n{line}\n")
            return
        handler(req)

    def _maxclients(self) -> int:
        return self.server.maxclients

    def _info(self, req: Request) -> None:
        """Short info for broadcast scans; the argument is the protocol version."""
        if self._maxclients() == 1:
            return  # ignore in single player

        if req.int_arg(1) != PROTOCOL_VERSION:
            text = f"{self.server.cvars.hostname.string}: wrong version\n"[:INFO_REPLY_SIZE - 1]
        else:
            clients = self.server.persistent.clients[:self._maxclients()]
            count = sum(cl.state >= state.ClientState.CONNECTED for cl in clients)
            hostname = self.server.cvars.hostname.string
            text = info_line(hostname, self.server.level.name, count, self._maxclients())
        req.reply("info\n" + text)

    def _get_challenge(self, req: Request) -> None:
        """A challenge number for a later ``connect``.

        It makes a client prove its address, against floods of connects from
        forged ones.
        """
        number = issue_challenge(self.server.persistent.challenges, req.adr,
                                 self.engine.frame_state.curtime,
                                 network.same_host, rand.randk)
        req.reply(f"challenge {number} p=34")

    def _direct_connect(self, req: Request) -> None:
        """A client's connect request (not through a master server)."""
        adr = req.adr
        printing.dprintf("SVC_DirectConnect ()\n")

        version = req.int_arg(1)
        if version != PROTOCOL_VERSION:
            req.reply("print\nServer is protocol version 34.\n")
            printing.dprintf(f"    rejected connect from version {version}\n")
            return

        qport = req.int_arg(2)
        challenge = req.int_arg(3)
        userinfo = req.arg(4)[:MAX_INFO_STRING - 1]

        # the IP, so the game can filter by it
        userinfo = infostring.set_value_for_key(userinfo, "ip", network.address_to_string(adr))

        local = self.engine.network.is_local(adr)
        if self.server.level.attractloop and not local:
            # demo and cinematic servers are only for local clients
            printing.printf("Remote connect in attract loop.  Ignored.\n")
            req.reply("print\nConnection refused.\n")
            return

        if not local:
            refused = check_challenge(self.server.persistent.challenges, adr, challenge,
                                      network.same_host)
            if refused:
                req.reply(f"print\n{refused}\n")
                return

        clients = self.server.persistent.clients[:self._maxclients()]

        # a client reconnecting from the same address and port gets its slot back
        for cl in clients:
            if cl.state < state.ClientState.CONNECTED:
                continue
            remote = cl.netchan.remote_address
            if (network.same_host(adr, remote)
                    and (cl.netchan.qport == qport or adr.port == remote.port)):
                if not local:
                    printing.dprintf(
                        f"{network.address_to_string(adr)}:reconnect rejected : too soon\n")
                    return
                printing.printf(f"{network.address_to_string(adr)}:reconnect\n")
                self.server.accept_client(cl, adr, qport, userinfo, challenge)
                return

        newcl = next((cl for cl in clients if cl.state == state.ClientState.FREE), None)
        if newcl is None:
            req.reply("print\nServer is full.\n")
            printing.dprintf("Rejected a connection.\n")
            return

        self.server.accept_client(newcl, adr, qport, userinfo, challenge)

    def _rcon_valid(self, req: Request) -> bool:
        password = self.server.cvars.rcon_password.string
        return bool(password) and req.arg(1) == password

    def _remote_command(self, req: Request) -> None:
        """An rcon command: run it, and send its console output back."""
        valid = self._rcon_valid(req)
        who = network.address_to_string(req.adr)
        printing.printf("{} from {}:\n{}\n".format(
            "Rcon" if valid else "Bad rcon", who, req.packet_text))

        printing.begin_redirect(state.Redirect.PACKET, state.SV_OUTPUTBUF_LENGTH,
                                self.server.send.flush_redirect)
        if not valid:
            printing.printf("Bad rcon_password.\n")
        else:
            self.engine.commands.execute_string(rcon_command(req.args))
        printing.end_redirect()

    def _status(self, req: Request) -> None:
        """Everything qplug or qspy can see: the server info and the players."""
        req.reply("print\n" + self.server.status_string())
