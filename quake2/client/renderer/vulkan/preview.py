"""Render a windowless path-traced preview of a Quake II BSP world."""

import argparse
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from PIL import Image

from q2data.archives import ZipArchive
from q2data.bsp import Bsp, load_bsp
from q2data.entities import Entity, iter_entities
from q2data.errors import FormatError
from q2data.filesystem import FileSystem
from quake2.client.renderer.vulkan.atmosphere import preset_sun_direction
from quake2.client.renderer.vulkan.device import VulkanDeviceError, open_compute_device
from quake2.client.renderer.vulkan.materials import RtxMaterials
from quake2.client.renderer.vulkan.sky_lights import SkyFile, load_sky_file, load_sky_obj
from quake2.client.renderer.vulkan.world import (
    SUBPIXEL_JITTER,
    Bloom,
    PreviewCamera,
    SunLight,
    ToneCurve,
    WorldTracer,
)
from quake2.shared.text import caseless_equal


def spawn_camera(bsp: Bsp, spawnpoint: str = "") -> PreviewCamera:
    """The camera where the game would start a single player.

    Mirrors the game's ``_single_player_start``: a non-empty ``spawnpoint``
    picks the start whose ``targetname`` matches it (case-insensitively); with
    none, the game uses the first *unnamed* start, because a named start (base1's
    ``"base2"``, for example) is a level transition rather than a single-player
    spawn. When no start is unnamed, it falls back to the first start.
    """
    starts = [
        entity for entity in iter_entities(bsp.entities)
        if entity.classname == "info_player_start"
    ]
    spot: Entity | None = None
    if spawnpoint:
        spot = next(
            (entity for entity in starts if caseless_equal(spawnpoint, entity.get("targetname"))),
            None,
        )
        if spot is None:
            raise FormatError(f"Couldn't find spawn point {spawnpoint!r}")
    else:
        spot = next((entity for entity in starts if not entity.get("targetname")), None)
        if spot is None and starts:
            spot = starts[0]  # no unnamed one: any
    if spot is None:
        raise FormatError("BSP has no single-player spawn; provide a camera position")
    origin = spot.get("origin", "0 0 0")
    assert origin is not None
    x, y, z = map(float, origin.split())
    # Quake II raises the view above the entity's spawn origin.
    return PreviewCamera((x, y, z + 22), (0, float(spot.get("angle") or 0), 0))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_directory", type=Path, help="Game directory containing maps or PAKs")
    parser.add_argument("map", help="Map name without the maps/ prefix or .bsp extension")
    parser.add_argument("output", type=Path, help="Output PNG path")
    parser.add_argument(
        "--size", type=int, nargs=2, default=(640, 480), metavar=("WIDTH", "HEIGHT")
    )
    parser.add_argument(
        "--upscale", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"),
        help="Reconstruct the traced image at the given output size",
    )
    parser.add_argument("--rtx-media", type=Path, help="Use a Q2RTX media archive for materials")
    parser.add_argument("--no-reflections", action="store_true", help="Use diffuse lighting")
    parser.add_argument("--no-denoise", action="store_true", help="Show raw lighting")
    parser.add_argument("--bloom", type=float, default=0.0, help="HDR bloom blend strength")
    parser.add_argument("--bloom-sigma", type=float, default=0.037, help="Blur in render heights")
    parser.add_argument("--tone-curve", action="store_true", help="Use the adaptive tone curve")
    parser.add_argument("--origin", type=float, nargs=3)
    parser.add_argument("--angles", type=float, nargs=3, metavar=("PITCH", "YAW", "ROLL"))
    parser.add_argument(
        "--spawnpoint", default="",
        help="Camera at the start whose targetname matches; the default is the "
        "first unnamed start, where single-player begins",
    )
    parser.add_argument(
        "--sun-preset", type=int,
        help="Aim the sun by the sun_preset (0-8); the clock presets read the current time",
    )
    parser.add_argument("--sun-latitude", type=float, default=32.9,
                        help="Latitude for the clock sun presets")
    args = parser.parse_args()
    try:
        with FileSystem() as fs:
            for name, error in fs.add_game_directory(args.game_directory):
                sys.stderr.write(f"{name}: {error}\n")
            bsp = fs.load(f"maps/{args.map}.bsp", load_bsp)
            if args.origin is None:
                camera = spawn_camera(bsp, args.spawnpoint)
            else:
                camera = PreviewCamera(tuple(args.origin), (0, 0, 0))
            if args.angles is not None:
                camera.angles = tuple(args.angles)
            with open_compute_device() as device, ExitStack() as lifetime:
                overrides = None
                sky = SkyFile()
                custom_sky = None
                if args.rtx_media is not None:
                    archive = lifetime.enter_context(ZipArchive(args.rtx_media))
                    overrides = RtxMaterials(archive, args.map)
                    sky = load_sky_file(archive.read, args.map)
                    custom_sky = load_sky_obj(archive.read, args.map)
                tracer = WorldTracer(
                    device, lifetime, fs.read, bsp, *args.size, overrides=overrides,
                    sky_clusters=sky.clusters, all_lava=sky.all_lava, custom_sky=custom_sky,
                )
                bloom = Bloom(args.bloom, args.bloom_sigma)
                tone_curve = ToneCurve() if args.tone_curve else None
                sun = None
                if args.sun_preset is not None:
                    azimuth, elevation = preset_sun_direction(
                        args.sun_preset, args.sun_latitude, 345.0, 45.0, time.time())
                    sun = SunLight(azimuth, elevation, 1.0, (1.0, 1.0, 1.0), 0.0)
                output_size = tuple(args.upscale) if args.upscale is not None else None
                tracer.resize(*args.size, output_size=output_size, bloom=bloom.enabled,
                              tone_curve=tone_curve is not None)
                frames = len(SUBPIXEL_JITTER) if tracer.upscale_groups is not None else 1
                for _ in range(frames):
                    tracer.trace(
                        camera,
                        denoise=not args.no_denoise,
                        reflections=not args.no_reflections,
                        bloom=bloom,
                        tone_curve=tone_curve,
                        sun=sun,
                    )
                Image.frombytes("RGBA", tracer.output_size, tracer.read_output()).save(args.output)
    except (OSError, ValueError, VulkanDeviceError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
