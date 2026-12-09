# q2data

Read and write Quake II's data files from Python.

q2data loads maps, models, sprites, textures, pictures, sounds, cinematics,
demos and archives into plain dataclasses holding numpy arrays. It reads them
the way Yamagi Quake II does, including the damaged and unusual files that the
engine tolerates. For each format it also has a writer, so you can build test
fixtures or convert files.

- **Dependencies:** numpy and Pillow only.
- **Pure Python:** nothing is compiled, and there is no global state.
- **Quiet:** it never prints. Problems raise `q2data.FormatError`. Problems
  that Quake II only warns about are returned in a `warnings` list on the
  loaded object.
- **Typed:** the package ships `py.typed` and passes `mypy --strict`.

q2data does not include any game data. To read the original game's files you
need your own copy of Quake II.

## Install

```sh
pip install q2data
```

It needs Python 3.12 or later.

## Quick start

Every loader takes `bytes`:

```python
import q2data

with open("baseq2/maps/base1.bsp", "rb") as f:
    level = q2data.load_bsp(f.read())

print(len(level.faces), "faces")
print(level.texture_names()[:5])
```

To find files the way the game does, use a `FileSystem`. It searches loose
directories and `.pak`/`.pk3` archives in Quake II's order:

```python
from q2data import FileSystem, load_bsp, load_md2, load_pcx

with FileSystem() as fs:
    failures = fs.add_game_directory("/path/to/quake2/baseq2")
    for path, error in failures:  # archives that could not be read
        print("skipped", path, error)

    level = fs.load("maps/base1.bsp", load_bsp)
    soldier = fs.load("models/monsters/soldier/tris.md2", load_md2)
    colormap = fs.load("pics/colormap.pcx", load_pcx)
```

Archive lookups ignore case, as Quake II's do. Of two directories, the one
added later is searched first, so a mod directory overrides `baseq2`:

```python
fs.add_game_directory("/path/to/quake2/baseq2")
fs.add_game_directory("/path/to/quake2/mymod")
```

## Formats

| Format | Load | Write | Result |
| --- | --- | --- | --- |
| Map (`.bsp`, IBSP 38) | `load_bsp` | `write_bsp` | `Bsp`: every lump as a numpy record array |
| Entity string | `parse_entities` | `format_entities` | a list of `Entity` |
| Model (`.md2`) | `load_md2` | `write_md2` | `Md2`: skins, texture coordinates, triangles, frames, GL commands |
| Quake III model (`.md3`) | `load_md3` | `write_md3` | `Md3`: frames, and meshes each with skins, triangles, texture coordinates and per-frame vertices |
| Sprite (`.sp2`) | `load_sp2` | `write_sp2` | `Sp2`: frames with their picture names |
| Wall texture (`.wal`) | `load_wal` | `write_wal` | `Wal`: four mip levels of palette indices |
| Heretic II texture (`.m8`, `.m32`) | `load_m8`, `load_m32` | `write_m8`, `write_m32` | `MipTexture`: RGBA |
| PCX picture | `load_pcx`, `load_palette` | `write_pcx` | `Image`: palette indices and palette, or RGBA |
| TGA, PNG, JPG, BMP | `load_picture` | (use Pillow) | `Image`: RGBA |
| DDS texture | `load_dds` | `write_dds` (uncompressed) | `DdsImage`: the top mip level, 2D, 3D, cubemap or array |
| Sound (`.wav`) | `load_wav` | `write_wav` | `Wav`: the header with its loop point, and the samples |
| Cinematic (`.cin`) | `CinematicReader` | `write_cinematic` | frames of palette indices, palettes and sound |
| Demo (`.dm2`) | `load_demo` | `write_demo` | the server messages, as a list of `bytes` |
| Archive (`.pak`) | `PakArchive` | `write_pak` | names, sizes and contents |
| Archive (`.pk3`, `.pk2`, `.pkz`, `.zip`) | `ZipArchive` | `write_zip` | names, sizes and contents |

Each format has its own module (`q2data.bsp`, `q2data.md2`, ...). The module
also holds the format's record layouts (numpy dtypes and `struct` formats),
its constants and its lower-level helpers.

## Examples

### Maps

```python
from q2data import load_bsp, parse_entities
from q2data.bsp import Contents, VisType

level = load_bsp(data)

# the record lumps are numpy structured arrays
normals = level.planes["normal"]            # (n, 3) float32
solid = level.brushes["contents"] & Contents.SOLID

# the entities
for entity in parse_entities(level.entities):
    if entity.classname == "info_player_start":
        print(entity["origin"])

# which clusters can be seen from cluster 0
visible = level.visibility.cluster_vis(0, VisType.PVS)   # bool array
```

### Models

```python
from q2data import load_md2

model = load_md2(data)
frame = model.frames[0]
positions = frame.positions()     # (vertices, 3) float32, in model space
triangles = model.triangles["vertex_indices"]
```

### Pictures

```python
from q2data import load_palette, load_pcx, load_wal
from q2data.image import Image

palette = load_palette(colormap_pcx)      # (256, 3) uint8

picture = load_pcx(pcx_data)
rgba = picture.to_rgba()                  # (h, w, 4), with the file's own palette
if picture.warnings:
    print(picture.warnings)               # e.g. "possible size issues"

wall = load_wal(wal_data)
rgba = Image(wall.width, wall.height, wall.pixels).to_rgba(palette, transparent_index=255)
```

### DDS textures

`load_dds` reads the textures of Q2RTX's media pack (`env/*.dds`: the sky,
clouds and terrain) the way Q2RTX's loader does, and the other common DDS
formats too:

- **Uncompressed:** 8-bit RGBA, BGRA, BGRX, RGB, BGR, luminance and alpha;
  16-bit and half-float; 32-bit float. Pixels keep the file's type (uint8,
  uint16, float16 or float32), with the channels in R, G, B, A order.
- **Block-compressed:** BC1 (DXT1), BC2 (DXT2, DXT3), BC3 (DXT4, DXT5), BC4,
  BC5 and BC7, decoded to uint8 with Pillow. BC6H is not read.
- **Shapes:** a 2D texture is `(height, width, channels)`; a 3D texture
  (`depth` above 1) is `(depth, height, width, channels)`; a cubemap or 2D
  array is `(layers, height, width, channels)`, with a cubemap's faces in
  the file's order.

Only the top mip level is decoded, as Q2RTX does. `mip_levels` says how many
the file holds, and `format` names its pixel format:

```python
from q2data import load_dds

sky = load_dds(data)
print(sky.format, sky.pixels.shape, sky.mip_levels)  # e.g. DXT5 (512, 512, 4) 10
if sky.is_cube:
    right, left, up, down, front, back = sky.pixels  # +X, -X, +Y, -Y, +Z, -Z
```

`write_dds` writes uncompressed textures with a DX10 header and one mip
level. It picks the format from the pixels' type and channel count: 8-bit
RGBA is stored as `B8G8R8A8_UNORM` and float32 as `R32_FLOAT` or
`R32G32B32A32_FLOAT`, the formats Q2RTX reads. 8-bit RGB is padded to
`B8G8R8X8_UNORM`. To choose the format yourself, pass `format` with a DXGI
format name, as `DdsImage.format` gives it. The pixels must already have that
format's type and channel count: `write_dds` stores them as they are and does
not convert. Block compression is lossy and is left to texture tools.

```python
import numpy as np
from q2data import DdsImage, write_dds

heights = np.zeros((256, 256, 1), np.float32)
data = write_dds(DdsImage(heights, 256, 256, 1))

faces = np.zeros((6, 64, 64, 4), np.uint8)
cube = write_dds(DdsImage(faces, 64, 64, 4, layers=6, is_cube=True))

# stored R, G, B, A and tagged sRGB, instead of the default B8G8R8A8_UNORM
photo = write_dds(DdsImage(faces[0], 64, 64, 4), format="R8G8B8A8_UNORM_SRGB")
```

To read another uncompressed format, add one line to the tables in
`q2data/dds.py`:
- `_DXGI_FORMATS` is keyed by the DX10 header's DXGI number;
- `_LEGACY_MASKS` is keyed by a legacy header's bit count and R, G, B, A
  masks;
- `_LEGACY_FOURCC` is keyed by a legacy header's FourCC code.

Each line is a `_Layout`: the format's name, the numpy type of one
component, the number of components stored per pixel, and, when they are not
stored R, G, B, A, the order to take them in. For example, B8G8R8A8 is
`_Layout("B8G8R8A8_UNORM", "u1", 4, (2, 1, 0, 3))`. A line in
`_DXGI_FORMATS` is also a format that `write_dds` can be asked for by name.
To make it the default for its type and channel count, map those to its
DXGI number in `_WRITE_DXGI`.

### Sounds, cinematics and demos

```python
from q2data import CinematicReader, load_demo, load_wav

sound = load_wav(wav_data)
print(sound.header.rate, sound.header.loop_start)

with open("video/ntro.cin", "rb") as f:
    for frame in CinematicReader(f.read):     # reads as it plays
        frame.pixels, frame.palette, frame.samples

messages = load_demo(dm2_data)
```

### Building files

The writers make it easy to build small files for tests:

```python
import numpy as np
from q2data import Wal, load_wal, write_pak, write_wal

texture = Wal("test/floor", 16, 16, "", 0, 0, 0, [np.zeros((16, 16), np.uint8)])
pak = write_pak({"textures/test/floor.wal": write_wal(texture)})
```

## Errors and warnings

- **`q2data.FormatError`** (a `ValueError`) means the file is not in the
  format, or is too damaged to read. A `FileSystem` raises
  `FileNotFoundError` for a name that is not on its search path.
- **Warnings:** Quake II loads some broken files anyway, such as a truncated
  PCX or a cinematic frame that reads past its data. q2data loads these the
  same way and adds a message to the result's `warnings` list. The caller
  decides what to report.

## Faithful to Quake II

q2data follows Yamagi Quake II's C code, not a cleaned-up version of each
format, so a file loads the same way here as it does in the game:
- **Entities:** the entity parser is the engine's tokenizer, with its `//`
  comments, quotes without escapes, and token length limit.
- **Sounds:** the WAV reader finds the loop point in the `cue` and `LIST`
  chunks, as the game does.
- **Archives:** archive names are looked up without regard to case. If a
  `.pak` holds the same name twice, the first copy is used.
- **Cinematics:** frames are decoded with the game's Huffman trees,
  including its tie-breaking.

## Licence

GPL version 2 or later, as Quake II's source. q2data is part of a Quake II
engine written in Python (<https://github.com/TimSC/quake2>), and is
published separately so that tools can use it without the engine.
