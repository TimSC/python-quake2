"""Which renderer the vid_renderer cvar names.

Yamagi loads a renderer as a library (ref_<name>.so); here the renderers are
modules. Any name but gl3 gets gl1.
"""

from types import ModuleType


def get_renderer() -> ModuleType:
    """The renderer module (gl1_main or gl3_main) for vid_renderer."""
    from quake2.client.vid import vid  # here: vid imports this module

    if vid.video.cvars.renderer.string == "gl3":
        from quake2.client.renderer.gl3 import main as gl3_main

        return gl3_main
    from quake2.client.renderer.gl1 import main

    return main
