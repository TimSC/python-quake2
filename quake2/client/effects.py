"""The client's particle effects (Yamagi's cl_effects.c, with
muzzle_flashes.py and entity_effects.py): bursts, trails, the lights an
effect adds, and the entities' events.

``Effects``, the client's part (``client.effects``), makes them in the
client's particle system; each stops early when the pool runs out. The
helpers that need no client stay functions. The trails walk from ``start`` to
``end`` a fixed spacing at a time, as the C does, including how the C
counts its steps (see ``countdown``).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import particles, scene, state, temp_entities
from quake2.shared import rand, vectors
from quake2.shared.effects import EF_GIB, EF_GREENGIB, EF_ROCKET, MZ_LOGIN, MZ_LOGOUT, EntityEvent
from quake2.shared.game_api import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_BODY,
    CHAN_WEAPON,
    EntityState,
)

if TYPE_CHECKING:
    from quake2.client.main import Client

GRAVITY = particles.GRAVITY
INSTANT = particles.INSTANT
# the colors of the teleport, widow and BFG-like bursts
BURST_COLORS = (2 * 8, 13 * 8, 21 * 8, 18 * 8)
NUKE_COLORS = (110, 112, 114, 116)


def vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


def trail_start(start: np.ndarray, end: np.ndarray,
                 spacing: float) -> tuple[np.ndarray, np.ndarray, Any]:
    """A trail's first point, its step (``spacing`` along it) and its length."""
    move = vector()
    move[:] = start
    vec = vector()
    vectors.vector_subtract(end, start, vec)
    length = vectors.vector_normalize(vec)
    vectors.vector_scale(vec, spacing, vec)
    return move, vec, length


def countdown(length: Any, step: float, whole: bool = False) -> Iterator[None]:
    """The passes of the C's ``while (len > 0) { len -= step; ... }``.

    ``whole`` is for the C's ``int len``: the length is cut to a whole
    number first, and after each step again, so a step under 1 still takes
    away 1.
    """
    if whole:
        length = int(length)
        while length > 0:
            length = int(length - step)
            yield
    else:
        while length > 0:
            length -= step
            yield


def normal_vectors(forward: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two unit vectors at right angles to ``forward`` (unit) and each other."""
    right = vector()
    up = vector()
    # this rotation and negation guarantees a vector not colinear with forward
    right[1] = -forward[0]
    right[2] = forward[1]
    right[0] = forward[2]
    d = vectors.dot_product(right, forward)
    vectors.vector_ma(right, -d, forward, right)
    vectors.vector_normalize(right)
    vectors.cross_product(right, forward, up)
    return right, up


def _random_direction() -> np.ndarray:
    direction = vector()
    direction[0] = rand.crandk()
    direction[1] = rand.crandk()
    direction[2] = rand.crandk()
    vectors.vector_normalize(direction)
    return direction


class Effects:
    """The client's particle effects, trails and effect lights: made in its
    particle system, at its time."""

    def __init__(self, client: "Client") -> None:
        self.client = client

    def teleporter_particles(self, ent: EntityState) -> None:
        """The sparkles rising from a teleporter pad."""
        time = self.client.level.time
        for _ in range(8):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = 0xDB
            for j in range(2):
                p.org[j] = ent.origin[j] - 16 + (rand.randk() & 31)
                p.vel[j] = rand.crandk() * 14
            p.org[2] = ent.origin[2] - 8 + (rand.randk() & 7)
            p.vel[2] = 80 + (rand.randk() & 7)
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = -GRAVITY
            p.alpha = 1.0
            p.alphavel = -0.5

    def logout_effect(self, org: np.ndarray, kind: int) -> None:
        """A player logging in (green), out (red) or respawning (yellow)."""
        colors = {MZ_LOGIN: 0xD0, MZ_LOGOUT: 0x40}
        time = self.client.level.time
        for _ in range(500):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = colors.get(kind, 0xE0) + (rand.randk() & 7)
            p.org[0] = org[0] - 16 + rand.frandk() * 32
            p.org[1] = org[1] - 16 + rand.frandk() * 32
            p.org[2] = org[2] - 24 + rand.frandk() * 56
            for j in range(3):
                p.vel[j] = rand.crandk() * 20
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = -GRAVITY
            p.alpha = 1.0
            p.alphavel = -1.0 / (1.0 + rand.frandk() * 0.3)

    def item_respawn_particles(self, org: np.ndarray) -> None:
        time = self.client.level.time
        for _ in range(64):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = 0xD4 + (rand.randk() & 3)
            p.org[0] = org[0] + rand.crandk() * 8
            p.org[1] = org[1] + rand.crandk() * 8
            p.org[2] = org[2] + rand.crandk() * 8
            for j in range(3):
                p.vel[j] = rand.crandk() * 8
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = -GRAVITY * 0.2
            p.alpha = 1.0
            p.alphavel = -1.0 / (1.0 + rand.frandk() * 0.3)

    def _explosion_burst(self, org: np.ndarray, color: int, count: int, color_run: int | None,
                         speed: int, fade: float, fade_time: float, fade_spread: float,
                         glow: scene.ParticleGlow = scene.ParticleGlow.NORMAL) -> None:
        """Particles flung from ``org`` in every direction, then falling."""
        time = self.client.level.time
        for _ in range(count):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = color + (rand.randk() & 7 if color_run is None else rand.randk() % color_run)
            for j in range(3):
                p.org[j] = org[j] + ((rand.randk() % 32) - 16)
                p.vel[j] = (rand.randk() % (2 * speed)) - speed
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = -GRAVITY
            p.alpha = 1.0
            p.alphavel = -fade / (fade_time + rand.frandk() * fade_spread)
            p.glow = glow

    def explosion_particles(self, org: np.ndarray) -> None:
        self._explosion_burst(org, 0xE0, 256, None, 192, 0.8, 0.5, 0.3,
                              scene.ParticleGlow.EMISSIVE)

    def bfg_explosion_particles(self, org: np.ndarray) -> None:
        self._explosion_burst(org, 0xD0, 256, None, 192, 0.8, 0.5, 0.3,
                              scene.ParticleGlow.EMISSIVE)

    def color_explosion_particles(self, org: np.ndarray, color: int, run: int) -> None:
        self._explosion_burst(org, color, 128, run, 128, 0.4, 0.6, 0.2)

    def big_teleport_particles(self, org: np.ndarray) -> None:
        """A boss teleporting: a ring of particles drawn in, rising."""
        time = self.client.level.time
        for _ in range(4096):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = BURST_COLORS[rand.randk() & 3]
            angle = math.pi * 2 * (rand.randk() & 1023) / 1023.0
            dist = rand.randk() & 31
            p.org[0] = org[0] + math.cos(angle) * dist
            p.vel[0] = math.cos(angle) * (70 + (rand.randk() & 63))
            p.accel[0] = -math.cos(angle) * 100
            p.org[1] = org[1] + math.sin(angle) * dist
            p.vel[1] = math.sin(angle) * (70 + (rand.randk() & 63))
            p.accel[1] = -math.sin(angle) * 100
            p.org[2] = org[2] + 8 + (rand.randk() % 90)
            p.vel[2] = -100 + (rand.randk() & 31)
            p.accel[2] = GRAVITY * 4
            p.alpha = 1.0
            p.alphavel = -0.3 / (0.5 + rand.frandk() * 0.3)

    def blaster_particles(self, org: np.ndarray, direction: np.ndarray) -> None:
        """A blaster bolt's impact puff, glowing in Q2RTX."""
        self.blaster_particles2(org, direction, 0xE0, scene.ParticleGlow.EMISSIVE)

    def blaster_particles2(self, org: np.ndarray, direction: np.ndarray, color: int,
                           glow: scene.ParticleGlow = scene.ParticleGlow.NORMAL) -> None:
        """A blaster impact puff in eight shades of ``color``."""
        time = self.client.level.time
        for _ in range(40):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = color + (rand.randk() & 7)
            d = rand.randk() & 15
            for j in range(3):
                p.org[j] = org[j] + ((rand.randk() & 7) - 4) + d * direction[j]
                p.vel[j] = direction[j] * 30 + rand.crandk() * 40
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = -GRAVITY
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.5 + rand.frandk() * 0.3)
            p.glow = glow

    def teleport_particles(self, org: np.ndarray) -> None:
        """A player teleporting: a box of particles bursting out."""
        time = self.client.level.time
        direction = vector()
        for i in range(-16, 16 + 1, 4):
            for j in range(-16, 16 + 1, 4):
                for k in range(-16, 32 + 1, 4):
                    p = self.client.particles.new()
                    if p is None:
                        return
                    p.time = time
                    p.color = 7 + (rand.randk() & 7)
                    p.alpha = 1.0
                    p.alphavel = -1.0 / (0.3 + (rand.randk() & 7) * 0.02)
                    p.org[0] = org[0] + i + (rand.randk() & 3)
                    p.org[1] = org[1] + j + (rand.randk() & 3)
                    p.org[2] = org[2] + k + (rand.randk() & 3)
                    direction[0] = j * 8.0
                    direction[1] = i * 8.0
                    direction[2] = k * 8.0
                    vectors.vector_normalize(direction)
                    vectors.vector_scale(direction, 50 + (rand.randk() & 63), p.vel)
                    p.accel[0] = p.accel[1] = 0
                    p.accel[2] = -GRAVITY

    def widow_splash(self, org: np.ndarray) -> None:
        time = self.client.level.time
        for _ in range(256):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = BURST_COLORS[rand.randk() & 3]
            direction = _random_direction()
            vectors.vector_ma(org, 45.0, direction, p.org)
            vectors.vector_ma(vectors.ORIGIN, 40.0, direction, p.vel)
            p.accel[0] = p.accel[1] = 0
            p.alpha = 1.0
            p.alphavel = -0.8 / (0.5 + rand.frandk() * 0.3)

    def _shell(self, origin: np.ndarray, count: int, radius: float,
               color: int | Callable[[], int]) -> None:
        """A sphere of particles around ``origin``, drawn for one frame."""
        time = self.client.level.time
        for _ in range(count):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = INSTANT
            p.color = color if isinstance(color, int) else color()
            vectors.vector_ma(origin, radius, _random_direction(), p.org)

    def tracker_shell(self, origin: np.ndarray) -> None:
        self._shell(origin, 300, 40, 0)

    def monster_plasma_shell(self, origin: np.ndarray) -> None:
        self._shell(origin, 40, 10, 0xE0)

    def widow_beam_out(self, sustain: "temp_entities.Sustain") -> None:
        """The widow's beam out: a sphere growing over 2.1 seconds."""
        ratio = 1.0 - ((sustain.endtime - self.client.level.time) / 2100.0)
        self._shell(sustain.org, 300, 45.0 * ratio, lambda: BURST_COLORS[rand.randk() & 3])

    def nuke_blast(self, sustain: "temp_entities.Sustain") -> None:
        """The nuke: a sphere growing over a second."""
        ratio = 1.0 - ((sustain.endtime - self.client.level.time) / 1000.0)
        self._shell(sustain.org, 700, 200.0 * ratio, lambda: NUKE_COLORS[rand.randk() & 3])

    def _plume(self, org: np.ndarray, direction: np.ndarray, color: int, count: int,
               magnitude: int,
               gravity: float) -> None:
        """Particles blown along ``direction``, spreading."""
        right, up = normal_vectors(direction)
        time = self.client.level.time
        for _ in range(count):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.color = color + (rand.randk() & 7)
            for j in range(3):
                p.org[j] = org[j] + magnitude * 0.1 * rand.crandk()
            vectors.vector_scale(direction, magnitude, p.vel)
            d = rand.crandk() * magnitude / 3
            vectors.vector_ma(p.vel, d, right, p.vel)
            d = rand.crandk() * magnitude / 3
            vectors.vector_ma(p.vel, d, up, p.vel)
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = gravity
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.5 + rand.frandk() * 0.3)

    def particle_steam_effect(self, org: np.ndarray, direction: np.ndarray, color: int, count: int,
                              magnitude: int) -> None:
        self._plume(org, direction, color, count, magnitude, -GRAVITY / 2)

    def particle_smoke_effect(self, org: np.ndarray, direction: np.ndarray, color: int, count: int,
                              magnitude: int) -> None:
        """Like steam, but without gravity."""
        self._plume(org, direction, color, count, magnitude, 0)

    def steam_sustain(self, sustain: "temp_entities.Sustain") -> None:
        """A steam jet's puff, every ``thinkinterval``."""
        direction = vector()
        direction[:] = sustain.dir
        self._plume(sustain.org, direction, sustain.color, sustain.count, sustain.magnitude,
                    -GRAVITY / 2)
        sustain.nextthink += sustain.thinkinterval

    def blaster_trail(self, start: np.ndarray, end: np.ndarray) -> None:
        self._blaster_trail(start, end, 0xE0, whole=True)

    def blaster_trail2(self, start: np.ndarray, end: np.ndarray) -> None:
        """The green blaster's trail; its particles keep the color of their last use, as in
        the C, whose length here is a float."""
        self._blaster_trail(start, end, None, whole=False)

    def _blaster_trail(self, start: np.ndarray, end: np.ndarray, color: int | None,
                       whole: bool) -> None:
        move, vec, length = trail_start(start, end, 5)
        time = self.client.level.time
        for _ in countdown(length, 5, whole=whole):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.3 + rand.frandk() * 0.2)
            if color is not None:
                p.color = color
                # Q2RTX's blaster trail glows; its green one is left normal
                p.glow = scene.ParticleGlow.EMISSIVE
            for j in range(3):
                p.org[j] = move[j] + rand.crandk()
                p.vel[j] = rand.crandk() * 5
                p.accel[j] = 0
            move += vec

    def flag_trail(self, start: np.ndarray, end: np.ndarray, color: int) -> None:
        self._flag_trail(start, end, color, whole=True)

    def tag_trail(self, start: np.ndarray, end: np.ndarray, color: int) -> None:
        """The tag token's trail: a flag trail with one more particle at the end."""
        self._flag_trail(start, end, color, whole=False, to_end=True)

    def _flag_trail(self, start: np.ndarray, end: np.ndarray, color: int, whole: bool,
                    to_end: bool = False) -> None:
        move, vec, length = trail_start(start, end, 5)
        time = self.client.level.time
        if to_end:
            # the C's `while (len >= 0)`
            steps = 0
            while length >= 0:
                length -= 5
                steps += 1
            passes: Iterator[Any] = iter(range(steps))
        else:
            passes = countdown(length, 5, whole=whole)
        for _ in passes:
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.8 + rand.frandk() * 0.2)
            p.color = color
            for j in range(3):
                p.org[j] = move[j] + rand.crandk() * 16
                p.vel[j] = rand.crandk() * 5
                p.accel[j] = 0
            move += vec

    def diminishing_trail(self, start: np.ndarray, end: np.ndarray, old: state.ClientEntity,
                          flags: int) -> None:
        """A gib's blood, or a grenade's or rocket's smoke, thinning out as it flies."""
        move, vec, length = trail_start(start, end, 0.5)
        time = self.client.level.time
        if old.trail_count > 900:
            orgscale, velscale = 4, 15
        elif old.trail_count > 800:
            orgscale, velscale = 2, 10
        else:
            orgscale, velscale = 1, 5

        for _ in countdown(length, 0.5, whole=True):
            if self.client.particles.full():
                return
            # fewer particles as it flies
            if (rand.randk() & 1023) < old.trail_count:
                p = self.client.particles.new()
                p.accel[:] = 0
                p.time = time
                if flags & (EF_GIB | EF_GREENGIB):
                    p.alpha = 1.0
                    p.alphavel = -1.0 / (1 + rand.frandk() * 0.4)
                    base = 0xE8 if flags & EF_GIB else 0xDB
                    p.color = base + (rand.randk() & 7)
                    for j in range(3):
                        p.org[j] = move[j] + rand.crandk() * orgscale
                        p.vel[j] = rand.crandk() * velscale
                        p.accel[j] = 0
                    p.vel[2] -= GRAVITY
                else:
                    p.alpha = 1.0
                    p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
                    p.color = 4 + (rand.randk() & 7)
                    for j in range(3):
                        p.org[j] = move[j] + rand.crandk() * orgscale
                        p.vel[j] = rand.crandk() * velscale
                    p.accel[2] = 20
            old.trail_count = max(old.trail_count - 5, 100)
            move += vec

    def rocket_trail(self, start: np.ndarray, end: np.ndarray, old: state.ClientEntity) -> None:
        """A rocket's smoke and fire."""
        self.diminishing_trail(start, end, old, EF_ROCKET)
        move, vec, length = trail_start(start, end, 1)
        time = self.client.level.time
        for _ in countdown(length, 1, whole=True):
            if self.client.particles.full():
                return
            if (rand.randk() & 7) == 0:
                p = self.client.particles.new()
                p.accel[:] = 0
                p.time = time
                p.alpha = 1.0
                p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
                p.color = 0xDC + (rand.randk() & 3)
                p.glow = scene.ParticleGlow.EMISSIVE
                for j in range(3):
                    p.org[j] = move[j] + rand.crandk() * 5
                    p.vel[j] = rand.crandk() * 20
                p.accel[2] = -GRAVITY
            move += vec

    def rail_trail(self, start: np.ndarray, end: np.ndarray) -> None:
        """The railgun's spiral and its core."""
        move = vector()
        move[:] = start
        vec = vector()
        vectors.vector_subtract(end, start, vec)
        length = int(vectors.vector_normalize(vec))
        right, up = normal_vectors(vec)
        time = self.client.level.time
        direction = vector()
        for i in range(length):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.accel[:] = 0
            d = i * 0.1
            vectors.vector_scale(right, math.cos(d), direction)
            vectors.vector_ma(direction, math.sin(d), up, direction)
            p.alpha = 1.0
            p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
            p.color = 0x74 + (rand.randk() & 7)
            p.glow = scene.ParticleGlow.EMISSIVE
            for j in range(3):
                p.org[j] = move[j] + direction[j] * 3
                p.vel[j] = direction[j] * 6
            move += vec

        # the core
        spacing = 0.75
        vectors.vector_scale(vec, spacing, vec)
        move[:] = start
        for _ in countdown(length, spacing, whole=True):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = time
            p.accel[:] = 0
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.6 + rand.frandk() * 0.2)
            p.color = 0x0 + (rand.randk() & 15)
            for j in range(3):
                p.org[j] = move[j] + rand.crandk() * 3
                p.vel[j] = rand.crandk() * 3
                p.accel[j] = 0
            move += vec

    def ionripper_trail(self, start: np.ndarray, end: np.ndarray) -> None:
        """The ionripper's trail, its particles flung left and right in turn."""
        move, vec, length = trail_start(start, end, 5)
        time = self.client.level.time
        left = False
        for _ in countdown(length, 5, whole=True):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 0.5
            p.alphavel = -1.0 / (0.3 + rand.frandk() * 0.2)
            p.color = 0xE4 + (rand.randk() & 3)
            for j in range(3):
                p.org[j] = move[j]
                p.accel[j] = 0
            p.vel[0] = 10 if left else -10
            left = not left
            p.vel[1] = 0
            p.vel[2] = 0
            move += vec

    def bubble_trail(self, start: np.ndarray, end: np.ndarray) -> None:
        """Bubbles every 32 units."""
        move, vec, length = trail_start(start, end, 32)
        time = self.client.level.time
        for _ in range(0, int(length), 32):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (1 + rand.frandk() * 0.2)
            p.color = 4 + (rand.randk() & 7)
            for j in range(3):
                p.org[j] = move[j] + rand.crandk() * 2
                p.vel[j] = rand.crandk() * 5
            p.vel[2] += 6
            move += vec

    def bubble_trail2(self, start: np.ndarray, end: np.ndarray, spacing: int) -> None:
        """Bubbles every ``spacing`` units, rising faster."""
        move, vec, length = trail_start(start, end, spacing)
        time = self.client.level.time
        # the C's int i < float len
        for _ in range(0, math.ceil(length), spacing):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -1.0 / (1 + rand.frandk() * 0.1)
            p.color = 4 + (rand.randk() & 7)
            for j in range(3):
                p.org[j] = move[j] + rand.crandk() * 2
                p.vel[j] = rand.crandk() * 10
            p.org[2] -= 4
            p.vel[2] += 20
            move += vec

    def debug_trail(self, start: np.ndarray, end: np.ndarray) -> None:
        """A line of long-lived particles, for debugging."""
        move, vec, length = trail_start(start, end, 3)
        for _ in countdown(length, 3):
            p = self.client.particles.new()
            if p is None:
                return
            p.time = self.client.level.time
            p.accel[:] = 0
            p.vel[:] = 0
            p.alpha = 1.0
            p.alphavel = -0.1
            p.color = 0x74 + (rand.randk() & 7)
            p.org[:] = move
            move += vec

    def force_wall(self, start: np.ndarray, end: np.ndarray, color: int) -> None:
        move, vec, length = trail_start(start, end, 4)
        time = self.client.level.time
        for _ in countdown(length, 4):
            if self.client.particles.full():
                return
            if rand.frandk() > 0.3:
                p = self.client.particles.new()
                p.accel[:] = 0
                p.time = time
                p.alpha = 1.0
                p.alphavel = -1.0 / (3.0 + rand.frandk() * 0.5)
                p.color = color
                for j in range(3):
                    p.org[j] = move[j] + rand.crandk() * 3
                    p.accel[j] = 0
                p.vel[0] = 0
                p.vel[1] = 0
                p.vel[2] = -40 - (rand.crandk() * 10)
            move += vec

    def tracker_trail(self, start: np.ndarray, end: np.ndarray, color: int) -> None:
        """The tracker's trail, a wave along its path."""
        move, vec, length = trail_start(start, end, 1)
        forward = vector()
        forward[:] = vec
        angle_dir = vector()
        right, up = vector(), vector()
        vectors.vector_to_angles(forward, angle_dir)
        vectors.angle_vectors(angle_dir, forward, right, up)
        vectors.vector_scale(vec, 3, vec)
        time = self.client.level.time
        for _ in countdown(length, 3):
            p = self.client.particles.new()
            if p is None:
                return
            p.accel[:] = 0
            p.time = time
            p.alpha = 1.0
            p.alphavel = -2.0
            p.color = color
            dist = vectors.dot_product(move, forward)
            vectors.vector_ma(move, 8 * math.cos(dist), up, p.org)
            for j in range(3):
                p.vel[j] = 0
                p.accel[j] = 0
            p.vel[2] = 5
            move += vec

    def heatbeam(self, start: np.ndarray, forward: np.ndarray) -> None:
        """The rings around the player's heat beam."""
        cl = self.client.level
        end = vector()
        vectors.vector_ma(start, 4096, forward, end)
        move = vector()
        move[:] = start
        vec = vector()
        vectors.vector_subtract(end, start, vec)
        length = vectors.vector_normalize(vec)
        right = vector()
        up = vector()
        right[:] = cl.v_right
        up[:] = cl.v_up
        vectors.vector_ma(move, -0.5, right, move)
        vectors.vector_ma(move, -0.5, up, move)
        time = cl.time
        ltime = cl.time / 1000.0
        step = 32.0
        start_pt = math.fmod(ltime * 96.0, step)
        vectors.vector_ma(move, start_pt, vec, move)
        vectors.vector_scale(vec, step, vec)
        rstep = math.pi / 10.0
        direction = vector()
        i = start_pt
        while i < length:
            if i > step * 5:
                # no rings after the fifth
                break
            rot = 0
            while rot < math.pi * 2:
                p = self.client.particles.new()
                if p is None:
                    return
                p.time = time
                p.accel[:] = 0
                variance = 0.5
                c = math.cos(rot) * variance
                s = math.sin(rot) * variance
                # trimmed near the start, so it looks like it starts at the origin
                if i < 10:
                    vectors.vector_scale(right, c * (i / 10.0), direction)
                    vectors.vector_ma(direction, s * (i / 10.0), up, direction)
                else:
                    vectors.vector_scale(right, c, direction)
                    vectors.vector_ma(direction, s, up, direction)
                p.alpha = 0.5
                p.alphavel = -1000.0
                p.color = 223 - (rand.randk() & 7)
                for j in range(3):
                    p.org[j] = move[j] + direction[j] * 3
                    p.vel[j] = 0
                rot += rstep
            move += vec
            i += step

    def flashlight(self, entity: int, pos: np.ndarray) -> None:
        self.color_flash(pos, entity, 400, 1, 1, 1)

    def color_flash(self, pos: np.ndarray, entity: int, intensity: float, r: float, g: float,
                    b: float) -> None:
        """A flash of light for 100 ms."""
        cl = self.client.level
        light = self.client.dynamic_lights.alloc(entity, cl.time)
        light.origin[:] = pos
        light.radius = intensity
        light.minlight = 250
        light.die = cl.time + 100
        light.color[:] = (r, g, b)

    def _event_sound(self, ent: EntityState, name: str, channel: int,
                     attenuation: float) -> None:
        self.client.sound.start_sound(None, ent.number, channel, self.client.sound.register(name),
                                      1,
                             attenuation, 0)

    def entity_event(self, ent: EntityState) -> None:
        """The sound (and particles) of an event on an entity this frame."""
        event = EntityEvent
        if ent.event == event.ITEM_RESPAWN:
            self._event_sound(ent, "items/respawn1.wav", CHAN_WEAPON, ATTN_IDLE)
            self.item_respawn_particles(ent.origin)
        elif ent.event == event.PLAYER_TELEPORT:
            self._event_sound(ent, "misc/tele1.wav", CHAN_WEAPON, ATTN_IDLE)
            self.teleport_particles(ent.origin)
        elif ent.event == event.FOOTSTEP:
            if self.client.cvars.footsteps.value:
                self.client.sound.start_sound(None, ent.number, CHAN_BODY,
                                              self.client.temp_entities.random_footstep(), 1,
                                     ATTN_NORM, 0)
        elif ent.event == event.FALLSHORT:
            self._event_sound(ent, "player/land1.wav", CHAN_AUTO, ATTN_NORM)
        elif ent.event == event.FALL:
            # `*` is the player model's own sound
            self._event_sound(ent, "*fall2.wav", CHAN_AUTO, ATTN_NORM)
        elif ent.event == event.FALLFAR:
            self._event_sound(ent, "*fall1.wav", CHAN_AUTO, ATTN_NORM)

    def clear_effects(self) -> None:
        self.client.particles.clear()
        self.client.dynamic_lights.clear()
        self.client.light_styles.clear()
