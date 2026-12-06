"""The client's connection to a server (Yamagi's cl_network.c).

Connecting (``connect``: getchallenge, then connect, then the server's
client_connect), reconnecting and disconnecting, forwarding commands to the
server, rcon and raw packets, pinging for servers, and reading the packets
that arrive: connectionless ones (``CONNECTIONLESS``) and the server's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import socket
import struct
import traceback
from collections.abc import Callable
from typing import TYPE_CHECKING

from quake2.client import state
from quake2.client.vid import vid
from quake2.engine import errors, printing, protocol
from quake2.engine.protocol import ERR_DROP
from quake2.platform import network, system
from quake2.shared import vectors
from quake2.shared.game_api import CVAR_NOSET
from quake2.shared.text import parse_int

if TYPE_CHECKING:
    from quake2.client.main import Client

CA = state.ConnectionState
NS_CLIENT = protocol.NetSource.CLIENT
STRINGCMD = protocol.ClcOp.STRINGCMD
DEFAULT_PORT = socket.htons(protocol.PORT_SERVER)  # in network order
RESEND_MS = 3000


def _encode(text: str) -> bytes:
    # the C's strings are bytes; latin-1 keeps each one
    return text.encode("latin-1", "replace")


def _address(text: str) -> protocol.NetAddress | None:
    """A server address, on Quake II's port unless it names one."""
    adr = network.string_to_address(text)
    if adr is not None and not adr.port:
        adr.port = DEFAULT_PORT
    return adr


def disconnect_command() -> None:
    printing.error(ERR_DROP, "Disconnected from server")


def packet_text(text: str) -> bytes:
    r"""A ``packet`` command's contents: connectionless, with \n for a newline."""
    return b"\xff\xff\xff\xff" + _encode(text.replace("\\n", "\n"))


class Connection:
    """The client's connection to a server: connecting, the packets, disconnecting."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        # the connectionless packets the client answers
        self.connectionless: dict[str, Callable[[], None]] = {
            "client_connect": self._client_connect,  # the server accepted us
            "info": self.client.parse_status_message,  # a server answered pingservers
            "cmd": self._gui_command,
            "print": self._print,
            "ping": self._ping,
            "challenge": self._challenge,  # from the server we connect to
            "echo": self._echo,  # a server's echo request
        }

    def _connectionless_packet(self) -> None:
        msg = self.engine.net_message
        msg.begin_reading()
        msg.read_long()  # the -1
        self.engine.commands.tokenize(msg.read_string_line(), False)

        name = self.engine.commands.arg(0)
        printing.printf(f"{network.address_to_string(self.engine.netchan.net_from)}: {name}\n")

        handler = self.connectionless.get(name)
        if handler is None:
            printing.printf("Unknown command.\n")
            return
        handler()


    def _write_stringcmd(self, text: str) -> None:
        msg = self.client.persistent.netchan.message
        msg.write_byte(STRINGCMD)
        msg.write_string(text)

    def forward_to_server(self) -> None:
        """Sends a command the client doesn't know to the server."""
        cls = self.client.persistent
        name = self.engine.commands.arg(0)
        if cls.state.value <= CA.CONNECTED.value or name[:1] in ("-", "+"):
            printing.printf(f'Unknown command "{name}"\n')
            return

        msg = cls.netchan.message
        msg.write_byte(STRINGCMD)
        msg.append_text(name)
        if self.engine.commands.argc() > 1:
            msg.append_text(" ")
            msg.append_text(self.engine.commands.args)

    def cmd_command(self) -> None:
        """``cmd ...``: sends the rest of the line to the server."""
        cls = self.client.persistent
        if cls.state not in (CA.CONNECTED, CA.ACTIVE):
            printing.printf(f'Can\'t "{self.engine.commands.arg(0)}", not connected\n')
            return
        if self.engine.commands.argc() > 1:  # not the command itself
            cls.netchan.message.write_byte(STRINGCMD)
            cls.netchan.message.append_text(self.engine.commands.args)

    def drop(self) -> None:
        """Disconnects after an ERR_DROP."""
        cls = self.client.persistent
        if cls.state in (CA.UNINITIALIZED, CA.DISCONNECTED):
            return
        self.disconnect()
        # drop the loading plaque, unless this is the game's first start
        if cls.disable_server_count != -1:
            self.client.screen.end_loading_plaque()

    def _send_connect_packet(self) -> None:
        """We have the server's challenge: ask to connect."""
        cls = self.client.persistent
        adr = _address(cls.server_name)
        if adr is None:
            printing.printf("Bad server address\n")
            cls.connect_time = 0
            return

        qport = int(self.engine.cvars.value("qport"))
        self.engine.cvars.userinfo_modified = False
        request = (f"connect {protocol.PROTOCOL_VERSION:d} {qport:d} {cls.challenge:d} "
                   f'"{self.engine.cvars.user_info()}"\n')
        self.engine.netchan.out_of_band_print(NS_CLIENT, adr, request)

    def check_for_resend(self) -> None:
        """Connects to a local server, or asks the server for a challenge again."""
        cls = self.client.persistent
        if cls.state == CA.DISCONNECTED and self.engine.frame_state.server_state:
            # a local server is running and we aren't in it; no challenge needed
            cls.state = CA.CONNECTING
            cls.server_name = "localhost"
            self._send_connect_packet()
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
        self.engine.netchan.out_of_band_print(NS_CLIENT, adr, "getchallenge\n")

    def connect_command(self) -> None:
        """``connect <server>``."""
        if self.engine.commands.argc() != 2:
            printing.printf("usage: connect <server>\n")
            return

        if self.engine.frame_state.server_state:
            # a local server stops first (this is how saved games reconnect)
            self.engine.server.shutdown("Server quit\n", False)

        self.engine.network.config(True)  # allow remote
        self.disconnect()
        cls = self.client.persistent
        cls.state = CA.CONNECTING
        cls.server_name = self.engine.commands.arg(1)
        cls.connect_time = -99999  # check_for_resend() fires at once

    def rcon_command(self) -> None:
        """``rcon ...``: sends the rest of the line to a server, with rcon_password."""
        password = self.client.cvars.rcon_password.string
        if password is None:
            printing.printf("You must set 'rcon_password' before\n"
                                    "issuing an rcon command.\n")
            return

        self.engine.network.config(True)  # allow remote

        words = [self.engine.commands.arg(i) for i in range(1, self.engine.commands.argc())]
        message = b"\xff\xff\xff\xffrcon " + _encode(password) + b" " + \
            b"".join(_encode(word) + b" " for word in words)

        cls = self.client.persistent
        if cls.state.value >= CA.CONNECTED.value:
            to = cls.netchan.remote_address
        else:
            if not self.client.cvars.rcon_address.string:
                printing.printf("You must either be connected,\n"
                                        "or set the 'rcon_address' cvar\n"
                                        "to issue rcon commands\n")
                return
            # the C sends to an empty address when the name doesn't resolve
            to = _address(self.client.cvars.rcon_address.string) or protocol.NetAddress()
            if to.port == 0:
                to.port = DEFAULT_PORT

        self.engine.network.send_packet(NS_CLIENT, message + b"\0", to)

    def disconnect(self) -> None:
        """Goes to the full screen console, telling the server we left.

        Also called from Com_Error, so it mustn't raise errors itself.
        """
        cls = self.client.persistent
        cl = self.client.level
        if cls.state == CA.DISCONNECTED:
            return

        if self.engine.frame_cvars.timedemo and self.engine.frame_cvars.timedemo.value:
            elapsed = system.milliseconds() - cl.timedemo_start
            if elapsed > 0:
                printing.printf("%i frames, %3.1f seconds: %3.1f fps\n\n",
                                cl.timedemo_frames, elapsed / 1000.0,
                                        cl.timedemo_frames * 1000.0 / elapsed)

        vectors.vector_clear(cl.refdef.blend)
        vid.set_palette(None)
        self.client.menus.stack.force_menu_off()
        cls.connect_time = 0
        self.client.cinematic.stop()
        self.client.music.stop()

        if cls.demo_recording:
            self.client.stop_recording()

        # three times, in case packets are lost
        final = bytes([STRINGCMD]) + b"disconnect"
        for _ in range(3):
            self.engine.netchan.transmit(cls.netchan, final)

        self.client.clear_state()

        if cls.download:  # stop a download
            cls.download.close()
            cls.download = None
        self.client.http_downloads.cancel(True)
        self.client.http_downloads.referer = ""
        cls.download_name = ""
        cls.download_position = 0

        cls.state = CA.DISCONNECTED
        self.client.sound.underwater = False

        self.client.write_configuration()  # for the game or mod being left
        # back to the game the player chose (a server may have used another mod)
        self.engine.cvars.set("game", self.engine.frame_state.user_given_game)

    def changing_command(self) -> None:
        """The server hints that it changes map: drop to the console."""
        cls = self.client.persistent
        if cls.download:
            return  # not in the middle of downloading a map

        self.client.screen.begin_loading_plaque()
        cls.state = CA.CONNECTED  # not active, but not disconnected
        # reset in case it didn't settle (a problem with the faster reconnects)
        self.client.keys.any_down = 0
        printing.printf("\nChanging map...\n")
        if self.client.http_downloads.server_retry != "":
            self.client.http_downloads.set_server(self.client.http_downloads.server_retry)

    def reconnect_command(self) -> None:
        """The server changes level: join it again."""
        cls = self.client.persistent
        if cls.download is not None:
            return  # not in the middle of downloading a map

        self.client.sound.stop_all_sounds()
        if cls.state == CA.CONNECTED:
            printing.printf("reconnecting...\n")
            self._write_stringcmd("new")
            return

        if cls.server_name:
            if cls.state.value >= CA.CONNECTED.value:
                self.disconnect()
                cls.connect_time = cls.realtime - 1500
            else:
                cls.connect_time = -99999  # at once
            cls.state = CA.CONNECTING
            printing.printf("reconnecting...\n")

    def _client_connect(self) -> None:
        """The server accepted us."""
        cls = self.client.persistent
        if cls.state == CA.CONNECTED:
            printing.printf("Dup connect received.  Ignored.\n")
            return

        netchan = self.engine.netchan
        netchan.setup(NS_CLIENT, cls.netchan, netchan.net_from, cls.quake_port)
        server = network.address_to_string(cls.netchan.remote_address)
        for i in range(1, self.engine.commands.argc()):
            arg = self.engine.commands.arg(i)
            if arg.startswith("dlserver="):
                self.client.http_downloads.referer = f"quake2://{server}"[:32 - 1]
                self.client.http_downloads.set_server(arg[len("dlserver="):])
                if self.client.http_downloads.server:
                    printing.printf("HTTP downloading enabled, URL: %s\n",
                                    self.client.http_downloads.server)

        # A local single player game pauses while we connect and load (it lets
        # through a few frames: four of the game's, or a hundred when the level
        # was visited before). Com_ServerState() is 2 (ss_game) for a local
        # game that is not a demo or cinematic. The game is unpaused once we
        # join, unless it was paused already; cl_loadpaused 0 turns this off.
        engine = self.engine
        if engine.frame_state.server_state == 2 and engine.cvars.value("maxclients") <= 1:
            if self.client.cvars.loadpaused.value and not self.client.cvars.paused.value:
                self.client.paused_at_load = True
                self.engine.cvars.set("paused", "1")

        self._write_stringcmd("new")
        cls.state = CA.CONNECTED

    def _challenge(self) -> None:
        self.client.persistent.challenge = parse_int(self.engine.commands.arg(1))
        self._send_connect_packet()

    def _read_packet(self) -> None:
        cls = self.client.persistent
        msg = self.engine.net_message

        if msg.cursize >= 4 and struct.unpack("<l", msg.data[:4])[0] == -1:
            try:
                self._connectionless_packet()
            except errors.DropError:
                raise
            except Exception as err:
                self._untrusted_data_error(err, "connectionless packet", False)
            return

        if cls.state in (CA.DISCONNECTED, CA.CONNECTING):
            return  # not connected: dropped
        if msg.cursize < 8:
            sender = network.address_to_string(self.engine.netchan.net_from)
            printing.printf(f"{sender}: Runt packet\n")
            return
        if not network.same_address(self.engine.netchan.net_from, cls.netchan.remote_address):
            sender = network.address_to_string(self.engine.netchan.net_from)
            printing.dprintf(f"{sender}:sequenced packet without connection\n")
            return
        if not self.engine.netchan.process(cls.netchan, msg):
            return  # not accepted

        try:
            self.client.parser.parse_server_message()
        except errors.DropError:
            raise
        except Exception as err:
            self._untrusted_data_error(err, "server message", True)

    def read_packets(self) -> None:
        """Reads every packet that arrived, then checks for a timed out server."""
        while True:
            sender = self.engine.network.get_packet(NS_CLIENT, self.engine.net_message)
            if sender is None:
                break
            self.engine.netchan.net_from = sender
            self._read_packet()

        cls = self.client.persistent
        cl = self.client.level
        silent = cls.realtime - cls.netchan.last_received
        timeout = self.client.cvars.timeout.value * 1000
        if cls.state.value >= CA.CONNECTED.value and silent > timeout:
            cl.timeout_count += 1
            if cl.timeout_count > 5:  # five frames' grace, for debuggers
                printing.printf("\nServer connection timed out.\n")
                self.disconnect()
        else:
            cl.timeout_count = 0

    def packet_command(self) -> None:
        """``packet <destination> <contents>``."""
        if self.engine.commands.argc() != 3:
            printing.printf("packet <destination> <contents>\n")
            return

        self.engine.network.config(True)  # allow remote
        adr = _address(self.engine.commands.arg(1))
        if adr is None:
            printing.printf("Bad address\n")
            return
        self.engine.network.send_packet(NS_CLIENT, packet_text(self.engine.commands.arg(2)), adr)

    def ping_servers(self) -> None:
        """``pingservers``: asks for info by broadcast, multicast and the address book."""
        self.engine.network.config(True)  # allow remote
        printing.printf("pinging broadcast...\n")
        query = f"info {protocol.PROTOCOL_VERSION}"

        def ping(adrtype: protocol.NetAddressType) -> None:
            adr = protocol.NetAddress()
            adr.type = adrtype
            adr.port = DEFAULT_PORT
            self.engine.netchan.out_of_band_print(NS_CLIENT, adr, query)

        if not self.engine.cvars.get("noudp", "0", CVAR_NOSET).value:
            ping(protocol.NetAddressType.BROADCAST)
            printing.printf("pinging multicast...\n")
            ping(protocol.NetAddressType.MULTICAST6)
        if not self.engine.cvars.get("noipx", "0", CVAR_NOSET).value:
            ping(protocol.NetAddressType.BROADCAST_IPX)

        for i in range(state.NUM_ADDRESSBOOK_ENTRIES):
            text = self.engine.cvars.string(f"adr{i}")
            if not text:
                continue
            printing.printf(f"pinging {text}...\n")
            adr = _address(text)
            if adr is None:
                printing.printf(f"Bad address: {text}\n")
                continue
            self.engine.netchan.out_of_band_print(NS_CLIENT, adr, query)

    def _gui_command(self) -> None:
        """A command from a front end on this machine."""
        if not self.engine.network.is_local(self.engine.netchan.net_from):
            printing.printf("Command packet from remote host.  Ignored.\n")
            return
        self.engine.commands.add_text(self.engine.net_message.read_string())
        self.engine.commands.add_text("\n")

    def _print(self) -> None:
        printing.printf("%s", self.engine.net_message.read_string())

    def _ping(self) -> None:
        self.engine.netchan.out_of_band_print(NS_CLIENT, self.engine.netchan.net_from, "ack")

    def _echo(self) -> None:
        netchan = self.engine.netchan
        netchan.out_of_band_print(NS_CLIENT, netchan.net_from, self.engine.commands.arg(1))

    def _untrusted_data_error(self, err: Exception, what: str, drop_connection: bool) -> None:
        """Reports an exception while reading a packet (not in the C).

        Packets are untrusted data; an exception a bad one causes (where the C
        would read garbage) would otherwise end the program. A message from
        the server drops the connection, as the C's ERR_DROP for an illegible
        message; a connectionless packet, which anyone can send, is ignored.
        The traceback shows with developer 1.
        """
        printing.dprintf("{}".format("".join(traceback.format_exception(err))))
        sender = network.address_to_string(self.engine.netchan.net_from)
        if drop_connection:
            printing.error(ERR_DROP, "CL_ParseServerMessage: %s in %s from %s",
                                   type(err).__name__, what, sender)
        printing.printf(f"CL_ReadPackets: {type(err).__name__} in {what} from {sender}, "
                                "ignored\n")
