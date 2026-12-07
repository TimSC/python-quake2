"""Render a windowless path-traced preview of a Quake II BSP world."""

import argparse
import sys
from contextlib import ExitStack
from pathlib import Path

from PIL import Image

from q2data.archives import ZipArchive
from q2data.bsp import Bsp, load_bsp
from q2data.entities import iter_entities
from q2data.errors import FormatError
from q2data.filesystem import FileSystem
from quake2.client.renderer.vulkan.device import VulkanDeviceError, open_compute_device
from quake2.client.renderer.vulkan.materials import RtxMaterials
from quake2.client.renderer.vulkan.world import (
    SUBPIXEL_JITTER,
    Bloom,
    PreviewCamera,
    ToneCurve,
    WorldTracer,
)


def spawn_camera(bsp: Bsp) -> PreviewCamera:
    """Use the first single-player start as a camera for the preview."""
    for entity in iter_entities(bsp.entities):
        if entity.classname == "info_player_start":
            origin = entity.get("origin", "0 0 0")
            assert origin is not None
            x, y, z = map(float, origin.split())
            # Quake II raises the view above the entity's spawn origin.
            return PreviewCamera((x, y, z + 22), (0, float(entity.get("angle") or 0), 0))
    raise FormatError("BSP has no single-player spawn; provide a camera position")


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
    args = parser.parse_args()
    try:
        with FileSystem() as fs:
            for name, error in fs.add_game_directory(args.game_directory):
                sys.stderr.write(f"{name}: {error}\n")
            bsp = fs.load(f"maps/{args.map}.bsp", load_bsp)
            if args.origin is None:
                camera = spawn_camera(bsp)
            else:
                camera = PreviewCamera(tuple(args.origin), (0, 0, 0))
            if args.angles is not None:
                camera.angles = tuple(args.angles)
            with open_compute_device() as device, ExitStack() as lifetime:
                overrides = None
                if args.rtx_media is not None:
                    archive = lifetime.enter_context(ZipArchive(args.rtx_media))
                    overrides = RtxMaterials(archive, args.map)
                tracer = WorldTracer(
                    device, lifetime, fs.read, bsp, *args.size, overrides=overrides
                )
                bloom = Bloom(args.bloom, args.bloom_sigma)
                tone_curve = ToneCurve() if args.tone_curve else None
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
                    )
                Image.frombytes("RGBA", tracer.output_size, tracer.read_output()).save(args.output)
    except (OSError, ValueError, VulkanDeviceError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
