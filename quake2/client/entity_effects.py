"""The particles some entities carry (Yamagi's cl_effects.c): the flies
around a corpse, the BFG's glow and the trap's swirl. The fly and BFG
particles turn at speeds seeded from the shared random sequence the first
time they are needed, as the C does.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import effects, particles, scene, state
from quake2.engine import messages, protocol
from quake2.shared import rand, vectors

if TYPE_CHECKING:
    from quake2.client.main import Client

class EntityEffects:
    """The particles some entities carry."""

    def __init__(self, client: "Client") -> None:
        self.client = client
        # the rotation speeds of the fly and BFG particles, seeded from the
        # shared random sequence the first time they are needed, as the C does
        self.avelocities = np.zeros((protocol.NUMVERTEXNORMALS, 3), dtype=np.float32)

    def _seed_avelocities(self) -> None:
        avelocities = self.avelocities
        if not avelocities[0][0]:
            for i in range(protocol.NUMVERTEXNORMALS):
                avelocities[i][0] = (rand.randk() & 255) * 0.01
                avelocities[i][1] = (rand.randk() & 255) * 0.01
                avelocities[i][2] = (rand.randk() & 255) * 0.01

    def _orbit(self, i: int, ltime: float) -> np.ndarray:
        """The direction particle ``i`` of an orbiting swarm faces at ``ltime`` (seconds)."""
        forward = effects.vector()
        angle = ltime * self.avelocities[i][0]
        sy = math.sin(angle)
        cy = math.cos(angle)
        angle = ltime * self.avelocities[i][1]
        sp = math.sin(angle)
        cp = math.cos(angle)
        forward[0] = cp * cy
        forward[1] = cp * sy
        forward[2] = -sp
        return forward

    def _orbit_particle(self, origin: np.ndarray, i: int, ltime: float, forward: np.ndarray,
                        time: float) -> particles.Particle | None:
        p = self.client.particles.new()
        if p is None:
            return None
        p.time = time
        dist = math.sin(ltime + i) * 64
        for j in range(3):
            p.org[j] = origin[j] + messages.VERTEX_NORMALS[i][j] * dist + forward[j] * 16
        p.vel[:] = 0
        p.accel[:] = 0
        return p

    def fly_particles(self, origin: np.ndarray, count: int) -> None:
        """The flies around a corpse."""
        time = self.client.level.time
        count = min(count, protocol.NUMVERTEXNORMALS)
        self._seed_avelocities()
        ltime = time / 1000.0
        for i in range(0, count, 2):
            p = self._orbit_particle(origin, i, ltime, self._orbit(i, ltime), time)
            if p is None:
                return
            p.color = 0
            p.colorvel = 0
            p.alpha = 1
            p.alphavel = -100

    def fly_effect(self, ent: state.ClientEntity, origin: np.ndarray) -> None:
        """The flies come in over 20 seconds, stay, and go over the last 20 of a minute."""
        time = self.client.level.time
        if ent.fly_stop_time < time:
            starttime = time
            ent.fly_stop_time = time + 60000
        else:
            starttime = ent.fly_stop_time - 60000
        n = time - starttime
        if n < 20000:
            count = int(n * 162 / 20000.0)
        else:
            n = ent.fly_stop_time - time
            count = int(n * 162 / 20000.0) if n < 20000 else 162
        self.fly_particles(origin, count)

    def bfg_particles(self, ent: Any) -> None:
        """The swarm around a BFG ball."""
        time = self.client.level.time
        self._seed_avelocities()
        ltime = time / 1000.0
        v = effects.vector()
        for i in range(protocol.NUMVERTEXNORMALS):
            p = self._orbit_particle(ent.origin, i, ltime, self._orbit(i, ltime), time)
            if p is None:
                return
            vectors.vector_subtract(p.org, ent.origin, v)
            dist = vectors.vector_length(v) / 90.0
            p.color = math.floor(0xD0 + dist * 7)
            p.colorvel = 0
            p.glow = scene.ParticleGlow.EMISSIVE
            p.alpha = 1.0 - dist
            p.alphavel = -100

    def trap_particles(self, ent: Any) -> None:
        """The trap's rising column, and its burst."""
        time = self.client.level.time
        ent.origin[2] -= 14
        start = effects.vector()
        end = effects.vector()
        start[:] = ent.origin
        end[:] = ent.origin
        end[2] += 64
        move, vec, length = effects.trail_start(start, end, 5)
        for _ in effects.countdown(length, 5, whole=True):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.3 + rand.frandk() * 0.2)
            p.color = 0xE0
            for j in range(3):
                p.org[j] = move[j] + rand.crandk()
                p.vel[j] = rand.crandk() * 15
                p.accel[j] = 0
            p.accel[2] = effects.GRAVITY
            move += vec

        ent.origin[2] += 14
        org = effects.vector()
        org[:] = ent.origin
        direction = effects.vector()
        for i in range(-2, 2 + 1, 4):
            for j in range(-2, 2 + 1, 4):
                for k in range(-2, 4 + 1, 4):
                    p = self.client.particles.new()
                    if p is None:
                        return
                    p.time = time
                    p.color = 0xE0 + (rand.randk() & 3)
                    p.alpha = 1.0
                    p.alphavel = -1.0 / (0.3 + (rand.randk() & 7) * 0.02)
                    p.org[0] = org[0] + i + ((rand.randk() & 23) * rand.crandk())
                    p.org[1] = org[1] + j + ((rand.randk() & 23) * rand.crandk())
                    p.org[2] = org[2] + k + ((rand.randk() & 23) * rand.crandk())
                    direction[0] = j * 8.0
                    direction[1] = i * 8.0
                    direction[2] = k * 8.0
                    vectors.vector_normalize(direction)
                    vectors.vector_scale(direction, 50 + (rand.randk() & 63), p.vel)
                    p.accel[0] = p.accel[1] = 0
                    p.accel[2] = -effects.GRAVITY
