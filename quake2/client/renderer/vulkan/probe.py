"""Inspect Vulkan tracing extensions without a window or game assets.

Run with `python -m quake2.client.renderer.vulkan.probe`. The probe checks
extension advertisement before the renderer attempts device creation.
"""

import ctypes as ct
import sys
from ctypes.util import find_library
from dataclasses import dataclass
from typing import Any

VK_SUCCESS = 0
VK_INCOMPLETE = 5
VK_STRUCTURE_TYPE_APPLICATION_INFO = 0
VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO = 1
VK_API_VERSION_1_2 = (1 << 22) | (2 << 12)

# These are the tracing-specific device extensions in Q2RTX's vkpt/main.c.
TRACING_EXTENSIONS = frozenset(
    {
        "VK_KHR_acceleration_structure",
        "VK_KHR_deferred_host_operations",
    }
)
RAY_QUERY_EXTENSIONS = TRACING_EXTENSIONS | {"VK_KHR_ray_query"}
RAY_PIPELINE_EXTENSIONS = TRACING_EXTENSIONS | {
    "VK_KHR_ray_tracing_pipeline",
    "VK_KHR_pipeline_library",
}


class VulkanProbeError(RuntimeError):
    """The Vulkan loader or a probe operation failed."""


class _ApplicationInfo(ct.Structure):
    _fields_ = [
        ("structure_type", ct.c_int32),
        ("next", ct.c_void_p),
        ("application_name", ct.c_char_p),
        ("application_version", ct.c_uint32),
        ("engine_name", ct.c_char_p),
        ("engine_version", ct.c_uint32),
        ("api_version", ct.c_uint32),
    ]


class _InstanceCreateInfo(ct.Structure):
    _fields_ = [
        ("structure_type", ct.c_int32),
        ("next", ct.c_void_p),
        ("flags", ct.c_uint32),
        ("application_info", ct.POINTER(_ApplicationInfo)),
        ("layer_count", ct.c_uint32),
        ("layer_names", ct.POINTER(ct.c_char_p)),
        ("extension_count", ct.c_uint32),
        ("extension_names", ct.POINTER(ct.c_char_p)),
    ]


class _ExtensionProperties(ct.Structure):
    _fields_ = [("name", ct.c_char * 256), ("spec_version", ct.c_uint32)]


@dataclass(frozen=True, slots=True)
class TracingSupport:
    """Tracing extension gaps for one enumerated physical device."""

    missing_ray_query: frozenset[str]
    missing_ray_pipeline: frozenset[str]

    @classmethod
    def from_extensions(cls, extensions: set[str]) -> "TracingSupport":
        return cls(RAY_QUERY_EXTENSIONS - extensions, RAY_PIPELINE_EXTENSIONS - extensions)


def _load_vulkan() -> ct.CDLL:
    try:
        if sys.platform == "win32":
            return ct.WinDLL("vulkan-1.dll")
        return ct.CDLL(find_library("vulkan") or "libvulkan.so.1")
    except OSError as error:
        raise VulkanProbeError(f"Could not load Vulkan: {error}") from error


def _check(result: int, operation: str) -> None:
    if result != VK_SUCCESS:
        raise VulkanProbeError(f"{operation} failed with VkResult {result}")


def _enumerate(
    function: Any,
    item_type: Any,
    *arguments: Any,
) -> Any:
    # Vulkan returns VK_INCOMPLETE if the list grows between these calls.
    for _ in range(4):
        count = ct.c_uint32()
        _check(function(*arguments, ct.byref(count), None), function.__name__)
        if count.value == 0:
            return ()
        items = (item_type * count.value)()
        result = function(*arguments, ct.byref(count), items)
        if result != VK_INCOMPLETE:
            _check(result, function.__name__)
            return items[: count.value]
    raise VulkanProbeError(f"{function.__name__} did not return a stable list")


def probe() -> list[TracingSupport]:
    """Load Vulkan 1.2 and inspect tracing extensions on each physical device."""
    vulkan = _load_vulkan()
    vulkan.vkCreateInstance.argtypes = [
        ct.POINTER(_InstanceCreateInfo),
        ct.c_void_p,
        ct.POINTER(ct.c_void_p),
    ]
    vulkan.vkCreateInstance.restype = ct.c_int32
    vulkan.vkDestroyInstance.argtypes = [ct.c_void_p, ct.c_void_p]
    vulkan.vkDestroyInstance.restype = None
    vulkan.vkEnumeratePhysicalDevices.argtypes = [
        ct.c_void_p,
        ct.POINTER(ct.c_uint32),
        ct.POINTER(ct.c_void_p),
    ]
    vulkan.vkEnumeratePhysicalDevices.restype = ct.c_int32
    vulkan.vkEnumerateDeviceExtensionProperties.argtypes = [
        ct.c_void_p,
        ct.c_char_p,
        ct.POINTER(ct.c_uint32),
        ct.POINTER(_ExtensionProperties),
    ]
    vulkan.vkEnumerateDeviceExtensionProperties.restype = ct.c_int32

    application = _ApplicationInfo(
        structure_type=VK_STRUCTURE_TYPE_APPLICATION_INFO,
        application_name=b"Quake II Vulkan probe",
        api_version=VK_API_VERSION_1_2,
    )
    create_info = _InstanceCreateInfo(
        structure_type=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
        application_info=ct.pointer(application),
    )
    instance = ct.c_void_p()
    _check(
        vulkan.vkCreateInstance(ct.byref(create_info), None, ct.byref(instance)),
        "vkCreateInstance",
    )
    try:
        devices = _enumerate(vulkan.vkEnumeratePhysicalDevices, ct.c_void_p, instance)
        return [
            TracingSupport.from_extensions(
                {
                    extension.name.decode("ascii")
                    for extension in _enumerate(
                        vulkan.vkEnumerateDeviceExtensionProperties,
                        _ExtensionProperties,
                        device,
                        None,
                    )
                }
            )
            for device in devices
        ]
    finally:
        vulkan.vkDestroyInstance(instance, None)


def main() -> int:
    """Report the tracing extensions required by each path."""
    try:
        devices = probe()
    except VulkanProbeError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    if not devices:
        sys.stderr.write("Vulkan reported no physical devices.\n")
        return 1

    for index, support in enumerate(devices):
        sys.stdout.write(f"Vulkan device {index}\n")
        for path, missing in (
            ("Ray query", support.missing_ray_query),
            ("Ray tracing pipeline", support.missing_ray_pipeline),
        ):
            status = ", ".join(sorted(missing))
            if missing:
                sys.stdout.write(f"  {path} missing {status}\n")
            else:
                sys.stdout.write(f"  {path} extensions advertised\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
