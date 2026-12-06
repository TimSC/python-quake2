"""The network channels' sending side (Yamagi's common/netchan.c): the
out-of-band datagrams, and a channel's packets sent and received with the
showpackets and showdrop output (``engine.netchan``). The channel itself is
``quake2.engine.net_channel.NetChannel``.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import struct
import time
from typing import TYPE_CHECKING, Any

from quake2.engine import net_channel, printing, protocol
from quake2.engine.messages import SizeBuffer
from quake2.platform import network
from quake2.shared.game_api import CVAR_NOSET

if TYPE_CHECKING:
    from quake2.engine.engine import Engine


class Netchan:
    """The network channels' sending and receiving, with the showpackets and
    showdrop output, and the out-of-band datagrams."""

    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        # where the packet the client or the server last read
        # (engine.net_message) came from: one for the process, as the C's
        self.net_from = protocol.NetAddress()
        self.showpackets: Any = None  # the cvars, made by init
        self.showdrop: Any = None
        self.qport: Any = None

    def init(self) -> None:
        self.showpackets = self.engine.cvars.get("showpackets", "0", 0)
        self.showdrop = self.engine.cvars.get("showdrop", "0", 0)
        # a port that should be nicely random
        self.qport = self.engine.cvars.get("qport", str(int(time.time()) & 0xFFFF),
                                           CVAR_NOSET)

    def out_of_band(self, sock: int, adr: Any, data: bytes) -> None:
        """A datagram outside a channel: its sequence is -1."""
        self.engine.network.send_packet(sock, struct.pack("<l", -1) + data, adr)

    def out_of_band_print(self, sock: int, adr: Any, text: str | bytes, *args: Any) -> None:
        """A text message out of band (latin-1; another character goes out as ?)."""
        if isinstance(text, (bytes, bytearray)):
            text = text.decode("latin-1")
        string = (text % args) if args else text
        data = string.encode("latin-1", "replace")[:protocol.MAX_MSGLEN - 4 - 1]
        self.out_of_band(sock, adr, data)

    def setup(self, sock: Any, chan: net_channel.NetChannel, adr: Any, chan_qport: int) -> None:
        chan.setup(sock, adr, chan_qport, self.engine.frame_state.curtime)

    def transmit(self, chan: net_channel.NetChannel, data: bytes | bytearray) -> None:
        """A packet of the channel: the reliable message when it's due, then
        data."""
        packet = chan.build_packet(data, self.engine.frame_state.curtime, int(self.qport.value))
        if packet is None:
            printing.printf(
                f"{network.address_to_string(chan.remote_address)}:Outgoing message overflow\n")
            return
        if packet.dumped_unreliable:
            printing.printf("Netchan_Transmit: dumped unreliable\n")
        self.engine.network.send_packet(chan.sock, packet.data, chan.remote_address)

        if self.showpackets.value != 0:
            size, sequence = len(packet.data), chan.outgoing_sequence - 1
            acks = f"ack={chan.incoming_sequence:d} rack={chan.incoming_reliable_sequence:d}\n"
            if packet.reliable:
                printing.printf(
                    f"send {size:4d} : s={sequence:d} reliable={chan.reliable_sequence:d} {acks}")
            else:
                printing.printf(f"send {size:4d} : s={sequence:d} {acks}")

    def process(self, chan: net_channel.NetChannel, msg: SizeBuffer) -> bool:
        """A packet read for the channel: False if it's out of order (or a
        duplicate)."""
        # the reliable bit shown is the one this packet will set, as the C
        reliable_shown = chan.incoming_reliable_sequence ^ 1
        header = chan.accept(msg, self.engine.frame_state.curtime)

        if self.showpackets.value:
            acks = f"ack={header.sequence_ack:d} rack={header.reliable_ack:d}\n"
            if header.reliable_message:
                printing.printf(f"recv {header.size:4d} : s={header.sequence:d} "
                                        f"reliable={reliable_shown:d} {acks}")
            else:
                printing.printf(f"recv {header.size:4d} : s={header.sequence:d} {acks}")

        if not header.accepted:
            if self.showdrop.value:
                address = network.address_to_string(chan.remote_address)
                printing.printf(f"{address}:Out of order packet {header.sequence:d} at "
                                        f"{chan.incoming_sequence:d}\n")
            return False
        if header.dropped > 0 and self.showdrop.value:
            address = network.address_to_string(chan.remote_address)
            printing.printf(
                f"{address}:Dropped {header.dropped:d} packets at {header.sequence:d}\n")
        return True
