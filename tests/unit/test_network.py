"""The network's addresses, loopback and UDP sockets (on the local host)."""

from types import SimpleNamespace

import pytest

from quake2.platform import network
from quake2.engine.protocol import NetAddress, NetAddressType, NetSource
from tests.unit.shared_engine import engine


def message() -> SimpleNamespace:
    return SimpleNamespace(data=bytearray(), cursize=0, maxsize=1400)


@pytest.mark.parametrize("text, expected", [
    ("127.0.0.1:27910", "[127.0.0.1]:27910"),
    ("10.1.2.3", "[10.1.2.3]:0"),
    ("[::1]:27901", "[::1]:27901"),
    ("[::ffff:10.0.0.1]:5", "[10.0.0.1]:5"),  # an IPv4 mapped address is IPv4
])
def test_addresses_as_strings(text, expected):
    address = network.string_to_address(text)
    assert network.address_to_string(address) == expected


def test_localhost_is_the_loopback():
    address = network.string_to_address("localhost")
    assert address.type == NetAddressType.LOOPBACK
    assert engine.network.is_local(address)


def test_bad_addresses(capsys):
    assert network.string_to_address("[::1") is None
    assert network.string_to_address(":27910") is None
    assert "NET_StringToSockaddr" in capsys.readouterr().out


def test_comparisons():
    a = network.string_to_address("10.0.0.1:1")
    b = network.string_to_address("10.0.0.1:2")
    assert network.same_host(a, b) and not network.same_address(a, b)
    assert network.same_address(a, network.string_to_address("10.0.0.1:1"))
    assert not network.same_host(a, network.string_to_address("[::1]:1"))


def test_socket_addresses_round_trip():
    for text in ("192.168.0.7:27910", "[fe80::1]:27910"):
        address = network.string_to_address(text)
        back = network.from_socket_address(*network.to_socket_address(address))
        assert network.same_address(address, back)
    assert network.to_socket_address(NetAddress()) == (0, None)


def test_the_loopback_keeps_four_packets():
    net = network.Network(engine)
    local = network.string_to_address("localhost")
    for i in range(6):
        net.send_packet(NetSource.CLIENT, bytes([i]), local)
    received = []
    msg = message()
    while net.get_packet(NetSource.SERVER, msg) is not None:
        received.append(bytes(msg.data))
    assert received == [b"\x02", b"\x03", b"\x04", b"\x05"]  # the oldest are dropped
    assert net.get_packet(NetSource.CLIENT, msg) is None


def test_udp_between_two_sockets():
    net = network.Network(engine)
    server = net._socket("localhost", network.PORT_ANY, NetSource.SERVER, network.socket.AF_INET)
    client = net._socket("localhost", network.PORT_ANY, NetSource.CLIENT, network.socket.AF_INET)
    if server is None or client is None:
        pytest.skip("no IPv4 sockets here")
    net.ip_sockets[NetSource.SERVER], net.ip_sockets[NetSource.CLIENT] = server, client
    try:
        to = network.string_to_address(f"127.0.0.1:{server.getsockname()[1]}")
        net.send_packet(NetSource.CLIENT, b"\xff\xff\xff\xffping", to)
        msg = message()
        network.select.select([server], [], [], 1.0)
        sender = net.get_packet(NetSource.SERVER, msg)
        assert sender is not None and bytes(msg.data) == b"\xff\xff\xff\xffping"
        assert network.socket.ntohs(sender.port) == client.getsockname()[1]
    finally:
        net.config(False)
    assert net.ip_sockets == [None, None]
