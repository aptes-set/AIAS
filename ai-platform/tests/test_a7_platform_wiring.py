"""A7-02 regression suite: platform tools/custom tools/tool usage wiring."""
from __future__ import annotations

from app.agent.manifest import all_manifests
from app.agent.platform_tools import PLATFORM_HANDLERS, PLATFORM_TOOL_SCHEMAS
from app.kernel.registry import get_spec, registered_names
from app.runtime.tool_custom import custom_tool_manifests
from app.runtime.tool_usage import MemoryToolUsageStore, tool_usage_stats


def test_platform_schemas_handlers_and_kernel_registration():
    names = {s["function"]["name"] for s in PLATFORM_TOOL_SCHEMAS}
    assert names == set(PLATFORM_HANDLERS)
    assert names == {"container_image_scan", "k8s_benchmark",
                     "mcp_list_tools", "mcp_call"}
    registered = registered_names()
    assert names <= registered
    for name in names:
        spec = get_spec(name)
        assert spec is not None and callable(spec.handler)


def test_platform_tools_visible_in_manifests_with_schema():
    manifests = {m["name"]: m for m in all_manifests()}
    for name in ("container_image_scan", "k8s_benchmark", "mcp_list_tools", "mcp_call"):
        assert name in manifests
        schema = manifests[name]["input_schema"]
        assert schema.get("properties")


def test_custom_tool_manifests_and_usage_stats_shape():
    assert callable(custom_tool_manifests)
    assert isinstance(custom_tool_manifests(), list)
    store = MemoryToolUsageStore()
    store.record({"tool": "container_image_scan", "task_id": "t1", "ok": True,
                  "elapsed_ms": 12.0, "error": "", "kind": "platform", "at": 1.0})
    stats = tool_usage_stats(store=store)
    assert stats["total_calls"] == 1
    assert stats["tools"][0]["tool"] == "container_image_scan"
