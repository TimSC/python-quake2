"""Compile the Vulkan renderer's GLSL to SPIR-V with libshaderc, for
development only: the game loads the committed .spv files and needs no
shader compiler.

usage: python scripts/compile_shaders.py SHADER...   (e.g. draw2d.vert)
       python scripts/compile_shaders.py --all

The names are relative to quake2/client/renderer/vulkan/shaders. This is the
same as `glslc --target-env=vulkan1.2 NAME -o NAME.spv`-style output named
after the stage (draw2d.vert -> draw2d.vert.spv, world.comp -> world.spv as
before, for compute shaders). It needs libshaderc (Debian/Ubuntu:
libshaderc1); glslc from the Vulkan SDK compiles the same sources.
"""

import ctypes
import ctypes.util
import sys
from pathlib import Path

SHADERS = Path(__file__).resolve().parent.parent / "quake2/client/renderer/vulkan/shaders"
# shaderc_shader_kind
KINDS = {".vert": 0, ".frag": 1, ".comp": 2}
TARGET_ENV_VULKAN = 0
ENV_VERSION_VULKAN_1_2 = (1 << 22) | (2 << 12)
COMPILATION_SUCCESS = 0


def output_name(source: Path) -> Path:
    """world.comp -> world.spv (as the compute shaders always were);
    draw2d.vert -> draw2d.vert.spv."""
    if source.suffix == ".comp":
        return source.with_suffix(".spv")
    return source.with_name(source.name + ".spv")


def _library() -> ctypes.CDLL:
    name = ctypes.util.find_library("shaderc_shared") or ctypes.util.find_library("shaderc")
    for candidate in (name, "libshaderc_shared.so", "libshaderc.so.1"):
        if candidate:
            try:
                lib = ctypes.CDLL(candidate)
                break
            except OSError:
                continue
    else:
        sys.exit("libshaderc not found (install libshaderc1, or use glslc)")
    lib.shaderc_compiler_initialize.restype = ctypes.c_void_p
    lib.shaderc_compile_options_initialize.restype = ctypes.c_void_p
    lib.shaderc_compile_options_set_target_env.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
    lib.shaderc_compile_options_set_optimization_level.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.shaderc_compile_into_spv.restype = ctypes.c_void_p
    lib.shaderc_compile_into_spv.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_char_p,
        ctypes.c_char_p, ctypes.c_void_p]
    for name in ("get_compilation_status", "get_length", "get_bytes", "get_error_message",
                 "release"):
        getattr(lib, f"shaderc_result_{name}").argtypes = [ctypes.c_void_p]
    lib.shaderc_result_get_length.restype = ctypes.c_size_t
    lib.shaderc_result_get_bytes.restype = ctypes.c_void_p
    lib.shaderc_result_get_error_message.restype = ctypes.c_char_p
    return lib


def compile_shader(lib: ctypes.CDLL, compiler: int, options: int, source: Path) -> bytes:
    text = source.read_bytes()
    result = lib.shaderc_compile_into_spv(compiler, text, len(text), KINDS[source.suffix],
                                          source.name.encode(), b"main", options)
    try:
        if lib.shaderc_result_get_compilation_status(result) != COMPILATION_SUCCESS:
            message = lib.shaderc_result_get_error_message(result).decode(errors="replace")
            raise SystemExit(f"{source.name}:\n{message}")
        return ctypes.string_at(lib.shaderc_result_get_bytes(result),
                                lib.shaderc_result_get_length(result))
    finally:
        lib.shaderc_result_release(result)


def main(names: list[str]) -> None:
    if names == ["--all"]:
        sources = sorted(p for p in SHADERS.iterdir() if p.suffix in KINDS)
    elif names:
        sources = [SHADERS / name for name in names]
    else:
        sys.exit(__doc__)
    lib = _library()
    compiler = lib.shaderc_compiler_initialize()
    options = lib.shaderc_compile_options_initialize()
    lib.shaderc_compile_options_set_target_env(options, TARGET_ENV_VULKAN,
                                               ENV_VERSION_VULKAN_1_2)
    lib.shaderc_compile_options_set_optimization_level(options, 2)  # performance
    for source in sources:
        spirv = compile_shader(lib, compiler, options, source)
        output_name(source).write_bytes(spirv)
        print(f"{source.name} -> {output_name(source).name} ({len(spirv)} bytes)")


if __name__ == "__main__":
    main(sys.argv[1:])
