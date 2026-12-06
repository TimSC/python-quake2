"""The entities each client sees (Yamagi's sv_entities.c).

Every server frame, ``build_client_frame`` picks the entities a client can
see or hear and stores their states (and the player state and the visible
areas) as the client's frame. ``write_frame_to_client`` then sends that
frame as a delta from the last frame the client acknowledged.
``record_demo_message`` writes a whole frame for ``serverrecord``.

The frames' entity states live in one ring shared by all clients,
``svs.client_entities``.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from q2data import demo as q2demo
from quake2.engine import entity_delta, player_delta, printing, protocol
from quake2.engine.messages import SizeBuffer
from quake2.game import edict
from quake2.server.state import Client, ClientFrame
from quake2.shared.effects import RF_BEAM
from quake2.shared.game_api import EntityState

if TYPE_CHECKING:
    from quake2.server.context import Server

NO_ENTITY = 99999  # past the last entity number, ends the merge in write_packet_entities()
SOUND_RANGE = 400.0  # sounds of entities without a model are sent within this distance
DEMO_MESSAGE_SIZE = 32768

# the PVS around the view position (see fat_pvs())
_fat_pvs = bytearray(65536 // 8)


def write_remove(msg: SizeBuffer, number: int) -> None:
    """Tells the client an entity is no longer in its frame."""
    bits = protocol.U_REMOVE
    if number >= 256:
        bits |= protocol.U_NUMBER16 | protocol.U_MOREBITS1
    msg.write_byte(bits & 255)
    if bits & 0xff00:
        msg.write_byte((bits >> 8) & 255)
    if bits & protocol.U_NUMBER16:
        msg.write_short(number)
    else:
        msg.write_byte(number)


def write_packet_entities(old: Sequence[EntityState],
                          new: Sequence[EntityState],
                          msg: SizeBuffer,
                          baselines: Sequence[EntityState], maxclients: int) -> None:
    """Writes the entities of a frame as a delta from an older frame.

    Both lists are in entity number order. An entity in both gets a delta
    (no bytes if it didn't change; players always get one, which keeps
    their old origin and stops them warping), a new one a delta from its
    baseline, and one that's gone a remove. The list stops early when the
    message gets near full.
    """
    msg.write_byte(protocol.SvcOp.PACKETENTITIES)

    oldindex = newindex = 0
    while newindex < len(new) or oldindex < len(old):
        if msg.cursize > protocol.MAX_MSGLEN - 150:
            break

        newent = new[newindex] if newindex < len(new) else None
        oldent = old[oldindex] if oldindex < len(old) else None
        newnum = newent.number if newent is not None else NO_ENTITY
        oldnum = oldent.number if oldent is not None else NO_ENTITY

        if newnum == oldnum:
            entity_delta.write_delta(oldent, newent, msg, False, newnum <= maxclients)
            oldindex += 1
            newindex += 1
        elif newnum < oldnum:
            baseline = baselines[newnum] if newnum < len(baselines) else None
            entity_delta.write_delta(baseline, newent, msg, True, True)
            newindex += 1
        else:
            write_remove(msg, oldnum)
            oldindex += 1

    msg.write_short(0)  # end of packetentities


def _has_bit(bits, n: int) -> bool:
    return bool(bits[n >> 3] & (1 << (n & 7)))


def _sendable(ent) -> bool:
    """Entities without a model are sent only for an effect, a sound or an event."""
    if ent.svflags & edict.SVF_NOCLIENT:
        return False
    s = ent.s
    return bool(s.modelindex or s.effects or s.sound or s.event)


class ClientFrames:
    """The frames the clients are sent: the entities each can see or hear,
    written as a delta from the frame it last acknowledged."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server

    def frame_entities(self, frame: ClientFrame | None) -> list[EntityState]:
        """A client frame's entity states, in entity number order."""
        if frame is None:
            return []
        ring = self.server.persistent.client_entities
        size = self.server.persistent.num_client_entities
        return [ring[(frame.first_entity + i) % size] for i in range(frame.num_entities)]

    def write_frame_to_client(self, client: Client, msg: SizeBuffer) -> None:
        """Writes the client's frame for this server frame."""
        sv = self.server.level
        frame = client.frames[sv.framenum & protocol.UPDATE_MASK]

        if client.lastframe <= 0 or sv.framenum - client.lastframe >= protocol.UPDATE_BACKUP - 3:
            # the client asks for a full frame, or hasn't got one through in a
            # long time: no delta
            oldframe = None
            lastframe = -1
        else:
            oldframe = client.frames[client.lastframe & protocol.UPDATE_MASK]
            lastframe = client.lastframe

        msg.write_byte(protocol.SvcOp.FRAME)
        msg.write_long(sv.framenum)
        msg.write_long(lastframe)  # what the delta is from
        msg.write_byte(client.suppressed_count)  # packets dropped for the rate
        client.suppressed_count = 0

        msg.write_byte(frame.areabytes)
        msg.write(bytes(frame.areabits[:frame.areabytes]))

        msg.write_byte(protocol.SvcOp.PLAYERINFO)
        player_delta.write_delta(oldframe.ps if oldframe else None, frame.ps, msg)

        baselines = sv.baselines[:sv.numbaselines]
        write_packet_entities(self.frame_entities(oldframe), self.frame_entities(frame), msg,
                              baselines, self.server.maxclients)

    def build_client_frame(self, client: Client) -> None:
        """Builds the client's frame: its player state, areas and visible entities."""
        clent = self.server.client_edict(client)
        if not clent.client:
            return  # not in the game yet

        svs = self.server.persistent
        frame = client.frames[self.server.level.framenum & protocol.UPDATE_MASK]
        frame.senttime = svs.realtime  # for the ping

        ps = clent.client.ps
        org = (np.asarray(ps.pmove.origin, dtype=np.float32) * np.float32(0.125)
               + ps.viewoffset).astype(np.float32)

        leafnum = self.engine.collision.point_leafnum(org)
        clientarea = self.engine.collision.leaf_area(leafnum)
        clientcluster = self.engine.collision.leaf_cluster(leafnum)

        frame.areabytes = self.engine.collision.write_area_bits(frame.areabits, clientarea)
        frame.ps = copy.deepcopy(ps)

        pvs = self.fat_pvs(org)
        phs = self.engine.collision.cluster_phs(clientcluster)

        frame.num_entities = 0
        frame.first_entity = svs.next_client_entities

        for e in range(1, self.server.game.num_edicts):
            ent = self.server.edict(e)
            if not _sendable(ent):
                continue
            if ent is not clent and not self._visible(ent, org, clientarea, phs, pvs):
                continue

            if ent.s.number != e:
                printing.dprintf("FIXING ENT->S.NUMBER!!!\n")
                ent.s.number = e

            state = svs.client_entities[svs.next_client_entities % svs.num_client_entities]
            state.copy_from(ent.s)
            if ent.owner is clent:
                state.solid = 0  # the player's own missiles aren't solid to them

            svs.next_client_entities += 1
            frame.num_entities += 1

    def record_demo_message(self) -> None:
        """Writes the whole world, without deltas, to the server demo.

        For footage to merge or assemble into demos (``serverrecord``).
        """
        svs = self.server.persistent
        if not svs.demofile:
            return

        buf = SizeBuffer()
        buf.init(DEMO_MESSAGE_SIZE)

        # a frame message without a player state
        buf.write_byte(protocol.SvcOp.FRAME)
        buf.write_long(self.server.level.framenum)
        buf.write_byte(protocol.SvcOp.PACKETENTITIES)

        nostate = EntityState()
        for e in range(1, self.server.game.num_edicts):
            ent = self.server.edict(e)
            if ent.inuse and ent.s.number and _sendable(ent):
                entity_delta.write_delta(nostate, ent.s, buf, False, True)

        buf.write_short(0)  # end of packetentities

        # and the multicasts since the last frame
        buf.write(bytes(svs.demo_multicast.data[:svs.demo_multicast.cursize]))
        svs.demo_multicast.clear()

        q2demo.write_block(svs.demofile, buf.data[:buf.cursize])

    def fat_pvs(self, org: np.ndarray) -> bytearray:
        """The PVS of all the leafs within 8 units of org.

        The client interpolates its view position, so one point's PVS isn't
        enough.
        """
        mins = org - 8
        maxs = org + 8
        leafs, _ = self.engine.collision.box_leafnums(mins, maxs, 64)
        count = len(leafs)
        if count < 1:
            printing.error(protocol.ERR_FATAL, "SV_FatPVS: count < 1")
        size = ((self.engine.collision.numclusters + 31) >> 5) << 2

        clusters = []
        for leaf in leafs[:count]:
            cluster = self.engine.collision.leaf_cluster(leaf)
            if cluster not in clusters:
                clusters.append(cluster)

        collision = self.engine.collision
        pvs = np.frombuffer(bytes(collision.cluster_pvs(clusters[0])[:size]), dtype=np.uint8)
        for cluster in clusters[1:]:
            pvs = pvs | np.frombuffer(bytes(collision.cluster_pvs(cluster)[:size]),
                                      dtype=np.uint8)
        _fat_pvs[:size] = pvs.tobytes()
        return _fat_pvs

    def _visible(self, ent, org: np.ndarray, clientarea: int, phs, pvs) -> bool:
        """Whether a client at org (in clientarea) sees or hears ent."""
        if not self.engine.collision.areas_connected(clientarea, ent.areanum):
            # doors can straddle two areas
            if not ent.areanum2 or not self.engine.collision.areas_connected(clientarea,
                                                                             ent.areanum2):
                return False  # blocked by a door

        if ent.s.renderfx & RF_BEAM:
            return _has_bit(phs, ent.clusternums[0])  # beams check one point, in the PHS

        if ent.num_clusters == -1:
            # in too many leafs to list: go by the head node
            if not self.engine.collision.headnode_visible(ent.headnode, pvs):
                return False
        elif not any(_has_bit(pvs, c) for c in ent.clusternums[:ent.num_clusters]):
            return False

        if not ent.s.modelindex:
            # a sound that would be attenuated away
            delta = org - ent.s.origin
            if float(np.dot(delta, delta)) > SOUND_RANGE * SOUND_RANGE:
                return False
        return True
