"""The Vulkan probe can interpret device extensions without a driver."""

from quake2.client.renderer.vulkan.probe import TracingSupport


def test_ray_query_device_does_not_require_pipeline_extensions() -> None:
    support = TracingSupport.from_extensions(
        {
            "VK_KHR_acceleration_structure",
            "VK_KHR_deferred_host_operations",
            "VK_KHR_ray_query",
        }
    )

    assert not support.missing_ray_query
    assert support.missing_ray_pipeline == {
        "VK_KHR_pipeline_library",
        "VK_KHR_ray_tracing_pipeline",
    }


def test_advertising_tracing_is_insufficient_without_acceleration_structures() -> None:
    support = TracingSupport.from_extensions(
        {
            "VK_KHR_deferred_host_operations",
            "VK_KHR_pipeline_library",
            "VK_KHR_ray_query",
            "VK_KHR_ray_tracing_pipeline",
        }
    )

    assert support.missing_ray_query == {"VK_KHR_acceleration_structure"}
    assert support.missing_ray_pipeline == {"VK_KHR_acceleration_structure"}
