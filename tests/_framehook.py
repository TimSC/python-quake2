"""The frame hook the test scripts share.

Every renderer's frame goes out through ``vid.end_frame()`` -- screen.py and
the menus all call it by that name -- so wrapping that module attribute hooks
gl1, gl3 and the Vulkan path tracer alike, and the tests no longer have to
know which renderer is loaded.  The old hooks wrapped ``gl1.sdl.Window.end_frame``
and so only ever fired under gl1.
"""

from quake2.client.renderer import gl_context
from quake2.client.vid import vid


def on_frame(callback):
    """Run ``callback(renderer)`` on every frame swap; returns a function that
    puts the original back.

    The callback runs before the renderer draws and swaps, so it sees the frame
    that was just rendered and the next has not begun -- the point the gl1 tests
    used to capture from.  ``renderer`` is the renderer itself -- the object
    with ``.view``, ``.context`` and ``.buffer``, which the client's
    entry-point interface does not carry -- or ``None`` before the renderer is
    up and while it restarts, so a callback that uses it must check for that.
    """
    original = vid.end_frame

    def hooked():
        callback(_concrete_renderer(vid.video.renderer))
        original()

    vid.end_frame = hooked

    def restore():
        vid.end_frame = original

    return restore


def _concrete_renderer(renderer):
    """The renderer behind the client's entry-point interface.

    ``vid.video.renderer`` is an ``interface.Renderer``: a frozen dataclass of
    the renderer's bound methods.  The renderer itself -- the object with
    ``.view``, ``.context`` and ``.buffer`` the frame tests look at -- is those
    methods' ``__self__``; ``end_frame`` is bound to it in gl1, gl3 and the
    Vulkan path tracer alike.
    """
    if renderer is None:
        return None
    return getattr(renderer.end_frame, "__self__", None)


def screenshot(renderer, path):
    """Best-effort screenshot for review; returns whether a file was written.

    gl1 and gl3 draw with OpenGL, so the back buffer is read after the batched
    2D is drawn -- the renderers do that in end_frame, just before the swap.
    The Vulkan path tracer keeps no GL buffer, so there is nothing to read here
    and the shot is skipped; the tests pass on game state, not on these files.
    """
    if not isinstance(getattr(renderer, "context", None), gl_context.GLContext):
        return False
    try:
        import OpenGL.GL as GL
        from PIL import Image

        draw_batched_2d(renderer)
        viewport = GL.glGetIntegerv(GL.GL_VIEWPORT)
        width, height = int(viewport[2]), int(viewport[3])
        if width <= 0 or height <= 0:
            return False
        GL.glReadBuffer(GL.GL_BACK)
        pixels = GL.glReadPixels(0, 0, width, height, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)
        Image.frombytes("RGB", (width, height), pixels).transpose(
            Image.FLIP_TOP_BOTTOM).save(path)
        return True
    except Exception:  # a missing review shot must never fail a test
        return False


def draw_batched_2d(renderer):
    """Flushes the renderer's batched 2D (the HUD and menus) to the back buffer.

    gl1 draws it from ``buffer.apply()`` and gl3 from ``flush_batch()``; the
    other has neither, so both are guarded.  end_frame flushes again before the
    swap, which is a no-op once the batch is empty.
    """
    buffer = getattr(renderer, "buffer", None)
    if buffer is not None:
        buffer.apply()
    flush_batch = getattr(renderer, "flush_batch", None)
    if flush_batch is not None:
        flush_batch()