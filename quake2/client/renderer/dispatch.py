"""Which renderer the vid_renderer cvar names.

Yamagi loads a renderer as a library (ref_<name>.so); here the renderers are
modules selected by name.
"""

from types import ModuleType

from quake2.client.vid import vid


def get_renderer() -> ModuleType:
    """The renderer module for vid_renderer.

    Only the chosen renderer is imported: each loads its OpenGL bindings.
    """
    name = vid.video.cvars.renderer.string
    if name == "vkpt":
        from quake2.client.renderer.vulkan import native as vulkan_native

        return vulkan_native
    if name == "rtx":
        from quake2.client.renderer.vulkan import main as vulkan_main

        return vulkan_main
    if name == "gl3":
        from quake2.client.renderer.gl3 import main as gl3_main

        return gl3_main
    from quake2.client.renderer.gl1 import main

    return main
