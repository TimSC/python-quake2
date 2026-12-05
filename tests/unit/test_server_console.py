"""The server's console commands: setmaster."""

import socket
from types import SimpleNamespace

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import common as common_h
from common.engine import engine
from server import sv_cmd


def test_setmaster_defaults_the_port(monkeypatch):
    args = ["setmaster", "10.0.0.1", "10.0.0.2:1234", "no such host.invalid"]
    printed = []
    pinged = []
    monkeypatch.setattr(sv_cmd.frame, "cvars", SimpleNamespace(dedicated=SimpleNamespace(value=1)))
    monkeypatch.setattr(engine.cvars, "set", lambda name, value: None)
    monkeypatch.setattr(engine.commands, "argc", lambda: len(args))
    monkeypatch.setattr(engine.commands, "arg", lambda i: args[i])
    monkeypatch.setattr(sv_cmd.clientserver, "printf", lambda fmt, *a: printed.append(fmt % a))
    monkeypatch.setattr(sv_cmd.netchan, "out_of_band_print",
                        lambda source, address, text: pinged.append(address))
    monkeypatch.setattr(sv_cmd.network, "string_to_address",
                        lambda text: None if "invalid" in text else _address(text))
    masters = [common_h.NetAddress() for _ in range(sv_cmd.server_h.MAX_MASTERS)]
    monkeypatch.setattr(sv_cmd.sv_init, "server", SimpleNamespace(masters=masters))
    monkeypatch.setattr(sv_cmd.sv_init, "svs", SimpleNamespace(last_heartbeat=0))

    sv_cmd._set_master()

    # without a port, the masters' (in network order, as addresses keep it)
    assert masters[1].port == socket.htons(common_h.PORT_MASTER)
    assert masters[2].port == socket.htons(1234)
    assert pinged == masters[1:3]
    assert "Bad address: no such host.invalid\n" in printed
    assert sv_cmd.sv_init.svs.last_heartbeat == -9999999


def _address(text: str) -> common_h.NetAddress:
    host, _, port = text.partition(":")
    address = common_h.NetAddress()
    address.ip = bytes(int(part) for part in host.split(".")) + bytes(12)
    address.port = socket.htons(int(port)) if port else 0
    return address
