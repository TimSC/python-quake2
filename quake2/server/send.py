"""What the server sends to its clients (Yamagi's sv_send.c).

Prints, stuffed commands, multicasts (to everyone, or to the clients that
can see or hear a point) and sounds, which collect in ``sv.multicast`` and
then go into each chosen client's reliable message or datagram; and, every
frame, each client's datagram (its frame, then the multicasts) within its
rate.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import numpy as np

from q2data import FormatError
from q2data import demo as q2demo
from quake2.engine import printing, protocol
from quake2.engine.messages import SizeBuffer
from quake2.engine.protocol import ERR_DROP, ERR_FATAL
from quake2.game import edict
from quake2.server import state
from quake2.shared import vectors
from quake2.shared.contents import MASK_WATER
from quake2.shared.game_api import ATTN_NONE, CHAN_NO_PHS_ADD, CHAN_RELIABLE, PRINT_HIGH, Multicast

if TYPE_CHECKING:
    from quake2.server.main import Server

CS = state.ClientState
SS = state.ServerState

# the entity number and channel share a signed 16 bit value: 13 bits for the
# entity, 3 for the channel
SND_MAX_ENTNUM = 4095

# (reliable?, the mask to check the clients against) of each multicast
_MULTICASTS = {
    Multicast.ALL: (False, None), Multicast.ALL_R: (True, None),
    Multicast.PHS: (False, "phs"), Multicast.PHS_R: (True, "phs"),
    Multicast.PVS: (False, "pvs"), Multicast.PVS_R: (True, "pvs"),
}


def _write_print(msg: SizeBuffer, level: int, text: str) -> None:
    msg.write_byte(protocol.SvcOp.PRINT)
    msg.write_byte(level)
    msg.write_string(text)


def client_printf(cl: state.Client, level: int, fmt: str, *args) -> None:
    """Prints text on one client (it shows if its msg level lets it)."""
    _write_print(cl.netchan.message, level, ((fmt % args) if args else fmt)[:1023])


def _in_mask(mask, cluster: int) -> bool:
    # the cluster is -1 in the void (or sometimes at a wall)
    return cluster >= 0 and bool(mask[cluster >> 3] & (1 << (cluster & 7)))


def _sound_origin(entity) -> np.ndarray:
    """Where an entity's sound comes from: its origin, or a brush model's centre."""
    if entity.solid == edict.SOLID_BSP:
        return (entity.s.origin + np.float32(0.5) * (entity.mins + entity.maxs)).astype(np.float32)
    return np.array(entity.s.origin, dtype=np.float32)


        # the clients not yet in the game get send_prep_client_messages()


class Sender:
    """What the server sends its clients: prints, multicasts, sounds and each frame's messages."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server

    def _clients(self) -> list[state.Client]:
        return self.server.persistent.clients[:self.server.maxclients]

    def flush_redirect(self, target: int, text: str) -> None:
        """Sends redirected console output to the rcon sender or the client."""
        if target == state.Redirect.PACKET:
            netchan = self.engine.netchan
            netchan.out_of_band_print(protocol.NetSource.SERVER, netchan.net_from,
                                      "print\n" + text)
        elif target == state.Redirect.CLIENT:
            _write_print(self.server.client.netchan.message, PRINT_HIGH, text)

    def broadcast_printf(self, level: int, fmt: str, *args) -> None:
        """Prints text on every client in the game (and a dedicated server's console)."""
        text = ((fmt % args) if args else fmt)[:2047]

        if self.engine.frame_cvars.dedicated.value:
            # without the high (coloured) bit
            printing.printf("%s", "".join(chr(ord(c) & 127) for c in text[:1023]))

        for cl in self._clients():
            if cl.state == CS.SPAWNED:
                _write_print(cl.netchan.message, level, text)

    def broadcast_command(self, fmt: str, *args) -> None:
        """Runs a command on every client (e.g. ``changing``, ``reconnect``)."""
        if not self.server.level.state.value:
            return
        text = ((fmt % args) if args else fmt)[:1023]
        self.server.level.multicast.write_byte(protocol.SvcOp.STUFFTEXT)
        self.server.level.multicast.write_string(text)
        self.multicast(None, Multicast.ALL_R)

    def _client_leaf(self, client: state.Client) -> tuple[int, int]:
        """The client's (area, cluster), worked out once a frame while it doesn't move."""
        e = self.server.client_edict(client)
        if (client.cached_framenum != self.server.level.framenum
                or not vectors.vectors_equal(client.cached_origin, e.s.origin)):
            client.cached_origin = [e.s.origin[0], e.s.origin[1], e.s.origin[2]]
            client.cached_leafnum = self.engine.collision.point_leafnum(e.s.origin)
            client.cached_area = self.engine.collision.leaf_area(client.cached_leafnum)
            client.cached_cluster = self.engine.collision.leaf_cluster(client.cached_leafnum)
            client.cached_framenum = self.server.level.framenum
        return client.cached_area, client.cached_cluster

    def multicast(self, origin, to) -> None:
        """Sends sv.multicast to the clients it is for, then clears it.

        ``MULTICAST_ALL`` goes to everyone (origin can be None), ``PVS`` to the
        clients that may see origin, ``PHS`` to those that may hear it. The
        ``_R`` kinds are reliable and also reach clients not yet in the game.
        """
        to = Multicast(to)  # the game passes the enum's integer
        if to not in _MULTICASTS:
            printing.error(ERR_FATAL, "%s: bad to:%i", "SV_Multicast", to.value)
        reliable, which = _MULTICASTS[to]

        sv = self.server.level
        from_area = 0
        mask = None
        if which is not None:
            leafnum = self.engine.collision.point_leafnum(origin)
            from_area = self.engine.collision.leaf_area(leafnum)
            cluster = self.engine.collision.leaf_cluster(leafnum)
            world = self.engine.collision
            mask = (world.cluster_phs if which == "phs" else world.cluster_pvs)(cluster)

        data = bytes(sv.multicast.data[:sv.multicast.cursize])
        if self.server.persistent.demofile:
            self.server.persistent.demo_multicast.write(data)  # serverrecord keeps everything

        for client in self._clients():
            if client.state in (CS.FREE, CS.ZOMBIE):
                continue
            if client.state != CS.SPAWNED and not reliable:
                continue
            if mask is not None:
                area, cluster = self._client_leaf(client)
                origin = self.server.client_edict(client).s.origin
                if not self._reaches(cluster, area, origin, mask, from_area):
                    continue
            (client.netchan.message if reliable else client.datagram).write(data)

        sv.multicast.clear()

    def start_sound(self, origin, entity, channel: int, soundindex: int,
                    volume: float, attenuation: float, timeofs: float) -> None:
        """Plays a sound on an entity's channel, for the clients that can hear it.

        An entity has eight channels (voice, weapon, feet...); channel 0 picks a
        free one, the others replace what plays on them. Channel bit 8 sends
        the sound to everyone, not only the PHS; an attenuation of 0 plays at
        full volume everywhere (up to 4 fades fastest). timeofs (0 to 0.255 s)
        starts the sound later in the frame. Without an origin the sound comes
        from the entity (the centre of a brush model).
        """
        if volume < 0.0 or volume > 1.0:
            printing.dprintf("%s: volume out of bounds [0-1]: %f\n", "SV_StartSound", volume)
            volume = 1.0
        if attenuation < 0.0 or attenuation > 4.0:
            printing.dprintf("%s: attenuation out of bounds [0-4]: %f\n",
                             "SV_StartSound", attenuation)
            attenuation = 0.0
        if timeofs < 0.0 or timeofs > 0.255:
            printing.dprintf("%s: timeofs out of bounds [0-0.255]: %f\n",
                             "SV_StartSound", timeofs)
            timeofs = 0.0

        ent = self.server.edict_index(entity)
        if ent > SND_MAX_ENTNUM:
            return

        flags = protocol.SND_ENT  # always the entity number, for the channel overrides
        if volume != protocol.DEFAULT_SOUND_PACKET_VOLUME:
            flags |= protocol.SND_VOLUME
        if attenuation != protocol.DEFAULT_SOUND_PACKET_ATTENUATION:
            flags |= protocol.SND_ATTENUATION
        # the client doesn't know brush models' odd origins, and an origin can
        # be given
        if (entity.svflags & edict.SVF_NOCLIENT or entity.solid == edict.SOLID_BSP
                or origin is not None):
            flags |= protocol.SND_POS
        if timeofs:
            flags |= protocol.SND_OFFSET

        if origin is None:
            origin = _sound_origin(entity)

        msg = self.server.level.multicast
        msg.write_byte(protocol.SvcOp.SOUND)
        msg.write_byte(flags)
        msg.write_byte(soundindex)
        if flags & protocol.SND_VOLUME:
            msg.write_byte(int(volume * 255))
        if flags & protocol.SND_ATTENUATION:
            msg.write_byte(int(attenuation * 64))
        if flags & protocol.SND_OFFSET:
            msg.write_byte(int(timeofs * 1000))
        msg.write_short((ent << 3) | (channel & 7))
        if flags & protocol.SND_POS:
            msg.write_pos(origin)

        # a sound that doesn't fade (radio chatter, voice-overs) goes to everyone
        use_phs = not (channel & CHAN_NO_PHS_ADD) and attenuation != ATTN_NONE
        if channel & CHAN_RELIABLE:
            to = Multicast.PHS_R if use_phs else Multicast.ALL_R
        else:
            to = Multicast.PHS if use_phs else Multicast.ALL
        self.multicast(origin, to)

    def _send_client_datagram(self, client: state.Client) -> None:
        """Sends the client its frame and the multicasts collected for it."""
        self.server.frames.build_client_frame(client)

        msg = SizeBuffer()
        msg.init(protocol.MAX_MSGLEN)
        msg.allowoverflow = True

        self.server.frames.write_frame_to_client(client, msg)

        # the multicasts after the entities, so their entity references are current
        if client.datagram.overflowed:
            printing.dprintf("WARNING: datagram overflowed for %s\n", client.name)
        else:
            msg.write(bytes(client.datagram.data[:client.datagram.cursize]))
        client.datagram.clear()

        if msg.overflowed:
            # it must leave room for the packet header
            printing.dprintf("WARNING: msg overflowed for %s\n", client.name)
            msg.clear()

        self.engine.netchan.transmit(client.netchan, bytes(msg.data[:msg.cursize]))
        # for the rate
        client.message_size[self.server.level.framenum % state.RATE_MESSAGES] = msg.cursize

    def _demo_completed(self) -> None:
        if self.server.level.demofile:
            self.engine.filesystem.close_file(self.server.level.demofile)
            self.server.level.demofile = 0
        self.server.parser.next_server()

    def _rate_drop(self, c: state.Client) -> bool:
        """Whether the client is over its rate and gets no packet this frame."""
        if c.netchan.remote_address.type == protocol.NetAddressType.LOOPBACK:
            return False  # never over the loopback
        if sum(c.message_size) > c.rate:
            c.suppressed_count += 1
            c.message_size[self.server.level.framenum % state.RATE_MESSAGES] = 0
            return True
        return False

    def _next_demo_chunk(self) -> bytes | None:
        """The next message of the demo the server plays; None at its end."""
        if self.server.cvars.paused.value:
            return b""

        demofile = self.server.level.demofile
        try:
            fs = self.engine.filesystem
            return q2demo.read_block(lambda size: fs.read_chunks(size, 1, demofile))
        except FormatError:
            printing.error(ERR_DROP, "SV_SendClientMessages: msglen > MAX_MSGLEN")
            return None

    def _send_disconnect(self, c: state.Client) -> None:
        """Drops a client whose reliable message overflowed."""
        c.netchan.message.clear()
        c.datagram.clear()
        self.broadcast_printf(PRINT_HIGH, "%s overflowed\n", c.name)
        self.server.drop_client(c)
        self.engine.netchan.transmit(c.netchan, b"")

    def _playing_media(self) -> bool:
        return self.server.level.state in (SS.CINEMATIC, SS.DEMO, SS.PIC)

    def send_client_messages(self) -> None:
        """Sends this frame's packet to every client in the game.

        A demo server sends each client the demo's next message instead.
        """
        if self.server.level.demofile and self.server.level.state == SS.DEMO:
            demo_msg = self._next_demo_chunk()
            if demo_msg is None:
                self._demo_completed()
                return
        else:
            demo_msg = b""

        for c in self._clients():
            if c.state == CS.FREE:
                continue
            if c.netchan.message.overflowed:
                self._send_disconnect(c)
                continue
            if self._playing_media():
                self.engine.netchan.transmit(c.netchan, demo_msg)
            elif c.state == CS.SPAWNED:
                if not self._rate_drop(c):
                    self._send_client_datagram(c)

    def send_prep_client_messages(self) -> None:
        """Sends the reliable messages of the clients still connecting."""
        if self._playing_media():
            return
        for c in self._clients():
            if c.state in (CS.FREE, CS.SPAWNED):
                continue
            if c.netchan.message.overflowed:
                self._send_disconnect(c)
                continue
            if (c.netchan.message.cursize
                or self.engine.frame_state.curtime - c.netchan.last_sent > 1000):
                self.engine.netchan.transmit(c.netchan, b"")  # the reliable part, if any

    def _reaches(self, cluster: int, area: int, origin, mask, from_area: int) -> bool:
        """Whether a client (in cluster and area, at origin) is in the multicast's mask."""
        if _in_mask(mask, cluster) and self.engine.collision.areas_connected(from_area, area):
            return True

        # A client half in opaque water has its origin below the surface but its
        # view above it, where it should see and hear things: try again higher up.
        # (Shooting under water from just above it has the same problem.)
        if self.engine.collision.point_contents(origin, 0) & MASK_WATER:
            higher = np.array(origin, dtype=np.float32)
            higher[2] += np.float32(32.0)
            world = self.engine.collision
            leafnum = world.point_leafnum(higher)
            if (_in_mask(mask, world.leaf_cluster(leafnum))
                    and world.areas_connected(from_area, world.leaf_area(leafnum))):
                return True
        return False
