"""Read and write Quake II data files.

A self-contained library: it depends only on numpy and Pillow, never prints,
and keeps no global state. Loaders take bytes and return plain dataclasses
with numpy arrays; a :class:`FileSystem` finds the bytes in a game's search
path (``fs.load(name, load_bsp)``). Problems with a file raise
:class:`FormatError`; problems that Quake II tolerates are returned as
warnings on the loaded object.

Each format has its module (``q2data.bsp``, ``q2data.md2``, ...); the main
class and loader of each are also here.
"""

from q2data.archives import Archive, PakArchive, ZipArchive, write_pak, write_zip
from q2data.bsp import Bsp, load_bsp, write_bsp
from q2data.cinematic import CinematicReader, write_cinematic
from q2data.dds import DdsImage, load_dds, write_dds
from q2data.demo import load_demo, write_demo
from q2data.entities import Entity, format_entities, parse_entities
from q2data.errors import FormatError
from q2data.filesystem import FileSystem
from q2data.image import Image
from q2data.md2 import Md2, load_md2, write_md2
from q2data.md3 import Md3, load_md3, write_md3
from q2data.miptex import MipTexture, load_m8, load_m32, write_m8, write_m32
from q2data.pcx import load_palette, load_pcx, write_pcx
from q2data.pictures import load_picture
from q2data.sp2 import Sp2, load_sp2, write_sp2
from q2data.wal import Wal, load_wal, write_wal
from q2data.wav import Wav, load_wav, write_wav

__version__ = "0.2.0"

__all__ = [
    "Archive",
    "Bsp",
    "CinematicReader",
    "DdsImage",
    "Entity",
    "FileSystem",
    "FormatError",
    "Image",
    "Md2",
    "Md3",
    "MipTexture",
    "PakArchive",
    "Sp2",
    "Wal",
    "Wav",
    "ZipArchive",
    "__version__",
    "format_entities",
    "load_bsp",
    "load_dds",
    "load_demo",
    "load_m8",
    "load_m32",
    "load_md2",
    "load_md3",
    "load_palette",
    "load_pcx",
    "load_picture",
    "load_sp2",
    "load_wal",
    "load_wav",
    "parse_entities",
    "write_bsp",
    "write_cinematic",
    "write_dds",
    "write_demo",
    "write_m8",
    "write_m32",
    "write_md2",
    "write_md3",
    "write_pak",
    "write_pcx",
    "write_sp2",
    "write_wal",
    "write_wav",
    "write_zip",
]
