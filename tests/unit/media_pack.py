"""A tiny Q2RTX media pack for the Vulkan renderer's tests."""

import io

from PIL import Image

from q2data.archives import ZipArchive, write_zip
from quake2.client.renderer.vulkan.materials import RtxMaterials


def bright_pack(texture: str, material: str = "") -> RtxMaterials:
    """A media pack with a white texture, which a BSP light synthesizes its
    emissive map from, and a material file entry when material is given."""
    stream = io.BytesIO()
    Image.new("RGBA", (4, 4), (255, 255, 255, 255)).save(stream, format="TGA")
    files = {f"textures/{texture}.tga": stream.getvalue()}
    if material:
        files["materials/baseq2.mat"] = f"textures/{texture}:\n{material}\n".encode()
    return RtxMaterials(ZipArchive(write_zip(files)).read, "base1")
