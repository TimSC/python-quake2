"""The client's particles (Yamagi's cl_particles.c).

The particles come from a fixed pool, as in Quake II: when all of them are
in use, effects make fewer. Each particle moves on its own from where it
was made (``org``, ``vel``, ``accel``) and fades at ``alphavel`` a second,
so a frame only has to work out where each one is now.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from quake2.client import scene
from quake2.shared import rand

if TYPE_CHECKING:
    from quake2.client.main import Client

GRAVITY = 40
# a particle's alphavel for one drawn for a single frame
INSTANT = -10000.0


def _vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True, eq=False)
class Particle:
    time: float = 0.0  # when it was made (ms)
    org: np.ndarray = field(default_factory=_vector)
    vel: np.ndarray = field(default_factory=_vector)
    accel: np.ndarray = field(default_factory=_vector)
    color: int = 0
    colorvel: float = 0.0
    alpha: float = 0.0
    alphavel: float = 0.0  # per second; INSTANT for one frame
    glow: scene.ParticleGlow = scene.ParticleGlow.NORMAL


class ParticleSystem:
    """The pool of particles: those free to use and those in the world.

    ``active`` runs from the oldest particle to the newest. The C keeps a
    linked list with the newest at its head, so a frame walks ``active``
    from the newest, and adds them to the view in the C's order.
    """

    def __init__(self, client: "Client", count: int = scene.MAX_PARTICLES) -> None:
        self.client = client
        self.pool = [Particle() for _ in range(count)]
        self.free: list[Particle] = []  # a stack; the next to use is last
        self.active: list[Particle] = []
        self.clear()

    def clear(self) -> None:
        self.free[:] = reversed(self.pool)
        self.active.clear()

    def full(self) -> bool:
        return not self.free

    def new(self) -> Particle | None:
        """A free particle, now in the world; None when all are in use.

        Its fields are as its last use left them, as in the C: the effects
        set what they use. Its glow, which isn't the C's, starts normal.
        """
        if not self.free:
            return None
        particle = self.free.pop()
        particle.glow = scene.ParticleGlow.NORMAL
        self.active.append(particle)
        return particle

    def add_to_view(self, time: float) -> None:
        """Adds the particles to the view at ``time`` (ms), and frees the faded ones."""
        shown: list[Particle] = []  # newest first, as the C's list
        ages: list[float] = []
        alphas: list[float] = []
        for p in reversed(self.active):
            if p.alphavel != INSTANT:
                age = (time - p.time) * 0.001
                alpha = p.alpha + age * p.alphavel
                if alpha <= 0:
                    self.free.append(p)
                    continue
            else:
                age = 0.0
                alpha = p.alpha
                # shown this frame only
                p.alphavel = 0.0
                p.alpha = 0.0
            shown.append(p)
            ages.append(age)
            alphas.append(min(alpha, 1.0))
        self.active[:] = shown[::-1]
        if not shown:
            return
        # where each is now, all at once: org + vel * age + accel * age²,
        # in float32 as a particle's own arrays would sum it (age rounded
        # to float32 first, age² worked out in double)
        age = np.array(ages)
        origins = (np.array([p.org for p in shown]) + np.array([p.vel for p in shown])
                   * age.astype(np.float32)[:, None]
                   + np.array([p.accel for p in shown]) * (age * age).astype(np.float32)[:, None])
        self.client.scene.add_particles(origins, [p.color for p in shown], alphas,
                                        [p.glow for p in shown])

    def _spray(self, org: np.ndarray, direction: np.ndarray, color: int, count: int,
               color_mask: int, spread: int, gravity: float, fade: float,
               glow: scene.ParticleGlow = scene.ParticleGlow.NORMAL) -> None:
        """Particles scattered around ``org`` and along ``direction``, falling and fading.

        ``color_mask`` picks from the colors after ``color`` (0 for the one
        color), ``spread`` how far along ``direction`` they go, and ``fade``
        how much longer than half a second they may last.
        """
        time = self.client.level.time
        for _ in range(count):
            p = self.new()
            if p is None:
                return
            p.time = time
            p.color = color + (rand.randk() & color_mask) if color_mask > 1 else color
            d = rand.randk() & spread
            for j in range(3):
                p.org[j] = org[j] + ((rand.randk() & 7) - 4) + d * direction[j]
                p.vel[j] = rand.crandk() * 20
            p.accel[0] = p.accel[1] = 0
            p.accel[2] = gravity
            p.alpha = 1.0
            p.alphavel = -1.0 / (0.5 + rand.frandk() * fade)
            p.glow = glow

    def particle_effect(self, org: np.ndarray, direction: np.ndarray, color: int,
                        count: int) -> None:
        """Wall impact puffs: eight shades of ``color``, falling a little
        slower; dim in Q2RTX, as its impacts and blood."""
        self._spray(org, direction, color, count, 7, 31, -GRAVITY + 0.2, 0.3,
                    scene.ParticleGlow.DIM)

    def particle_effect2(self, org: np.ndarray, direction: np.ndarray, color: int,
                         count: int) -> None:
        """A tighter puff, in eight shades of ``color``."""
        self._spray(org, direction, color, count, 7, 7, -GRAVITY, 0.3)

    def particle_effect3(self, org: np.ndarray, direction: np.ndarray, color: int,
                         count: int) -> None:
        """A tight puff of one color that rises."""
        self._spray(org, direction, color, count, 0, 7, GRAVITY, 0.3)

    def generic_particle_effect(self, org: np.ndarray, direction: np.ndarray, color: int,
                                count: int,
                                numcolors: int, dirspread: int, alphavel: float) -> None:
        """A puff with every parameter given (Yamagi's, for mods)."""
        self._spray(org, direction, color, count, numcolors, dirspread, -GRAVITY, alphavel)


