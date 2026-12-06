"""The client's connection to a server (Yamagi's cl_network.c).

Connecting (``connect``: getchallenge, then connect, then the server's
client_connect), reconnecting and disconnecting, forwarding commands to the
server, rcon and raw packets, pinging for servers, and reading the packets
that arrive: connectionless ones (``CONNECTIONLESS``) and the server's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from __future__ import annotations

import socket
import struct
import traceback
from collections.abc import Callable

from quake2.client import main, parse, screen, state
from quake2.client.menu import menu
from quake2.client.vid import vid
from quake2.engine import errors, netchan, printing, protocol, shared, vectors
from quake2.engine import text as stringlib
from quake2.engine.engine import engine
from quake2.platform import network, system
from quake2.server import main as sv_main

CA = state.ConnectionState
NS_CLIENT = protocol.NetSource.CLIENT
STRINGCMD = protocol.ClcOp.STRINGCMD
DEFAULT_PORT = socket.htons(protocol.PORT_SERVER)  # in network order
RESEND_MS = 3000


def _encode(text: str) -> bytes:
    # the C's strings are bytes; latin-1 keeps each one
    return text.encode("latin-1", "replace")


def _cls():
    return main.cls


def _address(text: str) -> protocol.NetAddress | None:
    """A server address, on Quake II's port unless it names one."""
    adr = network.string_to_address(text)
    if adr is not None and not adr.port:
        adr.port = DEFAULT_PORT
    return adr


def _write_stringcmd(text: str) -> None:
    msg = _cls().netchan.message
    msg.write_byte(STRINGCMD)
    msg.write_string(text)


def forward_to_server() -> None:
    """Sends a command the client doesn't know to the server."""
    cls = _cls()
    name = engine.commands.arg(0)
    if cls.state.value <= CA.CONNECTED.value or name[:1] in ("-", "+"):
        printing.printf(f'Unknown command "{name}"\n')
        return

    msg = cls.netchan.message
    msg.write_byte(STRINGCMD)
    msg.append_text(name)
    if engine.commands.argc() > 1:
        msg.append_text(" ")
        msg.append_text(engine.commands.args)


def _cmd_command() -> None:
    """``cmd ...``: sends the rest of the line to the server."""
    cls = _cls()
    if cls.state not in (CA.CONNECTED, CA.ACTIVE):
        printing.printf(f'Can\'t "{engine.commands.arg(0)}", not connected\n')
        return
    if engine.commands.argc() > 1:  # not the command itself
        cls.netchan.message.write_byte(STRINGCMD)
        cls.netchan.message.append_text(engine.commands.args)


def drop() -> None:
    """Disconnects after an ERR_DROP."""
    cls = _cls()
    if cls.state in (CA.UNINITIALIZED, CA.DISCONNECTED):
        return
    disconnect()
    # drop the loading plaque, unless this is the game's first start
    if cls.disable_server_count != -1:
        screen.end_loading_plaque()


def _send_connect_packet() -> None:
    """We have the server's challenge: ask to connect."""
    cls = _cls()
    adr = _address(cls.server_name)
    if adr is None:
        printing.printf("Bad server address\n")
        cls.connect_time = 0
        return

    qport = int(engine.cvars.value("qport"))
    engine.cvars.userinfo_modified = False
    request = (f"connect {protocol.PROTOCOL_VERSION:d} {qport:d} {cls.challenge:d} "
               f'"{engine.cvars.user_info()}"\n')
    netchan.out_of_band_print(NS_CLIENT, adr, request)


def check_for_resend() -> None:
    """Connects to a local server, or asks the server for a challenge again."""
    cls = _cls()
    if cls.state == CA.DISCONNECTED and printing.server_state():
        # a local server is running and we aren't in it; no challenge needed
        cls.state = CA.CONNECTING
        cls.server_name = "localhost"
        _send_connect_packet()
        return

    if cls.state != CA.CONNECTING or cls.realtime - cls.connect_time < RESEND_MS:
        return

    adr = _address(cls.server_name)
    if adr is None:
        printing.printf("Bad server address\n")
        cls.state = CA.DISCONNECTED
        return

    cls.connect_time = cls.realtime
    printing.printf(f"Connecting to {cls.server_name}...\n")
    netchan.out_of_band_print(NS_CLIENT, adr, "getchallenge\n")


def _connect_command() -> None:
    """``connect <server>``."""
    if engine.commands.argc() != 2:
        printing.printf("usage: connect <server>\n")
        return

    if printing.server_state():
        # a local server stops first (this is how saved games reconnect)
        sv_main.shutdown("Server quit\n", False)

    engine.network.config(True)  # allow remote
    disconnect()
    cls = _cls()
    cls.state = CA.CONNECTING
    cls.server_name = engine.commands.arg(1)
    cls.connect_time = -99999  # check_for_resend() fires at once


def _rcon_command() -> None:
    """``rcon ...``: sends the rest of the line to a server, with rcon_password."""
    password = main.client.cvars.rcon_password.string
    if password is None:
        printing.printf("You must set 'rcon_password' before\n"
                                "issuing an rcon command.\n")
        return

    engine.network.config(True)  # allow remote

    words = [engine.commands.arg(i) for i in range(1, engine.commands.argc())]
    message = b"\xff\xff\xff\xffrcon " + _encode(password) + b" " + \
        b"".join(_encode(word) + b" " for word in words)

    cls = _cls()
    if cls.state.value >= CA.CONNECTED.value:
        to = cls.netchan.remote_address
    else:
        if not main.client.cvars.rcon_address.string:
            printing.printf("You must either be connected,\n"
                                    "or set the 'rcon_address' cvar\n"
                                    "to issue rcon commands\n")
            return
        # the C sends to an empty address when the name doesn't resolve
        to = _address(main.client.cvars.rcon_address.string) or protocol.NetAddress()
        if to.port == 0:
            to.port = DEFAULT_PORT

    engine.network.send_packet(NS_CLIENT, message + b"\0", to)


def disconnect() -> None:
    """Goes to the full screen console, telling the server we left.

    Also called from Com_Error, so it mustn't raise errors itself.
    """
    cls = _cls()
    cl = main.cl
    if cls.state == CA.DISCONNECTED:
        return

    if engine.frame_cvars.timedemo and engine.frame_cvars.timedemo.value:
        elapsed = system.milliseconds() - cl.timedemo_start
        if elapsed > 0:
            printing.printf("%i frames, %3.1f seconds: %3.1f fps\n\n",
                            cl.timedemo_frames, elapsed / 1000.0,
                                    cl.timedemo_frames * 1000.0 / elapsed)

    vectors.vector_clear(cl.refdef.blend)
    vid.set_palette(None)
    menu.force_menu_off()
    cls.connect_time = 0
    main.client.cinematic.stop()
    main.client.music.stop()

    if cls.demo_recording:
        main.stop_recording()

    # three times, in case packets are lost
    final = bytes([STRINGCMD]) + b"disconnect"
    for _ in range(3):
        netchan.transmit(cls.netchan, final)

    main.clear_state()

    if cls.download:  # stop a download
        cls.download.close()
        cls.download = None
    main.client.http_downloads.cancel(True)
    main.client.http_downloads.referer = ""
    cls.download_name = ""
    cls.download_position = 0

    cls.state = CA.DISCONNECTED
    main.client.sound.underwater = False

    main.write_configuration()  # for the game or mod being left
    # back to the game the player chose (a server may have used another mod)
    engine.cvars.set("game", engine.frame_state.user_given_game)


def _disconnect_command() -> None:
    printing.error(shared.ERR_DROP, "Disconnected from server")


def packet_text(text: str) -> bytes:
    r"""A ``packet`` command's contents: connectionless, with \n for a newline."""
    return b"\xff\xff\xff\xff" + _encode(text.replace("\\n", "\n"))


def _packet_command() -> None:
    """``packet <destination> <contents>``."""
    if engine.commands.argc() != 3:
        printing.printf("packet <destination> <contents>\n")
        return

    engine.network.config(True)  # allow remote
    adr = _address(engine.commands.arg(1))
    if adr is None:
        printing.printf("Bad address\n")
        return
    engine.network.send_packet(NS_CLIENT, packet_text(engine.commands.arg(2)), adr)


def _changing_command() -> None:
    """The server hints that it changes map: drop to the console."""
    cls = _cls()
    if cls.download:
        return  # not in the middle of downloading a map

    screen.begin_loading_plaque()
    cls.state = CA.CONNECTED  # not active, but not disconnected
    # reset in case it didn't settle (a problem with the faster reconnects)
    main.client.keys.any_down = 0
    printing.printf("\nChanging map...\n")
    if main.client.http_downloads.server_retry != "":
        main.client.http_downloads.set_server(main.client.http_downloads.server_retry)


def _reconnect_command() -> None:
    """The server changes level: join it again."""
    cls = _cls()
    if cls.download is not None:
        return  # not in the middle of downloading a map

    main.client.sound.stop_all_sounds()
    if cls.state == CA.CONNECTED:
        printing.printf("reconnecting...\n")
        _write_stringcmd("new")
        return

    if cls.server_name:
        if cls.state.value >= CA.CONNECTED.value:
            disconnect()
            cls.connect_time = cls.realtime - 1500
        else:
            cls.connect_time = -99999  # at once
        cls.state = CA.CONNECTING
        printing.printf("reconnecting...\n")


def ping_servers() -> None:
    """``pingservers``: asks for info by broadcast, multicast and the address book."""
    engine.network.config(True)  # allow remote
    printing.printf("pinging broadcast...\n")
    query = f"info {protocol.PROTOCOL_VERSION}"

    def ping(adrtype: protocol.NetAddressType) -> None:
        adr = protocol.NetAddress()
        adr.type = adrtype
        adr.port = DEFAULT_PORT
        netchan.out_of_band_print(NS_CLIENT, adr, query)

    if not engine.cvars.get("noudp", "0", shared.CVAR_NOSET).value:
        ping(protocol.NetAddressType.BROADCAST)
        printing.printf("pinging multicast...\n")
        ping(protocol.NetAddressType.MULTICAST6)
    if not engine.cvars.get("noipx", "0", shared.CVAR_NOSET).value:
        ping(protocol.NetAddressType.BROADCAST_IPX)

    for i in range(state.NUM_ADDRESSBOOK_ENTRIES):
        text = engine.cvars.string(f"adr{i}")
        if not text:
            continue
        printing.printf(f"pinging {text}...\n")
        adr = _address(text)
        if adr is None:
            printing.printf(f"Bad address: {text}\n")
            continue
        netchan.out_of_band_print(NS_CLIENT, adr, query)


def _client_connect() -> None:
    """The server accepted us."""
    cls = _cls()
    if cls.state == CA.CONNECTED:
        printing.printf("Dup connect received.  Ignored.\n")
        return

    netchan.setup(NS_CLIENT, cls.netchan, netchan.net_from, cls.quake_port)
    server = network.address_to_string(cls.netchan.remote_address)
    for i in range(1, engine.commands.argc()):
        arg = engine.commands.arg(i)
        if arg.startswith("dlserver="):
            main.client.http_downloads.referer = f"quake2://{server}"[:32 - 1]
            main.client.http_downloads.set_server(arg[len("dlserver="):])
            if main.client.http_downloads.server:
                printing.printf("HTTP downloading enabled, URL: %s\n",
                                        main.client.http_downloads.server)

    # A local single player game pauses while we connect and load (it lets
    # through a few frames: four of the game's, or a hundred when the level
    # was visited before). Com_ServerState() is 2 (ss_game) for a local
    # game that is not a demo or cinematic. The game is unpaused once we
    # join, unless it was paused already; cl_loadpaused 0 turns this off.
    if printing.server_state() == 2 and engine.cvars.value("maxclients") <= 1:
        if main.client.cvars.loadpaused.value and not main.client.cvars.paused.value:
            main.client.paused_at_load = True
            engine.cvars.set("paused", "1")

    _write_stringcmd("new")
    cls.state = CA.CONNECTED


def _gui_command() -> None:
    """A command from a front end on this machine."""
    if not engine.network.is_local(netchan.net_from):
        printing.printf("Command packet from remote host.  Ignored.\n")
        return
    engine.commands.add_text(engine.net_message.read_string())
    engine.commands.add_text("\n")


def _print() -> None:
    printing.printf("%s", engine.net_message.read_string())


def _ping() -> None:
    netchan.out_of_band_print(NS_CLIENT, netchan.net_from, "ack")


def _challenge() -> None:
    _cls().challenge = stringlib.parse_int(engine.commands.arg(1))
    _send_connect_packet()


def _echo() -> None:
    netchan.out_of_band_print(NS_CLIENT, netchan.net_from, engine.commands.arg(1))


CONNECTIONLESS: dict[str, Callable[[], None]] = {
    "client_connect": _client_connect,  # the server accepted us
    "info": lambda: main.parse_status_message(),  # a server answered pingservers
    "cmd": _gui_command,
    "print": _print,
    "ping": _ping,
    "challenge": _challenge,  # from the server we connect to
    "echo": _echo,  # a server's echo request
}


def _connectionless_packet() -> None:
    msg = engine.net_message
    msg.begin_reading()
    msg.read_long()  # the -1
    engine.commands.tokenize(msg.read_string_line(), False)

    name = engine.commands.arg(0)
    printing.printf(f"{network.address_to_string(netchan.net_from)}: {name}\n")

    handler = CONNECTIONLESS.get(name)
    if handler is None:
        printing.printf("Unknown command.\n")
        return
    handler()


def _untrusted_data_error(err: Exception, what: str, drop_connection: bool) -> None:
    """Reports an exception while reading a packet (not in the C).

    Packets are untrusted data; an exception a bad one causes (where the C
    would read garbage) would otherwise end the program. A message from
    the server drops the connection, as the C's ERR_DROP for an illegible
    message; a connectionless packet, which anyone can send, is ignored.
    The traceback shows with developer 1.
    """
    printing.dprintf("{}".format("".join(traceback.format_exception(err))))
    sender = network.address_to_string(netchan.net_from)
    if drop_connection:
        printing.error(shared.ERR_DROP, "CL_ParseServerMessage: %s in %s from %s",
                               type(err).__name__, what, sender)
    printing.printf(f"CL_ReadPackets: {type(err).__name__} in {what} from {sender}, "
                            "ignored\n")


def _read_packet() -> None:
    cls = _cls()
    msg = engine.net_message

    if msg.cursize >= 4 and struct.unpack("<l", msg.data[:4])[0] == -1:
        try:
            _connectionless_packet()
        except errors.DropError:
            raise
        except Exception as err:
            _untrusted_data_error(err, "connectionless packet", False)
        return

    if cls.state in (CA.DISCONNECTED, CA.CONNECTING):
        return  # not connected: dropped
    if msg.cursize < 8:
        printing.printf(f"{network.address_to_string(netchan.net_from)}: Runt packet\n")
        return
    if not network.same_address(netchan.net_from, cls.netchan.remote_address):
        printing.dprintf(
            f"{network.address_to_string(netchan.net_from)}:sequenced packet without connection\n")
        return
    if not netchan.process(cls.netchan, msg):
        return  # not accepted

    try:
        parse.parse_server_message()
    except errors.DropError:
        raise
    except Exception as err:
        _untrusted_data_error(err, "server message", True)


def read_packets() -> None:
    """Reads every packet that arrived, then checks for a timed out server."""
    while True:
        sender = engine.network.get_packet(NS_CLIENT, engine.net_message)
        if sender is None:
            break
        netchan.net_from = sender
        _read_packet()

    cls = _cls()
    cl = main.cl
    silent = cls.realtime - cls.netchan.last_received
    timeout = main.client.cvars.timeout.value * 1000
    if cls.state.value >= CA.CONNECTED.value and silent > timeout:
        cl.timeout_count += 1
        if cl.timeout_count > 5:  # five frames' grace, for debuggers
            printing.printf("\nServer connection timed out.\n")
            disconnect()
    else:
        cl.timeout_count = 0


# the console commands (added by cl_main)
COMMANDS: dict[str, Callable[[], None]] = {
    "cmd": _cmd_command,
    "pingservers": ping_servers,
    "changing": _changing_command,
    "disconnect": _disconnect_command,
    "connect": _connect_command,
    "reconnect": _reconnect_command,
    "rcon": _rcon_command,
    "packet": _packet_command,
}
