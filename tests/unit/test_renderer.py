import dataclasses

import pytest

# The renderer modules are imported the way the game imports them (through
# the platform layer); imported on their own first, their import cycle breaks.
import quake2.platform.system  # noqa: F401
from quake2.client.renderer import interface


class Imports:
    """The renderer imports get_ref_api uses."""

    def __init__(self) -> None:
        self.restart_requests = []

    def request_restart(self, value) -> None:
        self.restart_requests.append(value)


@pytest.mark.parametrize("module", ["quake2.client.renderer.gl1.main", "quake2.client.renderer.gl3.main"])
def test_renderers_provide_every_entry_point(module):
    import importlib
    main = importlib.import_module(module)
    imports = Imports()
    re = main.get_ref_api(imports)
    assert isinstance(re, interface.Renderer)
    assert re.api_version == interface.API_VERSION
    for field in dataclasses.fields(interface.Renderer):
        if field.name not in ("api_version", "path_traced", "set_alpha_scale"):
            assert callable(getattr(re, field.name)), field.name
    assert not re.path_traced
    # only vkpt draws the HUD at an opacity (its photo mode fades it)
    assert re.set_alpha_scale is None
    assert len(imports.restart_requests) == 1  # the new restart API is announced
