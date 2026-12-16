"""vkpt's TAAU and FSR 1.0: which upscaler runs, as Q2RTX's
evaluate_taa_settings and vkpt_fsr_is_enabled choose, and the rows the
shaders read it from."""

import re
from pathlib import Path

import pytest

from quake2.client.renderer.vulkan import world
from quake2.client.renderer.vulkan.world import Fsr, Scaling, Upscaler, choose_scaling

WINDOW = (1280, 720)
HALF = (640, 360)
FSR_OFF = Fsr()


def choose(trace: tuple[int, int], *, denoise: bool = True, taa: int = 2,
           fsr: Fsr = FSR_OFF) -> Scaling:
    return choose_scaling(trace, WINDOW, denoise=denoise, taa=taa, fsr=fsr)


def test_taau_upscales_below_the_windows_size() -> None:
    assert choose(HALF) == Scaling(WINDOW, Upscaler.TAAU, False)
    # at the window's size the TAA runs as it is
    assert choose(WINDOW) == Scaling()


@pytest.mark.parametrize("taa", [0, 1])
def test_without_taau_the_window_stretches_the_trace(taa: int) -> None:
    assert choose(HALF, taa=taa) == Scaling()


def test_taau_is_the_denoisers() -> None:
    assert choose(HALF, denoise=False) == Scaling()


def test_fsr_upscales_the_taas_output() -> None:
    fsr = Fsr(enable=1)
    assert choose(HALF, fsr=fsr) == Scaling(WINDOW, Upscaler.FSR, True)
    assert choose(HALF, fsr=Fsr(enable=1, rcas=False)) == Scaling(WINDOW, Upscaler.FSR, False)
    # it needs no denoiser
    assert choose(HALF, denoise=False, fsr=fsr) == Scaling(WINDOW, Upscaler.FSR, True)


def test_fsr_1_runs_only_below_the_windows_size_and_2_always() -> None:
    assert choose(WINDOW, fsr=Fsr(enable=1)) == Scaling()
    # one axis at the window's size is not below it
    assert choose((640, 720), fsr=Fsr(enable=1)) == Scaling(WINDOW, Upscaler.TAAU, False)
    assert choose(WINDOW, fsr=Fsr(enable=2)) == Scaling(WINDOW, Upscaler.FSR, True)


def test_rcas_without_easu_forces_taau() -> None:
    fsr = Fsr(enable=1, easu=False)
    for taa in (0, 1, 2):
        assert choose(HALF, taa=taa, fsr=fsr) == Scaling(WINDOW, Upscaler.TAAU, True)
    assert choose(WINDOW, fsr=Fsr(enable=2, easu=False)) == Scaling(
        WINDOW, Upscaler.TAAU, True)
    # without the denoiser there is no TAAU to sharpen
    assert choose(HALF, denoise=False, fsr=fsr) == Scaling()


def test_fsr_without_either_pass_is_off() -> None:
    assert choose(HALF, taa=0, fsr=Fsr(enable=2, easu=False, rcas=False)) == Scaling()


def test_the_scaling_rows_follow_the_screen_blend_and_the_exposure_limits() -> None:
    assert world.LUMINANCE_ROW == world.BLEND_ROW + 2
    assert world.SCALE_ROW == world.LUMINANCE_ROW + 1
    assert world.STYLE_ROW == world.SCALE_ROW + 2
    shaders = Path(world.__file__).parent / "shaders"
    for name in ("world.comp", "asvgf.comp", "bloom.comp", "tone_curve.comp", "fsr.comp"):
        block = (shaders / name).read_text()
        assert re.search(r"vec4 tone_blend(\[2\];|;.*\n\s*vec4 tone_blend_shape;)"
                         r"(\s*//[^\n]*)*\s*vec4 tone_limits;"
                         r"(\s*//[^\n]*)*\s*vec4 scaling\[2\];", block), name


def test_the_taa_is_the_denoisers_last_pass() -> None:
    # filtered or not (flt_enable), the TAA runs last
    for passes in (world.FILTERED_PASSES, world.UNFILTERED_PASSES):
        assert world.DENOISE_PASSES[passes[-1]].variant == world.TAA_VARIANT
    asvgf = (Path(world.__file__).parent / "shaders" / "asvgf.comp").read_text()
    assert f"const int TAA = {world.TAA_VARIANT};" in asvgf
