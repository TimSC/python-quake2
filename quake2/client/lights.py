"""The client's lights (Yamagi's cl_lights.c): light styles and dynamic lights.

A light style is a string from the server (``CS_LIGHTS``) of brightnesses,
``a`` for dark to ``m`` for normal and on to ``z``, stepped through ten
times a second; the map's lightmaps are scaled by them. Dynamic lights
are the short flashes of muzzles, explosions and glowing entities.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from quake2.client import scene

if TYPE_CHECKING:
    from quake2.client.main import Client

NORMAL = np.float32(1.0)


def style_brightness(pattern: str) -> np.ndarray:
    """The brightness of each step of a light style: ``a`` 0, ``m`` 1, ``z`` about 2."""
    steps = np.frombuffer(pattern.encode("latin-1"), dtype=np.uint8).astype(np.float64)
    return ((steps - ord("a")) / (ord("m") - ord("a"))).astype(np.float32)


@dataclass(slots=True)
class LightStyle:
    brightness: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    value: np.float32 = NORMAL  # this tick's brightness


class LightStyles:
    """The level's light styles, stepped by ``run``."""

    def __init__(self, client: "Client") -> None:
        self.client = client
        self.styles = [LightStyle() for _ in range(scene.MAX_LIGHTSTYLES)]
        self.last_tick = 0

    def clear(self) -> None:
        for style in self.styles:
            style.brightness = np.zeros(0, dtype=np.float32)
            style.value = NORMAL
        self.last_tick = -1

    def set(self, index: int, pattern: str) -> None:
        self.styles[index].brightness = style_brightness(pattern)

    def run(self, time: float) -> None:
        """Steps the styles to their brightness at ``time`` (ms), ten steps a second."""
        tick = int(time / 100)
        if tick == self.last_tick:
            return
        self.last_tick = tick
        for style in self.styles:
            steps = style.brightness
            style.value = steps[tick % len(steps)] if len(steps) else NORMAL

    def add_to_view(self) -> None:
        for index, style in enumerate(self.styles):
            self.client.scene.add_light_style(index, style.value, style.value, style.value)


def _vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True, eq=False)
class DynamicLight:
    key: int = 0  # the entity it belongs to; 0 for none
    color: np.ndarray = field(default_factory=_vector)
    origin: np.ndarray = field(default_factory=_vector)
    radius: float = 0.0
    die: float = 0.0  # when it goes out (ms)
    decay: float = 0.0  # radius lost a second
    minlight: float = 0.0


class DynamicLights:
    """The fixed set of dynamic lights."""

    def __init__(self, client: "Client", count: int = scene.MAX_DLIGHTS) -> None:
        self.client = client
        self.lights = [DynamicLight() for _ in range(count)]

    def clear(self) -> None:
        for i in range(len(self.lights)):
            self.lights[i] = DynamicLight()

    def alloc(self, key: int, time: float) -> DynamicLight:
        """The light for ``key``: its own, else one gone out by ``time``, else the first.

        A reused light keeps the fields its last use left, as in the C: the
        callers set what they use.
        """
        if key:
            for light in self.lights:
                if light.key == key:
                    return light
        light = next((light for light in self.lights if light.die < time), self.lights[0])
        light.key = key
        return light

    def run(self, time: float, frametime: float) -> None:
        """Shrinks the lights by their decay, and puts out those past their time."""
        for light in self.lights:
            if not light.radius:
                continue
            # Vanilla Quake II put lights out at cl.time; at today's frame
            # rates that showed many for a fraction of a frame, so Yamagi
            # keeps each one for at least 32 ms
            if light.die < time - 32:
                light.radius = 0
                continue
            light.radius = max(light.radius - frametime * light.decay, 0)

    def add_to_view(self) -> None:
        for light in self.lights:
            if light.radius:
                self.client.scene.add_light(light.origin, light.radius, *light.color)


