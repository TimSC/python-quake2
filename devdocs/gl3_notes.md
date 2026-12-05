# gl3 (OpenGL 3.2) notes

What is worth knowing before changing the gl3 renderer
(`client/refresh/gl3/`). Most of it was found by reading pixels back and
comparing, because the bugs here rarely raise a GL error: the calls succeed
and the frame is black, or subtly wrong. The C reference is
`yquake2/src/client/refresh/gl3/`.

## 1. PyOpenGL: the silent failures

PyOpenGL's wrappers take Python objects where the C API takes pointers, and
some of the conversions are wrong without any error.

### 1.1 Buffer offsets must be `ctypes.c_void_p`

The last argument of `glVertexAttribPointer` (and the indices offset of
`glDrawElements`) is a byte offset into the bound buffer. Pass
`ctypes.c_void_p(offset)`:

```python
GL.glVertexAttribPointer(Attribute.TEX_COORD, 2, GL.GL_FLOAT, GL.GL_FALSE, stride,
                         ctypes.c_void_p(2 * FLOAT_SIZE))
```

A plain `int`, even `0`, is treated as *data*: PyOpenGL copies it into a
temporary array and passes that array's address. The attribute then reads
from somewhere far outside the buffer: every vertex gets the same, or
undefined, values, and nothing is drawn as it should be. `None` is NULL, so it
works for offset 0, but with an interleaved buffer every other offset needs
`c_void_p`. The stride is a plain `int`.

### 1.2 The `*iv` getters need a ctypes array

A Python list is accepted and silently left at 0:

```python
size = (ctypes.c_int * 1)()
GL.glGetActiveUniformBlockiv(program, index, GL.GL_UNIFORM_BLOCK_DATA_SIZE, size)
```

`gl3_shaders` reads the uniform block sizes this way.

### 1.3 `glIsEnabledVertexAttribArray` doesn't exist

Query `GL_VERTEX_ATTRIB_ARRAY_ENABLED` with `glGetVertexAttribiv` and a ctypes
array instead.

### 1.4 Use the real GL enum values

Texture formats must be `GL.GL_RGB` (6407) and `GL.GL_RGBA` (6408). The old
component counts `3` and `4` are accepted without an error but give a broken
texture.

## 2. Matrices

`client/refresh/gl3/header/hmm.py` is the part of HandmadeMath that gl3
needs. A matrix is indexed as HandmadeMath's `Elements[column][row]`, so the
code reads like the C; row by row, that array is already GL's column-major
order, and it is uploaded with a plain `flatten()`. Because the arrays are
transposed, `hmm.multiply(left, right)` is `right @ left`.

The 2D projection is `hmm.orthographic(0, width, height, 0, ...)`: bottom is
the height and top is 0, which gives Quake II's y-down screen. Swapping them
turns the screen upside down.

## 3. The GL state cache

`gl3_main.state` (`header/local.State`) remembers what is bound, and its
helpers skip the GL call when nothing changes:

- `state.use_program`, `state.bind_vao`, `state.bind_vbo`, `state.bind_ebo`,
  `state.select_tmu`;
- `gl3_image.bind` for textures;
- `state.current_ubo` for the uniform buffer last bound.

A direct `glUseProgram`, `glBindVertexArray`, `glBindBuffer` or
`glBindTexture` anywhere in the renderer puts the cache out of step. The next
helper call is then skipped: `glBufferData` fills whichever buffer is really
bound, and the draw uses old vertices, with no GL error. Always bind through
the helpers. Where something has to bind directly (`draw_stretch_raw` binds
its one-frame texture), bind back through the helper afterwards, or reset the
cached value so the next helper call binds again.

## 4. 2D drawing

### 4.1 Batching

As Yamagi's, `gl3_draw` batches textured rectangles that share a texture:
four vertices each, in the order (x, y+h), (x, y), (x+w, y+h), (x+w, y), and
the indices 0, 1, 2, 1, 3, 2 as `GL_UNSIGNED_SHORT`. `flush_batch` draws the
batch when the texture changes, before every rectangle drawn at once, before
the 3D view and at the end of the frame. `tests/unit/test_gl3_batch.py`
covers it without GL.

### 4.2 Yamagi's flush before a rectangle drawn at once

`_draw_rectangle_now` (the C's `drawTexturedRectangleNow`) flushes the batch
first, and the flush selects the plain 2D program and binds the batch's
texture. Its callers have already chosen their own program and texture, so
if a batch is pending the flush undoes their choice:

- `draw_pic_scaled_col` (the crosshair, with the tinted program) is drawn
  with the plain program and the batch's texture;
- `draw_stretch_raw` (cinematics) is drawn with the batch's texture instead
  of the video frame.

This is Yamagi's behaviour at the pinned commit (`4e2ad5e7`), and it is kept.
In the real client nothing is pending at those points: the view ends with the
3D frame (which flushes) and then the crosshair, and the HUD text comes after
it. A debug overlay that draws text before a tinted pic or a cinematic will
see the wrong pixels, and they are right for this C.

### 4.3 Default cvars that change what 2D pics look like

These are Yamagi's defaults:

- `vid_gamma` is 1.2, and the shader's gamma is `1.0 / vid_gamma`.
- `gl3_intensity_2D` and `gl3_intensity` are 1.5, so a 2D texel is drawn as
  `pow(texel * 1.5, 1 / 1.2)`.
- `gl_texturemode` is `GL_LINEAR_MIPMAP_NEAREST`. 2D pics have no mipmaps, so
  they get a plain `GL_LINEAR` minification filter: a mipmapped filter on a
  texture without mipmaps samples as black.
- `r_nolerp_list` names the font and the crosshairs
  (`pics/conchars.pcx pics/ch1.pcx pics/ch2.pcx pics/ch3.pcx`); they get
  `GL_NEAREST`, and every other 2D pic is bilinear.
- `r_2D_unfiltered` and `r_videos_unfiltered` are 0, so cinematics are
  bilinear too.
- `r_clear` is 0, so the screen isn't cleared each frame. The clear colour is
  pink, (1, 0, 0.5, 0.5).
- `gl3_usefbo` is 1 (see 5).

### 4.4 Image upload details that show in the pixels

- **The scrap:** pics up to 128×128 go into one 1024×1024 atlas with a
  1-texel border. Their texture coordinates are atlas coordinates, not 0..1.
  It is uploaded only when dirty, by `gl3_image.scrap_upload`, which the
  draws call first.
- **The transparent palette entry:** index 255 has alpha 0.
- **Edge colours:** `files.images.palette_to_rgba` gives each transparent
  pixel the colour of an opaque neighbour, so bilinear filtering at a pic's
  edge doesn't blend in black. Without it the font, the crosshair and the HUD
  get dark fringes that only a pixel comparison catches.
- **The alpha test:** the 2D shaders discard at `alpha <= 0.666`, in place of
  gl1's `glAlphaFunc(GL_GREATER, 0.666)`. With bilinear filtering, pixels near
  a transparent edge can fall either side of it.

## 5. The post-processing framebuffer

gl1 draws straight to the window's framebuffer. gl3 has one off-screen
target, used when `gl3_usefbo` is 1 and the view needs post-processing: under
water (`RDF_UNDERWATER`), or a screen blend. `_bind_post_process_fbo` makes it
on first use, at the view's size: an RGB texture with linear filtering and a
depth and stencil renderbuffer. The 3D view is drawn into it, then
`gl3_draw.draw_frame_buffer_object` binds the window's framebuffer again and
draws the texture as a 2D quad through `post_process_water` or
`post_process`. So:

- while it is in use, the 3D view is in the texture, not in the window's
  framebuffer, until that quad is drawn; a readback taken in between sees
  only the 2D layer;
- the texture's rows are bottom-up, like the window's; the quad's texture
  coordinates (t from 1 to 0, top to bottom) flip it back.

## 6. Shaders

- Every source gets `#version 150` in front (`GLSL_VERSION`); the GLSL in
  `gl3_shaders.py` has no `#version` line of its own.
- The attribute locations are fixed with `glBindAttribLocation` before
  linking (`header/local.Attribute`: position 0, texture coordinates 1,
  lightmap coordinates 2, vertex colour 3, normal 4, light flags 5). The
  vertex arrays depend on them, so don't look them up with
  `glGetAttribLocation`.
- Each uniform block's size is checked against the size the renderer
  expects (read back as in 1.2), then bound to its fixed binding point.
- The uniform buffers are uploaded whole, with `glBufferData(...,
  GL_DYNAMIC_DRAW)`, binding the buffer only when `state.current_ubo` differs.

## 7. Checking a renderer by reading pixels back

These apply to any check that compares a GL readback with a model of the
shaders on the CPU:

- **Read the frame before it is shown.** Read the draw buffer after drawing
  and before the swap; after the swap the back buffer's contents are
  undefined.
- **Rows come back bottom-up.** Flip the `glReadPixels` result before
  indexing it with Quake II's y-down coordinates. This applies to the
  window's framebuffer and to framebuffer objects.
- **Skip the ambiguous samples:**
  - with `GL_NEAREST` and minification, a texture coordinate exactly on a
    texel edge can go to either texel, depending on the driver's rounding;
  - texels whose alpha is within rounding of the 0.666 discard threshold;
  - post-processed (water warp) samples whose value changes by more than
    about one step when the lookup moves 0.02 texel.
- **Model the uploaded data, not the source image:** the scrap placement, the
  edge colours, the wrap mode and the filter. Then apply, in order, the alpha
  test, tint, intensity, gamma, 8-bit rounding and blending.
- **Replay the draws in painter's order,** from the clear colour: log each
  draw (pic, fill, flash, post-process) with its rectangle, texture
  coordinates, texture and tint.
- **Change the scene between frames** (move everything 40 px on the first
  frame, give a cinematic a new picture each frame), so stale vertex data or a
  stale texture shows up as wrong pixels instead of passing by accident.
- **Check that the check fails** with each bug you fixed put back. Only then
  is it trusted.

For whole frames: the renderer reworks were checked by saving every frame of
a map run on a fake clock, from the old tree and the new, with gl1 and with
gl3, and comparing them pixel for pixel (see `devdocs/pythonic_plan.md`).
`tests/_refshot.py` renders one fixed gl1 frame (a still camera, time
frozen) to a PNG for the same kind of comparison.
