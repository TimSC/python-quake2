"""Loading the renderer vid_renderer names, and falling back when it won't
start (the Vulkan renderers without a Vulkan driver or binding)."""

from types import SimpleNamespace
from typing import Any

import pytest

from quake2.client import scene
from quake2.client.renderer import interface
from quake2.client.vid import vid
from quake2.engine.cvars import CvarRegistry


def _client(registry: CvarRegistry) -> Any:
    return SimpleNamespace(
        engine=SimpleNamespace(cvars=registry),
        sound=SimpleNamespace(stop_all_sounds=lambda: None),
        level=SimpleNamespace(refresh_prepped=True, cinematic_palette_active=False),
        persistent=SimpleNamespace(disable_screen=False),
        keys=SimpleNamespace(mark_all_up=lambda: None),
        temp_entities=SimpleNamespace(clear_models=lambda: None),
    )


@pytest.mark.parametrize("name", ["vkpt", "rtx"])
def test_a_vulkan_renderer_that_wont_start_falls_back_to_gl3(
        name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = CvarRegistry()
    video = vid.Video()
    video.client = _client(registry)
    video.cvars = vid.VideoCvars(gamma=registry.get("vid_gamma", "1", 0),
                                 fullscreen=registry.get("vid_fullscreen", "0", 0),
                                 renderer=registry.get("vid_renderer", name, 0))
    started: list[str] = []

    def get_ref_api(_imports: Any) -> Any:
        loading = video.cvars.renderer.string  # type: ignore[union-attr]
        started.append(loading)
        return SimpleNamespace(api_version=interface.API_VERSION,
                               init=lambda: loading == "gl3", shutdown=lambda: None)

    monkeypatch.setattr(vid, "video", video)
    monkeypatch.setattr(vid.dispatch, "get_renderer",
                        lambda: SimpleNamespace(get_ref_api=get_ref_api))
    monkeypatch.setattr(video, "_renderer_imports", lambda: None)
    monkeypatch.setattr(vid.window.game_window, "shutdown_graphics", lambda: None)
    video.restart = scene.RestartKind.FULL

    video.check_changes()
    assert started == [name, "gl3"]
    assert registry.string("vid_renderer") == "gl3" and video.renderer is not None
