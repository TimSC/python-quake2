"""The network channel's sending side (Yamagi's common/netchan.c): the
out-of-band datagrams, and a channel's packets sent and received with the
showpackets and showdrop output. The channel itself is
``common.net_channel.NetChannel``.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import struct
import time
from typing import Any

from backends.unix import network
from common import clientserver, frame, net_channel
from common.engine import engine
from common.header import common as common_h
from common.header import shared
from common.sizebuf import SizeBuffer

# The packet the client or the server last read, and where from: one for the
# process, as the C's (each reads its packets in turn).
net_from = common_h.NetAddress()
net_message = SizeBuffer()
net_message.maxsize = common_h.MAX_MSGLEN

showpackets: Any = None
showdrop: Any = None
qport: Any = None


def init() -> None:
    global showpackets, showdrop, qport
    showpackets = engine.cvars.get("showpackets", "0", 0)
    showdrop = engine.cvars.get("showdrop", "0", 0)
    # a port that should be nicely random
    qport = engine.cvars.get("qport", str(int(time.time()) & 0xFFFF), shared.CVAR_NOSET)


def out_of_band(sock: int, adr: Any, data: bytes) -> None:
    """A datagram outside a channel: its sequence is -1."""
    network.net.send_packet(sock, struct.pack("<l", -1) + data, adr)


def out_of_band_print(sock: int, adr: Any, text: str | bytes, *args: Any) -> None:
    """A text message out of band (latin-1; another character goes out as ?)."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("latin-1")
    string = (text % args) if args else text
    out_of_band(sock, adr, string.encode("latin-1", "replace")[:common_h.MAX_MSGLEN - 4 - 1])


def setup(sock: Any, chan: net_channel.NetChannel, adr: Any, chan_qport: int) -> None:
    chan.setup(sock, adr, chan_qport, frame.state.curtime)


def transmit(chan: net_channel.NetChannel, data: bytes | bytearray) -> None:
    """A packet of the channel: the reliable message when it's due, then
    data."""
    packet = chan.build_packet(data, frame.state.curtime, int(qport.value))
    if packet is None:
        clientserver.printf(
            f"{network.address_to_string(chan.remote_address)}:Outgoing message overflow\n")
        return
    if packet.dumped_unreliable:
        clientserver.printf("Netchan_Transmit: dumped unreliable\n")
    network.net.send_packet(chan.sock, packet.data, chan.remote_address)

    if showpackets.value != 0:
        size, sequence = len(packet.data), chan.outgoing_sequence - 1
        acks = f"ack={chan.incoming_sequence:d} rack={chan.incoming_reliable_sequence:d}\n"
        if packet.reliable:
            clientserver.printf(
                f"send {size:4d} : s={sequence:d} reliable={chan.reliable_sequence:d} {acks}")
        else:
            clientserver.printf(f"send {size:4d} : s={sequence:d} {acks}")


def process(chan: net_channel.NetChannel, msg: SizeBuffer) -> bool:
    """A packet read for the channel: False if it's out of order (or a
    duplicate)."""
    # the reliable bit shown is the one this packet will set, as the C
    reliable_shown = chan.incoming_reliable_sequence ^ 1
    header = chan.accept(msg, frame.state.curtime)

    if showpackets.value:
        acks = f"ack={header.sequence_ack:d} rack={header.reliable_ack:d}\n"
        if header.reliable_message:
            clientserver.printf(f"recv {header.size:4d} : s={header.sequence:d} "
                                    f"reliable={reliable_shown:d} {acks}")
        else:
            clientserver.printf(f"recv {header.size:4d} : s={header.sequence:d} {acks}")

    if not header.accepted:
        if showdrop.value:
            address = network.address_to_string(chan.remote_address)
            clientserver.printf(f"{address}:Out of order packet {header.sequence:d} at "
                                    f"{chan.incoming_sequence:d}\n")
        return False
    if header.dropped > 0 and showdrop.value:
        address = network.address_to_string(chan.remote_address)
        clientserver.printf(
            f"{address}:Dropped {header.dropped:d} packets at {header.sequence:d}\n")
    return True
