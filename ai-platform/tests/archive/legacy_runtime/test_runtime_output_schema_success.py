"""回归：**成功的** core 工具输出必须通过自己的 output_schema。

背景（2026-12-09 复核发现）：`normalize()` 成功时把 error 设成 None，而 core 工具的
output_schema 把 error 声明成 string → 每次成功调用都被 runtime 判成
`ok=False, error="output_schema_invalid"`。模型因此以为工具失败，attempt 也被记成 failed。

这组用例守住：成功结果 schema 干净；失败结果仍然 ok=False 且保留原始错误。
"""
from __future__ import annotations

import pytest

from app.agent.manifest import manifest_for
from app.agent.observation import normalize
from app.runtime.schema import validate_args

CORE_SAMPLES = [
    ("finding_create", {"ok": True, "finding_id": "11111111-1111-1111-1111-111111111111"}),
    ("http_request", {"status_code": 200, "url": "http://lab/healthz", "ok": True}),
    ("tree_update", {"ok": True, "tree_version": 3}),
    ("execute_code", {"exit_code": 0, "stdout": "ok", "language": "java"}),
    ("evidence_get", {"ok": True, "evidence_ids": ["EV-1"]}),
]


@pytest.mark.parametrize("tool,raw", CORE_SAMPLES)
def test_successful_core_tool_output_validates_cleanly(tool, raw):
    observation = normalize(tool, raw)
    errors = validate_args((manifest_for(tool) or {}).get("output_schema"), observation)
    assert errors == [], f"{tool}: {errors[:4]}"
    assert observation["ok"] is True
    assert observation["error"] == ""


def test_failed_tool_keeps_its_error_and_is_marked_not_ok():
    observation = normalize("finding_create", {"error": "finding_create code=409: POC_REQUIRED"})
    errors = validate_args((manifest_for("finding_create") or {}).get("output_schema"), observation)
    assert errors == []
    assert observation["ok"] is False
    assert "POC_REQUIRED" in observation["error"]
