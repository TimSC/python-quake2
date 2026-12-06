"""What clients send the server (Yamagi's sv_user.c).

``execute_client_message`` reads a client's packet: user info, its moves
(checksummed, and replayed for dropped packets) and string commands. The
string commands the server knows are the parser's ``user_commands``: the
sign-on sequence (``new``, ``configstrings``, ``baselines``, ``begin``),
downloads, ``nextserver``, ``disconnect`` and ``info``; the game gets the
others.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from quake2.engine import (
    crc,
    entity_delta,
    messages,
    printing,
    protocol,
    usercmd_delta,
)
from quake2.engine.messages import SizeBuffer
from quake2.engine.protocol import ERR_DROP
from quake2.server import state
from quake2.shared import infostring
from quake2.shared.infostring import MAX_INFO_STRING
from quake2.shared.limits import (
    CS_NAME,
    CS_STATUSBAR,
    CS_STATUSBAR_END,
    MAX_CONFIGSTRINGS,
    MAX_QPATH,
)
from quake2.shared.movement import UserCmd
from quake2.shared.text import parse_int

if TYPE_CHECKING:
    from quake2.server.main import Server

CS = state.ClientState
SS = state.ServerState
SVC = protocol.SvcOp
CLC = protocol.ClcOp

MAX_STRINGCMDS = 8  # string commands a packet may run

CMD_MARGIN = 40  # message space kept for a command
SAFE_MARGIN = 24  # message space kept for more data added elsewhere

DOWNLOAD_CHUNK = 1024


def _stufftext(msg: SizeBuffer, text: str) -> None:
    msg.write_byte(SVC.STUFFTEXT)
    msg.write_string(text)


def _enough_space(msg: SizeBuffer, size: int, optimized: int) -> bool:
    """Whether size more bytes fit in a sign-on message."""
    if not optimized and msg.cursize >= protocol.MAX_MSGLEN // 2:
        return False
    return msg.cursize + size <= protocol.MAX_MSGLEN - (CMD_MARGIN + SAFE_MARGIN)


def _write_download_refusal(msg: SizeBuffer) -> None:
    msg.write_byte(SVC.DOWNLOAD)
    msg.write_short(-1)
    msg.write_byte(0)


class ClientMessageParser:
    """What the clients send the server: their moves, their string commands (sign-on, downloads, or
    the game's) and their userinfo."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server
        # the string commands the server runs itself; the others go to the game
        self.user_commands: dict[str, Callable[[state.Client], None]] = {
            # sent by the client itself
            "new": self._new,
            "configstrings": self._configstrings,
            "baselines": self._baselines,
            "begin": self._begin,
            "nextserver": self._nextserver,
            "disconnect": self._disconnect,
            # typed at the client's console
            "info": self._show_serverinfo,
            "download": self._begin_download,
            "nextdl": self._next_download,
        }

    def _same_level(self) -> bool:
        """Whether the command's spawn count is this level's (not one changed while connecting)."""
        return (self.engine.commands.argc() > 1
                and self._arg_int(1) == self.server.persistent.spawncount)

    def _begin_demo_server(self) -> None:
        name = f"demos/{self.server.level.name}"
        _, self.server.level.demofile = self.engine.filesystem.open_file(name, False)
        if not self.server.level.demofile:
            printing.error(ERR_DROP, "Couldn't open %s\n", name)

    def _new(self, cl: state.Client) -> None:
        """The server's first message to a client, on connecting and on each level."""
        printing.dprintf("New() from %s\n", cl.name)
        if cl.state != CS.CONNECTED:
            printing.printf("New not valid -- already spawned\n")
            return

        sv = self.server.level
        if sv.state == SS.DEMO:
            self._begin_demo_server()  # demo servers just send the file
            return

        # the serverdata, for every kind of server: the protocol and the game directory
        msg = cl.netchan.message
        msg.write_byte(SVC.SERVERDATA)
        msg.write_long(protocol.PROTOCOL_VERSION)
        msg.write_long(self.server.persistent.spawncount)
        msg.write_byte(1 if sv.attractloop else 0)
        msg.write_string(self.engine.cvars.string("gamedir"))

        playernum = -1 if sv.state in (SS.CINEMATIC, SS.PIC) else cl.slot
        msg.write_short(playernum)
        msg.write_string(sv.configstrings[CS_NAME])  # the full level name

        if sv.state == SS.GAME:
            self.server.edict(playernum + 1).s.number = playernum + 1
            cl.lastcmd = UserCmd()
            _stufftext(msg, f"cmd configstrings {self.server.persistent.spawncount} 0\n")

    def _print_overflowed_configstrings(self) -> None:
        overflow = self.server.level.configstrings_overflow
        if not overflow:
            return
        printing.printf("Failed to load %i resources: configstrings overflowed\n",
                        len(overflow))
        for name in overflow:
            printing.printf("  %s\n", name)

    def _index_skips(self, start: int, end: int) -> int:
        """The configstrings after start that its text runs into.

        A configstring that fills its MAX_QPATH buffer runs into the next ones,
        as the statusbar program does. Here the whole text is in the first
        index, and the ones its length covers are skipped.
        """
        length = len(self.server.level.configstrings[start])
        i = start
        while i < end - 1 and length >= MAX_QPATH * (i - start + 1):
            i += 1
        return i - start

    def _next_configstring(self, i: int, opt: int) -> int:
        # the statusbar program goes as one string
        if opt & state.OPTIMIZE_HUDSEND and CS_STATUSBAR <= i < CS_STATUSBAR_END:
            return i + 1 + self._index_skips(i, CS_STATUSBAR_END)
        return i + 1

    def _add_baselines(self, cl: state.Client, start: int, allow_zero: bool) -> None:
        """Sends the entity baselines from start that fit, and the next command."""
        sv = self.server.level
        msg = cl.netchan.message
        optimized = self.server.optimizations() & state.OPTIMIZE_MSGUTIL
        start = max(start, 0)

        i = start
        while i < sv.numbaselines:
            base = sv.baselines[i]
            if base.modelindex or base.sound or base.effects:
                if not _enough_space(msg, entity_delta.delta_size(None, base, True, True),
                                     optimized):
                    break
                msg.write_byte(SVC.SPAWNBASELINE)
                entity_delta.write_delta(None, base, msg, True, True)
            i += 1

        if not allow_zero and i == start and i < sv.numbaselines:
            printing.printf("%s: skipping index %i: too big to send\n", "SV_AddBaselines", i)
            i += 1

        if i >= sv.numbaselines:
            _stufftext(msg, f"precache {self.server.persistent.spawncount}\n")
        else:
            _stufftext(msg, f"cmd baselines {self.server.persistent.spawncount} {i}\n")

    def _configstrings(self, cl: state.Client) -> None:
        """Sends the configstrings from the given index that fit, and the next command."""
        start = self._start_arg()
        printing.dprintf("Configstrings(%i) from %s\n", start, cl.name)
        if cl.state != CS.CONNECTED:
            printing.printf("configstrings not valid -- already spawned\n")
            return
        if not self._same_level():
            printing.printf("SV_Configstrings_f from different level\n")
            self._new(cl)
            return

        msg = cl.netchan.message
        opt = self.server.optimizations()
        i = start
        while i < MAX_CONFIGSTRINGS:
            cs = self.server.level.configstrings[i]
            if cs != "":
                if not _enough_space(msg, messages.config_string_size(cs),
                                     opt & state.OPTIMIZE_MSGUTIL):
                    break
                msg.write_byte(SVC.CONFIGSTRING)
                msg.write_config_string(i, cs)
            i = self._next_configstring(i, opt)

        if i == start and i < MAX_CONFIGSTRINGS:
            printing.printf("%s: skipping index %i: too big to send\n",
                            "SV_Configstrings_f", i)
            i = self._next_configstring(i, opt)

        if i < MAX_CONFIGSTRINGS:
            _stufftext(msg, f"cmd configstrings {self.server.persistent.spawncount} {i}\n")
            return

        self._print_overflowed_configstrings()
        if opt & state.OPTIMIZE_CSBASE:
            self._add_baselines(cl, 0, True)  # the rest of the packet for baselines
        else:
            _stufftext(msg, f"cmd baselines {self.server.persistent.spawncount} 0\n")

    def _baselines(self, cl: state.Client) -> None:
        start = self._start_arg()
        printing.dprintf("Baselines(%i) from %s\n", start, cl.name)
        if cl.state != CS.CONNECTED:
            printing.printf("baselines not valid -- already spawned\n")
            return
        if not self._same_level():
            printing.printf("SV_Baselines_f from different level\n")
            self._new(cl)
            return
        self._add_baselines(cl, start, False)

    def _begin(self, cl: state.Client) -> None:
        """The client has everything: it enters the game."""
        printing.dprintf("Begin() from %s\n", cl.name)
        if self._arg_int(1) != self.server.persistent.spawncount:
            printing.printf("SV_Begin_f from different level\n")
            self._new(cl)
            return

        cl.state = CS.SPAWNED
        self.server.game.client_begin(self.server.player)
        self.engine.commands.insert_from_defer()

    def download_allowed(self, name: str) -> bool:
        """Whether the allow_download cvars let a client download a file (zoid's rules)."""
        cvars = self.server.cvars
        if ".." in name or "\\" in name or ":" in name or not cvars.allow_download.value:
            return False
        if name[:1] in (".", "/"):
            return False  # no leading dot, and it must be relative
        for prefix, allowed in (("players/", cvars.allow_download_players),
                                ("models/", cvars.allow_download_models),
                                ("sound/", cvars.allow_download_sounds),
                                ("maps/", cvars.allow_download_maps)):
            if name.startswith(prefix) and not allowed.value:
                return False
        return "/" in name  # it must be in a directory

    def _begin_download(self, cl: state.Client) -> None:
        """Starts a download (from an offset, to resume one)."""
        name = self.engine.commands.arg(1)
        offset = max(self._arg_int(2), 0) if self.engine.commands.argc() > 2 else 0

        if not self.download_allowed(name):
            _write_download_refusal(cl.netchan.message)
            return

        if cl.download:
            self.engine.filesystem.free_file(cl.download)

        cl.downloadsize, cl.download = self.engine.filesystem.load_file(name)
        cl.downloadcount = min(offset, cl.downloadsize)

        # maps from the game's own paks can't be downloaded
        if not cl.download or (name.startswith("maps/")
                               and self.engine.filesystem.file_from_protected_pak):
            printing.dprintf("Couldn't download %s to %s\n", name, cl.name)
            if cl.download:
                self.engine.filesystem.free_file(cl.download)
                cl.download = None
            _write_download_refusal(cl.netchan.message)
            return

        self._next_download(cl)
        printing.dprintf("Downloading %s to %s\n", name, cl.name)

    def next_server(self) -> None:
        """Goes on to the nextserver cvar's command (after a cinematic, demo or end picture)."""
        sv = self.server.level
        if sv.state == SS.GAME or (sv.state == SS.PIC and not self.engine.cvars.value("coop")):
            return  # not while playing a normal game

        self.server.persistent.spawncount += 1  # so another doesn't sneak in
        v = self.engine.cvars.string("nextserver")
        self.engine.commands.add_text(f"{v}\n" if v else "killserver\n")
        self.engine.cvars.set("nextserver", "")

    def _nextserver(self, cl: state.Client) -> None:
        """A client finished or skipped a cinematic."""
        if self._arg_int(1) != self.server.persistent.spawncount:
            printing.dprintf("Nextserver() from wrong level, from %s\n", cl.name)
            return  # left over from the last server
        printing.dprintf("Nextserver() from %s\n", cl.name)
        self.next_server()

    def execute_user_command(self, cl: state.Client, text: str) -> None:
        """Runs a client's string command, or hands it to the game."""
        # no $cvar expansion: clients mustn't read the server's cvars
        self.engine.commands.tokenize(text, False)
        self.server.set_client(cl)

        handler = self.user_commands.get(self.engine.commands.arg(0))
        if handler is not None:
            handler(cl)
        elif self.server.level.state == SS.GAME:
            self.server.game.client_command(self.server.player)

    def _client_think(self, cl: state.Client, cmd: UserCmd) -> None:
        cl.command_msec -= cmd.msec
        if cl.command_msec < 0 and self.server.cvars.enforcetime.value:
            printing.dprintf("command_msec underflow from %s\n", cl.name)
            return
        self.server.game.client_think(self.server.client_edict(cl), cmd)

    def _read_move(self, cl: state.Client, msg: SizeBuffer) -> bool:
        """Reads a move and runs it (and the ones lost with dropped packets).

        False when the rest of the packet is to be ignored (a bad checksum).
        """
        checksum_index = msg.readcount
        checksum = msg.read_byte()
        lastframe = msg.read_slong()  # signed: -1 is no frame yet

        if lastframe != cl.lastframe:
            cl.lastframe = lastframe
            if cl.lastframe > 0:
                sent = cl.frames[cl.lastframe & protocol.UPDATE_MASK].senttime
                cl.frame_latency[cl.lastframe & (state.LATENCY_COUNTS - 1)] = \
                    self.server.persistent.realtime - sent

        oldest = UserCmd()
        oldcmd = UserCmd()
        newcmd = UserCmd()
        usercmd_delta.read_delta(msg, UserCmd(), oldest)
        usercmd_delta.read_delta(msg, oldest, oldcmd)
        usercmd_delta.read_delta(msg, oldcmd, newcmd)

        if cl.state != CS.SPAWNED:
            cl.lastframe = -1
            return True

        if msg.readcount > msg.cursize:
            # cut short by the end of the packet (the C checksums what lies
            # past it in its buffer, which fails)
            printing.dprintf("Failed command checksum for %s (truncated move)\n", cl.name)
            return False

        calculated = crc.sequence_crc_byte(msg.data, checksum_index + 1,
                                           msg.readcount - checksum_index - 1,
                                           cl.netchan.incoming_sequence)
        if calculated != checksum:
            printing.dprintf("Failed command checksum for %s (%d != %d)/%d\n",
                             cl.name, calculated, checksum, cl.netchan.incoming_sequence)
            return False

        if not self.server.cvars.paused.value:
            dropped = cl.netchan.dropped
            if dropped < 20:
                # replay what the dropped packets carried
                for _ in range(dropped - 2):
                    self._client_think(cl, cl.lastcmd)
                if dropped > 1:
                    self._client_think(cl, oldest)
                if dropped > 0:
                    self._client_think(cl, oldcmd)
            self._client_think(cl, newcmd)

        cl.lastcmd = newcmd
        return True

    def execute_client_message(self, cl: state.Client) -> None:
        """Reads the client's packet in net_message."""
        self.server.set_client(cl)
        msg = self.engine.net_message

        move_issued = False  # one move a packet
        string_commands = 0

        while True:
            if msg.readcount > msg.cursize:
                printing.printf("SV_ReadClientMessage: badread\n")
                self.server.drop_client(cl)
                return

            c = msg.read_byte()
            if c == -1:
                break

            if c == CLC.NOP:
                pass

            elif c == CLC.USERINFO:
                cl.userinfo = msg.read_string()[:MAX_INFO_STRING - 1]
                self.server.userinfo_changed(cl)

            elif c == CLC.MOVE:
                if move_issued:
                    return  # someone is trying to cheat
                move_issued = True
                if not self._read_move(cl, msg):
                    return

            elif c == CLC.STRINGCMD:
                text = msg.read_string()
                # against floods of string commands
                string_commands += 1
                if string_commands < MAX_STRINGCMDS:
                    self.execute_user_command(cl, text)
                if cl.state == CS.ZOMBIE:
                    return  # it disconnected

            else:
                printing.printf("SV_ReadClientMessage: unknown command char\n")
                self.server.drop_client(cl)
                return

    def _arg_int(self, i: int) -> int:
        return parse_int(self.engine.commands.arg(i))

    def _start_arg(self) -> int:
        return max(self._arg_int(2), 0) if self.engine.commands.argc() > 2 else 0

    def _show_serverinfo(self, cl: state.Client) -> None:
        infostring.print_info(self.engine.cvars.server_info())

    def _disconnect(self, cl: state.Client) -> None:
        self.server.drop_client(cl)

    def _next_download(self, cl: state.Client) -> None:
        """Sends the next chunk of the client's download."""
        if not cl.download:
            return

        n = min(cl.downloadsize - cl.downloadcount, DOWNLOAD_CHUNK)
        msg = cl.netchan.message
        msg.write_byte(SVC.DOWNLOAD)
        msg.write_short(n)

        cl.downloadcount += n
        msg.write_byte(cl.downloadcount * 100 // (cl.downloadsize or 1))  # percent
        msg.write(cl.download[cl.downloadcount - n:cl.downloadcount])

        if cl.downloadcount == cl.downloadsize:
            self.engine.filesystem.free_file(cl.download)
            cl.download = None
