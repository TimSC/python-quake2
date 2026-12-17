# Q2RTX renderer port to the Pythonic branch

Add an opt-in Vulkan path-tracing renderer to the root Python engine.
Use the Q2RTX checkout at `f2526e9a` as the rendering reference and the
existing Python engine as the reference for game behavior. The first
milestone is a stock BSP map rendered with path-traced lighting. The
release milestone is playing a stock map and demo with the full client UI.

Keep protocol 34, map and asset formats, entity definitions, saves, demos,
console and config behavior, and engine output files compatible. The
existing GL1 and GL3 renderers keep their presets, output and performance.
Q2PRO networking and game changes such as the flare gun are outside the
port. Follow the compatibility and test rules in
[the Pythonic plan](pythonic_plan.md) and [the layout plan](pythonic_plan2.md).

## Internal structure

[AGENTS.md](../AGENTS.md) allows changes to module layout, names, data
structures, internal APIs and algorithms. The files below show where the
work starts. Reshape the renderer, scene and window interfaces where that
gives GL and Vulkan a cleaner way to share client services. For example,
move GL context setup out of shared window management if doing so gives
both backends a clear window lifecycle. Update all callers in the same
step and keep the game runnable after each change. Give the Vulkan
renderer ownership of its device and GPU resources, pass engine services
explicitly, and use NumPy for bulk scene data. Use Yamagi C at `4e2ad5e7`
to resolve questions about inherited game behavior.

## Integration points

| Existing code | Role in the port |
| --- | --- |
| [Renderer entry points](../quake2/client/renderer/interface.py) and [dispatch](../quake2/client/renderer/dispatch.py) | Add a renderer package and adapt the registration, frame and drawing API as needed for both GL and Vulkan. Use `vid_renderer` to select it and load Vulkan only when selected. |
| [Scene data](../quake2/client/scene.py) | Translate `RefDef` camera, entities, light styles, dynamic lights, area visibility and particles into GPU inputs. Pass any additional client data explicitly after identifying the effect that needs it. |
| [Video lifecycle](../quake2/client/vid/vid.py), [window management](../quake2/client/vid/window.py) and [platform windowing](../quake2/platform/windowing.py) | Add Vulkan window surface creation and presentation with the usual input, resize, fullscreen and restart behavior. Preserve renderer selection and fallback behavior while refactoring the video lifecycle as needed. |
| [q2data](../q2data/README.md) and the engine filesystem | Load BSP, models and textures through existing loaders and search paths. Build triangle meshes, GPU buffers and acceleration structures inside the renderer. |
| [Q2RTX Vulkan renderer](../Q2RTX/src/refresh/vkpt) | Reference for scene conversion, material and light sampling, shaders, and the rendering passes. Adapt calls that currently reach into Q2PRO or SDL to the Python engine's interfaces. |

## Steps

### 1. Prove Vulkan access from Python

Use a local prototype to load the system Vulkan loader through Python
bindings and exercise the Vulkan calls used by the selected Q2RTX tracing
path. Start with one GPU, one platform and a working Q2RTX shader
configuration. Verify acceleration-structure creation, command submission,
and a shader dispatch on the target driver. Record the driver, required
features and extensions, and the choice of bindings. Keep renderer code
pure Python with no compiled extension or required build step. Compile
shader sources only when developing or regenerating shader assets, and
distribute the corresponding SPIR-V files so installation and launch
require no shader compiler. Document the regeneration command and keep
Vulkan dependencies out of `q2data`.

Inventory the Q2RTX shader includes, generated definitions, CPU/GPU buffer
layouts and assets used by that path. Review the source and asset licenses
before copying or distributing them. Record provenance, preserve notices,
and identify which assets must be supplied separately. Keep proprietary
game data and captures out of the repository.

### 2. Add the Vulkan window and renderer lifecycle

Prototype surface and swapchain creation on the first target platform.
Use that result to decide how to organize window creation, graphics setup
and presentation. Split shared input and display handling from
backend-specific setup if the current window interface couples them to
OpenGL. Cover the GL window lifecycle before changing shared code.

Exercise clear and present, resize, minimize and restore, fullscreen,
renderer restart and shutdown. Test failed initialization and partial
resource cleanup, including fallback to the existing GL renderers on
unsupported hardware. Keep the unfinished backend opt-in for development
until it can draw gameplay and the UI.

### 3. Render one stock BSP map

Convert BSP faces to indexed triangles with texture coordinates. Preserve
sky, liquid and translucent surface classifications for the later passes.
Load stock textures through the game filesystem. Build static acceleration
structures at map registration and upload the camera and scene data at
frame time. Port the minimum Q2RTX material and light sampling needed for
a stock indoor scene, then render and present it with the chosen tracing
shaders. Establish a portable stock-texture material fallback before using
optional Q2RTX asset overrides.

Verify triangle winding, UVs, material assignment, light extraction and
shader buffer layout with synthetic fixtures. Inspect a fixed camera view
of a stock map for direct light, shadows and indirect light, and test
unloading and reloading the map. Document which lighting and materials
are in use so the prototype is reproducible.

### 4. Render the full moving scene

Add BSP submodels and animated MD2 models, followed by the other model
formats supported by the current client. Handle interpolation, view
weapons, entity effects, dynamic lights, animated light styles, particles,
sky, water and transparency. Match the client scene inputs against GL
during demo playback. Treat Q2RTX effects that require additional game
state as optional work outside this renderer port.

Cache static geometry and textures across frames and update instance
transforms and animated data in batches. For animated MD2 models, reuse
the client’s current frame, old frame and interpolation fraction to
produce updated vertices. Check the traced pose against GL3 before
switching the model’s color draw to Vulkan. Check resource lifetime across
map transitions and in-flight GPU work. Profile Python scene preparation
and GPU passes separately before optimizing uploads or acceleration
structure updates.

### 5. Draw the client UI and complete renderer behavior

Implement the client’s 2D drawing operations for pictures, fonts,
console, menus, HUD and cinematics, including palette handling and the
world-to-UI transition. Wire up screenshots through the existing command
and output conventions. Verify switching between Vulkan and GL, including
model and image re-registration. Add the renderer to the video menu once
a stock map and demo are playable and startup fallback has been tested.

### 6. Bring over the remaining rendering passes

Port denoising, temporal accumulation, tone mapping, and the material and
lighting features needed for the target RTX appearance. Reset temporal
history on map changes, resize and camera cuts. Add optional effects
after the baseline pipeline works. Compare fixed views with the pinned
Q2RTX build using matching camera, resolution, quality settings and
assets where possible. Record deliberate visual differences due to stock
assets or scene data.

## Verification at each step

- Add tests before changing behavior behind an existing interface. Use
  synthetic assets and keep unit tests runnable without a window, Vulkan
  driver or proprietary data. Cover renderer selection, scene conversion,
  binary layout and resource lifecycle as those pieces are introduced.
- Run `env/bin/python -m pytest`, `env/bin/python -m mypy` and `ruff check`.
  Run `scripts/test_q2data_wheel.sh` if `q2data` changes.
- With game data available, run `tests/run_all.py` and
  `tests/harness/run.sh`. Exercise the new renderer on a supported GPU
  with Vulkan validation enabled, including resize, repeated map loads
  and switching renderers.
- For frame-path changes, run paired GL1 and GL3 timedemos with
  `+demomap demo1.dm2 +timedemo 1` and `r_vsync 0` and check for
  regressions. Once Vulkan can play the demo, record a separate baseline
  with the GPU, driver, resolution and quality settings. Use CPU and GPU
  timings to track changes within the Vulkan renderer.

Record each completed step and its verification here. Document planned
player-visible behavior changes and update their tests in the same change.

## Running the experimental preview

Install the optional Python binding in the engine environment. The system
Vulkan driver needs Vulkan 1.2, a compute queue, buffer device addresses,
acceleration structures, deferred host operations and ray queries.

```sh
env/bin/python -m pip install -r requirements-rtx.txt
env/bin/python -m quake2.client.renderer.vulkan.probe
env/bin/python -m quake2.client.renderer.vulkan.triangle
env/bin/python main.py -datadir /path/to/quake2data/Data +set vid_renderer rtx +map base1
```

In the GL preview, `rtx_scale` controls the traced resolution as a
percentage of the view. It accepts 25–100 and defaults to 50. Use
`set rtx_scale 100` for native resolution. `vkpt` takes Q2RTX's
`viewsize` (25–200) and dynamic resolution (`drs_*`) instead. `rtx_denoise` defaults to 1. Set it to 0 to disable spatial
filtering and reprojection during motion. Both take effect in the next
rendered frame. To try animated MD2 shadows, set `rtx_alias_shadows 1`.
The default is 0 because the extra scene updates have a measurable cost.
Use `set rtx_alias_models 1` to include textured animated models in
secondary rays. Use `2` to also show eligible opaque MD2s in the traced
camera view, or `0` to restore GL3 model color. The default is 0. The
mode takes effect on the next frame.

Use `set rtx_upscale 1` to reconstruct a viewport-sized image while ray
tracing at `rtx_scale`. It defaults to 0 and can be toggled live. At
100% render scale, the renderer presents the native trace directly.
`vkpt` has no `rtx_upscale`: below 100% it upscales with Q2RTX's TAAU
(`flt_taa 2`, the default) or FSR 1.0 (`flt_fsr_enable 1`), see the
progress entry "TAAU and FSR 1.0".
For the headless preview, `--size 320 200 --upscale 640 400` uses eight
jittered frames to produce a 640×400 PNG.

For Q2RTX world textures, run `set rtx_media /path/to/q2rtx_media.pkz`
and `vid_restart`. The preview reads the archive separately from the
engine filesystem. Set `rtx_media` to an empty string and restart to
return to stock WALs. Use `set rtx_reflections 0` for diffuse-only
shading with the pack loaded. The headless preview accepts `--rtx-media`
and `--no-reflections` for matching captures.

The same world tracing code can write a PNG without a window. Add
`--no-denoise` for a matching unfiltered image:

```sh
env/bin/python -m quake2.client.renderer.vulkan.preview /path/to/quake2data/Data/baseq2 base1 /tmp/base1.png
```

### The native renderer

`vid_renderer vkpt` (Q2RTX's renderer name) is the standalone Vulkan
renderer. It uses no OpenGL: it presents to the game window through a
swapchain. Like the preview, it traces the world, brush models and opaque
MD2s, and it reads the same `rtx_*` cvars. Every opaque model shows in the
camera view, as if `rtx_alias_models` were 2. As Q2RTX, it traces every
3D thing (see "Traced translucent models, shells and IR goggles"); the
raster pass draws only a model whose skin is missing over the traced
view, and skips the depth fill when there is none. Under water
the view is drawn off screen and warped into place with the screen blend,
as GL3's framebuffer object does; elsewhere `gl_polyblend` turns the blend
off. It also draws the 2D UI (pics, text, the console, menus, the HUD and
cinematics) in Vulkan, and takes screenshots. `rtx_intensity` (default
1.5) is gl3_intensity's and gl3_intensity_2D's counterpart for everything
it draws, gamma corrected by `vid_gamma` as GL3 does. The video menu
offers it as **[Vulkan Path Tracer]**, with an `rtx_intensity` slider
and Q2RTX's resolution scaling page. As Q2RTX's renderer does, it loads a model's `.md3`
in place of its `.md2` where the game data has one (Q2RTX's media pack
has the HD weapons and items). It presents to a Win32 window on Windows
and an X11 window on Linux. Pyglet uses XWayland in Wayland sessions.
When Vulkan presentation fails or the driver lacks ray-query support,
the client falls back to GL3:

```sh
env/bin/python main.py -datadir /path/to/quake2data/Data +set vid_renderer vkpt +map base1
```

For the local `DataRTX` layout, the native renderer finds the material
tables, textures and sky faces through the mounted game data. An explicit
`rtx_media` path is still supported: the renderer mounts it into the
engine filesystem at startup, so the pack's precomputed sky LUTs resolve
from it too, and unmounts it at shutdown. Clear it to use the mounted
assets when switching from a configuration that saved an explicit path:

```sh
venv/bin/python main.py -datadir /home/tim/dev/quake2data/DataRTX \
    +set vid_renderer vkpt +set rtx_media '""'
```

For a lighting comparison, add `+set rtx_sun 1 +set sun_elevation 25`. The 25-degree elevation and default
`sun_azimuth 345` give the direction of Q2RTX's morning preset.
`sun_angle` sets the angular diameter in degrees, `sun_brightness`
and `sun_color_r/g/b` control the linear light, and `sun_bounce` scales
the sun on the diffuse bounce. The manual sun defaults to 0 and can be
enabled live.

With the Q2RTX media archive mounted through `DataRTX`, use
`+set rtx_atmosphere 2 +set sun_elevation 25 +set sun_angle 5`
for Stroggos at the morning sun direction. Mode 1 uses Earth and mode
0 restores the map sky box. The atmosphere supplies its own direct
sunlight, so it can run with `rtx_sun 0`.

Native Vulkan enables bloom by default. Use `+set bloom_enable 0` (Q2RTX's
cvar, not archived) to disable
it. `bloom_sigma` is the Gaussian
standard deviation relative to render height and defaults to 0.037.
`bloom_intensity` sets the blend strength and defaults to 0.002.
The underwater settings are `bloom_intensity_water` and
`bloom_sigma_water`. The headless preview accepts `--bloom` and
`--bloom-sigma`. `tm_low_percentile` and `tm_high_percentile` select which part of the
luminance histogram sets the exposure, defaulting to 70 and 90.

The native Vulkan renderer uses Q2RTX's adaptive SDR curve; `tm_enable 0`
shows the HDR image unmapped, as Q2RTX's does. The adaptive curve
meters a dense log-luminance histogram and
solves an exposure and a contrast-preserving slope each frame. Its
controls are Q2RTX's `tm_*` cvars (`tm_dyn_range_stops`, `tm_noise_stops`,
`tm_slope_blur_sigma`, `tm_exposure_bias`, `tm_knee_start`,
`tm_white_point`, `tm_reinhard`, `tm_exposure_speed_up`,
`tm_exposure_speed_down` and `tm_noise_blend`), with Q2RTX's defaults.
The headless preview takes `--tone-curve` for a matching capture; without
it the preview keeps its fixed curve.

To run with the Khronos validation layer from a directory that isn't
installed, the layer's directory must also be on `LD_LIBRARY_PATH`. Its
manifest names the library without a path, and if the loader can't find
it, it only says so with `VK_LOADER_DEBUG=layer`:

```sh
LD_LIBRARY_PATH=$layer/usr/lib/x86_64-linux-gnu \
VK_ADD_LAYER_PATH=$layer/usr/share/vulkan/explicit_layer.d \
VK_INSTANCE_LAYERS=VK_LAYER_KHRONOS_validation env/bin/python main.py ...
```

The demo shaders are original to this project. For shader changes, run
`scripts/compile_shaders.py` with the shaders' names, or with `--all`. It
compiles through the system libshaderc (Debian and Ubuntu: `libshaderc1`)
and targets Vulkan 1.2. A compute shader `name.comp` becomes `name.spv`;
any other stage `name.vert` becomes `name.vert.spv`. The same can be done
from the project root with a Vulkan SDK shader compiler:

```sh
shader_dir=quake2/client/renderer/vulkan/shaders
glslc --target-env=vulkan1.2 "$shader_dir/triangle.comp" -o "$shader_dir/triangle.spv"
glslc --target-env=vulkan1.2 "$shader_dir/world.comp" -o "$shader_dir/world.spv"
glslc --target-env=vulkan1.2 "$shader_dir/resolve.comp" -o "$shader_dir/resolve.spv"
glslc --target-env=vulkan1.2 "$shader_dir/exposure.comp" -o "$shader_dir/exposure.spv"
glslc --target-env=vulkan1.2 "$shader_dir/bloom.comp" -o "$shader_dir/bloom.spv"
glslc --target-env=vulkan1.2 "$shader_dir/upscale.comp" -o "$shader_dir/upscale.spv"
glslc --target-env=vulkan1.2 "$shader_dir/draw2d.vert" -o "$shader_dir/draw2d.vert.spv"
glslc --target-env=vulkan1.2 "$shader_dir/draw2d.frag" -o "$shader_dir/draw2d.frag.spv"
for stage in mesh.vert mesh.frag depthfill.vert depthfill.frag warp.frag; do
    glslc --target-env=vulkan1.2 "$shader_dir/$stage" -o "$shader_dir/$stage.spv"
done
```

## Progress

- **Optical chrome and screen mirrors.** Chrome and screens below 0.02
  roughness follow the reflection/refraction path up to `pt_reflect_refract`, including when
  indirect lighting is off or at half resolution. Chrome tints the
  reflected view with its base color. A screen keeps its own emission and
  follows Q2RTX's Fresnel term with a 0.05 floor. The hit along the
  reflected path uses the optical cone's anisotropic gradients. Rough
  chrome and screens still use the ordinary material's direct and
  indirect lighting. The GL-composited RTX preview also traces its
  mirrors along the optical path.
  A windowless Vulkan fixture rendered the same chrome and screen
  reflections at GI levels 0, 0.5 and 1, with and without denoising.
  A two-mirror chain required two optical bounces. The preview's
  windowless world path passed the same chrome fixture, and the fixed
  DataRTX `base1` mirror view rendered at all three GI levels.
  Paired windowed `demo1.dm2` runs on the RTX 3090 at 640×400 with vsync
  off measured 133.0 and 132.2 fps before and 130.9 and 133.3 fps after.
  Pytest, strict `q2data` mypy, Ruff and the Yamagi harnesses passed.
- **A-SVGF material replay and temporal tap placement.** Denoised
  checkerboard fields stay on fixed sides as in Q2RTX. Reprojection
  adds the screen motion to the center of the appropriate field pixel.
  Compressing its absolute screen coordinate had produced a quarter-field
  pixel offset even at rest. Stationary flat-screen taps also use the
  exact pixel center. Gradient replay keeps the previous normal, base
  color, metalness, roughness and specular factor. The replay was selected
  for high luminance, so the port uses it only for the gradient and keeps
  the fresh radiance sample for temporal filtering. This avoids feeding a
  bright path into the temporal average on consecutive frames.
  In fixed DataRTX views of `base1` at 384×240 with `flt_taa 0`, switching
  on temporal specular changed the right grill's mean linear specular
  luminance by +24.7% before and −4.5% after. The left grill went from
  +4.9% to +1.2%. The metal band and studded wall were within 0.4% after
  the change. These figures average the last 32 of 120 frames per setting
  before tone mapping. The SDR means still vary with the filter.
  On the RTX 3090 at 640×400 with vsync off, the paired windowed
  `demo1.dm2` timedemos measured 132.5 and 134.3 fps before and
  131.3 and 133.5 fps after. The windowed Vulkan cinematic smoke test,
  pytest, strict `q2data` mypy, Ruff and the Yamagi harnesses passed.
- **Texture filtering along the optical path.** The atlas sampler uses up
  to 16 anisotropic taps. At reflected and refracted hits, the camera
  pixel's ray cone grows with total path length. Its intersection with
  the hit plane gives elliptical texture gradients in that instance's
  local UV space, with the same LOD bias as the primary view. This
  applies before reading normal maps and material textures, including
  in the side reflection used with the denoiser off and in perfect
  mirror reflections. Regular indirect hits still sample fixed mips.
  Material bump scales extrapolate above 1, including the global
  `pt_bump_scale` multiplier and glass's 0.2 factor. A windowless GPU
  probe verified circular and grazing footprints, preservation of a
  one-texel stripe at 16:1, and the mapped normal at bump scales 1 and 2.5.
  Fixed DataRTX views exercised glass and water in `base3` and the
  `cgrbase1_1` mirror material in `base1`.
  The repeated windowed `demo1.dm2` timedemos at 640×400 with vsync off
  measured 131.7–134.2 fps before and 132.2–133.3 fps after on the RTX
  3090. Pytest, strict `q2data` mypy, Ruff and the C harnesses passed.
- **Indirect lobe selection and shadow rays.** The first bounce selects one
  GGX specular or diffuse ray, with probability 1 for low-roughness pure
  metals and 0.5 for other reflective materials. Each lobe's throughput
  includes the reciprocal of its selection probability. At half resolution
  the first bounce is diffuse. A second bounce continues that path as a
  diffuse ray and keeps the first bounce's denoiser channel. The denoised
  diffuse sample follows Q2RTX's uniformish hemisphere about the geometric
  normal and goes into the SH without cosine compensation. Regular bounce
  hits read the base color from mip 2. Bounce queries see sky and portal
  triangles, with the actual portal triangle used for specular MIS. True
  misses contribute zero. Polygon, dynamic and sun shadows use Q2RTX's
  0.01-unit offsets toward the viewer and short of the light.
  Stock `demo1.dm2` at 640×400 with vsync off measured 111.9 fps before
  and 117.4 fps after on the RTX 3090. Captured `base1` with DataRTX and
  the media pack at 0.5, 1 and 2 bounces. A windowless Vulkan fixture
  confirmed zero diffuse contribution through a gap or a sky light with
  analytic sampling disabled, and a nonzero contribution from ordinary sky.
  The Vulkan cinematic smoke test, pytest, strict `q2data` mypy, Ruff and
  the Yamagi collision, movement and random-number harnesses passed.
- **UI texture filtering.** `vkpt` supports Q2RTX's archived
  `pt_bilerp_chars` and `pt_bilerp_pics`. Both default to 0 (nearest);
  set either to 1 for bilinear filtering of console characters or pictures
  respectively. Picture filtering still honors Yamagi's nearest-image list
  and `r_2D_unfiltered` picture overrides. The picture default changes from
  linear to nearest, following Q2RTX. Both switches update cached textures
  on the next frame after the previous draw completes. Unit coverage checks
  the defaults, independent changes and the nearest override for crosshairs.
  Both switches were exercised live on an RTX 3090 with `base1`, DataRTX
  and the RTX media pack. Pytest, strict `q2data` mypy, Ruff and the C
  harness comparisons passed. At 640×400 with vsync off, the two paired
  stock `demo1.dm2` runs measured 99.0 and 97.7 fps before the change,
  and 97.8 and 106.1 fps after it.
- **Device and dispatch.** The extension probe enumerates both tracing paths.
  The optional `vulkan` binding opens a ray-query compute device. The
  synthetic triangle program builds bottom- and top-level acceleration
  structures, dispatches a shader and reads back a hit and a miss. Verified
  with Khronos validation on Mesa lavapipe.
- **Stock world.** The renderer converts the world BSP to indexed geometry,
  samples its WAL textures, and traces shadow rays to emissive polygons and
  live dynamic lights. It samples a diffuse bounce and uses a simple sky
  and camera fill light. The headless preview rendered `base1` with
  texture sampling and ray queries. It reuses the scene across frames and
  accumulates up to 64 samples of an unchanged view. Verified accumulation
  and history reset when a live dynamic light changes.
- **Live client preview.** `vid_renderer rtx` uses Vulkan for the static
  world color pass and reads it back for GL3 presentation. GL3
  still draws world depth, moving alias models, particles, translucency, the
  UI, and the underwater view. The video menu offers it as
  **[Vulkan RTX (Preview)]**. Tested `base1`, the HUD and weapon, and switching
  RTX → GL3 → RTX on an NVIDIA GeForce RTX 3090 with driver 620.73.04.
  `demo1.dm2` completed all 689 frames at 83.3 fps with Vulkan synchronization
  validation enabled in a 640×400 window. Verified that startup selects
  GL3 if the optional Vulkan binding is unavailable. All 1,008 unit tests
  at the time, the `q2data` type check, the Yamagi harnesses and the
  game-data smoke cases passed. Alternating GL timedemos against the
  branch before the preview gave 75.8–76.7 fps before and 75.9–77.6 fps
  after on GL1; GL3 gave 110.6 fps before and 111.8 fps after.
- **Resolution and noise.** A view-relative scale replaces the fixed
  320×240 image. Changing sizes preserves the BSP acceleration structures
  and resets pixel history. The new resolve pass filters lighting using
  depth, normals and albedo, then applies the original center-pixel
  texture sample. The motion pass reprojects lighting from the previous
  view and rejects mismatched depth, normals or albedo. Camera cuts and
  changes to dynamic lights reset history. On a matched 640×400 `base1`
  camera sweep, RGB error relative to a stationary 64-frame reference
  was 1.98 levels raw, 0.89 with spatial filtering, and 0.65 with both
  passes on an 8-bit scale. At 50% scale on the RTX 3090, the tuned
  build finished both validated 689-frame timedemos at 81.5–84.4 fps,
  versus 79.9–80.4 fps for the earlier preview in the comparison runs.
  Live changes from 50% to 100% scale and disabling denoising were
  verified without restarting the renderer. All 1,011 unit tests, the
  Yamagi harnesses and the game-data smoke cases passed; the engine-only
  static scan reported zero problems.
- **Moving BSP brushes.** Inline BSP models get their own reusable
  bottom-level acceleration structures. When a visible brush moves, the
  renderer updates its transform and rebuilds the top-level structure
  in place. Rays sample the brush textures in local coordinates and
  shade using the transformed normal. GL3 retains depth for compositing
  raster entities and draws translucent faces. Sampled emissive polygons
  still come from the static world. Geometry changes reset lighting
  history. Synthetic tests verified movement, removal, dynamic-light
  occlusion and texture coordinates under translation. Paired timedemos
  with Vulkan validation on the RTX 3090 gave 79.9–83.3 fps before and
  82.6–83.3 fps after. The instrumented
  demo populated the brush scene for all 689 frames, with 311 instance
  updates and up to seven simultaneous brushes. All 1,013 unit tests, the
  Yamagi harnesses and all game-data smoke cases passed; the engine-only
  static scan passed.
- **Animated MD2 shadows.** The optional shadow pass uses the same
  interpolation, topology and orientation as GL3. Identical local poses
  share geometry and changed poses refit their acceleration structures
  in place. The models block direct lights and diffuse bounce rays.
  GL3 still draws their skins and the first-person weapon. Synthetic
  and live tests verified animated shadows, sky occlusion and switching
  the option in game. The validated demo ran at 71.9–74.3 fps with alias
  shadows and 79.6–82.1 fps without them.
- **Q2RTX texture overrides.** An optional media archive supplies world
  diffuse, emissive and normal maps, including grouped definitions,
  per-map overrides and texture scales. BSP texture coordinates keep
  their logical WAL dimensions even when the replacements are larger.
  The preview packs images up to 512 pixels per edge into its storage
  buffer atlas. Normal maps affect shading while geometric normals
  still guide visibility, ray offsets and denoising. Stock WALs provide
  the fallback for missing textures or a pack that cannot be used.
  A fixed `base1` view was pixel-identical with the pack disabled.
  Synthetic Vulkan tests verified colored emission, light on a
  neighboring wall and normal-map shading. The NVIDIA 1.8.1 pack
  rendered in the live client, and a missing archive used stock
  materials without switching away from Vulkan. On the RTX 3090, the
  validated 689-frame demo ran at 81.1 fps before the change, 81.2–82.5
  fps with stock textures after it, and 72.0 fps with the pack enabled.
  All 1,020 unit tests, strict type checks, the Yamagi harnesses and the
  game-data smoke cases passed.
- **Specular materials.** Q2RTX diffuse alpha supplies roughness and normal
  alpha supplies metalness. The preview reads the corresponding overrides
  and dielectric specular factor from material definitions. It traces
  one reflection bounce and evaluates glossy highlights from dynamic
  lights. It reuses reflection samples when the camera is stationary
  and filters rough reflections while preserving sharp mirror detail.
  Stock WAL maps keep their prior history and surface layouts. The
  stock shader specializes out reflections, and a matched stock capture
  was byte-identical. Live switching and synthetic Vulkan tests covered
  mirror reflections, roughness and moving-light highlights. The two
  frame histories share the trace and resolve pipelines. On the RTX
  3090, the validated 689-frame demo ran at 81.2 fps before this change,
  82.0–83.5 fps with stock textures after it, and 70.4 fps with the
  media pack and reflections enabled. All 1,023 unit tests, the type
  checks, the Yamagi harnesses and the game-data smoke cases passed.
- **Animated MD2 color.** The ray scene uses GL3's interpolated pose,
  selected skin and command-vertex UVs, including seams. Color is opt-in
  for secondary rays and the camera view. GL3 still writes model depth
  for composited objects. First-person models, translucent models, glow
  and other special color passes keep their GL3 camera rendering. The
  traced models use flat geometric normals and game skins. Missing skins
  and the trace buffer limits fall back to GL3 camera color.
  Synthetic Vulkan checks covered skin switching, an animated BLAS refit,
  primary-ray visibility and a model's skin in a mirror. The live client
  switched through both color modes and back on `base1`. In the last
  validated 689-frame RTX 3090 run, mode 0 measured 78.4–81.2 fps,
  mode 1 measured 66.5 fps and mode 2 measured 63.8 fps. The first
  three measurements overlapped the trailing game smoke check. All 1,025
  unit tests, Ruff, the type checks, the engine-only static scan, the
  Yamagi harnesses and the game-data smoke cases passed; the unscoped
  static check reported the existing local OpenGL example import errors.
- **Variance-guided diffuse reconstruction.** Moving frames reproject
  a bilinear history footprint and discard taps with incompatible
  normals, material colors or surface planes. The spatial filter
  spreads short histories over a wider area, then uses luminance
  variance to preserve lighting edges once history has accumulated.
  The second moment fits in existing history storage. Emission and
  base textures stay unfiltered. This uses parts of the SVGF approach
  within the preview's existing trace and resolve passes.
  Against a 64-frame unfiltered reference, the final frames of two
  moving `base1` interior paths improved from 0.577 to 0.532 and
  from 0.567 to 0.493 RGB RMSE on the 8-bit output. The unfiltered
  captures were byte-identical. A moving-camera occlusion test
  confirmed that a newly exposed wall starts fresh histories while
  visible neighbors reuse theirs on the RTX 3090 and Mesa lavapipe.
  Validated RTX 3090 timedemos ran at 82.5–85.5 fps before and
  83.3–85.6 fps after. All 1,025 unit tests, the type checks, Ruff, the
  Yamagi harnesses and the game-data smoke cases passed; the engine-only
  static scan passed.
- **Temporal upscaling.** An optional viewport-sized Vulkan pass combines
  jittered low-resolution samples and reprojects display history through
  the previous camera. Surface depth and normals guide spatial filtering
  and history rejection. The current neighborhood bounds the reused color.
  Camera cuts, changing lights and moving traced instances reset the history.
  GL3 presents the reconstructed image alongside the remaining raster
  effects. This is the preview's first temporal upscaler.
- **Native Vulkan presentation (`vid_renderer vkpt`), first increment.**
  This is steps 4 and 5 without GL. On X11, the window is made with a GL
  context detached from it (`WindowFlag.VULKAN`); NVIDIA refuses a
  Vulkan surface on a window GLX is still attached to. Pyglet makes the
  window again on fullscreen changes. It counts these in
  `Window.generation`, and the renderer then makes its surface and
  swapchain again (`ComputeDevice.replace_surface`). The device has one
  queue for graphics, compute and present (`device.py`). The swapchain
  is FIFO with `r_vsync`, else immediate or mailbox (`swapchain.py`).
  One render pass draws batched, textured, tinted quads, one descriptor
  set per texture (`draw2d.py`, `textures.py`). The traced view is
  copied from the tracer's output buffer into a texture on the GPU, with
  no readback, and drawn as a quad in drawing order. `WorldTracer.trace`
  traces without the readback; `frame` still returns the bytes for the
  preview. The traced-world code the preview and `vkpt` share moved into
  `traced.py` (`TracedWorld`). Frames are drawn one at a time.
  `screenshot` draws the last frame again and copies the swapchain image
  back. Not drawn yet: particles, sprites, beams, translucent surfaces,
  the view weapon and the underwater warp. The player menu's model view
  is a grey rectangle.
  On `base1` the traced world, models, HUD, crosshair, console, menus,
  fade screen and the `idlog.cin` cinematic draw correctly. The Khronos
  validation layer reported nothing in these runs or the preview's.
  Earlier validated runs in this file may not have loaded the layer: see
  "The native renderer" above. Without validation, RTX 3090 demo1
  timedemos at 640×400 and `rtx_scale 50` gave 151.7–158.1 fps against
  the preview's 79.2–82.7. All 1,034 unit tests and Ruff passed, with
  the separate Q2RTX checkout excluded. Nothing in `q2data` or the GL
  renderers changed.
- **`vkpt`, second increment: raster effects over the traced view.**
  The swapchain's render pass has a depth attachment. Each 3D view
  first clears its rectangle's depth, then fills it from the tracer's
  primary surface buffer (`depthfill.vert`/`.frag`): the hit distance
  along each ray becomes the depth of the raster projection, with the
  sky at the far plane. The tests check that `view_projection` puts a
  traced hit where, and as deep as, the fill does. Everything the
  tracer leaves out is then drawn with one textured mesh pipeline
  (`mesh.vert`/`.frag`, `scene.py`, `pipelines.py`), shaded as GL3's
  alias and surface shaders are: untraced models lit by
  `R_LightPoint`, the view weapon with its own FOV, mirrored for
  `hand 1`, hidden for `hand 2`, in GL's depth hack range; translucent
  and shell models; sprites; beams as six-sided tubes; particles as
  round, view-facing quads; and the TRANS33/TRANS66 surfaces of the
  world and of translucent brush models, back to front, with GL3's
  flowing scroll and water warp. Faces are culled by bounding sphere
  against the frustum, and neighbours with the same texture and state
  are merged. Each view writes its vertices once, and the 3D views
  record in drawing order between the 2D batches (`Draw2D.view`). The
  player menu's model now draws. Behaviour change: the `vkpt`-only cvar
  `rtx_intensity_2d` is renamed `rtx_intensity`, as it now lights the
  rasterized models and surfaces as well. On `base1` and `demo1` the
  weapon, monsters, gibs, blood and blaster particles, explosion
  sprites, the damage flash and the window glass draw correctly; the
  Khronos validation layer (loaded, see above) reported nothing. Water
  is untested by eye. RTX 3090 demo1 timedemos at 640×400 and
  `rtx_scale 50` gave 134.7–135.0 fps against the preview's 75.7–81.8
  (151.7–158.1 before this pass). All 1,045 unit tests and Ruff
  passed, with the separate Q2RTX checkout excluded.
- **`vkpt`, third increment: parity with GL3, and the video menu.**
  - *Underwater warp.* A view under water (`RDF_UNDERWATER` without
    `RDF_NOWORLDMODEL`) is recorded into an off-screen colour and depth
    target the size of the swapchain. Its 2D and 3D coordinates stay
    the same. It is drawn in a render pass compatible with the
    swapchain's, so the same pipelines draw in both. Then `warp.frag`
    draws it into its place with GL3's post-processing formula, worked
    out in GL3's bottom-up texture coordinates, and the screen blend
    mixed in (`Draw2D.mark`/`warp`). As in GL3, the blend is applied
    under water whatever `gl_polyblend` is.
  - *`gl_polyblend`.* The cvar now turns the screen blend off elsewhere.
  - *Null model.* An entity without a model is GL3's double pyramid. It
    is lit by `R_LightPoint` and rotated as `GL3_RotateForEntity` does,
    and its colour wraps as GL3's bytes do (`c & 255`).
  - *Mipmaps.* Skins, sprites and the translucent walls are mipmapped as
    GL3's are (all but pics). The levels are made with numpy (2x2 means)
    and sampled with GL3's default `GL_LINEAR_MIPMAP_NEAREST`, repeated.
  - *Menu and fallback.* The video menu offers **[Vulkan Path Tracer]**
    with intensity and render-scale sliders. A unit test checks that
    `vkpt` and `rtx` fall back to `gl3` when they fail to start.
  - *Not ported, on purpose.* `r_shadows`: GL's projected blob shadows
    have no counterpart, as the tracer casts real shadows.
  - *Verification.*
    - Validated runs reported nothing. In base1 the run switched
      `vkpt` → `gl3` → `vkpt`, changed map to base2 and resized to
      800×600. Under water it went through jail1, command and base1.
    - In jail1's deep water, GL3 and `vkpt` warp alike. The weapon's
      pixels match to within one level: (59, 38, 27) against
      (59, 38, 26). The walls are brighter in `vkpt` (83 against 59 in
      red), because the tracer lights them more than GL3's lightmaps do.
    - In command's moving coolant (`func_water` model 93), GL draws the
      volume's inside faces and leaves out the world walls inside it,
      by PVS. The tracer has no PVS culling, so it shows those walls.
    - demo1 timedemos: 134.8 and 134.9 fps, unchanged from the second
      increment's 134.7–135.0.
    - All 1,053 unit tests, mypy and Ruff passed, with the separate
      Q2RTX checkout excluded.
- **`vkpt`, fourth increment (step 6 begins): texture filtering and MD3
  models.**
  - *Texture filtering in the tracer.* The atlas keeps each texture with
    its mip chain (`atlas_texels`; `world.comp` finds the levels from the
    width and height). Texels are sampled trilinearly. The level of
    detail comes from ray differentials for the camera's hits and from
    ray cones for the bounces and reflections, the cone widened by the
    surface's roughness. Up to four taps follow the footprint's long axis
    (anisotropic). Q2RTX's 512-texel textures no longer sparkle at a
    distance, which made them look "surreal".
  - *MD3 models.* `q2data.md3` reads and writes Quake III's format,
    checked as Q2PRO checks it. For `vkpt` only, the model cache loads an
    `.md2`'s `.md3` in its place, by the file's ident as Q2RTX does:
    33 of the pack's 54 `.md3` files hold MD2s. Each mesh has its own
    skins, picked by `skinnum` as Q2RTX's `get_mesh_material`. The meshes
    are lerped with GL3's frame formula. They are lit by the formula
    GL3's shade-dot table was made with, applied to their own normals:
    the normal's dot `d` with the yaw's vector tilted up, then `1 + d`,
    or `1 + 0.3d` facing away. It matches the table to its rounding.
    The tracer poses each mesh as it does an MD2 (`TracedMesh`).
  - *Model materials.* The material files (`materials/baseq2.mat`, then
    the map's) give the skins' kinds. As in Q2RTX, an INVISIBLE mesh
    isn't drawn: the machine gun's muzzle-flash mesh. A GLASS mesh (the
    health packs') is traced as Q2RTX's transparent geometry: its records
    carry the glass code (negated, in the radiance slot) and its instances
    the transparent mask, so the camera sees it refract and reflect as the
    world's glass does (`traced.py`, `alias_surfaces`).
  - *Verification.*
    - Validated runs on DataRTX reported nothing. They drew all ten view
      weapons (the HD models, hands included), the large and medium
      health packs and the black hole, with `rtx_alias_models` 0 and 1.
      The weapons' gold tint at base1's start is the room's light: GL3's
      stock weapons are as gold there.
    - All the pack's real MD3s load: positions within their frames'
      bounds and unit normals. The writer keeps one layout, so files
      that store a mesh's skins before its triangles, or junk after
      their names' NULs, don't round-trip byte for byte, but their data
      does.
    - demo1 timedemos on the stock data: 133.4–138.5 fps with the
      filtering. With MD3 support, in runs alternating with a copy of the
      tree without it: 139.7 and 143.3 fps against 133.2–134.8 (a
      first 124.0 overlapped another game instance). DataRTX:
      120.7 fps.
    - All 1,068 unit tests, mypy, Ruff and the q2data wheel
      tests passed.
- **Sky boxes and mounted RTX materials.** The native renderer traces
  the map's six environment faces with Quake II's face orientation
  and sky rotation. The same sky is visible to camera and reflection
  rays and supplies indirect light where diffuse rays leave the BSP.
  It reads TGA and PCX faces from mounted game data and uses the preview
  gradient if the box is missing. Native material loading also uses
  mounted material definitions and replacement textures when
  `rtx_media` is empty. The explicit path still overrides that lookup.
  Synthetic Vulkan tests checked all six directions, rotation and
  fallback on the RTX 3090 and Mesa lavapipe. On `DataRTX`, the native
  client loaded the sky and material maps without an explicit archive.
  The fixed `base1` comparison with the pinned C build still shows
  differences from physical sky and lighting. Validated native
  689-frame timedemos measured 64.7–66.9 fps before and 66.4–68.0 fps
  after on the RTX 3090.
  GL1 measured 75.8 and 76.4 fps before and after. GL3 measured
  110.5 and 111.1 fps. All 1,069 unit tests, mypy, Ruff, Yamagi
  harnesses and game-data smoke cases passed. The full-tree static
  scan still reports the local OpenGL example import errors.
- **Directional sunlight and exposure.** The native renderer samples a
  sun disk for soft shadows and shades the directly visible surface and
  the diffuse bounce. Camera rays and reflections can see the disk.
  The exposure compute pass meters a 16×16 grid of linear radiance before
  tone mapping and adapts the exposure on the GPU. A manual bias in
  stops uses the same resolve path. Synthetic Vulkan cases verified
  illumination through an opening, occlusion by an opaque wall,
  adaptation, resizing and upscaling on the RTX 3090 and Mesa lavapipe.
  The live `DataRTX` client switched both controls without restarting.
  In the fixed `base1` view, the mean 8-bit luminance of an interior
  crop was 17.3 with the sky box alone, 73.1 with sun and automatic
  exposure, and 35.8 with a minus 2.5 stop bias. The C reference
  measured 30.6 in that crop. The bias is specific to this comparison.
  The 1,071 unit tests, project type check, Ruff, Yamagi harnesses
  and game-data smoke cases passed. The full-tree static scan still
  reports the existing local OpenGL example import errors.
  Alternating validated native 689-frame timedemos on `DataRTX`
  measured 65.5 and 73.5 fps with both features off, and 64.2 and
  62.4 fps with both enabled on the RTX 3090.
- **Precomputed atmosphere.** The native renderer reads Q2RTX's Earth
  and Stroggos DDS scattering, transmittance and irradiance tables from
  the mounted game data. It bakes ground-level atmospheric radiance
  into an RGBE skybox and attenuates direct sunlight through the same
  tables. Camera, reflection and bounce rays share the result. The
  skybox is rebuilt when the planet or sun settings change. Missing
  tables restore the map skybox. The default retains the map sky box.
  Live validation switched between Stroggos, Earth and the original
  sky box. Both table sets rendered on the RTX 3090 and Mesa
  lavapipe. In the fixed `base1` view at the previous exposure bias,
  the interior crop measured 35.8 with the map sky, 39.7 with Earth,
  and 36.3 with Stroggos. The C reference measured 30.6.
- **Emissive BSP light styles.** Traced emitters use the first
  animated BSP style, as Q2RTX does, and respect `light_styles 0`
  in the material definitions. A style change updates the visible
  surface and its sampled illumination and resets lighting history.
  Synthetic Vulkan tests switched a fixture and its illumination of a
  nearby surface off and back on, on the RTX 3090 and Mesa lavapipe.
  The 1,075 unit tests, project mypy check, Ruff, Yamagi harnesses
  and the game-data smoke cases passed. The full-tree static scan
  still reports the existing local OpenGL example import errors.
  Validated 689-frame native timedemos on `DataRTX` measured
  64.0–67.4 fps with the sky box and 62.1 fps in both Stroggos
  runs on the RTX 3090.
  The GL1 pairs varied in both directions, 76.6 to 74.0 fps and
  71.7 to 74.3 fps before and after. GL3 measured 108.9 to 110.7 fps.
- **HDR bloom and histogram exposure.** The opt-in bloom path keeps
  the traced frame in linear half-float RGB through a quarter-resolution
  reduction, separable Gaussian blur and composite. Tone mapping encodes
  the composited frame for the SDR swapchain. Underwater bloom uses
  Q2RTX's wet intensity and fades back on resurfacing. Automatic exposure now
  meters a percentile-clipped 128-bin log-luminance histogram from the
  existing 16×16 sample grid. The previous exposure comparison used
  the older untrimmed meter and its bias is specific to that capture.
  In the fixed `base1` comparison, the interior crop's mean display
  luminance was 77.8 with the full histogram and 67.2 with the 70th
  to 90th percentiles. The C reference measured 30.6. The color and
  brightness still depend on the tone-mapping curve.
  Synthetic Vulkan checks verified halos, histogram metering,
  non-aligned dimensions, upscaling and byte-identical output after
  disabling bloom on the RTX 3090 and Mesa lavapipe. The native
  `DataRTX` client toggled the HDR path without rebuilding its scene.
  The 1,076 unit tests, project mypy check, Ruff, Yamagi harnesses
  and game-data smoke cases passed. The full-tree static scan still
  reports the existing local OpenGL example import errors.
  The legacy timedemo pairs measured 62.0 to 59.7 fps on GL1 and
  90.1 to 90.8 fps on GL3. Bloom and histogram dispatches use only
  the Vulkan path.
  The final validated native `DataRTX` timedemo pair measured
  61.2 fps with bloom off and 60.2 fps with bloom on, using the
  default blur and blend strength on the RTX 3090.
- **Adaptive tone curve.** `rtx_tone_curve 1` replaces the fixed
  Reinhard-and-gamma output with Q2RTX's SDR tone curve
  (`tone_curve.comp`, from Q2RTX's `tone_mapping_*` passes). The resolve
  pass and the bloom composite write linear half-float HDR when it is on.
  A view-weighted 128-bin log-luminance histogram meters the frame, and
  the exposure is solved from it each frame with a noise floor and a
  constrained, Gaussian-smoothed contrast slope that preserves the
  integrated display range. Exposure and curve adapt over time with
  `tm_exposure_speed_up` and `tm_exposure_speed_down`. The mapped color
  goes through the `tm_knee_start`/`tm_white_point` knee, optionally
  mixed with Reinhard (`tm_reinhard`), and is gamma-encoded for the SDR
  swapchain. `rtx_auto_exposure` is bypassed while the curve runs, as the
  curve adapts on its own. The controls take Q2RTX's names and defaults,
  as the cvars rule below asks: `tm_dyn_range_stops`, `tm_noise_stops`,
  `tm_slope_blur_sigma`, `tm_exposure_bias`, `tm_knee_start`,
  `tm_white_point`, `tm_reinhard`, `tm_exposure_speed_up`,
  `tm_exposure_speed_down` and `tm_noise_blend`. The headless preview
  takes `--tone-curve` for a matching capture.
  - *Verification.* A unit test checks the curve's clamped parameters
    travel in the postprocess state and that writing them does not reset
    the lighting history. A fixed `base1` capture on DataRTX rendered
    with the curve on the RTX 3090; the view's mean 8-bit luminance rose
    from 14.0 on the previous fixed path to 62.1, the curve mapping the
    scene's HDR into the display range. All 1,077 unit tests, the strict
    `q2data` type check and Ruff passed, with the separate Q2RTX checkout
    excluded. The demo timedemo was not rerun for this entry: the local
    data directory has no demo file.
- **Dynamic lights as spheres.** The traced renderer now shades the
    engine's dynamic lights the way Q2RTX does: emissive spheres with
    solid-angle irradiance and soft shadows, where they were point lights
    with a linear `(intensity - distance - 52) / 256` falloff and a hard
    `8R` cutoff. `world.comp`'s `dynamic_lighting()` ports Q2RTX's
    `compute_dynlight_sphere`: the irradiance
    `2 * (1 - sqrt(max(0, 1 - (R/d)^2)))`, clamped by Q2RTX's solid-angle
    caps (`2π` for primary rays, `0.02` for bounces, as its
    `max_solid_angle` does), a Frisvad ONB around the light direction, and
    the sphere's disk sampled with a deterministic five-tap quadrature
    (centre plus a ring at 0.7) in place of Q2RTX's random single sample;
    each tap applies the Lambert `NdotL/π` term and a shadow ray from the
    shaded point. `specular_dynamic_lighting()` reads the same irradiance.
    `world.py` packs each light the way Q2RTX's `add_dlights` does: a
    sphere radius of 10 (Q2RTX's `V_AddLight` default, which both its
    entity-trail lights and its pooled `CL_AddDLights` flashes go through)
    and the colour scaled by `intensity / 25` (its
    `VectorScale(color, intensity / 25, color)`). That keeps the engine's
    Yamagi-style intensity field (100–400) as the brightness scalar, with
    no engine-side change and GL3 untouched. Q2RTX has no distance cutoff,
    so the hard cutoff becomes a smooth `1 - smoothstep(6R, 12R, d)` fade
    instead, to keep the 32-light loop bounded. Q2RTX's spot variant
    (`compute_dynlight_spot`, feeding its own `V_Flashlight`) has no
    source of spot dlights in this engine, so only the sphere path is
    ported.
  - *Verification.* GPU checks on the synthetic `box_room` (no game data)
    compared three scenes against a Python mirror of `dynamic_lighting()`
    run on the RTX 3090: a quad occluder between the light and the far
    wall reproduces the penumbra profile (max deviation 0.009 over 51
    samples, a gradient rather than a hard edge), the floor's radial
    profile matches the solid-angle curve (max deviation 0.010 over 41
    samples, decaying with distance), and beyond twelve radii the lit and
    unlit renders differ by exactly zero (138 pixels) while inside the
    fade the light is clearly visible. The `_frame_data` packing test
    covers the new layout. All 1,077 unit tests and Ruff passed. The demo
    timedemo was not rerun for this entry: the local data directory has no
    demo file.
- **Per-cluster light lists.** The traced renderer now samples the
    emissive polygons from the visibility cluster of the surface it hit,
    the way Q2RTX's `collect_light_polys` does, instead of one level-wide
    area distribution over every emissive triangle. `q2data/bsp.py` gains
    `point_leaf` and `point_cluster`, the `BSP_PointLeaf` node-tree walk
    that places a point in a cluster. The new
    `quake2/client/renderer/vulkan/light_lists.py` ports the collection:
    `cluster_points` is `get_triangle_off_center` (the centroid pushed one
    unit along the normal so the lookup lands inside a leaf),
    `cluster_bounds` the per-cluster boxes, `light_affects_cluster` the
    plane-vs-box cull, and `collect_cluster_lights` the PVS-gated per
    cluster lists, capped at Q2RTX's 1024 lights. A light joins a cluster
    when the light's own cluster sees it in the PVS and its plane does not
    lie wholly behind the cluster's box. `world.comp`'s `polygon_lighting`
    binary-searches the hit surface's cluster run in the same
    area-weighted packing; instances (aliases, moving brushes) share
    their surface-block custom index, and the ray query exposes no
    per-instance id, so they keep the level-wide run the lists end with
    (Q2RTX lights them from model lights instead, which are not ported
    yet). `world.py` uploads the runs, the cluster offsets and the per
    triangle clusters as three storage buffers; the descriptor bindings
    after them shift by two, which moves the history buffers to 7/8 in
    `world.comp`, `exposure.comp`, `resolve.comp`, `upscale.comp`,
    `bloom.comp` and `tone_curve.comp`.
  - *Verification.* 1,098 unit tests pass, including 16 new light-list
    tests (the node walk against the `box_room` leaves, the push-off
    point, the bounds, the cull, the PVS-gated collection and the
    fallback run) and mypy (strict over `q2data`), Ruff and the `q2data`
    wheel tests are clean. A/B renders of base1 and q2dm1 on DataRTX
    against the stashed global-distribution build differ by sampling
    noise only: base1 mean absolute difference 0.43/255 (max 10, five
    pixels above 8 of 307,200), q2dm1 mean 2.1 (max 34, four pixels
    above 32) — the per-cluster lists are near-complete for the clusters
    the views see. `build_light_lists` costs 0.712 s once per map load
    on base1 (1446 clusters), off the frame path; the demo timedemo was
    not rerun: the local data directory has no demo file.
- **Model lights (CPU side).** The traced renderer can now pull the light
    triangles out of a model, the way Q2RTX's `extract_model_lights`
    (`models.c`) and `instance_model_lights` (`main.c`) do. A skin material
    carrying Q2RTX's `is_light` flag (`MATERIAL_FLAG_LIGHT`) and an emissive
    image emits from its triangles. The new
    `quake2/client/renderer/vulkan/model_lights.py` ports the two CPU
    stages: `extract_model_lights` counts a model's light triangles and
    emits them as light polygons — the triangle's corners, the off-centre
    lookup point from `cluster_points`, the emissive colour and the emissive
    factor (the light texcoord region's area for a partially emissive map,
    else 1) — refusing, warning and skipping the whole model on the
    limitations its extraction cannot handle (a light material on a mesh
    with more than one skin, more than one vertex-animation frame, or
    skeletal animation); and `instance_model_lights` maps each light into
    world space with the entity transform, gives it the cluster its
    off-centre point lands in (`BSP_PointLeaf`, via `q2data`'s
    `point_cluster`) and drops the ones in no cluster, capped at Q2RTX's
    16384. `parse_materials` now reads `is_light`. The third stage —
    `inject_model_lights` (`vertex_buffer.c`), which merges the instanced
    lights into the per-cluster lists the shader samples — is not ported:
    it needs the per-frame light-list upload this renderer builds once at
    map load, and model lights only matter once model skins carry emissive
    maps, so it lands with that work. On the current data no model skin is
    flagged `is_light`, so the pipeline is a no-op.
  - *Verification.* 1,113 unit tests pass, including 14 new model-light
    tests (the extraction's counts, off-centre and emissive factor, the
    three warn-and-skip limitations, and the instancing's transform,
    cluster lookup, negative-cluster drop and cap) and one new `is_light`
    parse test. mypy (strict over `q2data`) and Ruff are clean. It is a
    no-op on the current data — no model skin is flagged `is_light` — so
    there is no render diff to check.
- **Physical sky sun presets.** The traced renderer's sun now aims by
    Q2RTX's sun presets and uses its `physical_sky` cvar names. In
    `quake2/client/renderer/vulkan/atmosphere.py`: the `SUN_PRESET_*`
    constants (0-8, as `physical_sky.c`'s enum), the
    `SUN_PRESET_AZIMUTH_ELEVATION` table (Q2RTX's fixed-preset sun
    directions), `direction_to_sun` (a port of `CalculateDirectionToSun`:
    the 23.439° axial tilt folded into the noon altitude, the day-79
    spring equinox, the day-of-year quaternion rotation, the frame whose X
    is North, Y is Zenith and Z is East) and `preset_sun_direction`, which
    reads the clock presets (Current Time and Fast Time) or returns a
    fixed preset's direction. The renderer's `rtx_atmosphere` cvar is now
    `physical_sky` (Q2RTX's name and default 2) with
    `physical_sky_brightness` scaling the sky; `sun_preset` (default 5)
    and `sun_latitude` (default 32.9) join it under Q2RTX's names, while
    `rtx_sun` (`sun_enabled`) stays this port's own cvar. `_frame_sun`
    takes the sun's angular diameter from the planet the mode selects, as
    Q2RTX's `UpdatePhysicalSkyCVars` overwrites `sun_angle` from the sky's
    `sunAngularDiameter`, and `_sun_direction` reads
    `preset_sun_direction`. `quake2/engine/cvars.py` maps the old
    `rtx_atmosphere` onto `physical_sky`. The preview gains `--sun-preset`
    and `--sun-latitude` to aim the sun from a preset.
  - *Verification.* 1,013 unit tests pass (1,138 with `tests/q2data`),
    including 8 new sun tests covering the equinox-noon direction, the
    unit-vector invariant, the azimuth/elevation round-trip, the preset
    table against Q2RTX, the fixed, manual and clock preset directions,
    and the renderer's dispatch. mypy (strict over `q2data`) and Ruff are
    clean. Headless previews of q2dm1 aimed with `--sun-preset` 0, 5 and 6
    differ from no sun in 35,541-45,976 of 49,152 pixels (mean absolute
    difference 4-6 of 255) and from each other, while the below-horizon
    Night preset (3) is identical to no sun — the sun is culled below the
    horizon, as `SunLight.write` does.
- **Model normal and emissive maps.** Model skins now read Q2RTX's whole
    material, not just its kind. `RtxMaterials.get_model` loads a model's
    `texture_normals` and `texture_emissive` maps and its `base_factor`,
    `emissive_factor`, `bump_scale`, `specular_factor`, `metalness_factor`
    and `roughness_override`, the way the world's `get` does, but without
    the `textures/` prefix or the `_light`/`_n` suffix fallback, since a
    model's material names its maps outright. `alias.py` gains an
    `AliasTexture` (the base, emissive and normal atlas descriptors plus
    the `Material`), and `alias_surfaces` writes the emissive descriptor
    into the surface's fourth vector and the normal descriptor and bump
    scale into the fifth, and at the full stride the specular, metalness,
    roughness and chrome factors into the sixth, so `world.comp` — which
    already reads the normal and emissive slots — lights and reflects
    models by their maps. `world.py`'s `_alias_texture` resolves a skin's
    model key (the skin name without its extension), loads its overrides
    and packs each map into the texture atlas beside the base skin through
    the new `_store_alias_texture` helper. Q2RTX's `inject_model_lights`
    and model light extraction stay a no-op on current data, which flags
    no model `is_light`; the visible effect here is the normal and
    emissive maps themselves.
  - *Verification.* 1,140 tests pass (`tests/unit` and `tests/q2data`),
    with new tests for `get_model`'s override lookup, the alias surface's
    emissive/normal/factor rows at both strides, and `_alias_texture`'s
    atlas packing (a GPU-free `WorldTracer` subclass packs a base skin and
    a model normal map, then checks the descriptors and material factors).
    mypy (strict over `q2data`) and Ruff are clean. The preview tool traces
    only the world's brushes — it passes no model entities to `trace` — so
    the model maps are checked by those unit tests rather than a render
    diff; a render check needs a scene that spawns models.
- **Mounting the RTX media pack.** `vkpt` now mounts `rtx_media` into the
    engine filesystem when it starts and unmounts it when it shuts down, so
    the whole pack -- its models, its textures and Q2RTX's precomputed sky
    LUTs -- resolves through `ri.load_file`, shadowing baseq2 the way
    Q2RTX's `q2rtx_media.pkz` shadows `pak0.pak` (`add_game_dir` puts each
    pack at the head of the search path, so the mount goes to the head
    too). Only the material override tables read the pack before, straight
    from a `ZipArchive`; its model and texture files and the atmosphere's
    `env/inscatter_*.dds` were not in the engine filesystem, which is why
    `rtx_media` outside the gamedir fell back to "RTX atmosphere
    unavailable, using sky box". The new `EngineFileSystem.add_pack(path)`
    reads an archive from any path with `q2data`'s `PACK_TYPES` reader,
    sorts it and inserts it at the head; `remove_pack` unmounts and closes
    it. Both reach the renderer through `RefImport`; `VkptRenderer.init()`
    calls them when `rtx_media` is set and `shutdown()` undoes it, and only
    `vkpt` builds the Vulkan renderer, so gl1 and gl3 never see the pack.
    The material overrides' `ZipArchive` now outlives the loading scope
    too -- reparented into the map's `map_resources` and closed with the
    tracer, since a model's emissive and normal maps are read lazily while
    tracing.
  - *Verification.* 1,145 tests pass (`tests/unit` and `tests/q2data`),
    with new tests that `add_pack` mounts a zip ahead of `pak0` and
    `remove_pack` restores it, that a non-archive path is refused, that the
    renderer mounts only when `rtx_media` is set and unmounts on shutdown,
    and that the reparented media archive stays readable after the loading
    scope exits. mypy (strict over `q2data`) and Ruff are clean. The real
    `q2rtx_media.pkz`, mounted through `EngineFileSystem`, resolves every
    `env/` LUT the atmosphere reads -- `inscatter`, `transmittance`,
    `irradiance` and `clouds`, for Stroggos and Earth -- and resolves none
    of them after `remove_pack`.
- **Q2RTX's light lists, and `inject_model_lights`.** The world's light
    lists are now Q2RTX's indexed interaction buffer, and the per-frame
    model-light injection is in. `light_lists.py` stores each light polygon
    once (`polygons`: four `vec4`s per light -- the three corner positions
    and a tail carrying the emitter surface and the radiance, Q2RTX's
    `LightPolygon`), and the per-cluster lists are ranges of polygon
    indices (`offsets`' CSR plus the `lights` index list), with the
    level-wide run at the end for instances. Q2RTX's constants: `MAX_LIGHTS_PER_CLUSTER
    = 1024`, `MAX_LIGHT_LIST_NODES = 1 << 19`, `LIGHT_POLY_VEC4S = 4`. This
    removes the per-cluster duplication of light polygons the old CDF runs
    carried, and makes the injection below a cheap append of indices.
    `inject_model_lights` is a parity port of `vertex_buffer.c`: each model
    light joins every cluster its own cluster sees in the PVS, by appending
    its polygon index into space reserved in that cluster's list; when the
    lists would not fit it warns with Q2RTX's message and the caller keeps
    the static lists (Q2RTX's `copy_bsp_lights` fallback), and a light
    whose cluster is out of range joins no list. Q2RTX's light-count
    history came later (see "Light-count history"). `world.py` runs it per frame:
    `_model_lights` extracts the emissive skins under Q2RTX's gating (an
    `is_light` material with a non-zero emissive colour, no multi-frame or
    skeletal models, capped at `MAX_MODEL_LIGHTS`), `_emissive_light_stats`
    computes the statistics Q2RTX bakes into a model light polygon (the mean
    sRGB-decoded colour normalised by the bounding-box area, whether the
    whole texture is emissive, and the bounding box's texture-coordinate
    area), and `_update_model_lights` rebuilds the interaction buffer only
    when the instanced lights change. The polygon buffer is allocated with
    headroom for the model rows and a new `light_list` storage buffer holds
    the lists. `world.comp` walks a cluster's list, computes each light's
    mass (the triangle area times the tail radiance), samples proportional
    to the mass, and reads a world light's colour from its emitter surface
    and a model light's (`emitter = -1`) from its polygon tail; the other
    five shaders shift their bindings by one to make room, and all six are
    recompiled. `alias.py` carries `AliasShadow.num_frames` and the three
    light statistics on `AliasTexture`.
  - *Verification.* 1,152 tests pass (`tests/unit` and `tests/q2data`):
    five new tests for `inject_model_lights` (joining through the PVS,
    respecting the PVS, no model lights, the overflow warning and fallback,
    and the model indices after the world polygons), two new tests for the
    emissive light statistics, and the light-list tests updated for the
    indexed layout. mypy (strict over `q2data`) and Ruff are clean. The
    rework leaves the image byte-identical where the two layouts overlap:
    headless previews of q2dm1 from four viewpoints -- including views with
    up to 93,066 lit pixels of 307,200 -- match the pre-rework renderer
    exactly (maximum channel difference 0 of 255), and a full `q2dm1` run
    with the media pack mounted traces without errors.
- **The map config files, and `pt_enable_nodraw`.** Each map load now runs
    `maps/default.cfg` and then `maps/<map>.cfg`, as Q2RTX's
    `R_BeginRegistration_RTX` does, before the traced world loads. A new
    `Commands.add_config_file` (Q2RTX's `Com_AddConfigFile`) runs the file
    if it exists and stays silent when it does not -- most maps have no cfg
    of their own. `TracedWorld.exec_map_configs` calls it for both files,
    and the `vkpt` renderer runs them first thing in `begin_registration`,
    so their cvar values shape the world loaded below; the renderer import
    gains `add_config_file`, wired in `vid.py`. `pt_enable_nodraw` is
    registered (Q2RTX's name, default and flags) and wired to the world
    mesh: Q2RTX traces the SURF_NODRAW surfaces by default and removes them
    when the cvar is set, for maps that use them as fake lighting blocks.
    `world_mesh` used to drop those surfaces unconditionally; it now keeps
    them, matching Q2RTX, and `drop_nodraw` (the cvar) removes them. Q2RTX
    keeps sky-material surfaces at the cvar's value 1; the port has no
    material kinds yet, so it drops them all -- its SURF_SKY surfaces were
    already excluded, for the sky pass. The change is invisible on the maps
    at hand: q2dm1's 99 NODRAW surfaces are all SURF_SKY fake-sky blocks,
    excluded either way.
  - *Verification.* 1,154 tests pass (`tests/unit` and `tests/q2data`): a
    new test for `add_config_file` (runs the file, silent when missing),
    the world-mesh tests updated for the new default plus one for
    `drop_nodraw`. mypy (strict over `q2data`) and Ruff are clean. A full
    `q2dm1` run with the media pack traces without errors and runs the
    config files -- the `reset` lines of `maps/default.cfg` print at map
    load (`pt_enable_nodraw: 0`, `bloom_intensity: 0.002`;
    `physical_sky_space` is not registered yet, so it reports as an unknown
    cvar, per the rule below). A headless preview of q2dm1 is byte-identical
    to the pre-change renderer (maximum channel difference 0 of 255), as its
    NODRAW surfaces are all SURF_SKY.
- **Synthetic emissive textures.** Some textures are meant to glow but
    ship without an emissive map; Q2RTX synthesizes one at load time
    (`MAT_SynthesizeEmissive`, `material.c`, which calls
    `apply_fake_emissive_threshold`, `textures.c`) whenever a material is
    marked `synth_emissive` and has no emissive map of its own. The
    synthesis decodes the texture from sRGB, measures each pixel's
    luminance, keeps the pixels at or above `emissive_threshold` (Q2RTX's
    `pt_surface_lights_threshold`, default 215), blurs that mask with an
    11-tap filter, scales each bright pixel's color by the blurred mask and
    its own luminance squared, doubles the result with wrap-around bilinear
    filtering, smooths it once more with a 3-tap filter, and re-encodes to
    sRGB at full alpha; a 1x1 texture passes through untouched. Q2RTX
    renormalizes the mask to peak at one and the luminance by the brightest
    pixel anywhere in the texture -- every pixel's, not only the bright
    ones -- and the port keeps that arithmetic step for step.
    `parse_materials` now reads `synth_emissive` (a bool) and
    `emissive_threshold` (an int, defaulting to 215) into `Material`, and
    `RtxMaterials.get` synthesizes the emissive under the same condition
    Q2RTX uses, so the doubled texture is packed into the atlas at its own
    size -- the shader already samples each texture with its own dimensions.
    No new cvar is registered: the threshold is a constant unless a `.mat`
    overrides it, and the surface-lights cvars land with the path-tracing
    increment.
  - *Verification.* 1,158 tests pass (`tests/unit` and `tests/q2data`):
    four new tests -- parsing the two keys, the synthesis (a single bright
    texel becomes a glow peaking at its doubled position, a dark texture
    yields nothing, a 1x1 passes through) and the `get` wiring (synthesis
    only when the material is synthetic and has no emissive map; an explicit
    map wins and is not doubled). mypy (strict over `q2data`) and Ruff are
    clean. The numpy port matches a literal translation of Q2RTX's
    `apply_fake_emissive_threshold` exactly -- maximum channel difference 0
    across 12 randomized textures (sizes, thresholds and contents varied).
    The shipped pack marks only three The Reckoning textures
    (`e2u2/yellow1_4`, `e2u2/yellow1_6`, `e2u3/baselt_6`), none of which
    the DataRTX maps use, so a headless preview of q2dm1 is byte-identical
    to the pre-change renderer (same checksum, maximum channel difference 0
    of 255).
- **Material kinds and the transparent pass.** A material's `kind` now
    decides how its surfaces are drawn, as Q2RTX's `collect_surfaces`
    (`bsp_mesh.c`) does. `surface_kind` resolves a surface's kind from its
    material and flags: water and slime demote to regular without the warp
    flag, glass without the transparency flag, a sky flag makes it sky, a
    plain transparent surface becomes the derived TRANSPARENT kind unless
    its material is a light, and a screen on a transparent surface becomes
    glass. `world_mesh` leaves out the kinds Q2RTX draws in its transparent
    pass -- water, slime, glass and transparent -- using the material
    definitions, and `translucent_surfaces` draws exactly those kinds, so
    water the tracer used to bake as opaque now goes to the raster pass's
    water path, with GL3's texel-space texture coordinates.
    `parse_materials` reads only the kind names `material.c`'s table names;
    TRANSPARENT is derived per surface, never named. Without material
    definitions every surface keeps the regular default and the transparent
    flag alone decides, as before.
  - *Verification.* 1,165 tests pass (`tests/unit` and `tests/q2data`):
    `surface_kind`'s demotion rules, the kind parse, `world_mesh`'s
    kind-based exclusion (water demotes without warp; a light material's
    transparent surface stays traced), `surface_is_translucent`, and the
    water primitive's texel-space coordinates and alpha. mypy (strict over
    `q2data`) and Ruff are clean. A face-by-face census of both DataRTX
    maps shows the change moves exactly one texture: q2dm1's `e2u3/bluwter`
    water -- 73 faces, warp but no transparency flag -- leaves the traced
    mesh (228 triangles) for the raster pass, and its light no longer
    reaches the scene; Q2RTX emits none from water, whose texture has no
    emissive map. The preview renders the traced world only, so its q2dm1
    image changes deterministically where the water used to be hit and lit
    (maximum channel difference 72 of 255, a smooth change with no
    spikes); the water's raster draw is unit-tested above, and the full
    engine loads q2dm1 without errors. q2rdm2's water already carried the
    transparency flag, so its preview is byte-identical.
- **Traced explosion fireballs.** The explosion and flash models Q2RTX
    names (`models.c`'s `get_model_class`: `models/objects/explode`,
    `r_explode` and `flash`) are traced now, whatever their entity flags
    say, as Q2RTX's `main.c` lifts them out of the entity flag filtering
    into its explosion geometry. Their surfaces carry a radiance in the
    surface table's normal row -- the field the world's light surfaces
    already use -- so the fireball the camera sees emits its own skin's
    colour, and the traced fireball replaces the raster pass's: an entity
    the tracer drew is left its depth only. The radiance is the entity's
    alpha (`RF_TRANSLUCENT`'s, otherwise 1) times Q2RTX's
    `pt_explosion_brightness` (default 4.0) for the explosion models and
    the alpha alone for the flash, as Q2RTX's any-hit shader multiplies.
    A fireball's alpha fades frame by frame, so its surface records are
    rebuilt when the radiance changes, as for a change of skin.
    Two differences from Q2RTX, both because its any-hit shaders had no
    equivalent here: the traced fireball occluded, where a Q2RTX ray passes
    through it; and it emitted its skin's colour, where Q2RTX mixes
    `get_explosion_color()`'s fire gradient into the emission by the
    alpha. (Both since closed: see "Explosions in the effects rays".) The fireball's dlight, which `temp_entities` raises, already
    reached the scene and is unchanged.
  - *Verification.* 1,172 tests pass: `is_explosion_model` on the model
    names the map data holds, the radiance for each model and alpha, the
    alpha rule Q2RTX's instance upload uses, the traced pose of a
    translucent, fullbright fireball beside an excluded first-person
    weapon, the surface record's radiance, and the rebuild when it changes.
    mypy (strict over `q2data`), Ruff and `check_static` are clean. The
    preview draws no entities, so its q2dm1 image is byte-identical to the
    pre-change renderer (same checksum). In the engine, a fireball forced
    into every frame at q2dm1's spawn 100 units ahead of the start (frame
    1, alpha 1.0) changes `read_output` at frame 150 by 8,986 pixels
    brighter by more than 4 of 255 and a maximum of 240 with
    `cl_lights 0`, so the light comes from the traced geometry and not the
    dlight; with the dlights on, 10,332 pixels. The tracer traced the
    fireballs it was given (10 of 10 at frame 10). Two runs with no
    fireball differ by 169 pixels above 8 of 255, the filter's history, so
    the change is far above the noise. Filling the entity list with those
    fireballs also exposed the instance buffer's bound: an MD3 entity
    instances once per part, so 128 entities could need more than the
    `MAX_ENTITIES + 1` it held, and the world stopped drawing. It now holds
    `2 * MAX_ENTITIES + 1`.
- **Sky openings are area lights.** The base1 report of a dark sky glow
    was two things. The first was this: Q2RTX turns the sky openings a
    map's `maps/sky/<map>.txt` names into light polygons, so a room sees
    the sky through its own openings and not through the whole world
    (`bsp_mesh.c`'s `collect_sky_and_lava_light_polys`). `sky_lights.py`
    parses that file -- the cluster list, its comments, the `!all_lava`
    marker, Q2RTX's `MAX_SKY_CLUSTERS` cap -- and `portal_lights` fans
    each admitted face the way Q2RTX's light polygons fan, into the light
    lists with Q2RTX's marker for "the sky" (a negative radiance) and no
    emitter, so the lists keep one layout. `world.comp` samples them by
    the same estimator and, where Q2RTX returns `env_map(L, true)` -- its
    environment texture with the sun roughly removed -- returns
    `sky(direction)`, the map's sky box faces. `pt_bsp_sky_lights`
    (default 0, as in Q2RTX) admits the faces of any cluster; the file's
    list is what decides by default. `!all_lava` was left out here, as LAVA
    surfaces were light polygons through their emissive maps; since
    2026-12-17 they no longer are (only light materials are), and the lava
    light polygons and `!all_lava` are ported (see "The light lists against
    Q2RTX's").
    The second was the traced mesh's winding, and it is the larger fix.
    Q2RTX's `create_poly` winds a face's fan `(p0, p[i + 2], p[i + 1])`,
    the reverse of the ring's own order, so a triangle's normal is the
    face's normal; our fan ran the ring's way, which points into the
    solid (on q2dm1's floors the ring's cross product is down while the
    plane's normal is up). The light lists look a surface up by the point
    a little along that normal, so 18,867 of base1's 19,561 triangles
    (8,171 of q2dm1's 8,606) landed in a solid leaf with no cluster and
    joined no light list at all -- no surface light reached them, and the
    sky portals could not either. `world_mesh` now fans as Q2RTX does,
    and `triangle_clusters` ports Q2RTX's two-step lookup: the centroid
    pushed 0.01 along the normal, and a whole unit instead where that is
    in no cluster. base1 drops to 699 unclustered triangles, q2dm1 to
    260. `box_room`'s rings now run the way a real map's do, checked
    against the geometry rather than the axis, so the fixture and the
    maps agree about which way a ring winds.
  - *Verification.* 1,183 tests pass: the sky file's parse (comments,
    `!all_lava`, the cap, the order and duplicates kept), the portal fan's
    vertex order against `face_ring`, the unlisted-cluster and
    non-sky-face exclusions, `pt_bsp_sky_lights` at 0, 1 and 2, the two
    errors the loaders raise, the portals joining the lists after the
    surface lights, the mesh's fan against a face's ring with an edge
    reversed, and the cluster lookup's retry (a split placed between the
    two offsets, with the placed clusters kept). mypy (strict over
    `q2data`), Ruff and `check_static` are clean. The preview renders
    base1 from `-139 579 200` looking up at an opening (pitch 45):
    15,984 of 307,200 pixels change by more than 8 of 255 with the
    portals on and a maximum of 114, the image brighter by 2 of 255 on
    average; q2dm1 from its spawn changes in 20,585 pixels, maximum 82.
    With the portals off, the winding fix alone changes 28,212 pixels of
    the same base1 view, maximum 124 -- the surface lights now reach the
    surfaces they name. The engine runs q2dm1 under `vkpt` for 150 frames
    without an error and writes its output. The sky lights are not
    compared against a Q2RTX render: the port's `sky()` is the map's sky
    box and Q2RTX's `env_map` its environment texture, and the portal
    areas, the sky-luminance clamps (`pt_min_log_sky_luminance`) and
    `pt_env_scale` on this path are not measured against the pinned build
    here.
- **The maps' own sky polygons.** Fifteen maps ship a
    `maps/sky/<map>.obj` beside the cluster file: polygons for openings
    the BSP's own sky surfaces do not describe -- `fact2.obj` is a hall
    window "brought a bit inwards to reduce noise", `q2dm1.obj` a 128x128
    quad above a courtyard. Q2RTX appends their triangles to the light
    polygons directly and does not consult the cluster file at all
    (`bsp_mesh_create_custom_sky_prims`); each triangle's cluster is the
    one holding the point a unit along its normal. `load_sky_obj` parses
    them the way Q2RTX's tinyobj does -- a face fans from its first
    corner, a corner may carry texture and normal indices after slashes,
    and one that is not defined is an error rather than a guess. They
    join the file's lights through `portal_lights`' `custom`, and the
    demo levels read the base level's sky (`sky_file_name`, as
    `bsp_mesh_create_from_bsp` does). Q2RTX adds the polygons to the
    traced mesh as sky primitives as well; here they stay lights only,
    because this port draws the sky where a ray misses rather than on a
    sky surface, so the opening already shows sky.
  - *Verification.* 1,191 tests pass, including the fan's vertex order,
    the slash and undefined corners, the missing and empty files, the
    demo-level fallback and the merge. mypy (strict over `q2data`), Ruff
    and `check_static` are clean. The lists grow as the polygons say:
    `fact2` has no cluster file, so its OBJ is the map's only sky light --
    0 light polygons to 8, reaching 187 of its clusters; base1 210 to
    227 polygons and 1,097 to 1,172 clusters; q2dm1 46 to 48. The
    preview changes in 315 pixels of a base1 view of the `x = -1064`
    window wall (maximum 21 of 255) and 38 of a `fact2` spawn view
    (maximum 15): the openings are extra light, not a replacement, and
    the spawn views are mostly away from them. Not compared against a
    Q2RTX render, and the polygon areas are not measured against the
    pinned build.
- **World light regions and SDR defaults.** For textured world lights,
  `light_lists.py` clips each triangle to the glowing region of each UV
  repeat, bakes the mean linear emissive color, and finds the cluster of
  the clipped polygon. The shader uses the emitter's light style and
  Q2RTX's square-root cosine spotlight term. It samples an interleaved
  partition of at most eight candidates, weights them by luminance and
  projected solid angle, and samples uniform directions over the chosen
  spherical triangle. Rough reflections also use direct GGX highlights
  from polygon emitters. Q2RTX's BRDF weighting during light selection
  and temporal shadow statistics are still missing. Native `vkpt` now defaults to
  full-resolution tracing, bloom and adaptive tone mapping. The adaptive pass
  encodes SDR with the sRGB transfer function. Archived `rtx_scale` and
  `rtx_tone_curve` values continue to take precedence.
- **Model lighting and atlas capacity.** The instance index selects a
  per-instance lighting cluster for brushes and alias models. Aliases
  use the center of their posed bounds and try the corners if the center
  is in solid, following Q2RTX. Ordinary aliases emit according to the
  skin material. The texture atlas grows within the device's storage
  limit, preserving offsets and rebuilding the frame descriptors. On
  base1 this lets the barrels use their 1024×1024 skin, normal map and
  emissive map in the ray tracer. The native renderer uses scene lighting
  without the preview's camera light.
- **Specular outliers and history.** Rough reflections crossfade from
  ray hits on emissive world surfaces to direct polygon-light sampling.
  This avoids counting the same emitter through both paths. Non-polygon
  emissive hits use Q2RTX's distance-and-roughness anti-flicker factor.
  Aliases with changing poses can reuse up to six samples through the
  existing surface-guide checks. Rough specular history can use those
  checks when the camera is stationary. Brush movement and lighting
  changes still reset history. Resets advance the random sequence so a
  bright outlier does not recur at the same pixel on each reset.
  In the first base1 barrel view, the 99th-percentile linear luminance
  dropped 78% and 87% in the left and right barrel patches, respectively.
  Animated light styles remain the main cause of history resets in this
  capture. Per-channel gradient tests and full A-SVGF are still pending.
- **Spatial firefly rejection.** The resolve filters diffuse and rough
  specular samples independently. The existing surface guides select
  neighbors, and the local luminance quartiles limit unsupported bright
  samples before the weighted average. Rough reflections also use a
  median-based ceiling to handle clustered speckles near emitters.
  Emission, albedo and smooth reflections bypass this rejection. In
  matched base1 captures, the 99th-percentile linear luminance fell
  about 52% in both barrel patches and over 98% in two patches alongside
  the first lamp. The lamp core's luminance was effectively unchanged.
- **À-trous spatial reconstruction.** The firefly filter seeds separate
  diffuse and rough-specular buffers. Four à-trous wavelet iterations use
  Q2RTX's 3×3 kernel at steps of 1, 2, 4 and 8 pixels. The specular channel
  stops after the third iteration, and keeps its own roughness and normal
  weights. Both channels use the surface guides, and diffuse luminance
  variance controls how much they filter across lighting edges. The
  composite adds emission and applies the original albedo after filtering.
  The low-frequency spherical-harmonic buffer, separate direct-light
  channel and temporal gradient passes are still missing.
- **Q2RTX's A-SVGF.** `shaders/asvgf.comp` ports Q2RTX's denoiser pass
  by pass, as specializations of one compute shader: gradient
  reprojection (one sample per 3×3 stratum, shaded again by
  `world.comp`'s gradient variant with the previous frame's random seed
  and light styles), the gradient image and its seven à-trous
  iterations, the temporal filter with antilag, the low-frequency SH
  downsample and its à-trous, and the four HF/specular à-trous
  iterations, the last of which composites. The three channels are
  Q2RTX's: direct diffuse (HF), indirect diffuse as SH (LF), and specular
  divided by its base reflectivity. In `vkpt` the `flt_*` cvars (Q2RTX's
  names and defaults, no flags) set it, and `flt_enable` replaces
  `rtx_denoise`, which `vkpt` no longer registers (a flagged behaviour
  change); the preview keeps `rtx_denoise`. Checked on base1: a static
  gradient sample matches the previous frame to a median relative 6e-7, a
  dynamic light switched off settles in one frame, and the Khronos
  validation layer (with synchronization validation) reports nothing.
  Still missing: per-object motion vectors, blue noise (a hash stands in)
  and `flt_grad_weapon`.
- **Water, slime, glass and the TRANS walls.** With `vkpt` the tracer
  draws them as Q2RTX's `reflect_refract.rgen` does, and the raster pass
  no longer draws the world's translucent surfaces, nor those of the brush
  entities the tracer traces (a translucent entity stays rasterized).
  `world_mesh(..., transparent=True)` gives the surfaces Q2RTX's
  transparent pass takes, each with a `Transparency` code (water, slime,
  glass, TRANS33, TRANS66, plus a flowing flag), kept negated in the
  surface record's radiance slot: Q2RTX's transparent surfaces give no
  light. They are separate instances (mask `0x04`) that the camera's rays
  and all but the last reflected or refracted ray see, and shadow and
  bounce rays don't; the world's transparent triangles keep their own
  light clusters.
  - Water and slime: index 1.34, Q2RTX's Fresnel from above and below
    (with total internal reflection), the medium's extinction
    (`pt_water_density`), and `water_n.tga`'s three moving wave samples
    (a flowing surface's waves move along its texture's s axis, where
    Q2RTX uses the BSPX tangent). Vertical water is glass, as Q2RTX's
    force-field rule. The camera's medium is its leaf's contents.
  - Glass: Q2RTX's thin glass (`pt_thick_glass` 0, its default): dual
    refraction at 1.52, tinted by the base color. Thick glass isn't ported.
  - TRANS walls: alpha 0.33 or 0.66 stays on the surface, the rest goes
    through with a 1.005 dual refraction; Q2RTX's rule of passing through
    the rest of the instance it split on is kept.
  - Checkerboard (with the denoiser): as Q2RTX, the trace is two
    half-width fields side by side, the even field (x and y of the same
    parity) on the left unless the frame's swap (`sample_index & 1`, Q2RTX's
    `pt_swap_checkerboard`) moves it right. At its first transparent
    surface the left field reflects (or stays on a TRANS wall) and the
    right one refracts (or goes through), each weighted by 2. The trace
    width is rounded up to even. Every A-SVGF pass works in the fields:
    spatial taps stay in their field; the temporal filter takes a split
    pixel's history from its own field and other pixels' from the screen;
    gradients reproject within the field. A last pass (variant 19, Q2RTX's
    `checkerboard_interleave.comp`) puts the fields back on the screen and
    blends each split pixel half with its four neighbours of the other
    field. The raster depth fill maps screen pixels to the fields.
  - Without the denoiser there are no fields: the path Q2RTX's G-buffer
    keeps (the refraction, or what a wall lets through) is the pixel's
    surface, at the path's length along the camera ray, and the other path
    (the reflection, or the wall itself) is traced as a side path and added
    as the pixel's specular light, in place of the surface's own.
  - `pt_reflect_refract` (0 to 2, default 2) and `pt_water_density` (0.5)
    are Q2RTX's cvars, registered by `vkpt` with no flags. With 0 the
    transparent surfaces are shaded as opaque ones, as in Q2RTX.
  - A Q2RTX material whose `texture_base` is a `.wal` (its texture's own,
    as the 24 water materials in `baseq2.mat`) is now loaded from the WAL
    with the palette; the pack's image loader failed on it, and the tracer
    then fell back to stock materials for the whole map (command, mine1).
  - Checked: unit tests for the meshes, codes, records, rows, medium,
    cvars and the raster skip; in game on command (teleport with
    `cheats 1`) water and glass reflect and refract, and with
    `pt_reflect_refract 0` draw opaque; the validation layer reports
    nothing.
- **Bounce rays (`pt_num_bounce_rays`).** Q2RTX's indirect lighting
  settings (`indirect_lighting.rgen`), as `Bounces` in `world.py` and a
  `bounce_settings` row in `world.comp`:
  - `pt_num_bounce_rays` (default 1, archived, as Q2RTX's): 0 traces no
    bounce light and no specular bounce ray (the direct specular stays);
    0.5 traces the diffuse bounce on every other row, alternating each
    frame, at twice the weight, and no specular ray (Q2RTX's "low", whose
    half-resolution pass has roughness 1 and no metal); 1 is the diffuse
    bounce and the reflected ray; 2 adds Q2RTX's second diffuse bounce,
    from the first bounce's hit (and the reflected ray's) around its
    geometric normal. Other values are rounded into 0 to 2, as C's
    `round`.
  - The bounces' hits are lit as Q2RTX's: the first by the polygon lights,
    the dynamic lights (`pt_indirect_dyn_lights` 1) and the sun, the second
    by the sun only. Both add the emission of surfaces that aren't sampled
    as polygon lights, with Q2RTX's spotlight term. The first bounce had no
    dynamic lights or emission before: a change in the look, towards
    Q2RTX's.
  - `pt_sun_bounce_range` (2000): the sun's bounce light fades out with
    the hit's distance, as Q2RTX's `sun_attenuation`.
  - The port keeps its own sample count (two or four bounce rays a pixel,
    where Q2RTX traces one ray that is either diffuse or specular). A ray
    that leaves the map adds the sky, as the first bounce did; Q2RTX's
    sky polygons are lights, which its diffuse bounces don't count.
  - Checked: unit tests for the rounding, the row and the cvars; on base1
    with the validation layer the mean brightness rises 2.8, 8.1, 10.3,
    10.6 over 0, 0.5, 1, 2, and at 0.5 the even and odd rows match.
- **Side-by-side with Q2RTX.** Fixed views on base1 in deathmatch
  (`teleport x y z pitch yaw roll`, which both games now take), the port
  at Q2RTX's fov 75 and gun fov. To hold the gun the same in both, the
  port's game and the Q2RTX fork's game library have two new cvars, both
  defaulting to 1 and honoured only where the cheat commands are (single
  player, or `cheats 1`): `g_gun_bob 0` zeroes the gun angles (the bob and
  the lag behind turns), and `g_gun_idle 0` holds a ready weapon on its
  first idle frame (the hand grenade on frame 16). The default play is
  unchanged. Fixed from those comparisons:
  - *No gamma on the traced view.* Q2RTX applies neither `vid_gamma` nor
    `intensity` to its 3D view. The port's 2D pass applied both to the
    traced scene quad, which came out too bright; the quad is now drawn
    ungraded (`Batch.graded`). This is a deliberate change in what the
    player sees, towards Q2RTX's; the HUD and console keep the grading.
  - *The traced view weapon.* As Q2RTX's `AS_FLAG_VIEWER_WEAPON`: the gun
    is baked into world space with `create_viewweapon_matrix`'s gun-fov
    scale and the hand mirror (`view_weapon_pose`), and traced under its
    own mask (`WEAPON_MASK`). Primary rays see it; shadow and bounce rays
    only from the weapon's own pixels, as Q2RTX's `cl_player_model 2`
    default. Not ported: the weapon's motion vectors and
    `flt_grad_weapon` in the denoiser.
  - *Materials as `get_material`.* Metalness is the normal map's alpha
    times `metalness_factor`, roughness the base texture's alpha (raised
    to `roughness_override`), both only with a normal map; CHROME is a
    mirror only below roughness 0.02. The port forced CHROME to metal,
    which made the blaster dark.
  - *Smooth vertex normals.* MD2 normals from `bytedirs`, MD3 normals per
    frame, lerped, stored octahedral in an eighth surface row; the trace
    interpolates them with the hit's barycentrics.
  - Checked: tone-mapped means within about 1 of Q2RTX's at
    `pt_num_bounce_rays` 1 and 2 (43.7 vs 44.3, 53.1 vs 54.3).
  - Found from them, and ported in the next entry: Q2RTX's direct sun
    and sky-light highlights, and its fake specular. The gun's size and
    place still differ a little (its scale is Q2RTX's; the pose and
    animation frame come from the client).
- **Specular as Q2RTX samples it.** `Specular` in `world.py` and a
  `specular_settings` row (two vec4s) in `world.comp` and `asvgf.comp`,
  with Q2RTX's cvars and defaults:
  - `pt_sun_specular` (1): the sun's direct highlight (`get_sunlight`),
    GGX towards the sun's centre widened by its disk, at any roughness.
    The reflected ray now sees the sky without the sun, as Q2RTX's
    `env_map(dir, true)`, where it saw the sun's disk before.
  - `pt_specular_mis` (1): the sky lights' highlights are sampled from
    the lights too (they were skipped), shared with the reflected ray by
    the balance heuristic between the light's density (one over the
    triangle's solid angle) and GGX's visible-normal density. Q2RTX's
    ray hits the sky triangle; here a miss searches the cluster's sky
    lights for the one it left through (`sky_light_crossing`).
  - `pt_direct_roughness_threshold` (0.18): where the lights' highlights
    move from the reflected ray to light sampling (0.16 to 0.20 was
    fixed before).
  - `pt_fake_roughness_threshold` (0.2) and `pt_specular_anti_flicker`
    (2): the reflected ray's `indirect_specular_weight`, which now fades
    all it sees (the hit's lighting as well as its emission) and is zero
    above roughness 0.3, where the ray is no longer traced. The denoiser
    derives that rough specular from the filtered indirect diffuse
    harmonics instead (`fake_specular` in `asvgf.comp`, from
    `asvgf_atrous.comp`), when the bounce light is traced.
  - The reflection's hit is lit by the sun with `sun_bounce` and the
    `pt_sun_bounce_range` fade, shortened by roughness, as Q2RTX's.
  - Every surface now has its material's `specular_factor` (1 by
    default), with or without a normal map, as Q2RTX's `get_material`:
    without one it is a rough (1) dielectric with a faint highlight.
    This changes the look of surfaces without normal maps (all of the
    stock data's), towards Q2RTX's, and the specular pipeline always
    runs.
  - Checked: unit tests for the row, its clamping and the cvars. Against
    Q2RTX on the two base1 views, the tone-mapped means at
    `pt_num_bounce_rays` 0, 0.5, 1, 2 are now 41.7, 44.0, 44.2, 44.6
    against 42.5, 43.9, 44.3, 44.1 (they were 41.4, 41.7, 43.7, 44.0),
    and 52.2, 52.8, 53.2, 53.7 against 53.6, 54.8, 54.3, 54.5. The metal
    trim under the ceiling is lit at 0 bounces, as in Q2RTX. No
    artifacts with `pt_specular_mis 0` or `flt_enable 0`. The Khronos
    validation layer isn't installed on this machine, so it wasn't run.
- **Visible-normal sampling (`pt_ndf_trim`).** The reflected ray samples
  GGX's visible normals as Q2RTX's `ImportanceSampleGGX_VNDF` does, with
  `pt_ndf_trim` (0.9) cutting the distribution's tail, and weighs what it
  sees by `F * G1(NoL)`, Q2RTX's estimator. It sampled the plain normal
  distribution before, with a weight capped at 4, and went straight to
  the mirror direction below roughness 0.05. Checked: unit tests for the
  setting and cvar; the first base1 view is within 0.4 of Q2RTX's mean
  at every `pt_num_bounce_rays` (42.9, 44.0, 44.2, 44.0 against 42.5,
  43.9, 44.3, 44.1). The second is 1 to 2 darker, mostly its sky and
  around the crashed ship's top, still to look into.
- **Animated textures.** As Q2RTX's `animate_materials.comp`, with
  Yamagi's frame choice (`GL3_TextureAnimation`): a surface whose texinfo
  has a `next_texinfo` chain shows frame `int(time * 2)` of it in the
  world, and its entity's frame on a brush model (the client sets that
  from `EF_ANIM*`). The textures of every frame are loaded with the map
  (`texture_chains`). When a frame changes, `WorldTracer` writes the
  records of those triangles again (`AnimatedSurfaces`, built with the
  same `SurfaceMaterials.rows` as the static records), one write per run
  of consecutive triangles. The surface's light follows its texture
  where it is sampled from the texture; Q2RTX also makes a surface a
  light polygon if any frame is one, which here only the first frame
  decides. Checked: unit tests for the chains (looping and broken), the
  frames, and the in-place writes; on base1 the arrow by the second
  player start (brush model `*34`) flashes between its frames.
- **Brush model lights.** As Q2RTX's `collect_light_polys` per model and
  `process_bsp_entity`: a brush model's light surfaces become light
  polygons in model space when the map loads (`brush_light_polys`), and
  each frame they are moved with their entity and merged into the lists
  with the model lights (`instance_model_lights`, `inject_model_lights`).
  Before, only the world model's surfaces gave light. A textured light is
  clipped to its glowing region with its colour, as the world's; one
  without an emissive texture takes its base texture's mean colour. Each
  keeps its surface record (`LightPoly.emitter`), so its light style
  applies. Checked: unit tests for the extraction and the move; on base1
  the light panels of the `func_door` over the second player start
  (`*31`) take the view looking up at them from 18.7 to 25.4, against
  Q2RTX's 28.8.
- **Brush model clusters.** A brush entity's surfaces take their lights
  from the cluster of the model's centre, moved with the entity, or of a
  bounding-box corner when the centre is in no leaf (Q2RTX's
  `process_bsp_entity`, with the port's `model_light_cluster`). They took
  the cluster of the entity's origin, which for an inline model is
  usually the map's origin: base1's lift by the second player start
  (`*31`, its walls, ceiling and lights) was lit from cluster 385,
  somewhere else, rather than 923. Checked: a unit test; with bloom off,
  the lift's wall view goes from 29.9 to 39.8 at 0 bounces and from 37.0
  to 44.7 at 1 (Q2RTX: 42.1 and 44.7), and the ceiling view from 14.6 to
  17.6 and 18.4 to 21.9 (Q2RTX: 19.8 and 27.4). The ceiling grate is
  still darker than Q2RTX's.
- **God rays (`gr_enable`, `gr_intensity`, `gr_eccentricity`).** Q2RTX's
  `god_rays.comp`: the sunlight scattered towards the camera along the
  camera ray's last segment (after any reflection or refraction), marched
  in steps of 5 to 20 units with a normalized Henyey-Greenstein phase
  (0.75, or 0.5 in water), a density of 1 inside the world's box fading
  out a quarter of its size outside it, and, in water, slime or lava, the
  medium's extinction and depth below its surface. Where Q2RTX looks the
  sun up in a shadow map (`shadow_map.c`), a ray towards the sun does, and
  the depth below the water is a ray to the transparent surfaces. Q2RTX
  marches at half resolution and blurs the result with a 5x5 bilateral
  filter (`god_rays_filter.comp`) before adding it; here every pixel
  marches, at most 160 steps (longer ones past that), and the result
  joins the emission unfiltered, which is speckled where Q2RTX's is
  smooth. At the default intensity that's below a level of the
  8-bit output in air; in water, where Q2RTX scales it by 30 times the
  water density, it may show. Checked: unit tests for the row and cvars;
  in base1's courtyard looking towards the sun with `gr_intensity 100`
  the haze falls where Q2RTX's does and adds about as much (1.7 against
  2.1 on the mean).
- **Survey of base1's deathmatch spots.** Eight views from the
  `info_player_deathmatch` points, against Q2RTX with the gun held still
  (`g_gun_bob 0`, `g_gun_idle 0`). Fixed from it:
  - *God rays broke the denoiser's gradients.* The march drew its random
    jitter from the pixel's seed in place, and the history keeps that
    seed for A-SVGF's gradient samples, which re-shade the pixel with it
    (and skip the god rays). Every gradient then saw different lighting,
    so the denoiser dropped its history: indoors the image went speckled
    and, through the exposure, darker (one view 39.2 against Q2RTX's
    49.2, at any `gr_intensity`). The march now takes its own seed; the
    view is 47.0, and the same with `gr_enable 0`.
  - *Toksvig (`pt_toksvig`).* Q2RTX's `AdjustRoughnessToksvig`: a normal
    map's mipmaps average its normals to less than unit length, and the
    shorter they are the rougher the surface, faded in over the first mip
    level of the hit's footprint; mirrors keep their roughness. The port's
    mipmaps already average without renormalizing. Fine metal meshes
    (base1's crate vents) sparkled where Q2RTX's are smooth.
  - *The base colour is clamped to 1.* Q2RTX's `get_material` clamps the
    base texture times `base_factor`; the port didn't, and with the pack's
    usual factor of 2.5 bright texels went above white (base1's yellow
    hazard stripes, `grate2_3`, glowed).
  - Not a difference: `+0cgrate3_1`'s "GRID MA" screen blinks (its
    second frame's emissive map is black), so a shot may catch either.
  Then open: with base1's wall lamps (`baselt_2`) in view the port was
  about 10% darker overall (37.8 against 42.6 at (488, 272), yaw 180).
  Solved below ("Colour textures decode as sRGB"): it was the albedo, not
  the lamp. The view weapon was a few degrees turned against Q2RTX's
  (solved below, "The view weapon at Q2RTX's gun scale").
- **Screens as black mirrors.** Q2RTX's SCREEN material, where it is
  smoother than `MAX_MIRROR_ROUGHNESS` (0.02), is a "black mirror"
  (`reflect_refract.rgen`): no diffuse light, a perfect reflection
  weighted by Schlick's Fresnel from 0.05, and its emission (which Q2RTX
  puts in the other checkerboard field, at twice the weight). 29 of the
  pack's 32 screen textures have such glass. The record's mirror slot,
  which held CHROME's flag, is now `materials.Mirror` (none, CHROME,
  SCREEN): a screen's mirror texels lose their diffuse light and take an
  f0 of 0.05, and Toksvig leaves both kinds of mirror alone, as Q2RTX's
  `is_mirror` does. Checked: a unit test; base1's `cgrbase1_1` panel
  matches Q2RTX's head on.
- **Security cameras (`pt_cameras`).** Q2RTX's CAMERA monitors show what
  one of the map's cameras sees (`cameras.c`, `reflect_refract.rgen`).
  `cameras.py` reads `maps/cameras/<map>.txt` (up to 8 lines of position
  and direction) and builds each camera's frustum as `prepare_camera`
  does: a 90-degree width at a 1.75 aspect. Each CAMERA face of the world
  gets one of them at random, as Q2RTX's `Q_rand` pick does (so which
  monitor shows which camera differs between the two), stored in the
  record's mirror slot as `Mirror.CAMERA + 1 + camera`. The mesh keeps
  each triangle's BSP face for this. In the shader, a texel inside the
  monitor's picture (texels 11..245 by 14..148 of the 256-square
  texture) has no emission; its even checkerboard field restarts the
  path from the camera, and its odd field is the screen's black mirror,
  both at twice the weight. Outside the picture the monitor is a regular
  surface; with `pt_cameras 0`, `pt_reflect_refract 0` or no camera file
  it is a SCREEN. Q2RTX also turns on `sv_novis` on maps with cameras so
  that entities outside the player's view are sent; the port leaves the
  server alone, so a camera's picture shows the world but may miss
  entities out of the player's PVS. Checked: unit tests; base3's monitors
  show the same picture of camera 0 as Q2RTX's.
- **Colour textures decode as sRGB.** The open "lamp exposure" gap of the
  survey (view d 10% darker with base1's `baselt_2` lamp in view) was not
  the lamp. Both games meter that corridor at the bottom of the adapted
  luminance range (log2 0.0002), so neither exposure adapts and the
  port's darker image was its darker HDR, which every brighter view hid
  behind auto exposure. A direct-only, specular-only and fixed-albedo
  split put it in the diffuse albedo: `texture_color` filtered the
  texture's sRGB bytes and then decoded them with a 2.2 power, where
  Q2RTX's sRGB images decode each texel with the exact curve and filter
  linear light. base1's textures are dark (sRGB means 0.1 to 0.2, raised
  by `base_factor 2.5`), where the curve's linear toe gives up to half as
  much again: 0.0100 for 0.1 against 0.0063. Now `world.comp`'s texel
  fetch takes an `srgb` flag (base, emissive and sky box textures decode;
  normal maps don't), the atlas builds colour textures' mipmaps from
  linear light (`mip_chain(..., srgb=True)`), as Q2RTX's blits of its sRGB
  images do, and the brush-model lights' base colour and the emissive
  statistics share `light_lists.srgb_to_linear`. Checked: unit tests; all
  eight survey views within 1.4 of Q2RTX's mean (view d 43.1 against
  42.9, was 37.8).
- **The tone curve's noise floor as Q2RTX's.** Below `tm_noise_stops`,
  Q2RTX blends the curve with a slope-one exposure line anchored at the
  curve's value at the noise bin but the luminance of the bin before it,
  so the line runs one bin (0.25 EV) higher than the port's; it is also
  not capped at the curve. `tone_curve.comp` now does the same (about 3%
  in the darkest views).
- **CHROME's mirror tinted by its base colour.** Q2RTX's chrome mirror
  multiplies the path by the base colour, with no Fresnel term
  (`reflect_refract.rgen`); the port's weighted it by Schlick's from the
  base colour, brighter at grazing angles. The viewmodel skins are
  CHROME, but their mirror texels are few.
- **The path tracer's menu.** The video menu shows a "path tracer
  settings" entry for `vkpt` in place of its two sliders. It opens a menu
  of Q2RTX's video settings that the port has (exposure bias, contrast,
  global illumination, refraction depth, security cameras, god rays,
  denoiser, textures) and the port's `rtx_*` cvars (reflections, bloom,
  tone mapping, auto exposure and exposure, colour intensity, render
  scale, manual sun). They take effect as they change, as
  Q2RTX's do. The video menu now shows a renderer's settings as soon as it
  is chosen in the list, before apply; a renderer that hasn't run yet has
  its cvars made with its own defaults (`RENDERER_CVAR_DEFAULTS`, checked
  against the renderers' tables by a test). Q2RTX's entries the port
  lacks (texture LOD bias, thick glass) join it as they are ported
  (caustics and texture filtering are in, see "Caustics, texture
  filtering and lava", and projection, see "Translucent brush entities
  and projections"); the anti-aliasing entry
  (`flt_taa`) is in, with Q2RTX's three choices, and FSR's two (see "TAAU
  and FSR 1.0", which replaced the upscaling toggle).
- **The view weapon at Q2RTX's gun scale.** Q2RTX shrinks the gun to
  `cl_gunscale` (0.25) about its origin, to keep it out of walls in the
  traced scene. The origin is the eye before the client's 1/16 unit nudge
  of `vieworg`, so the scale is not about the eye and shows: with the same
  gun frame (`gun_next`), the port's unscaled gun was a few degrees turned
  against Q2RTX's, and it now lies over it. `view_weapon_pose` scales by
  `VIEW_WEAPON_SCALE` (not a cvar: the port has no `cl_gunscale`), and
  the weapon's pixels start their shadow and bounce rays a quarter as far
  off the surface (`ray_bias`, `ray_tmin` in `world.comp`).
- **Animated light polygons.** As Q2RTX's `collect_frames_emissive_info`
  and `animate_light_polys`: a world light on an animated texture (the
  `comp10_1` screens of base3, lab, hangar1 and others) is clipped to the
  union of its frames' glowing regions, and its polygons take each frame's
  emissive colour times its radiance as the texture steps
  (`AnimatedLights`, `union_region`). Their rows in the light buffer are
  rewritten when the frame changes. Checked on base3's screens: the same
  brightness as Q2RTX (37.9 against 38.0).
- **The patched PVS.** Q2RTX's light lists follow the PVS in
  `maps/pvs/<map>.bin`, which the media pack ships for all 39 maps; 16 of
  them see more than the BSP's PVS (jail1 47% more, hangar1 30%), across
  water, glass and transparent surfaces. The port read only the BSP's, so
  those maps' lists missed lights behind such surfaces. Now `vkpt` loads
  the file's first matrix (`load_patched_pvs`, from the media pack or the
  game's files), and for a map without one joins the BSP's PVS as Q2RTX
  does (`join_pvs`, `see_through_pairs`: `connect_pvs` per see-through
  world triangle in face order, then `make_pvs_symmetric`). The light
  lists and the model lights' injection take the matrix
  (`ClusterLightLists.pvs`). Checked: Q2RTX regenerates biggun's file
  byte for byte the same as the shipped one, and the port's join gives
  the shipped matrix exactly on 13 of the 14 maps that differ from their
  BSP (waste1 is 0.5% off). Not ported: Q2RTX saves the joined PVS for a
  map without one (the port writes no file), and its server sends
  entities by the patched PVS too, where the port's server keeps the
  BSP's (the game and protocol stay Yamagi's).
- **The full-screen blend as Q2RTX's.** The game's damage, pickup and
  underwater blend was drawn over the traced view as GL3 draws it (alpha
  0.4 in water, which made jail1's underwater view orange: 56.5 against
  Q2RTX's 37.7). With the tone curve on, `vkpt` now mixes it into the HDR
  before the curve as `tone_mapping_apply.comp` does: the colour brought
  to the adapted luminance, the alpha held to `tm_blend_max_alpha` (0.2),
  and fading from `tm_blend_scale_center` (0) at the screen's centre to
  `tm_blend_scale_border` (1) at its edge (`tm_blend_scale_fade_exp`,
  `tm_blend_distance_factor`); `tm_blend_enable` (archived) turns it off.
  The underwater warp now follows Q2RTX's `pt_waterwarp` (archived,
  default 0: no warp). Both are deliberate changes in what the player
  sees with `vkpt`, towards Q2RTX's; with `rtx_tone_curve 0` the blend
  is drawn as before. The cvars are Q2RTX's names and defaults. Checked
  in jail1 under the water: 40.7 against 37.7. Still open there: the
  water's surface seen from below is a little warmer than Q2RTX's, and a
  block in the dark passage catches light Q2RTX's doesn't.
- **The physical sky's clouds and mountains.** Q2RTX draws both into its
  sky (`physical_sky.comp`); the port's sky had a flat ground colour and
  no clouds (city1 showed a bare horizon where Q2RTX has mountains under
  a clouded sky). `sky_layers.py` now bakes them into the sky cube on the
  CPU, from the media pack's `env/` files: the clouds ray marched through
  `clouds.dds` as `RaymarchClouds` does (128 steps through a layer 2 to
  3.4 km up, the sun's light through 8 steps towards it, lit by the
  precomputed atmosphere at the layer, seen through the air in front);
  the terrain from the `terrain_albedo`, `terrain_normal` and
  `terrain_depth` cubes, box filtered to the bake's size with a coverage
  share, lit by the sun and sky and shadowed by marching the 30 km height
  field (`terrain_heightmap.dds`) towards the sun, where Q2RTX renders a
  shadow map of it. The sun's light is dimmed by the clouds'
  transmittance towards it, as Q2RTX's sun colour, summed over the
  clouded sun disc, is. The atmosphere gained Q2RTX's general
  `precomputed_sky.glsl` functions for this (`sky_radiance`,
  `sky_radiance_to_point`, `sky_irradiance`), checked against the old
  ground-level bake within its RGBE rounding. With the layers, the sky is
  baked at 256 texels a side (the clouds at 128, filled in between), in
  about 5 s when the sun or the sky changes; without the pack's files it
  falls back to the flat ground. The cvars are Q2RTX's:
  `physical_sky_draw_clouds`, `sky_scattering`, `sky_transmittance`,
  `sky_phase_g`, `sky_amb_phase_g`. Checked on city1 (the view from the
  tower): the mountains' outline and the cloud bands sit where Q2RTX's
  do; the port's mountains are softer, its cube being a quarter of
  Q2RTX's 1024 texels. Not ported: the sun's disc hidden by clouds (the
  port draws the disc apart from the sky), and the space views
  (`physical_sky_space`).
- **The view from space.** boss2 and space turn on `physical_sky_space`
  from their `maps/*.cfg`, and Q2RTX then draws `physical_sky_space.comp`
  in place of the atmosphere: the map's sky box at a tenth of its
  (gamma 2.2) brightness, and a planet along the sky's -X, textured from
  the pack's `env/planet_albedo.tga` and `planet_normal.tga` (an ocean
  that glints, city lights on the night side) in O'Neil's thin
  scattering atmosphere. `space.py` bakes it into the sky cube; the
  environment scale is fixed at 0.3, the sun never sets, its light is
  its colour times the share Q2RTX's narrow disc edge gives
  (`sun_disc_share`: 0.57 for Stroggos' 5 degree sun) unless the planet
  hides it, and god rays are off, as Q2RTX's ("they look weird in
  space"). The cvar is Q2RTX's `physical_sky_space`. Checked on boss2
  with the sky held still (`sky space1 0 0 0 1` in both): the nebula,
  sun and planet in the same places, 29.4/27.4, 38.0/40.9 and 44.7/44.9
  against Q2RTX. The planet's ground is a little darker than Q2RTX's.
- **The sky box as Q2RTX turns it.** Q2RTX loads a sky box's faces "ft",
  "bk", "up", "dn", "rt" and "lf" as a Vulkan cube's +X to -Z and looks
  it up with y and z swapped: a quarter turn from Quake II's layout, which
  `vkpt` drew. `load_sky` now resamples the faces into the tracer's cube
  as Q2RTX shows them (a sky whose faces aren't square keeps Quake II's
  layout), and takes a PNG or JPG ahead of the TGA, as Q2RTX's
  `r_texture_formats` "pjt" does (the pack's `space1` is PNG). A
  deliberate change in what `vkpt` shows, towards Q2RTX's; GL3 is as
  before. Checked on boss2 with `physical_sky 0`: 43.4/42.1 and
  31.8/32.0 against Q2RTX, where the old layout showed another part of
  the nebula.
- **The physical sky turns with the map's.** Q2RTX's sky matrix turns
  the environment, physical or not, by the map's `skyrotate` about its
  `skyaxis`, and carries the sun's direction with it
  (`vkpt_evaluate_sun_light`). `vkpt` baked its physical sky unturned and
  kept the sun still; now the baked sky takes the sky box's rotation and
  `SunLight.write` turns the sun by the frame's sky angle.
- **The animated sun.** Q2RTX's `sun_animate` moves the manual sun
  (`sun_preset 0`) from `sun_azimuth` and `sun_elevation`: at speed 1 a
  degree of elevation every 3.6 s, coming down the far side past the
  zenith with its azimuth turned half round (`animate_sun`), timed from
  when the cvar last changed. Q2RTX redraws its sky every frame; the
  port's bake takes seconds, so a moving sun re-bakes the sky at each
  whole degree, while its light and disc move every frame. Checked on
  city1 (`sun_animate 20`): the sun rises between shots.
- **The sky lights weighed by the sky's luminance.** Under the physical
  sky, Q2RTX picks a sky light (a sky opening) by its solid angle times
  the sky's mean luminance, held between `pt_min_log_sky_luminance` and
  `pt_max_log_sky_luminance` (2^-10 and 2^-3), where `vkpt` counted it
  as a light of luminance 1, as Q2RTX does for the sky box. The mean is
  taken over the baked sky's texels (`sky_luminance`) and passed with
  the sky (`set_sky(sky_light_mass=)`, `bounce_settings.z` in
  `world.comp`). This moves samples between the sky and the other lights
  without changing what they add up to: city1's views are as before
  (59.9, 66.5, 50.5 against Q2RTX's 54.9, 64.6, 47.0). The cvars are
  Q2RTX's.
- **Temporal anti-aliasing.** Q2RTX's default `flt_taa 2` runs its
  TAAU (`asvgf_taau.comp`) even at the window's size: the camera is
  jittered each frame by a 128-step Halton (2, 3) sequence and the
  denoised image is blended with the previous output. `vkpt` had none
  at full size, so its edges were jagged where Q2RTX's are smooth. It is
  now the denoiser's last pass (variant 20 of `asvgf.comp`, after the
  interleave), as Q2RTX's: in PQ space, the centre held to its
  neighbours' mean (`flt_taa_anti_sparkle`), the history from the
  previous output by a Catmull-Rom filter at the longest motion of the
  3x3 window, clamped to the neighbourhood's spread (`flt_taa_variance`,
  doubled where the fields split), and blended at a tenth (more with
  motion). The motion is the camera's, from each pixel's depth (the sky's
  as a direction): the port has no per-object motion vectors. The
  interleaved image and the TAA's output are two more rows of the
  denoiser's frame (`R_COLOR`, `R_TAA`), which swaps each frame. It runs
  with the denoiser at the screen's size; an upscaled frame keeps
  `rtx_upscale`'s pass. The cvars are Q2RTX's (`flt_taa` 0 turns it off;
  1 and 2 are the same here). (Since "TAAU and FSR 1.0": the output has
  its own buffers in place of the `R_TAA` row, and `flt_taa 1` is Q2RTX's
  TAA without the jitter.) Checked on base1's two views: edges as
  smooth as Q2RTX's, and as jagged as before with `flt_taa 0`; 46.6/45.7
  and 55.2 against Q2RTX's 43.9 and 54.4.
- **The models' tangents.** Q2RTX normal-maps a model in a frame made of
  its vertex tangents (`compute_missing_model_tangents`): each
  triangle's position derivative along the skin's s, made unit, summed
  over each vertex's triangles and made unit again, blended across the
  triangle by its barycentrics, with the bitangent the normal crossed
  with it and turned by the mesh's handedness (the first triangle with a
  skin area: whether normal x tangent points along t). A vertex is a
  position and skin coordinate pair, so a seam splits one. `vkpt` took
  each triangle's own texture axes, so the frame jumped at every edge.
  The records gain a ninth row (eighth in the stock layout), the three
  corners' tangents packed as the normals are and the handedness, which
  `alias_surfaces` fills for a skin with a normal map
  (`vertex_tangents`); `world.comp` reads them where the handedness is
  set, and the world, whose tangents are one per polygon in Q2RTX too,
  keeps the texture axes. The tangents come from the pose being drawn,
  where Q2RTX blends each frame's. Also Q2RTX's softer bumps on glass
  (a fifth of the bump scale). Checked on base1's two views with the gun
  pinned: the blaster's bumps and highlights as Q2RTX's.
- **Traced particles.** Q2RTX doesn't rasterize its particles
  (`transparency.c`, `path_tracer_particle.rahit`): each is a quad facing
  the camera, half `pt_particle_size` (0.5) wide and shrunk by alpha^0.05
  as it fades, in a structure only the effects rays see
  (`AS_FLAG_EFFECTS`). Along each segment of the camera's path (through
  water, glass and monitors, dimmed by the path's throughput) the shader
  blends the particles it passes, nearest first, into a premultiplied
  transparent layer: each faded to its edge by `pt_particle_softness`
  and lit at `pt_particle_brightness` times last frame's adapted
  luminance. The denoiser composites the layer over its output (a
  fifteenth frame row), as Q2RTX's `compositing.comp`; without it the
  sample is dimmed and the particles added to its emission. `effects.py`
  builds the quads and colours on the CPU and keeps one bottom-level
  structure, rebuilt each frame, whose instance is last in the scene; its
  colours take the world buffer's last bytes. The raster pass leaves the
  particles to the tracer while `pt_enable_particles` is on. Q2RTX's
  client also gives each effect a brightness: the client's particles
  carry it as a `ParticleGlow` (impact puffs and blood dim at 0.5;
  explosions, blasters, rocket fire, rail spirals and the BFG's at
  `pt_particle_emissive`, 10), which only `vkpt` reads. Q2RTX's own
  client remade some effects (its impacts are dirt and sparks); the port
  keeps Yamagi's and takes only the brightness. Checked on base1 against
  Q2RTX: a rocket's pale smoke puffs and glowing fire, and the blaster's
  glowing trail.
- **Traced sprites.** The sprites go the particles' way
  (`path_tracer_sprite.rahit`): each frame's quad facing the view, in a
  second effects structure whose instance's custom index tells the shader
  it hit a sprite. Its picture (the frame's, loaded as a sprite and kept
  in the atlas) is sampled at its top mip, its alpha times the entity's
  (applied twice to the colour, as Q2RTX's), its colour's luminance raised
  to 2.2 and brought to 2000 times the adapted luminance.
  `pt_enable_particles` and `pt_enable_sprites` now mean what they do in
  Q2RTX: off, the effect isn't drawn at all; the raster pass draws them
  only when the tracer doesn't run. Stock Quake II's only sprites are the
  BFG's; checked on base1 against Q2RTX: the ball leaving the gun.
- **Traced beams.** The lasers (`RF_BEAM`) go the particles' way too
  (`path_tracer_beam.rint`, `pt_logic_beam`): a third effects structure
  of boxes (procedural geometry, `prepare_box_buffer`), one per beam,
  from its old origin to its origin with radius `pt_beam_width` times
  half its frame (2 for a laser, 8 for a fat one). The shader tests a
  box's candidate itself: a cylinder with round ends, faded away from its
  axis by `pt_beam_softness` and with how much of it the ray crosses, in
  its palette colour made linear and brought to `pt_particle_emissive`,
  times 20 times the adapted luminance and a noise (Q2RTX's blue noise; a
  random number here). `pt_enable_beams` switches them as the others.
  Checked on city3 against Q2RTX (the fat yellow lasers in the cave).
- **Beams as lights.** Q2RTX makes each beam (up to 64, in a stable
  order) a light as well, drawn or not (`vkpt_build_beam_lights`,
  `vkpt_build_cylinder_light`): the three sides of a prism of its radius,
  five units longer at both ends, six triangles appended to the model
  lights, in its palette colour made linear times `pt_beam_lights` (1)
  and 20 and last frame's adapted luminance. `effects.beam_lights` builds
  them; the adapted luminance is on the GPU, so the light row's spare
  float (`LightPoly.adapted`) asks the shader to apply it, to the light's
  sampling weight as well as its colour. Checked on city3 against Q2RTX:
  the lights add the same to the view (1.4 of the mean in Q2RTX, 1.3 in
  the port); the cave is a little darker than Q2RTX's either way.
- **Explosion sprites.** Q2RTX's client draws a rocket's or grenade's
  fireball (not a big one) as one of the media pack's animated sprites
  (`cl_explosion_sprites` 1, `rocket_{0,1,5,6}.sp2`, 60 frames at
  `cl_explosion_frametime` 20 ms, fading along a smoothstep), standing
  upright and facing the view (`sprite_vertical`). The pack is mounted
  only while vkpt runs, so the client registers the sprites only when
  they exist, and only then makes the two cvars: gl1 and gl3 keep
  Yamagi's models and cvar list. The sprite follows the fireball's
  random yaw instead of a random number of its own, so the client's
  random numbers stay those of Yamagi's whatever the renderer. The
  sprites now take their entity's alpha whether or not it is translucent,
  as Q2RTX's. The shared sprite loader grows the image list for all 60
  frames so the animation reaches its final frame. Checked on base1
  against Q2RTX: a rocket's fireball rising off the wall. gl3's timedemo
  is unchanged (115 fps).
- **Explosion lights.** With a path-traced renderer Q2RTX's client
  lights a fireball with a sphere light that follows a curve over its
  life (`CL_AddExplosionLight`, `ex_poly_light`: orange to dark, growing
  then shrinking, rising from 20 to 72 units above it, at intensity 500)
  and gives the other explosions no light. The renderer interface now
  says whether it path traces (`Renderer.path_traced`, Q2RTX's
  `REF_TYPE_VKPT`; only vkpt does), the client asks `vid.path_traced()`,
  and a dynamic light carries its sphere's radius (`DynamicLight.radius`,
  10 unless given, as Q2RTX's `V_AddLight`), which the tracer now reads
  instead of a fixed 10. gl1 and gl3 keep Yamagi's lights. Checked on
  base1 against Q2RTX: the wall's glow around a rocket's fireball.
- **BSP lights without an emissive map.** A LIGHT surface glows only
  from an emissive map (Q2RTX's `get_emissive_factor` times its emissive
  texture); with none, Q2RTX synthesizes one from the texture
  (`bsp_mesh_register_textures`, `MAT_SynthesizeEmissive`) only when no
  material file names the texture, and never for a warped one
  (`pt_enable_surface_lights` 1, `pt_enable_surface_lights_warp` 0, kept
  as constants in `materials.py`). The port used to light such a surface
  with its whole base colour: city3's warped light (`e3u1/metal4_1`,
  value 20000) lit its cave five times brighter than Q2RTX's. Brush model
  lights follow (no emissive map, no light polygon).
- **The glow of the surfaces a path passes.** Q2RTX adds the emission of
  every surface a camera path meets to its transparent layer, the ones it
  goes through as well (`primary_rays.rgen`, `reflect_refract.rgen`), so a
  screen on a translucent face (a SCREEN material there becomes GLASS)
  shows its picture over what is behind it. The shader now adds each
  passed surface's emission, times the path's throughput (a translucent
  face's after its field's share, glass's and water's before their
  Fresnel split); a monitor showing a camera gives none. A transparent
  surface's record keeps its Transparency code where an opaque one keeps
  its radiance, so its radiance moves to the vertex normals' spare float;
  transparent surfaces are still no light polygons. Checked on base3
  against Q2RTX: the console's radar and the side screens' text. Q2RTX's
  side screens still let less of the room through than the port's.
- **Blaster impacts.** Q2RTX's client makes the blaster, green blaster
  and flechette impacts their own explosion type (`ex_blaster`), which
  fades as the others do but, path traced, is lit by its own short curve
  (`ex_blaster_light`: a yellow sphere 15 units off the wall, brightest
  halfway); it also draws the yellow blaster's impact fullbright and
  translucent, as it does the other two. The client now has
  `ExplosionType.BLASTER` and a light curve per type; gl1 and gl3 keep
  Yamagi's solid impact and its fading light. Checked on base1 against
  Q2RTX: the wall's glow around a blaster bolt's impact.
- **Translucent BSP lights.** Q2RTX turns a texture into a light material
  before it meshes the map (`bsp_mesh_register_textures` runs before
  `collect_surfaces`), so a TRANS33 or TRANS66 LIGHT surface whose
  emissive map it synthesizes stays opaque. The port now does the same
  (`with_surface_lights`), and also makes such a texture a light when the
  pack has an emissive map for it but no material, as Q2RTX does. No
  stock map has one: the pack defines every texture its translucent
  lights use.
- **Menu bloom.** When a single-player game is paused under a menu, Q2RTX
  blurs the view behind it (`vkpt_bloom_update`'s menu mode,
  `frame_menu_mode`): the bloom alone at full strength, its sigma growing
  to 0.03 of the height over 150 ms of real time, whether or not bloom is
  on. The refdef now says when that is (`RefDef.menu_mode`: a menu has the
  keys and `paused` is 1), set even while the paused view isn't rebuilt;
  gl1 and gl3 ignore it. Checked on base1 against Q2RTX's options menu:
  the same blur. The menus stay Yamagi's, which dim the whole screen
  (`Draw_FadeScreen`) where Q2PRO's draw a tinted band.
- **Fog volumes.** Q2RTX's local fog (`fog.c`): up to eight boxes of
  uniform fog, or fog graded to nothing at one face, set with the `fog`
  console command (options parsed as Q2PRO's `Cmd_ParseOptions`, `-a here`
  taking the last view's origin, `-p` printing a volume as a command) and
  cleared at each map load, before the map's configs run. `fog.py` keeps
  them and packs them as `vkpt_fog_upload`; the frame carries them after
  the effects' rows, their colours scaled by `pt_fog_brightness` (0.01).
  The shader finds a camera ray's two volumes and blends their fog around
  the traced effects, as `path_tracer_transparency.glsl` does, along the
  whole camera path. Q2RTX picks the two by testing each slot's packed
  density where it means its span, which keeps the first two volumes a
  ray crosses rather than the nearest; kept, as it decides what is seen.
  No stock map or pack config uses fog. Checked on base1 against Q2RTX
  with a uniform volume and a graded one over it: the same haze.
- **The player's own model.** Q2RTX's client hands a path tracer the
  player's model and its linked ones (the weapon, models 3 and 4) with
  `RF_VIEWERMODEL`, upright and 15 units behind the eye (`entities.c`,
  `cl_player_model 3`); the tracer puts them under their own mask
  (`AS_FLAG_VIEWER_MODELS`), which the world's shadow and bounce rays,
  the reflections and the security cameras see and the camera's rays and
  the weapon's own pixels don't. The port's client now does the same when
  `vid.path_traced()` (gl1 and gl3 keep Yamagi's, which leaves the model
  out), the raster pass never draws it, and the tracer traces it under
  `VIEWER_MASK` (0x20). A see-through or shelled player model stays out,
  as the tracer has no see-through models yet. There is no
  `cl_player_model` cvar: its first-person default is the only mode. Seen
  on base3 in a glass screen, below the view as in Q2RTX's, but darker
  and duller; not found why (the comparison runs the port with the stock
  skins, `r_retexturing 0`, where Q2RTX has the pack's).
- **Bounce sampling (checked).** The port's reflected ray already samples
  GGX's visible normals (`visible_normal`, Q2RTX's
  `ImportanceSampleGGX_VNDF`) and weighs it as Q2RTX does (F times
  G1(NoL)). Where Q2RTX chooses each first bounce at random between that
  ray and a diffuse one (`indirect_lighting.rgen`, half and half unless
  the surface is a pure metal), the port traces both: the same mean, with
  less noise for a second ray's cost. Kept.
- **Back faces.** Q2RTX's camera, reflected, refracted and bounce rays
  cull back-facing triangles (`trace_geometry_ray`; only its thick glass
  doesn't); its shadow and effects rays don't. The port's `trace` now
  culls them too. Q2RTX turns every MD2's and MD3's triangles round as it
  loads them (`models.c`), so the port's alias instances take
  anticlockwise for their front instead (`alias_facing`); the left hand's
  weapon, which the port mirrors in its vertices, is turned back, and the
  player's own model and the explosions are seen from both sides, as
  Q2RTX's `AS_FLAG_VIEWER_MODELS` instance and its effects rays. The
  instance flags are written by value: the `vulkan` module's
  `VK_GEOMETRY_INSTANCE_TRIANGLE_FRONT_COUNTERCLOCKWISE_BIT_KHR` is 8
  (`FORCE_NO_OPAQUE`), where the spec's is 2. A ray through a translucent
  brush now leaves it through its far face, as Q2RTX's (base3's glass
  screens are boxes of glass, front and back).
- **Blue noise.** Q2RTX samples with blue noise (`textures.c`'s
  `load_blue_noise`, `get_rng`): 512 layers of 256 by 256 from the
  game's `blue_noise.pkz`, a layer for each random number, the pixel's
  seed starting each frame a layer on (`generate_rng_seed`). The port's
  `sample_random` now does the same where the files are found
  (`blue_noise.py`, read once, appended to the texture atlas; its offset
  in `NOISE_ROW`): a seed holds the pixel and the layer, and each number
  reads its layer and moves to the next. It takes the 8-bit copies of the
  images, four layers to a texel, with each value spread over its step by
  a hash; the beams flicker by the frame's layer, and A-SVGF's a-trous
  passes jitter their taps by two layers, as Q2RTX's. A-SVGF's
  gradient samples replay a pixel's seed as before. Without the files the
  tracer hashes, as it did. The timedemo doesn't slow (vkpt, demo1: 20.2
  and 20.0 fps with it, 19.6 without).
- **Survey (with back faces and blue noise).** The single-player spawn
  views against Q2RTX, mean of 255: bunk1 41.5 against 41.6, ware1 50.3
  against 50.0, jail1 56.1 against 55.2, fact1 49.8 against 47.4, power1
  64.9 against 62.2, lab 19.9 against 19.7, with the same colours. mine1's
  spawns differ between the two (Q2RTX's player lands hurt, elsewhere), so
  it compares nothing.
- **Motion vectors.** Q2RTX reprojects its history by each pixel's
  motion, from each instance's transform in the last frame
  (`transform_prev`, matched by an entity hash of the scene entity's id,
  its model and the mesh). The port's denoiser and TAA projected the
  surface point into the last camera, so a model moving across the
  screen (the view weapon while turning) dragged the history behind it.
  Now the client gives each entity an id, as Q2RTX's `centity_t.id` (a new
  one each time the entity starts afresh; the gun's is 1); the tracer
  keeps each instance's placement by that hash (a brush model's by its
  name; the view weapon's is the affine of `view_weapon_pose`) and writes
  each instance's motion, the affine from this frame's world point to the
  last's (`instance_motion`), after the clusters in `surface_clusters`.
  `world.comp` moves the camera ray's hit back by it and keeps the
  difference in a new frame row (`R_MOTION`), which A-SVGF's
  `previous_raster` and the TAA's `screen_motion` add. A model's
  animation moves its points too, as Q2RTX's (which keeps each vertex's
  last position): when a pose's world vertices change, the tracer writes
  where its triangles' corners were in the last frame (`previous_corners`,
  after the motion rows, up to a million floats), the instance's fourth
  motion row says where, and `world.comp` blends them by the hit's
  barycentrics. A surface seen through glass or in a mirror is taken to
  stay put. Checked on base1 turning with `+right` and `+left`, and
  firing while turning: the weapon stays as sharp as Q2RTX's, mid-recoil
  too. The timedemo doesn't slow (vkpt, demo1: 21.3 fps with the
  instances' motion, 21.2 with the corners).
- **Light-count history.** Q2RTX keeps each frame's light list lengths
  (`light_counts_history`), and a gradient sample, which replays the last
  frame's random numbers, partitions its cluster's list by the length the
  last frame had (`light_lists.h`): a model light coming or going then
  doesn't change which of the others the replay chooses, which would read
  as a change in the lighting and drop the history. The port rebuilds
  the lists when the model lights change; the tracer now keeps the last
  frame's lengths after the offsets in `cluster_offsets` (their start in
  `LIGHT_COUNTS_ROW`), and `sample_polygon_light` partitions a gradient
  sample's list by them, reading no further than the list's end (Q2RTX
  reads on into the next cluster's). Checked on base1 firing the blaster.
- **The sun's disc behind the clouds (decided).** Q2RTX draws the disc
  into its sky and the clouds over it, so the clouds' structure shows
  across the disc. The port draws the disc apart, in a colour already
  dimmed by the clouds' average over the disc (see "The physical sky's
  clouds and mountains"), so it is as bright on average; what's missing
  is the clouds' detail across a disc about a degree wide, which isn't
  worth a pass.
- **The specular lobe in the light choice.** Q2RTX weighs each light's
  chance by its solid angle and the surface's Phong lobe towards the
  light's centre (`spherical_tri_area`, with `RoughnessSquareToSpecPower`,
  mixed in by `phong_weight`, at most 0.9), as one sample serves both its
  diffuse and specular light. The port samples a light for each apart;
  its specular sample now chooses by the lobe (`Lobe`, `specular_lobe`),
  weighed 0.9 so that no light is left out, and its diffuse sample by
  the solid angle alone, as before. The mean doesn't move (base1's spawn
  without the denoiser: 42.8 against 42.7 of 255), and there it shows no
  measurable change in noise: its surfaces are rough, with few lights in
  their highlights. The timedemo doesn't slow (21.0 fps).
- **The god rays' filter.** Q2RTX marches its god rays at half the
  resolution, one pixel of each 2x2 block on a rotated grid
  (`GetRotatedGridOffset`), and `god_rays_filter.comp` spreads them over
  the rest with a 5x5 filter of those blocks within the pixel's field,
  weighed by depth and distance, and adds them to the transparent layer.
  The port marched at every pixel and added the result to the emission
  unfiltered, which left it speckled. With the denoiser it now does as
  Q2RTX's: `world.comp` marches at the grid's pixel (`god_ray_pixel`) and
  keeps the result in a frame row of its own (`R_GOD_RAYS`), and A-SVGF's
  composite adds it through the filter (`filtered_god_rays`) to the
  transparent layer. Without the denoiser every pixel marches, as before.
  Checked in base1's courtyard with `gr_intensity 100`: the haze is as
  smooth as Q2RTX's, and as bright as before (2 to 4 of 255 above Q2RTX's).
  The timedemo doesn't slow (21.0 fps).
- **Shadowing statistics (`pt_light_stats`).** Q2RTX counts, for each
  cluster, light and six orientations of the surface
  (`get_primary_direction`), the shadow rays that reached the light and
  those that didn't, and weighs each light's chance by the last frame's
  share that reached it (at least 0.1); a gradient sample reads the frame
  before, whose choice it replays (`light_lists.h`, `path_tracer_rgen.h`).
  Its buffers hold every cluster and light pair, three times over (power2:
  2048 clusters by 2509 lights, 247 MB each). The port keeps the counts
  per entry of the static light lists instead, the only pairs it reads
  (power2: 305 099 entries, 15 MB each): a device-local buffer of three
  regions, a frame's each, bound at binding 16 in every set
  (`create_query_pipelines`' `fixed`), this frame's region cleared before
  the trace (`dispatch_query`'s `clear`). The static lists' offsets
  follow the light list lengths in `cluster_offsets`, so a cluster's list
  entry finds its static entry (its static lights lead its list; the
  injected model lights, which Q2RTX leaves out too, follow).
  `sample_polygon_light` weighs each light by `light_stats_share` and
  counts its shadow ray (`count_light_ray`). Checked on base1's spawn
  without the denoiser, turning by 0.01 degrees a second so that each
  frame is a single sample: frames are 1.5% nearer the still view's
  converged image (28.3 against 28.7 RMS of 255) with the same mean;
  there most lights reach the surfaces, where Q2RTX aims it at shadowed
  ones. The timedemo, on an idle machine: 20.5 fps with it, 20.8 without
  (the timedemo is held by the CPU: the GPU is busy about 21% of it).
- **TAAU and FSR 1.0.** Below the window's size (`rtx_scale` under
  100) `vkpt` now upscales as Q2RTX does, choosing as its
  `evaluate_taa_settings` and `vkpt_fsr_is_enabled` do
  (`world.choose_scaling`):
  - *TAAU* (`flt_taa 2`, the default, with the denoiser): the TAA pass
    (`asvgf_taau.comp`) runs at the window's size. Each output pixel takes
    the traced pixel nearest its centre, less the jitter, its 3x3
    neighbourhood's moments and longest motion, and blends with its
    history by a Catmull-Rom filter, weighted by the traced sample's
    distance from its centre (`get_sample_weight`). The history is two
    output-sized buffers of PQ half floats (bindings 11 and 12 of the
    denoiser's sets), which replace the `R_TAA` frame row (sixteen rows
    now). Bloom and the tone curve then run at the window's size, as
    Q2RTX's do on the TAA's output.
  - *FSR 1.0* (`flt_fsr_enable`: 0 off, the default; 1 below the
    window's size; 2 always; `flt_fsr_easu`, `flt_fsr_rcas` and
    `flt_fsr_sharpness`, archived, as Q2RTX's `fsr.c`): `fsr.comp` is
    AMD's FP32 EASU and RCAS from `ffx_fsr1.h`, with its approximations,
    on storage buffers, one thread a pixel. It runs last, on the
    tone-mapped (sRGB) image, as FSR asks: the TAA, bloom and tone curve
    stay at the traced size, EASU upscales to the window (into its own
    buffer, binding 11) and RCAS sharpens it into the output. Without
    EASU, RCAS sharpens the TAAU's output, and TAAU is forced whatever
    `flt_taa` says, as Q2RTX's `force_upscaling`.
  - The post chain is reordered for this: the World block has a
    `scaling` pair of rows after the screen blend (the post-processing
    size, the output's, whether a later pass takes the image, RCAS's
    sharpness, whether EASU ran, and the texture LOD scale), which bloom
    and the tone curve read in place of the traced size and the old
    upscaler flag. The upscaler (`upscale.comp`, the preview's
    `rtx_upscale`), EASU and RCAS are the last postprocess passes;
    `dispatch_query` lost its `upscale` argument.
  - Q2RTX's `pt_texture_lod_bias` (0) is in: it scales the camera rays'
    texture footprints by 2 to the bias, and TAAU and FSR add log2 of the
    scale (a mip sharper at 50%), as Q2RTX's `main.c` does, so the
    textures are as sharp as the output's pixels.
  - Q2RTX jitters the camera only in its upscaling mode (`flt_taa 2`, at
    any size); `flt_taa 1` is its TAA without jitter. The port jittered
    for both, and now follows it.
  - `rtx_upscale` is retired from `vkpt` (a flagged change of the cvar
    rule): TAAU and FSR take its job. The preview keeps it. The video
    menu's upscaling toggle became Q2RTX's "AMD FSR 1.0" toggle and
    sharpness slider, after the anti-aliasing entry.
  - Checked on base1's courtyard at `rtx_scale 50` / `viewsize 50`
    against Q2RTX, by the mean horizontal gradient of the frame (its
    sharpness): TAAU 3.03 against 3.10, FSR 3.91 against 3.96, TAAU with
    RCAS 4.53 against 4.89; before the LOD bias the port's TAAU was
    visibly softer. The timedemo (native size, idle machine): 20.7 fps,
    as before.
- **Win32 presentation.** The Vulkan instance enables `VK_KHR_win32_surface`
  and creates its surface on pyglet's client-area window. The Windows
  Vulkan window skips WGL pixel format setup so Vulkan can own the drawable.
  Startup and surface recreation use the same platform selection. On an
  RTX 3090, the menu presented in windowed, desktop fullscreen and
  exclusive fullscreen modes. The renderer captured screenshots after
  `vid_restart` and after minimizing and restoring the exclusive window.
  An injected Vulkan surface failure fell back to GL3 and drew a frame.
  With the RTX media pack, `base1` rendered at 1920×1080 in exclusive
  fullscreen. The driver's cold world shader compile outlasted the
  default connection timeouts. The Windows launch example in the README
  raises both for the local game. With those settings, `demo1.dm2` completed
  689 frames at 13.1 fps at 640×480 with vsync off.
  The focused fullscreen window hides the cursor over its client area even
  when mouse capture is off. Win32's cursor message and pyglet's visibility
  updates both apply this rule.
- **Caustics, texture filtering and lava.**
  - *Caustics* (`pt_caustics`, default 1, archived): Q2RTX's
    `trace_caustic_ray`. A light sample from a surface under water or
    behind glass casts one more ray, at the transparent surfaces only,
    back faces culled. Level water and slime focus the light by their
    wave normal (`clamp((1 - (1 - |n.xz|)^2) * 100, 0, 8)`, fading in
    over the first 50 units below the surface) and add the medium's
    extinction; glass and vertical water tint it by their base colour at
    mip 2, TRANS33 and TRANS66 by their alpha. As in Q2RTX
    (`ENABLE_SHADOW_CAUSTICS` in `direct_lighting.rgen` and
    `reflect_refract.rgen`), only the direct light of the surfaces the
    camera and the reflected or refracted paths see takes it: the polygon
    lights, the sun, the dynamic lights and the direct specular. The
    flag is the second transparent row's `w`; the shared water normal
    is `local_water_normal`. The video menu's "caustics" toggle follows
    "security cameras", as in Q2RTX's menu.
  - *Texture filtering* (`pt_nearest`, default 0, archived): Q2RTX's
    samplers for its wall and skin images, in the software filter
    (`texture_footprint`, every material texture): 0 anisotropic; 1
    "mixed", the nearest texel where the footprint magnifies (level of
    detail at most 0), anisotropic where it minifies; 2 the top mip's
    nearest texel, as Q2RTX's nearest sampler has no mips. Sprites and
    the water normal map stay linear, as Q2RTX's other samplers are. A
    new frame row, `TEXTURE_ROW` (`world.TextureFilter`), carries it.
    The menu's "texture filtering" choice follows "textures".
  - *Lava*: Q2RTX traces lava opaque too, and the port already lit the
    scene with it. What the port lacked was Q2RTX's `perturb_tex_coord`
    and lava's bounces: a SURF_WARP surface's textures now turbulate
    (`lava_uv_warp`, the software renderer's turb table) and a
    SURF_FLOWING one's scroll (half a repeat a second), in the base,
    emissive and normal maps; and a LAVA surface takes no diffuse or
    specular bounce light (`indirect_lighting.rgen`). An opaque surface
    keeps these as `world.SurfaceTraits` in its vertex normals' spare
    float, where a transparent one keeps its radiance. The frame's time
    is written for the preview too.
  - *Fixed along the way*: falling out of the map crashed the port
    (`OverflowError` storing the origin's 1/8 units in an int16). The
    origin and velocity now wrap as C's shorts do
    (`player_movement.as_short`), so the player comes back at the top
    of the world, as in Quake II.
  - Checked against Q2RTX: base1's pool floor (`teleport 608 672 -170 60
    90 0`) brightens and turns green with caustics in both (15.9 to
    17.2 in Q2RTX, 15.8 to 17.2 here); the three filters give the same
    blocky texels on the magnified view weapon in both, with the media
    pack's wall textures minified alike; mine2's lava pool (`noclip`,
    `teleport -1175 -593 -120 40 0 0`) warps alike. The port's lava
    room there is brighter than Q2RTX's (the walls by about a quarter,
    the lava by a tenth), as it was before this change. 1,239 unit
    tests pass. The timedemo, alternating with the previous commit on
    the same (busier) machine: 19.6 and 20.2 fps against 20.0 and 19.9;
    caustics cost about 0.2 fps (20.1 with `pt_caustics 0`).
- **Translucent brush entities and projections.**
  - *Translucent brush entities* (`RF_TRANSLUCENT`): traced as Q2RTX's
    `process_bsp_entity` does. The whole model goes into the transparent
    instances (`AS_FLAG_TRANSPARENT`: no shadow, seen by the camera's,
    reflected and refracted rays), with the entity's alpha (0.70 from the
    client) in the instance's flags (`alias.translucent_flags`,
    `INSTANCE_TRANSLUCENT` and the alpha in 255ths, where Q2RTX keeps a
    half float in `alpha_and_frame`). `pass_transparent` splits the path
    at it as at a TRANS wall, its alpha the surface's (1, 0.33 or 0.66)
    times the entity's, and goes on through the same model's other
    surfaces so its inside doesn't show. Unlike a TRANS wall it doesn't
    distort what is behind (Q2RTX's `MATERIAL_KIND_TRANSP_MODEL`). The
    caustic rays let `1 - alpha` through, as Q2RTX's. The `rtx` preview
    still rasterizes them, at GL3's 0.25.
  - *Projections* (`pt_projection`, default 0, archived): Q2RTX's
    `projection.glsl`, perspective, panini, stereographic, cylindrical,
    equirectangular and Mercator, each keeping the view's vertical field
    of view, as its `main.c` scales them. A projection block, the same
    text in `world.comp` and `asvgf.comp` (a test keeps them equal), maps
    a screen position to a view direction and back; the camera rays, the
    texture footprint and `fwidth_depth` (by the ray's per-pixel steps),
    and every reprojection (the history, the gradient samples, the
    motion vectors, the TAA) go through it, the previous frame's by its
    own camera rows. Perspective keeps the former expressions. The mode
    is the view row's `y` (`VIEW_ROW`, the former `TEXTURE_ROW`), which
    `asvgf.comp` now declares too. As in Q2RTX, a view without a world
    stays perspective; the raster pass draws no 3D things under the
    others, which it couldn't place (all of Q2RTX's are traced). The
    video menu's "projection" choice follows "texture filtering".
  - *Checked against Q2RTX:* with every brush entity made translucent in
    both clients for the test (a temporary change, removed), base1's
    door `*19` (`teleport -1240 1632 0 0 0 0`) shows the corridor behind
    it alike (crop mean 56.4/45.8/28.0 here, 58.8/48.7/30.2 in Q2RTX).
    The five projections at `teleport 62 -51 46 0 35 0` put the lamp
    within 0.1 pixel of Q2RTX's. 1,244 unit tests pass. The timedemo
    is not yet measured: the machine was busy.
- **Traced translucent models, shells and IR goggles.** `vkpt` now traces
  the models it rasterized, as Q2RTX's renderer does, so its raster pass
  has no 3D drawing left but a model whose skin is missing.
  - *Translucent models* (`RF_TRANSLUCENT`: the BFG and plasma balls, the
    spheres, the powerscreen): the pose's alpha
    goes into its instance flags as a brush entity's does, and the
    instance into the transparent mask (no shadow), as Q2RTX's
    `MATERIAL_KIND_TRANSP_MODEL` and `AS_FLAG_TRANSPARENT`.
    `pass_transparent` already split the path at an entity's alpha, with
    no distortion. Explosions keep their own radiance and are not made
    see-through.
  - *Shells*: Q2RTX's client hands the path tracer the shell renderfx on
    the model itself (and on its linked weapon), not as a second 0.30
    alpha entity, and gives the view weapon the player's powerups
    (`shell_effect_hack`); the port's client does the same when
    `vid.path_traced()`. The renderer packs the shell into the instance
    flags' third byte (`alias.shell_bits`; glass parts get none, as
    Q2RTX's), and `world.comp`'s `shell_emission` is Q2RTX's
    `get_emissive_shell`: the shell's colour (half damage and double
    first, then red, green, blue added), a fifth on the view weapon,
    times the adapted luminance times 100, times the base colour. The
    camera's and the side samples' hits dim it by `1 - 0.9 * metallic`;
    the bounce and specular rays add it on the base colour, as
    `indirect_lighting.rgen` does.
  - *IR goggles* (`RDF_IRGOGGLES`, the Rogue pack's): a warm model
    (`RF_IR_VISIBLE`) gets a red shell whatever its own, and the tone
    pass tints the picture red at 0.8, keeping each pixel's luminance
    (Q2RTX's `fs_colorize`, `ToneCurve.ir_goggles`, the tone row's
    `w`). Without the tone curve (`tm_enable 0`) there is no tint yet.
  - *The raster's leftovers*: no null-model marker (Q2RTX draws none),
    and no depth fill when there is nothing to draw over the trace.
  - The `rtx` preview is unchanged: it still rasterizes translucent and
    shelled models with GL3's second shell entity.
  - *Checked:* unit tests for the client's shell entities (both ways),
    the pose selection, the instance flags and masks, the shell bits
    against the shader, the tone row and the null model. 1,250 unit
    tests pass. Compared with Q2RTX on base1 (2026-12-11): the quad
    shell on the view weapon matches. The BFG differed in two ways, now
    fixed and matching:
    - *Its light:* when path traced, Q2RTX's client lights the BFG with a
      sphere of radius 20 in a yellow-green ("nvgreen", 0.27, 0.58, 0.05),
      at 100 for the flying ball rather than Yamagi's 200
      (`entities.BFG_SPHERE_LIGHT`). The port lit it pure green, so the room
      at the impact was a dimmer green where Q2RTX's is yellow-green.
    - *Its sprite:* Q2RTX loads sprite frames as UNORM images, not sRGB
      (`IF_NONE` in models.c), so the traced sprites read their bytes
      without decoding. The port decoded them, making the ball a saturated
      green where Q2RTX's is pale. This applies to every traced sprite,
      the explosions' too.
- **Timedemo profiling and speed-ups.** All four renderers profiled on
  `demo1.dm2` and `demo2.dm2` (`+timedemo 1`, `r_vsync 0`).
  - *Frame path:*
    - `alias_surfaces` packs normals and tangents per vertex and gathers
      them to corners afterwards (bit-identical output; 607 to 403 µs a
      model with a normal map).
    - `q2data.bsp.point_leaves`/`point_clusters` find many points' leaves
      at once, and the model light clusters are found in one batch. The
      single and batch lookups share one arithmetic, so they agree. Against
      the old lookup, 0 to 2 triangles a map change leaf: points exactly
      on a plane.
    - The light lists test a light against all its PVS clusters at once
      (map load: 1.9 s to 0.05 s).
    - The client's particles go to the scene in one batch
      (`Scene.add_particles`; 1.4 to 0.3 ms for 560).
    - `vkpt`'s trace no longer blocks. `ComputeDevice.commands(wait=False)`
      leaves the work pending until `device.finish()`, which everything that
      writes or frees what a trace reads calls first: the next trace, a
      skin upload, `set_sky`, `resize`, `read_output`, `Texture.close` and
      closing the level. The frame's drawing waits only on the last frame's
      fence, so the trace runs on the GPU while the CPU builds the raster,
      the 2D drawing and the next frame, as in Q2RTX. The barrier before
      the copy also covers the depth fill's read of the history. The `rtx`
      preview stays synchronous, because it reads the trace back each frame.
  - *Load (counted in the timedemo, as it falls in the first frames):*
    - the physical sky's terrain shadow marches only the points still
      below the highest ground and unshadowed (identical, about 6×);
    - the alias atlas grows by a GPU copy, not a host read of mapped
      memory.
  - *Measured (fps, demo1/demo2, machine idle):*

    | | before | after round 1 | async trace |
    |---|---|---|---|
    | gl1 | 80.9/75.8 | 84.7/82.9 | |
    | gl3 | 114.2/97.5 | 124.7/108.8 | |
    | rtx | 38.8/35.1 | 41.1/43.2 | |
    | vkpt | 20.4/17.6 | 23.6/21.2 | 28.6/26.4 |

    A later batch, run while Steam was open, gave gl1 83.4/83.1, gl3
    125.9/109.7, rtx 33.5/32.9 and vkpt 23.9/22.5. With both load changes
    reverted, `vkpt` scored the same there (22.0), so that drop was the
    machine, not the code.
  - *Left, by size:*
    - `vkpt` is now CPU-bound (about 34 ms a frame in `render_frame`):
      `alias_surfaces` about 8 ms, `_alias_shadows` and `_effects` 3 ms
      each, and the first-use skin loads and the sky bake (about 4 s, once).
      The first is gone: the models are animated on the GPU (below).
    - `rtx`: the per-frame wait (about 12 ms) and the readback for GL
      (5 ms).
    - GL1/GL3: the BSP walk (`_recursive_world_node`, `box_on_plane_side`,
      about 2 ms a frame) and `cull_alias_model`; GL1's PyOpenGL call
      overhead.
    - Map load: `block_alloc.alloc` and the MD4 checksum.
- **Models animated on the GPU.** As Q2RTX's `instance_geometry.comp`,
  a compute pass (`alias_animate.comp`) blends the models' poses, where
  `alias_surfaces` used to on the CPU.
  - *At load:* each mesh's frames go to the GPU once
    (`alias.load_mesh_buffer`):
    - its points, and its vertex normals (none for flat ones);
    - its tangents, made per frame as Q2RTX's
      `compute_missing_model_tangents`, with one handedness a mesh;
    - its indices, corner vertices and skin coordinates.
  - *Each frame:* the CPU writes one 384-byte record a pose with work
    (`animation_record`): the frames and blend (GL3's `frame_lerp`), the
    view weapon's placement and the skin's rows. The pass then writes, by
    buffer address:
    - the vertices of a new or refitted acceleration structure, before
      the builds;
    - the surface records. These are written again only when a model's
      pose, skin or radiance changes, or its records move;
    - for the motion vectors, where its corners were in the last frame,
      from the last frame's blend and placement. These are written only
      when the blend changed: the instance's motion covers the rest.

    `alias_surfaces`, `pose_points`, `pose_normals` and `pose_tangents`
    stay as the shader's CPU reference. On real MD2s and MD3s (still,
    lerped and weapon poses), the GPU agrees with them:
    - vertices and corners to float rounding;
    - normals within 0.04° (the octahedral packing);
    - tangents within 0.005°.
  - *Changed on purpose, to match Q2RTX:*
    - a lerped pose's tangents are its two frames' tangents blended, not
      made again from the blended pose (up to about 5° apart; still
      poses are unchanged);
    - the handedness is the mesh's (its first deciding triangle), not the
      pose's. The left hand's mirrored weapon keeps its mesh's;
    - an MD2's normals are flat when frame 0's are all the same;
    - a model is lit from its origin's cluster (Q2RTX's
      `fill_model_instance`), not its bounds' centre;
    - the view weapon's tangents turn with its placement;
    - a triangle whose sides are within a sine of 1e-5 of a line counts
      as collapsed (`COLLAPSED_SINE`). The GPU's rounding leaves exactly
      collinear corners a sliver of area.
  - *Measured:* `vkpt`, fps, demo1/demo2, two rounds with the trees
    interleaved, machine idle:
    - before: 31.5/29.1 and 32.0/29.4;
    - after: 41.5/37.1 and 41.5/37.1.

    One more demo2 run counted 819 frames, not 618, at 43.2 fps. This is
    a known timedemo pacing flake, so it is left out.
- **Light sampling as Q2RTX's.** The spherical-triangle light mass, the
  Arvo sampling, the eight-light partitions of a list, the shadowing
  statistics and the sky lights' `pdfw` MIS were in already. What
  differed was the structure around them. `world.comp`'s
  `direct_illumination` is now Q2RTX's `get_direct_illumination`
  (`light_lists.h`, `path_tracer_rgen.h`):
  - *One sample for each shading event.* It takes a candidate from the
    polygon lights (`sample_polygon_light`) and one from the dynamic
    lights (`sample_dynamic_light`), with the same random numbers. It
    chooses between them by luminance, weighed by the specular lobe
    towards each, and traces one shadow ray. The diffuse light and the
    highlight both come from that sample. Only a chosen polygon light
    counts in the shadowing statistics, as in Q2RTX.
  - *The lobe* is weighed by the material's `phong_weight` (its share of
    specular reflection, at most 0.9). It was a fixed 0.9 on a separate
    specular sample, and none on the diffuse one.
  - *Primary hits:* one light sample a pixel, as `direct_lighting.rgen`
    (it was 4, or 2 on gradient pixels). The sun is sampled once too. The
    diffuse bounce rays keep their count.
  - *Bounce and reflection hits:* the same function, with no specular,
    and the dynamic lights capped at 0.02 sr (`indirect_lighting.rgen`).

  *Changed on purpose, to match Q2RTX:*
  - *Dynamic lights:* one, chosen at random, at a random point on its
    near hemisphere (`compute_dynlight_sphere`). This replaces every
    light at 5 fixed points with 5 shadow rays. The fade-out between 6
    and 12 radii is gone: Q2RTX cuts no light off.
  - *Their highlights:* they come from the shared sample's GGX, weighed
    by `direct_specular_weight`, like the polygon lights'. A smooth
    surface (below `pt_direct_roughness_threshold`) shows none, as in
    Q2RTX, whose reflected rays don't see dynamic lights. The port drew a
    highlight for every light, on every surface, from the light's centre.
  - *Noise:* more before the denoiser, as in Q2RTX, from one sample a
    pixel and the random dynamic light.

  *Checked on base1:*
  - Against the old shader, the views' mean brightness is unchanged:
    42.7 to 42.9, 58.2 to 58.5 and 15.6 to 15.8 of 255. Q2RTX's: 40.8,
    56.5 and 14.4.
  - With quad damage (a steady blue dynamic light on the player), the
    old and new shots agree within about one level.
  - *Timedemo* (`vkpt`, fps, demo1/demo2, two interleaved rounds against
    a tree that differs only in the shader): before 41.4/36.9 and
    41.5/37.1, after 44.8/39.3 and 43.5/38.1.
- **Gradient samples replay the previous surface.** base1's crate grills
  (at `599 -202 -145`, angles `1 45 0`) shimmered in multi-pixel blobs,
  where Q2RTX's barely do. The cause was in the A-SVGF gradient samples.
  `shade_gradient_sample` traces again toward the point the previous frame
  saw, and the grill's fine normal map gave that hit a slightly different
  normal and Toksvig roughness. The replayed highlight then differed from
  the previous one, so the specular gradient was false
  (`flt_show_gradients 1` showed the grills blue). `flt_antilag_spec`
  then cut the specular history short.
  - Q2RTX's `asvgf_gradient_reproject.comp` copies the previous G-buffer
    into the gradient pixel. The port now does the same for the point,
    the shading normal (`R_NORMAL`) and the roughness (`R_SPEC`'s w).
  - Base colour and metalness are still sampled again. Reusing the stored
    reflectivity (the history's packed f0) darkened the grills' highlights
    by about 40%; why is not yet known.
  - *Checked* (bursts of six shots, single player, `r_retexturing 1`;
    pixels in the grill area whose luminance swings by more than 40
    levels): before 123 and 124, after 75 and 49, Q2RTX 35. The grills'
    brightness is unchanged (left 14.1 to 14.6, right 11.9 to 13.1).
    With `flt_show_gradients 1` the grills' false gradients are gone.
  - *Timedemo* (`vkpt`, fps, demo1/demo2, two interleaved rounds against
    HEAD): before 38.0/32.7 and 43.9/32.9, after 36.1/39.6 and 41.3/34.6.
    The runs were noisy (HEAD's demo1 varied by 6 fps), and they show no
    consistent change. The change adds three reads to each gradient
    sample.
  - Still open: the port's left grill shows dimmer, softer highlights
    than Q2RTX's (mean 14 against 27). This was so before the change.
- **Q2RTX's switches for taking the lighting apart.** `world.py`'s
  `LightingSwitches`, two frame rows after the view row, carry Q2RTX's
  `pt_direct_polygon_lights`, `pt_direct_dyn_lights`, `pt_direct_sun_light`,
  `pt_indirect_polygon_lights`, `pt_indirect_dyn_lights`,
  `pt_roughness_override`, `pt_metallic_override` and `pt_bump_scale`.
  Their defaults and flags are Q2RTX's (no archive flag). They act as in
  `direct_lighting.rgen`, `indirect_lighting.rgen` and `get_material`:
  - the polygon lights are sampled above 0, dropped at 0, and below 0 the
    bounce and reflected rays see them as bright surfaces instead;
  - the overrides replace the roughness after Toksvig's, and the
    metalness, whether or not the material has a normal map;
  - `pt_bump_scale` scales every normal map's bumps.

  The Q2RTX build already has all eight.
  - *A fixed exposure:* Q2RTX's `tm_min_luminance` and `tm_max_luminance`
    (defaults 0.0002 and 1, the clamp the port's meter had) are in the
    port too. `ToneCurve` writes them, in stops, to a new row
    (`LUMINANCE_ROW`, the shaders' `tone_limits`) after the blend rows.
    `tone_curve.comp` holds the metered luminance between them, as
    `tone_mapping_curve.comp` does. Set equal, they fix the exposure in
    both engines. At the grill view with both at 0.01 (denoised), the
    whole view is 20.4 in Q2RTX and 20.5 in the port, and the crate 29.5
    and 29.6. The left grill is 11.7 and 6.4.
  - *First use, base1's crate grills* (`flt_enable 0`; brightness of the
    left grill and of the whole view, out of 255):

    | Setting | Q2RTX left / whole | Port left / whole |
    |---|---|---|
    | defaults | 19.9 / 32.8 | 7.5 / 33.8 |
    | `pt_bump_scale 0` | 36.6 / 33.0 | 8.2 / 34.3 |
    | `pt_roughness_override 0.3`, `pt_metallic_override 1` | 32.6 / 23.1 | 5.8 / 11.9 |
    | `pt_direct_polygon_lights 0` | 9.0 / 7.6 | 3.2 / 7.2 |
    | `pt_direct_polygon_lights -1` | 10.9 / 11.1 | 7.0 / 24.2 |

    Without the polygon lights the two views match, so the polygon
    lights' highlight on metal is where the port falls short. The code
    that makes it matches Q2RTX's: the light's choice and weight, GGX,
    Fresnel, Smith's G, `phong_weight` and the compositing. The cause is
    not yet found. A second lead: with `-1`, the port's bounce rays see
    the lights much brighter than Q2RTX's do.
- **The denoiser's history follows Q2RTX's motion vectors.** Shiny metal
  smeared and glowed under the denoiser. Example: the band of ribbed metal
  at the top left of base1's single-player start, a bright smear where
  Q2RTX shows a highlight on each rib. The cause was `asvgf.comp`'s
  `previous_raster`:
  - It reprojected each jittered sample to where the previous frame's
    jittered sample lay. Q2RTX's motion vectors leave the camera's jitter
    out, so in a still view a pixel takes its history from the same
    pixel.
  - The port's history therefore moved by the difference between the two
    jitters, up to a pixel each frame. The bilinear taps mixed in the
    neighbours' specular, divided by their own reflectivity, and a
    highlight on a dark texel spread over its brighter neighbours.
  - Now the raster subtracts the current frame's jitter, as Q2RTX's
    motion does. This applies to the gradient samples' choice, the LF
    gradient and the temporal filter alike.

  *Checked* (base1, `tm_min_luminance` = `tm_max_luminance` = 0.01, out of
  255):

  | View | Q2RTX | Port before | Port after |
  |---|---|---|---|
  | start, studded wall, metal 1, roughness 0.1 | 14.2 | 75.4 | 22.6 |
  | start, metal band, same | 27.4 | 86.6 | 46.6 |
  | start, metal band, defaults | 74.0 | 112.4 | 92.5 |

  The band's smear is gone: its ribs show as Q2RTX's do.
  - *Denoiser follow-up:* later tests with `flt_taa 0` isolated a linear
    specular history bias on the crate grills. See “A-SVGF material
    replay and temporal tap placement” for the fix and new measurements.
  - *Still open, the grills' shading:* without the denoiser, the port's
    left grill is 2.5 against Q2RTX's 7.8, though the crate around it
    matches (17.1 and 20.1). The polygon lights' highlight on the grill's
    metal is weaker in the port.
  - *Also open:* at the start, the whole view is about 20% brighter in the
    port, even with metal 0 (41.7 against 33.8), and not at the grill.
- **Closer to Q2RTX's light, measured unmapped.** The port now has
  Q2RTX's `tm_enable`. At 0 the picture is Q2RTX's HDR image as Q2RTX
  shows it then: the light times `STORAGE_SCALE_HDR` (128), clipped and
  sRGB-encoded. With `bloom_enable 0` that gives the two renderers' light
  in linear terms, which the tone-mapped screenshots hid. Comparisons
  must also wait about 20 seconds after a cvar change: the history of a
  change the gradients don't see fades by 1% a frame, and the port runs
  fewer frames a second than Q2RTX.
  Deliberate changes in behaviour, each following Q2RTX:
  - *Specular storage.* Q2RTX keeps the noisy direct diffuse (HF) and
    specular light in shared-exponent images (`packRGBE`, scaled by 32),
    so a channel saturates near 128, and its specular is clamped
    (`clamp_output`) after dividing by the base reflectivity. Before,
    the direct pass and the reflected ray were clamped apart. `world.comp`
    now does the same round trip (`stored_rgbe`), so sharp highlights
    reach the denoiser as clipped as Q2RTX's.
  - *Reflectivity.* Q2RTX's `get_reflectivity`:
    - the albedo is the base colour times 0.96 times (1 - metallic);
    - a dielectric's base reflectivity is 0.04;
    - the material's specular factor scales the Fresnel term
      (`schlick_fresnel`), not the reflectivity;
    - each light's diffuse share is what that light's Fresnel term
      leaves (1 - F), and so is each diffuse bounce ray's;
    - one point on the sun gives both its diffuse light and its
      highlight.
    The port used to dim the whole albedo by Schlick's term at the view
    angle.
  - *Diffuse bounces and the sky.* Q2RTX's diffuse bounce ray that hits a
    sky light (a sky triangle the direct pass samples) adds nothing.
    The port added the sky to every bounce that left the map, so its
    bounce light was about 3.5 times Q2RTX's at base1's start. Now
    `bounce_lighting` asks `sky_light_crossing`, as the reflected ray
    already did.
  - *The sun's colour.* Q2RTX doesn't take the transmittance times the
    sun's colour. `physical_sky.comp` (and `physical_sky_space.comp`)
    add up, over the texels of its 1024 cube that the soft-edged disc
    reaches, the sky's radiance and the disc's, times an estimate of the
    texel's solid angle, 1 / hres^2 / sqrt((1 + x^2) (1 + y^2)). That
    estimate is up to 2.6 times too large towards a face's corner.
    `sky.sun_disc_texels` lists those texels, and `Atmosphere.sun_light`
    and `bake_space` add them up as Q2RTX does, with the clouds and the
    planet over them, and the terrain's texels left out. The default
    Stroggos sky's morning sun is now 1.3 times brighter.

  *Checked* at base1's start, linear (`tm_enable 0`, `bloom_enable 0`,
  out of 1000):

  | Light | Q2RTX | Port before | Port after | With the sun clip below |
  |---|---|---|---|---|
  | all, whole view | 168.4 | 229.5 | 182.8 | 171.7 |
  | all, floor | 147.7 | 248.7 | 153.0 | 151.0 |
  | bounces only (direct lights off), whole view | 30.9 | 111.5 | 36.6 | 29.9 |
  | direct only, whole view | 145.8 | 153.5 | 160.7 | 151.1 |
  | the sun alone, the wall | 253.2 | | | 261.2 |

  With fixed exposure 0.01 and metal 1, roughness 0.1, the studded wall
  is now 19.0 (Q2RTX 14.3, 22.6 before).
  - *The sky near the sun.* What the polygon lights gave the wall too
    much was sky light. Q2RTX's light polygons, their colours (the
    emissive factors included) and the per-cluster lists all match the
    port's: dumped from both for base1, the lights' power agrees to
    0.1% and every cluster's list to 1%. With the sky dimmed out
    (`physical_sky_brightness -10`) the wall matched (7.6 against 7.4);
    with it, the port's was twice Q2RTX's and redder. The sky the camera
    sees matched to 0.1%. Q2RTX's `env_map(direction, remove_sun)`, used
    by the sky lights' samples and by the bounce and specular rays that
    leave the map (not by the camera or mirrors), holds the physical sky
    under (1 - cos) * 200 of the angle to the sun, before `pt_env_scale`:
    that takes out the disc and dims the glow within about 5 degrees of
    it, which a low sun throws onto upright walls. `world.comp`'s
    `sky_without_sun` does the same (`set_sky`'s `sun_clip`, 200 times
    the environment scale, as the port bakes its cube already scaled).
    The polygon lights' sky light on the wall is now 65.5 (Q2RTX 62.6,
    121.2 before), and its colour matches. With the default settings and
    fixed exposure 0.01 (sRGB screenshot means): the whole view 33.3
    (Q2RTX 32.5), the wall 49.5 (49.4; 58.0 before), the metal band
    80.0 (74.0; 88.7 before); the crate grills 20.2 (20.3).
  - *`bloom_enable`.* The port's bloom switch was its own archived
    `rtx_bloom`; it is now Q2RTX's `bloom_enable` (not archived, as
    Q2RTX's, and the video menu's bloom toggle sets it, as
    `q2rtx.menu`'s). The port's measurements above ran with its bloom on
    (`bloom_enable` was an unknown command), which spreads a little light
    around bright lights but keeps the means.
  - *Normal maps.* Two of the port's differences made smooth metal
    glint too much. Q2RTX normalizes each material normal map as it
    uploads it (`normalize_normal_map.comp`, before the mipmaps), and
    `world.py`'s `normalized_normal_map` now does too. And the camera's
    hit took its normal map at `trace`'s isotropic ray-cone footprint,
    with no `pt_texture_lod_bias`, while Q2RTX's `get_material` samples it
    with the camera's anisotropic gradients, as the base colour.
    `world.comp` now maps the camera hit's normal again once
    `camera_footprint` is set. With all surfaces metal at roughness 0.1
    and the sun alone, the studded start wall went from 52.2 to 38.9
    (Q2RTX 24.6, linear). The rest is still open (see the audit below).
  - *Still open:* metal. The metal band's bounce light is 1.4 times
    Q2RTX's (94.6 against 67.9, linear) and its sunlight 1.07 times;
    smooth metal (metal 1, roughness 0.1) is 1.36 times Q2RTX's (the wall
    19.5 against 14.3), and the grill's left highlight is half Q2RTX's
    (5.2 against 11.7). These measurements predate the port's switch to
    Q2RTX's single-ray lobe selection.
- **Audit items, 2026-12-16.** Closed from the audit below:
  - *Surface lights.* Q2RTX's `pt_enable_surface_lights` (0 off, 1 the
    custom materials only, 2 all), `pt_enable_surface_lights_warp`,
    `pt_surface_lights_fake_emissive_algo` (0 the diffuse texture itself,
    1 the threshold synthesis, other values none),
    `pt_surface_lights_threshold` and `pt_bsp_radiance_scale` are
    registered by `vkpt` (`materials.SurfaceLights`). Q2RTX reloads its
    resources when one changes; the port applies them at the next map
    load. **Behaviour change:** a BSP light's radiance is its value times
    `pt_bsp_radiance_scale` with no clip at 32, as `compute_emissive`
    (base1 has no light that bright), and a material's own
    `emissive_threshold` is taken only where its `.mat` sets one.
  - *Sun below the horizon.* `SunLight` writes the sun's direction even
    when it has set, so the sky light's sun clip (`env_map`'s
    `remove_sun`) still knows where it is.
  - *Static environment.* With `physical_sky 0` the sky box is Q2RTX's
    `ENVIRONMENT_STATIC`: mixed toward its average by
    `pt_envmap_desaturate` (0.1), scaled by `pt_envmap_brightness` (0.5)
    and `pt_env_scale`, and its sky lights weigh by the sky box's average
    colour, as `prepare_sky_matrix`.
  - *Tone mapping.* **Behaviour change:** `rtx_tone_curve`,
    `rtx_exposure` and `rtx_auto_exposure` are retired. The tone curve
    always runs, Q2RTX's `tm_enable` switches it, and the path tracer
    menu loses its tone mapping, auto exposure and exposure rows, which
    Q2RTX's menu doesn't have. An old config's `set` lines for them only
    make unused cvars.
  - *Denoiser cvars.* `flt_grad_weapon` (0.25) and `flt_scale_overlay` (1)
    are in.
  - *Denoiser off.* **Behaviour change:** `flt_enable 0` no longer
    switches `vkpt` to the preview's resolve, which gathered a still view's
    frames into a clean image. As Q2RTX's, the denoiser's passes give way
    to `compositing.comp` (asvgf.comp's `COMPOSITE`): the fields as traced,
    the bounce light kept as a colour from cosine samples about the shading
    normal, no gradient samples, the fields swapped each frame
    (`pt_swap_checkerboard`, as the depth fill already allowed), the fake
    specular off, and no TAA or TAAU (Q2RTX's `evaluate_taa_settings`
    leaves `AA_MODE_OFF`), so the view is traced at the render scale and
    shown as it is. On base1, with the TAA, the unfiltered view was about
    12% darker than the filtered one, which Q2RTX's comment on the fake
    specular expects. A filtered frame after an unfiltered one starts its
    filter's history afresh, as `temporal_frame_valid`.
  - *Photo mode.* Paused by the `pause` command (Q2RTX's `cl_paused 2`;
    the client's `RefImport.paused_by_command`, which leaves out the menus
    and the console, which pause a single player game too), with
    `pt_accumulation_rendering` (1, archived), `vkpt` takes Q2RTX's
    reference mode (`photo_mode.py`): unfiltered and without the TAA, two
    bounces, at least four reflections (`pt_reflect_refract`, at most 10),
    `pt_texture_lod_bias` of -log2(sqrt(frames)), and the specular
    anti-flicker, sun bounce range and NDF trim off. After five frames to
    settle it averages `pt_accumulation_rendering_framenum` (500, at least
    128) frames, then keeps a running average at that weight: asvgf.comp's
    interleave mixes each frame into a float accumulator (Q2RTX's
    `IMG_HQ_COLOR_INTERLEAVED`) in the filter's free scratch row, each
    from a new Halton subpixel offset. A change of view, size or sun
    starts again (`vkpt_reset_accumulation`). With
    `pt_accumulation_rendering 1` the renderer draws Q2RTX's "Photo mode:
    accumulating samples... N%" line above the view, fading 50 frames
    after it is done, with the focal distance and aperture when `pt_dof`
    is on.
  - *Depth of field.* Q2RTX's `pt_dof` (1, archived: 1 in the photo
    mode, 2 without the denoiser, 3 always, never with another
    `pt_projection`), `pt_aperture` (2), `pt_aperture_type` (0, a disk;
    3 or more a polygon, rounded), `pt_aperture_angle` (0) and `pt_focus`
    (200): world.comp's `aperture_ray` starts each camera ray at a point
    of the aperture, through its pixel's point on the focal plane, as
    `get_primary_ray` (`DOF_ROW`, after the lighting switches). Gradient
    samples keep the pinhole. A change of the lens restarts the photo
    mode's average. Not yet seen in a game run.
    On base1 the averaged view keeps the sharpest
    textures' detail; its noise falls as an average of independent frames
    (a weight of 0.01 left twice the grain of 1/500).
  - *The photo mode's HUD and menu.* As Q2RTX's, the renderer sets the
    HUD's opacity while it draws the view (`RefImport.set_hud_alpha`,
    `SCR_SetHudAlpha`): with `pt_accumulation_rendering` 1 it fades with
    the progress line, over 50 frames once the frames are averaged; with 2
    it is 0 at once. The client draws its HUD, from the crosshair to the
    pause plaque, at that opacity through the renderer's optional
    `set_alpha_scale` (`R_SetAlphaScale`, vkpt's only), and the console
    and menus opaque. The path tracer settings open Q2RTX's "photo mode
    settings" page (Q2RTX's options menu has it; here it stays with the
    renderer it belongs to): enable photo mode (no, yes, "yes, hide GUI
    immediately"), the activation key (a binding of `pause`, set as in the
    key bindings menu), show pause plaque (`scr_showpause`), the frames to
    accumulate (100 to 8000), depth of field, the aperture's shape and its
    rotation. Without its free camera. Seen in a game run: the HUD shows
    while the frames gather and fades after. The view weapon dissolves
    with `pt_dof` on, as it must in Q2RTX: its aperture offsets every
    camera ray, and the weapon, shrunk to a quarter (`cl_gunscale`), is a
    few units from the eye, out of focus by far.
  - *Render scale and dynamic resolution.* **Behaviour change:** under
    `vkpt`, `viewsize` is Q2RTX's render scale (25 to 200 percent of the
    window, clamped as Q2RTX's, printing "Resolution scale: N%") and the
    view fills the screen; `vkpt` no longer registers `rtx_scale`, whose
    job it was (an archived value stays in the config, unused). Under the
    other renderers `viewsize` shrinks the view as Yamagi's. `sizeup` and
    `sizedown` take Q2RTX's steps under `vkpt` (5 below 100, 10 above).
    Above 100 the trace is larger than the window and drawn down to it.
    The dynamic resolution (`resolution.py`, Q2RTX's `drs_process`):
    `drs_enable` (0, archived), `drs_target` (60 frames a second, 30 to
    240, archived), `drs_minscale` (50, 25 to 100), `drs_maxscale` (100,
    50 to 200), `drs_gain` (20), `drs_adjust_up` (0.92),
    `drs_adjust_down` (0.98) and `drs_last_scale` (archived, the scale at
    the renderer's shutdown, to start near it). Every five frames that
    drew the world it averages the middle three GPU times (the trace's
    work, timed with a pair of Vulkan timestamps, in place of Q2RTX's
    profiler frame time) and raises the scale by 1 to 10 under 92% of the
    target, or lowers it by 10 over 98% (Q2RTX's `Q_clipf(f, -1, -10)`
    has its bounds swapped; its SSE build, Linux's, always gives -10).
    The photo mode renders at `viewsize` but at least 100, or at DRS's
    largest scale. The path tracer settings open Q2RTX's "resolution
    scaling options" page. Seen in a game run: at a 240 fps target the
    scale saws between 84 and 96 at 3.4 to 4.4 ms, and at 30 climbs to 100.
  - *Thick glass.* Q2RTX's `pt_thick_glass` (0; 1 without the denoiser,
    the photo mode's or `flt_enable 0`'s; 2 always; `reflect_refract.rgen`):
    world.comp's `thick_glass` refracts into the glass by its normal map
    (index 1.52), tinted by its colour on the way in, and out where the ray
    leaves through a back face, which that one trace doesn't cull
    (`cull_back_faces`); inside (`MEDIUM_GLASS`, which dims nothing) the
    Fresnel term blends into total internal reflection. The first
    transparent surface splits the fields as thin glass does; later ones,
    with the denoiser, follow the likelier path (refraction below a Fresnel
    weight of 0.75), and without it choose at random, weighted. Through
    base1's 8-unit windows at 45° the room behind moves about 10 pixels.
    The menu has Q2RTX's "thick glass refraction" row, and its
    "reflection/refraction depth" choices (off, 1, 2, 4, 8): the bounces
    now go to 10, as Q2RTX's main.c keeps them, where the port kept them
    to 2 (the photo mode's 4 were cut to 2).
  - *Materials without the media pack.* **Fixed:** when `rtx_media` names
    a pack that can't be read (the 0-byte `q2rtx_media.pkz` of
    2026-12-12), the world now takes the materials the game data mounts
    (DataRTX's `materials/baseq2.mat`, as Q2RTX reads them) instead of
    none: glass, chrome, screens and the rest were all plain walls in
    every run since. Views compared since then without the pack (the
    photo mode, the red cast at base1's start) need looking at again.
    Without the pack (`q2rtx_media.pkz` has been 0 bytes since
    2026-12-12, and no other copy is on the machine), the mounted
    materials name `overrides/*_light.tga` emissive maps that don't
    exist, so no world texture is a light at all, in the port as in
    Q2RTX: the dark, red base1 of those runs. The light measurements need
    the pack back.
  - *Debug views.* `bloom_debug` (0; 1, 2 or 3 show the bloom's
    quarter-size image after the downscale, the horizontal blur or the
    vertical blur, stretched over the view and tone mapped, with the bloom
    not blended in; only while the bloom runs) and `tm_debug` (0; 1 the
    histogram, its bins against the tallest, 2 the curve as
    0.5·curve/`tm_dyn_range_stops` + 1, a 256×100 bar chart at the bottom
    left, scaled with the TAA output's height over the window's). Both are
    read from `DEBUG_ROW`, a row after the scaling rows. With `tm_debug`
    the renderer also draws Q2RTX's "Adapted luminance: L (ev: E)" line
    over the HUD, from a host-visible word the tone pass writes the
    adapted EV to (binding 17, read a frame or two late, as Q2RTX's
    feedback).
  - *Models with a missing skin.* **Behaviour change:** a model whose
    skin picture can't be loaded was drawn by the raster pass in the
    renderers' checkerboard `notexture`; now, as Q2RTX's `MAT_Find` keeps a
    material for the skin's name with no base image (texture index 0, its
    1×1 magenta invalid texture), it is traced in magenta under that
    material (`traced.skin_name`, `world.INVALID_TEXTURE`). The name is the
    entity's `skinnum`'s, else the first (`get_mesh_material`); an MD3
    part's likewise.
  - *Explosions in the effects rays.* **Behaviour change:** the explosion
    and flash models were opaque traced surfaces that emitted their skin's
    colour, hid what was behind them and cast shadows. Now, as Q2RTX's
    effects TLAS and `path_tracer_explosion.rahit`, their instances are
    under `EFFECTS_MASK` (flags `INSTANCE_EXPLOSION`, and `INSTANCE_FIRE`
    for the explosion models) and `trace_effects` blends them with the
    particles: the skin's top mip, mixed into `get_explosion_color()`'s
    fire gradient by the entity's alpha for the explosion models, times
    the alpha (and `pt_explosion_brightness` for those), faded by the
    alpha, at 500 times the adapted luminance. The ray passes through; they
    cast no shadow. The alpha travels in the instance flags (in 255ths), the
    alpha times the brightness in the surface record as before. Seen in a
    game run: base1's rocket blast is a see-through fireball.
  - *Light markers.* Q2RTX's client cvar `cl_show_lights` (0): each
    dynamic light also adds a particle (`Scene.add_light_markers`, after
    the test lights and before `cl_add_particles` can drop them) with
    Q2RTX's colour -1 (`scene.OWN_COLOR`): its own bytes, each channel over
    the brightest, a brightness of the brightest channel and the light's
    sphere radius. Every renderer reads the bytes
    (`shared.particle_rgb`); `vkpt`'s traced particles also take the
    brightness and, in place of `pt_particle_size`, the radius, as
    Q2RTX's `write_particle_geometry`.
  - *Light polygons from light materials.* **Behaviour change:** the world's
    and brush models' light polygons came from every surface with an
    emissive map and some radiance. As Q2RTX's `collect_light_polys` (its
    `any_light_frame` test), they now come only from a texinfo whose
    material, in any frame of its animation, is a light (`Material.is_light`:
    `is_light 1` in a `.mat`, or `as_surface_light`'s synthesized BSP
    light): `SurfaceMaterials.is_light` and `light_texinfos`. The others
    still glow where a ray sees them, and light the scene only through the
    bounces, as in Q2RTX. `baseq2.mat` has some 490 wall materials with an
    emissive map and no `is_light`, among them the computer screens,
    arrows and alarms, which were sampled as lights here and are not in
    Q2RTX: the scenes that were brighter than Q2RTX's are to measure again.
  - *Animated lights in any frame.* As Q2RTX's `collect_light_polys` and
    `animate_light_polys`: an animated texture's triangle is a light when
    any frame glows (`animated_lights` looks at every frame, not the
    first), and a light dark in its first frame still gets its polygons,
    coloured by the current frame once the lists are built
    (`AnimatedLights.recolor`). The brush models' animated lights now
    step too: `brush_light_polys` takes their union regions, and
    `_brush_light_polys` gives each its entity's frame's colour as the
    model lights are instanced. No stock map has either case. The frames'
    colours are each frame's emissive colour times its own radiance, where
    Q2RTX multiplies the frame material's `emissive_factor` by the first
    texinfo's light value: the same unless a chain's texinfos have
    different light values.
  - *The light lists against Q2RTX's, with the media pack (2026-12-17).*
    Q2RTX's light polygons were dumped with a temporary `Com_Printf` in
    `bsp_mesh_create_from_bsp` (removed after) and matched to the port's.
    base1's textured lights now agree: area 22,898 against 22,896, power
    23,714 against 23,707 (more, smaller triangles: the port clips each
    mesh triangle where Q2RTX clips the face). Three fixes followed:
    - **Fixed, behaviour change:** the emission a bounce ray finds is left
      out only on a light material's surface (`SurfaceTraits.LIGHT`, Q2RTX's
      `MATERIAL_FLAG_LIGHT` in `indirect_lighting.rgen`'s
      `is_analytic_light`). It was left out on every surface with an
      emissive map, so since the light-material change above the screens'
      and the lava's glow lit nothing at all.
    - **Fixed, behaviour change:** lava light polygons
      (`collect_sky_and_lava_light_polys`): a LAVA face with an emissive
      map is a light polygon, whole and in its map's average colour times
      the material's `emissive_factor`, where it looks into a listed sky
      cluster, or in a `!all_lava` map (city1, q2dm6) wherever its plane
      faces down (`sky_lights.lava_lights`, `world.lava_colors`,
      `light_lists.LavaLights`; `load_sky_file` replaces
      `load_sky_clusters` and keeps the mark). They join the lists between
      the surface lights and the sky. mine2's list now matches Q2RTX's
      (area 392,063, power 19,198.5, every lava triangle in place and
      colour); mine1, mine4, jail4 and city1 gain theirs too.
    - **Fixed:** sky light polygons are fanned from the ring without its
      collinear corners (`mesh.without_collinear`, Q2RTX's
      `remove_collinear_edges`), drop triangles with no area, and are
      looked up a whole unit off the face. base1's sky lights were 227
      triangles of 1,295,375 area against Q2RTX's 163 of 1,337,346; now
      163 of 1,337,345.
  - *Verification, 2026-12-17.* 1,347 unit tests pass and Ruff is clean.
    demo1's timedemo, now with the media pack (earlier runs had none, at
    some 120 fps): new 47.3, 38.7 and 32.9 fps against the previous tree's
    46.3, 46.4, 43.5, 37.8 and 35.2, on a GPU shared with another job, so
    level within the noise. The driver's shader cache (`~/.cache/nvidia`,
    `~/.nv`) is at its 1 GB default limit: the two trees' shaders evict
    each other, and a load that has to compile `world.spv`'s pipelines
    again took over four minutes, so many runs timed out at load.
  - *Verification, 2026-12-16.* 1,342 unit tests pass and Ruff is clean.
    demo1's timedemo against the previous tree, twice each: GL3 124.0 and
    124.7 fps against 123.7 and 124.4; `vkpt` 119.7 and 120.1 against 120.1
    and 119.7.
- **Differences from Q2RTX (audit, 2026-12-12).** Every known way `vkpt`
  still differs from Q2RTX, to be closed one by one: the aim is Q2RTX's
  behaviour wherever it can be had. Each item names Q2RTX's code (paths
  under `Q2RTX/src/refresh/vkpt/`) and is marked **do** (feasible, to
  port), **check** (seen or suspected, the cause not yet found) or **no**
  (decided against, with the reason). The "Remaining" list below keeps
  the longer notes on some of them. The cvar lists come from comparing
  every `Cvar_Get` and `UBO_CVAR_DO` in Q2RTX's renderer with what `vkpt`
  registers.
  - *Measured, cause open.*
    - **check** Smooth metal's sun highlight. With all surfaces metal at
      roughness 0.1, the sun alone, base1's studded start wall is 38.9
      against Q2RTX's 24.6 (linear; 52.2 before the camera footprint fix
      below), with 4974 lit pixels against 4004. It is equal with
      `pt_bump_scale 0`, so it comes from the normal-mapped normals.
      Measurements predate the 16× filtering change. The hardware
      sampler's level of detail still needs comparison with
      `texture_footprint`'s. Measured again on 2026-12-17 with the media
      pack: 28.6 against 25.1. The same run, with no bounce rays, gives
      the start's metal band 152 against Q2RTX's 102: the light polygons
      add 63 to its frame between the slots in the port, 9 in Q2RTX, and
      `pt_direct_roughness_threshold` (0.02 or 1) doesn't change it, so it
      is neither the sampled highlight nor, the band being metal, diffuse
      light. Cause open.
    - **done** The crate grill's left highlight is half Q2RTX's (5.2
      against 11.7, sRGB means at fixed exposure). 2026-12-17, with the
      pack and the bounce fix: 11.7 against 12.6.
    - **done** The metal band's bounce light, 1.4 times Q2RTX's (94.6
      against 67.9). 2026-12-17: 57.2 against 63.0 (the start's view,
      fixed exposure; the whole view 28.1 against 29.2). The port is now
      some 5% darker in both base1 views.
    - **done** mine2's lava room is brighter than Q2RTX's (walls by a
      quarter, the lava by a tenth). Measured again on 2026-12-17 after the
      lava light polygons and the bounce fix: 21.0 against 20.7 at fixed
      exposure, the same colour.
    - **check** base3's glass screens (`+0comp10_1`) let more of the room
      through, with a grey band along their top.
      2026-12-17, with the pack (`teleport -527 -368 -249 0 51 0`, fixed
      exposure): the screen's inside is 18.7, 6.8, 2.4 against Q2RTX's
      12.8, 3.1, 1.2, the top band 10.3 against 5.1, the whole view 24.9
      against 22.4. The cluster lookup of the box's inner faces is the
      same as Q2RTX's (`create_poly`'s 0.01, then 1 unit); cause open.
  - *Path tracing.*
    - **done** The indirect pass selects a single diffuse or specular lobe per
      first bounce and weights it by the selection probability. Diffuse SH
      uses the geometric normal and Q2RTX's uniformish hemisphere.
      Bounce hits sample base color at mip 2. Sky triangles contribute
      separately from true misses, which add no light. Light shadow rays
      step 0.01 toward the viewer and end 0.01 short of the light.
    - **check** Shadow rays in Q2RTX run the masked any-hit test
      (`pt_logic_masked`, for `texture_mask` materials); the port's are
      opaque. No `.mat` in the pack uses `texture_mask` (below).
    - **done** `env_map`'s sun clip has the sun's direction below the
      horizon too.
    - **done** The emissive radiance of a BSP light is `value * 0.001`
      (`compute_emissive`, `pt_bsp_radiance_scale`), with no clip.
    - **done** The surface-light cvars: `pt_enable_surface_lights`,
      `pt_enable_surface_lights_warp`, `pt_surface_lights_threshold`,
      `pt_surface_lights_fake_emissive_algo` (`material.c`,
      `MAT_SynthesizeEmissive`), applied at the next map load.
  - *Textures.*
    - **done** 16× anisotropy, projected texture gradients behind reflective
      and refractive surfaces, and material bump scales above 1 (see above).
  - *Denoiser and history.*
    - **done** Gradient material replay, fixed denoised fields, and
      pixel-centered history taps (see above).
    - **done** With the denoiser off (`flt_enable 0`) Q2RTX composites the
      traced fields unfiltered (`compositing.comp`), swaps the fields every
      frame, turns the fake specular off and runs no TAA
      (`evaluate_taa_settings`); so does the port now, in place of the
      preview's accumulating resolve.
    - **done** Q2RTX's photo mode (`pt_accumulation_rendering`,
      `pt_accumulation_rendering_framenum`): paused by the `pause`
      command, the frames are averaged unfiltered (see the progress entry).
    - **done** The photo mode's HUD: faded with the progress line, and
      hidden with `pt_accumulation_rendering 2` (`SCR_SetHudAlpha`,
      `R_SetAlphaScale`). Seen in a game run.
    - **done** `flt_grad_weapon` (world.comp scales the weapon's specular
      gradients as it shades them) and `flt_scale_overlay` (the
      transparent layer, god rays included, as asvgf.comp composites).
    - **no** `flt_taa_history_weight`: declared in `global_ubo.h`, read
      by no shader.
  - *Camera and image.*
    - **done** Depth of field: `pt_dof`, `pt_aperture`,
      `pt_aperture_angle`, `pt_aperture_type`, `pt_focus`
      (`primary_rays.rgen`). Not yet checked in a game run.
    - **done** The photo mode's menu (`q2rtx.menu`'s photomode page),
      opened from the path tracer settings. `scr_showpause` keeps
      Yamagi's meaning: Q2RTX's 2 moves the plaque into its demo bar,
      which Yamagi doesn't have. The freecam's mouse wheel for the focus
      and aperture is **no** (`pt_freecam` is not planned), and so is
      the line about it under the lens settings.
    - **done** The static environment map, when the physical sky is off:
      `pt_envmap_brightness`, `pt_envmap_desaturate` (`env_map`), and its
      sky lights' power from the sky box's average colour.
    - **no** `pt_show_sky`: a debug view of the sky polygons, which the
      port keeps no geometry of.
    - **done** `rtx_tone_curve` retired for Q2RTX's `tm_enable`, with the
      fixed curve's `rtx_exposure` and `rtx_auto_exposure`. (`rtx_bloom`
      retired for `bloom_enable` on 2026-12-12.)
    - **done** `bloom_debug` (the bloom's quarter-size image after the
      downscale, the horizontal or the vertical blur, stretched over the
      view, `bloom.c`) and `tm_debug` (the histogram or the curve as a bar
      chart, `tone_mapping_apply.comp`'s `show_bar_chart`, and the adapted
      luminance's line, `vkpt_tone_mapping_draw_debug`). Seen in a game run.
    - **no, for now** HDR output (`vid_hdr`, `tm_hdr_peak_nits`,
      `tm_hdr_saturation_scale`, `ui_hdr_nits`): needs an HDR swapchain
      through the window layer.
    - **done** Dynamic resolution (`drs_*`) and the `viewsize` render
      scale, retiring `vkpt`'s `rtx_scale` (a flagged behaviour change,
      see the progress entry). Seen in a game run.
  - *Geometry and materials.*
    - **done** Thick glass (`pt_thick_glass`), and Q2RTX's up to 10
      reflection and refraction bounces (`pt_reflect_refract`, the port
      kept them to 2). Seen in a game run.
    - **done** A model with a missing skin: Q2RTX traces it in its
      invalid texture, a magenta texel (texture index 0, not a
      checkerboard), with the skin's material; the port rasterized it.
      Now traced the same way (`skin_name`, `INVALID_TEXTURE`).
    - **done** Explosions and flashes: Q2RTX's own any-hit
      (`path_tracer_explosion.rahit`), in the effects rays. Seen in a
      game run.
    - **done** Per-particle radius and vertical sprites. The vertical
      sprites were already in (`refdef_sprites` stands `EXPLOSION_SPRITES`
      upright). The radius is only set by Q2RTX's `cl_show_lights`, now
      in (see "Light markers").
    - **done** Animated light polygons: a surface lit only in a later
      frame of its animation, and the brush models' animated lights (no
      stock map has either; see "Animated lights in any frame").
    - **done** World light polygons only from light materials: Q2RTX's
      `collect_light_polys` makes them only from a material flagged as a
      light in some frame (`is_light 1` in a `.mat`, or a synthesized BSP
      light surface's); the port took any surface with an emissive map and
      radiance (see "Light polygons from light materials").
    - **do** `texture_mask` (alpha-tested surfaces). Not started: it needs
      the masked world triangles in a mesh and instance of their own (as
      the transparent world's), built without the opaque bit, their mask
      textures in the atlas and a table for them, and the traces to test
      the candidates (`pt_logic_masked`), with nothing in the pack to show
      it.
    - **no** `pt_test_shell`: Q2RTX reads it only in `USE_DEBUG` builds
      (`main.c`), so its release builds have no such cvar.
  - *Not planned.* `profiler*`, `pt_debug_*`, `pt_freecam`,
    `pt_primbuf`, `dump_image`, `sli` (multi-GPU), `ray_tracing_api`,
    `vk_validation`, `min_driver_version_*`, `sun_gamepad`, and the
    IQM models: debugging, hardware or input matters with no effect on
    the picture, or nothing in the pack uses them.
  - *Fixed in this audit* (see the progress entries above): the sky's
    light near the sun (`remove_sun`), the normal maps' normalization at
    upload, the camera's normal-map footprint, `bloom_enable`.
- **Remaining.** What `vkpt` still lacks against Q2RTX, roughly in the
  order it shows. The paths are in `Q2RTX/src/refresh/vkpt/` and its
  `shader/` directory. Each item is ported the Python way: numpy on the
  CPU side, our own compute shaders through ray queries (no ray-tracing
  pipeline). Each is checked against fixed views of the pinned Q2RTX
  build on DataRTX.
  - *Physical sky and sun presets.*
    1. The clouds' detail across the sun's disc (decided against, see
       above; the clouds, terrain, space views and sun presets are in). The sky polygons the
       pack adds to some maps (`maps/sky/*.obj`) are in, see above.
    2. The per-map settings in `maps/*.cfg`: the cfg files run at map
       load, and the cvars the shipped ones set (`physical_sky_space`,
       `bloom_intensity`, `pt_enable_nodraw`) are all in.
  - *Lights.*
    - Model lights are extracted, instanced and injected into the
      per-cluster lists, and the sky openings are area lights, weighed
      by the physical sky's luminance (see the progress entries above).
    - The light sampling is Q2RTX's `get_direct_illumination` (see
      "Light sampling as Q2RTX's" above). Nothing is left of it.
  - *Materials.*
    - The other kinds' looks are in: LAVA (see "Caustics, texture
      filtering and lava"), CHROME, SCREEN and CAMERA (see above).
    - mine2's lava room is brighter here than in Q2RTX (walls by about a
      quarter, the lava by a tenth); not yet found why.
    - Animated light polygons are complete (see "Animated light
      polygons" and "Animated lights in any frame" above).
    - base3's glass screens (`+0comp10_1`): Q2RTX's let less of the room
      through than the port's, though both tint by the same base colour;
      the port's show a grey band along their top that Q2RTX's don't. Each
      screen is a box of glass (`flat1_2` faces inside, at its top and
      bottom); the band is in the refracted path, where the texture's
      lighter top strip lets through the box's inner top face, which
      Q2RTX's leaves dark. Not found why: the inside is a WINDOW leaf in
      the room's own cluster.
    - The remaining `.mat` key, which `parse_materials` skips today:
      `texture_mask` (alpha-tested surfaces); no `.mat` in the pack uses
      it, so nothing shows its lack.
  - *Translucency and refraction.* Q2RTX traces what `vkpt` rasterizes:
    - Q2RTX's thick glass (`pt_thick_glass`); the translucent brush
      entities are in (see "Translucent brush entities and
      projections") and so are the translucent and shelled models (see
      "Traced translucent models, shells and IR goggles"). A model with
      a missing skin is traced in Q2RTX's magenta invalid texture; the
      IR goggles' tint needs the tone curve;
    - the particles, sprites and beams are in (see above), with Q2RTX's
      vertical explosion sprites and `cl_show_lights`' per-particle radius;
    - the explosion and flash models are traced through the effects
      rays, as Q2RTX's `path_tracer_explosion.rahit` (see "Explosions in
      the effects rays").
    The raster pass stays for the 2D UI.
  - *Path tracing.* The bounces are in (see "Bounce sampling" above).
    Q2RTX's light-sampling refinements are in: the light-count history,
    the specular lobe in the light choice and the shadowing statistics
    (see above).
  - *Denoising and upscaling.*
    - A-SVGF is ported (see above), with motion vectors (see "Motion
      vectors").
    - TAAU and FSR 1.0 are in (see above), and so are Q2RTX's dynamic
      resolution (`drs_*`) and its `viewsize` render scale (see "Render
      scale and dynamic resolution").
  - *Image.*
    - HDR display output. `compositing.comp` runs only with Q2RTX's
      denoiser off, where the port has its own resolve.
      The dense histogram and contrast-preserving curve of
      `tone_mapping_*.comp` are ported (see "Adaptive tone curve" above).
      The native bloom pass runs on the TAA's output, at the window's
      size with TAAU, and before FSR and the raster overlays.
    - God rays are in, with their filter (see above).
  - *Cvars (decided).* A feature ported from Q2RTX takes Q2RTX's cvar
    names, when it lands and only once it works to Q2RTX's meaning: the
    same range, default and archive flag. That means `sun_*` and
    `physical_sky*` with the sky, `tm_*` and `bloom_*` with HDR,
    `pt_num_bounce_rays` with the extra bounces, `flt_*` with A-SVGF,
    and so on.
    - No name is registered before its feature works, so none claims a
      behaviour `vkpt` doesn't have.
    - The `rtx_*` cvars stay for what is this port's own: `rtx_scale`
      (the preview's only, since `viewsize` took it over in `vkpt`),
      `rtx_media`, `rtx_upscale` (the preview's only), `rtx_reflections`,
      `rtx_alias_*`, and
      `rtx_denoise` until A-SVGF replaces our filter. When a Q2RTX cvar
      takes over one's job, the `rtx_*` cvar is retired in the same
      change, as a flagged behaviour change.
    - `vkpt` registers the new cvars, so GL1, GL3 and the `rtx` preview
      are unchanged.
    - Each map load runs `maps/default.cfg` and then `maps/<map>.cfg`,
      as Q2RTX's `main.c` does (see the progress entry above).
      `pt_enable_nodraw` and `bloom_intensity` exist today; the cfgs'
      `physical_sky_space`, `sun_*` and `tm_*` lines report as unknown
      cvars until those features land.
  - *Not planned.* Multi-GPU (`mgpu.c`), the profiler overlay and debug
    lines, freecam, and the IQM models (Q2RTX's pack has none for
    Quake II).
  - *Reference notes.* The C reference builds its ray-generation sources
    as compute shaders with `KHR_RAY_QUERY` defined for its ray-query
    path, so its shaders can be read as ours are structured. The preview
    (`vid_renderer rtx`) shares the tracer and stays as a debugging aid.
