"""A renderer's entry points for the client (gl1's and gl3's GetRefAPI).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from quake2.client import scene
from quake2.client.renderer import interface


def end_world_renderpass() -> bool:
    return True


def get_ref_api(r: Any) -> interface.Renderer:
    """The entry points of a renderer just made (Gl1Renderer or Gl3Renderer)."""
    # the client is told the renderer uses the new restart API
    r.ri.request_restart(scene.RestartKind.NO)
    return interface.Renderer(
        init=r.init,
        shutdown=r.shutdown,
        prepare_for_window=r.prepare_for_window,
        init_context=r.init_context,
        get_drawable_size=r.context.drawable_size,
        shutdown_context=r.context.shutdown,
        is_vsync_active=r.context.is_vsync_active,
        begin_registration=r.begin_registration,
        register_model=r.register_model,
        register_skin=r.register_skin,
        set_sky=r.set_sky,
        end_registration=r.end_registration,
        render_frame=r.render_frame,
        find_pic=r.find_pic,
        pic_size=r.pic_size,
        draw_pic_scaled=r.draw_pic_scaled,
        draw_pic_scaled_col=r.draw_pic_scaled_col,
        draw_stretch_pic=r.draw_stretch_pic,
        draw_char_scaled=r.draw_char_scaled,
        draw_tile_clear=r.draw_tile_clear,
        draw_fill=r.draw_fill,
        draw_fade_screen=r.draw_fade_screen,
        draw_stretch_raw=r.draw_stretch_raw,
        set_palette=r.set_palette,
        begin_frame=r.begin_frame,
        end_world_renderpass=end_world_renderpass,
        end_frame=r.end_frame,
    )
