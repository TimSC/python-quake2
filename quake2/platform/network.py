"""The network (Yamagi's backends/unix/network.c): UDP sockets over IPv4 and
IPv6 for the client and the server, the loopback that joins them in a single
player game, and the addresses as strings.

`net` is the process's one network, as the sockets bind the game's ports.

An address for Python's socket module is a (family, address) pair, the
address as the module wants it for the family: (host, port) for IPv4,
(host, port, flowinfo, scope_id) for IPv6, the port in host byte order. A
`NetAddress` keeps its port in network byte order, as the C's.
"""

import errno
import os
import select
import socket
import struct
import sys
from collections import deque
from typing import TYPE_CHECKING, Any

from quake2.engine import printing
from quake2.engine.protocol import (
    ERR_FATAL,
    PORT_ANY,
    PORT_SERVER,
    NetAddress,
    NetAddressType,
    NetSource,
)
from quake2.platform import system
from quake2.shared.game_api import CVAR_NOSET
from quake2.shared.text import caseless_equal

if TYPE_CHECKING:
    from quake2.engine.engine import Engine

MAX_LOOPBACK = 4  # packets waiting each way; older ones are dropped
QUAKE2MCAST = "ff12::666"

SocketAddress = tuple[int, Any]  # (family, address); (0, None) for none


def _v4_mapped(ip: bytes) -> bool:
    return ip[:12] == b"\x00" * 10 + b"\xff\xff"


def _link_local(ip: bytes) -> bool:
    return ip[0] == 0xFE and (ip[1] & 0xC0) == 0x80


def _multicast(ip: bytes) -> bool:
    return ip[0] == 0xFF


def to_socket_address(a: NetAddress) -> SocketAddress:
    """The address as the socket module takes it; (0, None) for the loopback."""
    port = socket.ntohs(a.port)
    if a.type == NetAddressType.BROADCAST:
        return socket.AF_INET, ("255.255.255.255", port)
    if a.type == NetAddressType.IP:
        return socket.AF_INET, (socket.inet_ntoa(a.ip[:4]), port)
    if a.type == NetAddressType.MULTICAST6:
        # the scope matters for a link-local destination
        return socket.AF_INET6, (QUAKE2MCAST, port, 0, a.scope_id)
    if a.type == NetAddressType.IP6:
        if _v4_mapped(a.ip):
            return socket.AF_INET, (socket.inet_ntoa(a.ip[12:16]), port)
        return socket.AF_INET6, (socket.inet_ntop(socket.AF_INET6, a.ip), port, 0, a.scope_id)
    return 0, None


def from_socket_address(family: int, address: Any) -> NetAddress:
    """A received packet's sender (an IPv4 mapped IPv6 one as IPv4)."""
    a = NetAddress()
    if family == socket.AF_INET:
        a.ip = socket.inet_aton(address[0]) + a.ip[4:]
        a.type = NetAddressType.IP
    elif family == socket.AF_INET6:
        # Python gives a link-local host as "address%interface"
        ip = socket.inet_pton(socket.AF_INET6, address[0].split("%")[0])
        if _v4_mapped(ip):
            a.ip = ip[12:16] + a.ip[4:]
            a.type = NetAddressType.IP
        else:
            a.ip = ip
            a.type = NetAddressType.IP6
            a.scope_id = address[3]
    else:
        return a
    a.port = socket.htons(address[1])
    return a


def same_address(a: NetAddress, b: NetAddress) -> bool:
    """The same host and port (any two loopbacks are the same)."""
    if a.type != b.type:
        return False
    if a.type == NetAddressType.LOOPBACK:
        return True
    if a.type == NetAddressType.IP:
        return a.ip[:4] == b.ip[:4] and a.port == b.port
    if a.type == NetAddressType.IP6:
        return a.ip[:16] == b.ip[:16] and a.port == b.port
    return False


def same_host(a: NetAddress, b: NetAddress) -> bool:
    """The same host, whatever the port."""
    if a.type != b.type:
        return False
    if a.type == NetAddressType.LOOPBACK:
        return True
    if a.type == NetAddressType.IP:
        return a.ip[:4] == b.ip[:4]
    if a.type == NetAddressType.IP6:
        return a.ip[:16] == b.ip[:16]
    if a.type == NetAddressType.IPX:
        return a.ipx[:10] == b.ipx[:10]
    return False


def host_to_string(a: NetAddress) -> str:
    """The host: "1.2.3.4", or an IPv6 one with its scope where it matters."""
    if a.type in (NetAddressType.IP, NetAddressType.LOOPBACK):
        return ".".join(str(byte) for byte in a.ip[:4])
    if a.type == NetAddressType.BROADCAST:
        return "255.255.255.255"
    if a.type not in (NetAddressType.IP6, NetAddressType.MULTICAST6):
        return "invalid IP address family type"
    scope_id = 0
    if _v4_mapped(a.ip):
        address: tuple = (socket.inet_ntoa(a.ip[12:16]), 0)
    else:
        scope_id = a.scope_id
        address = (socket.inet_ntop(socket.AF_INET6, a.ip), 0, 0, scope_id)
    try:
        host = socket.getnameinfo(address, socket.NI_NUMERICHOST)[0]
    except OSError:
        return "<invalid>"
    # A multicast (link) or link-local address carries its scope: the client
    # connects to the server with this string.
    if a.type == NetAddressType.MULTICAST6 or (len(address) == 4 and _link_local(a.ip)):
        host = f"{host}%{scope_id}"[:63]
    return host


def address_to_string(a: NetAddress) -> str:
    """"[host]:port"."""
    return f"[{host_to_string(a)}]:{socket.ntohs(a.port)}"[:63]


def _resolve(text: str) -> SocketAddress | None:
    """A host name or address, with an optional port ("host:port",
    "[ipv6]:port"), resolved."""
    copy = text[:127]
    host = copy
    end = 0
    if copy[:1] == "[":
        end = copy.find("]")
        if end == -1:
            printing.printf("NET_StringToSockaddr: invalid IPv6 address %s\n", text)
            return None
        host = copy[1:end]
        end += 1
    # As Yamagi's: the host ends at the first ':' after it, the port starts
    # after the last.
    rest = copy[end:]
    port = None
    if ":" in rest:
        if end == 0:
            host = rest[:rest.find(":")]
        port = rest[rest.rfind(":") + 1:]
    try:
        if host == "":  # Python takes "" as any address; getaddrinfo fails
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        results = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_DGRAM)
    except socket.gaierror as err:
        printing.printf("NET_StringToSockaddr: string %s:\n%s\n", text, err.strerror)
        return None
    except UnicodeError as err:  # IDNA refuses names like "a..b"; getaddrinfo fails
        printing.printf("NET_StringToSockaddr: string %s:\n%s\n", text, str(err))
        return None
    family, _, _, _, address = results[0]
    if family not in (socket.AF_INET, socket.AF_INET6):
        printing.printf("NET_StringToSockaddr: string %s:\nprotocol family %i not supported\n",
                            text, family)
        return None
    return family, address


def string_to_address(text: str) -> NetAddress | None:
    """An address from a string; "localhost" is the loopback."""
    if text == "localhost":
        a = NetAddress()
        a.type = NetAddressType.LOOPBACK
        return a
    resolved = _resolve(text)
    return None if resolved is None else from_socket_address(*resolved)


class Network:
    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        self.local = NetAddress()  # the loopback's address
        # the packets on their way to each side (CLIENT, SERVER)
        self.loopbacks: list[deque[bytes]] = [deque(), deque()]
        self.ip_sockets: list[socket.socket | None] = [None, None]
        self.ip6_sockets: list[socket.socket | None] = [None, None]
        self.multicast_interface: str | None = None  # +set multicast <interface>
        self.last_from = NetAddress()  # the sender of the last packet

    def is_local(self, a: NetAddress) -> bool:
        return same_address(a, self.local)

    # ------------------------------------------------------------ packets

    def get_packet(self, source: NetSource, message: Any) -> NetAddress | None:
        """The next packet for the client's or the server's side, into the
        message: its sender, or None if there is none."""
        loop = self.loopbacks[source]
        if loop:
            data = loop.popleft()
            message.data = bytearray(data)
            message.cursize = len(data)
            self.last_from = self.local.copy()
            return self.last_from
        for sock in (self.ip_sockets[source], self.ip6_sockets[source]):
            if sock is None:
                continue
            try:
                data, address = sock.recvfrom(message.maxsize)
            except OSError as err:
                if err.errno in (errno.EWOULDBLOCK, errno.ECONNREFUSED):
                    continue
                # Yamagi prints the address the failed call left, which is
                # the last sender's
                printing.printf("%s: %s from %s\n", os.strerror(err.errno or 0),
                                    "NET_GetPacket", address_to_string(self.last_from))
                continue
            sender = from_socket_address(sock.family, address)
            self.last_from = sender
            if len(data) == message.maxsize:
                printing.printf("Oversize packet from %s\n", address_to_string(sender))
                continue
            message.data = bytearray(data)
            message.cursize = len(data)
            return sender
        return None

    def send_packet(self, source: NetSource, data: bytes | bytearray, to: NetAddress) -> None:
        if to.type == NetAddressType.LOOPBACK:
            loop = self.loopbacks[source ^ 1]  # to the other side
            if len(loop) >= MAX_LOOPBACK:
                loop.popleft()
            loop.append(data)
            return
        if to.type in (NetAddressType.BROADCAST, NetAddressType.IP):
            sock = self.ip_sockets[source]
        elif to.type in (NetAddressType.IP6, NetAddressType.MULTICAST6):
            sock = self.ip6_sockets[source]
        elif to.type in (NetAddressType.IPX, NetAddressType.BROADCAST_IPX):
            return  # no IPX sockets
        else:
            printing.error(ERR_FATAL, "%s: bad address type", "NET_SendPacket")
            return
        if sock is None:
            return
        address = to_socket_address(to)
        # an IPv4 mapped IPv6 address goes on the IPv4 socket
        if to.type == NetAddressType.IP6 and address[0] == socket.AF_INET:
            sock = self.ip_sockets[source]
            if sock is None:
                return
        if address[0] == socket.AF_INET6:
            host = address[1][0].split("%")[0]
            if _multicast(socket.inet_pton(socket.AF_INET6, host)):
                address = self._multicast_scope(address)
                if address is None:
                    return
        try:
            sock.sendto(data, address[1])
        except OSError as err:
            printing.printf("%s ERROR: %s to %s\n", os.strerror(err.errno or 0),
                                "NET_SendPacket", address_to_string(to))

    def _multicast_scope(self, address: SocketAddress) -> SocketAddress | None:
        """A multicast destination with the scope of +set multicast's
        interface: a getnameinfo/getaddrinfo cycle of "ff0x::xxx%interface"."""
        ipv6 = address[1]
        if self.multicast_interface is None:
            printing.printf("NET_SendPacket: IPv6 multicast destination but +set "
                                "multicast not specified: %s\n", ipv6[0])
            return None
        try:
            host = socket.getnameinfo(ipv6, socket.NI_NUMERICHOST)[0]
        except OSError as err:
            printing.printf("NET_SendPacket: getnameinfo: %s\n", err.strerror)
            return None
        try:
            results = socket.getaddrinfo(f"{host}%{self.multicast_interface}", str(ipv6[1]),
                                         socket.AF_INET6, socket.SOCK_DGRAM, 0,
                                         socket.AI_NUMERICHOST)
        except socket.gaierror as err:
            printing.printf("NET_SendPacket: getaddrinfo: %s\n", err.strerror)
            return None
        return socket.AF_INET6, results[0][4]

    # ------------------------------------------------------------ sockets

    def config(self, multiplayer: bool) -> None:
        """Opens the sockets for a multiplayer game; a single player game
        uses only the loopback, so they are closed."""
        if multiplayer:
            self._open()
            return
        for sockets in (self.ip_sockets, self.ip6_sockets):
            for i, sock in enumerate(sockets):
                if sock is not None:
                    sock.close()
                    sockets[i] = None

    def _open(self) -> None:
        port = self.engine.cvars.get("port", f"{PORT_SERVER}", CVAR_NOSET)
        ip = self.engine.cvars.get("ip", "localhost", CVAR_NOSET)
        for sockets, family in ((self.ip6_sockets, socket.AF_INET6),
                                (self.ip_sockets, socket.AF_INET)):
            for source, port_number in ((NetSource.SERVER, int(port.value)),
                                        (NetSource.CLIENT, PORT_ANY)):
                if sockets[source] is None:
                    sockets[source] = self._socket(ip.string, port_number, source, family)

    def _socket(self, interface: str, port: int, source: NetSource,
                family: int) -> socket.socket | None:
        """A non-blocking UDP socket bound to the interface and port."""
        if not interface or caseless_equal(interface, "localhost"):
            host = "::" if family == socket.AF_INET6 else "0.0.0.0"
        else:
            host = interface
        service = None if port == PORT_ANY else f"{port:5d}"
        try:
            results = socket.getaddrinfo(host, service, family, socket.SOCK_DGRAM,
                                         socket.IPPROTO_UDP, socket.AI_PASSIVE)
        except socket.gaierror as err:
            printing.printf("%s ERROR: getaddrinfo:%s\n", "NET_Socket", err.strerror)
            return None
        sock = None
        bound = False
        for ai_family, ai_type, ai_protocol, _, address in results:
            try:
                sock = socket.socket(ai_family, ai_type, ai_protocol)
            except OSError as err:
                printing.printf("%s: socket: %s\n", "NET_Socket", err.strerror)
                continue
            try:
                sock.setblocking(False)
            except OSError as err:
                printing.printf("%s: ioctl FIONBIO: %s\n", "NET_Socket", err.strerror)
                sock.close()
                continue
            options = [(socket.SO_REUSEADDR, "SO_REUSEADDR")]
            if family == socket.AF_INET:
                options.insert(0, (socket.SO_BROADCAST, "SO_BROADCAST"))
            for option, name in options:
                try:
                    sock.setsockopt(socket.SOL_SOCKET, option, 1)
                except OSError as err:
                    printing.printf("%s ERROR: setsockopt %s:%s\n", "NET_Socket", name,
                                        os.strerror(err.errno or 0))
                    sock.close()
                    return None
            try:
                sock.bind(address)
            except OSError as err:
                printing.printf("%s: bind: %s\n", "NET_Socket", err.strerror)
                sock.close()
            else:
                bound = True
                family = ai_family
                break
        if not bound or sock is None:
            return None
        if family == socket.AF_INET6:
            self._join_multicast(sock, source)
        return sock

    def _join_multicast(self, sock: socket.socket, source: NetSource) -> None:
        """+set multicast <interface>: the interface multicast goes out on,
        for the client and the server; the server joins Quake II's group."""
        cv = self.engine.cvars.get("multicast", "NULL", CVAR_NOSET)
        self.multicast_interface = cv.string if cv.string != "NULL" else None
        if self.multicast_interface is None:
            return
        try:
            index = socket.if_nametoindex(self.multicast_interface)
        except OSError:
            index = 0
        if index == 0:
            printing.printf("%s: invalid interface: %s\n", "NET_Socket",
                                self.multicast_interface)
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, index)
        except OSError as err:
            printing.printf("%s: IPV6_MULTICAST_IF: %s\n", "NET_Socket", err.strerror)
        if source != NetSource.SERVER:
            return
        group = bytes(16)
        try:
            group = socket.inet_pton(socket.AF_INET6, QUAKE2MCAST)
        except OSError as err:
            printing.printf("%s: inet_pton: %s\n", "NET_Socket", err.strerror)
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP,
                            group + struct.pack("=I", index))
        except OSError as err:
            printing.printf("%s: IPV6_JOIN_GROUP: %s\n", "NET_Socket", err.strerror)

    def shutdown(self) -> None:
        self.config(False)

    def sleep(self, msec: int) -> None:
        """A dedicated server waits for a packet, or for the terminal, at most
        msec; anything else runs at full speed."""
        server_sockets = [sock for sock in (self.ip_sockets[NetSource.SERVER],
                                            self.ip6_sockets[NetSource.SERVER])
                          if sock is not None]
        dedicated = self.engine.frame_cvars.dedicated
        if not server_sockets or (dedicated is not None and not dedicated.value):
            return
        waiting: list[Any] = [sys.stdin] if system.platform.stdin_active else []
        select.select(waiting + server_sockets, [], [], msec / 1000.0)
