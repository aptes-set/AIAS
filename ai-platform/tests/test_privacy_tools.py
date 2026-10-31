"""P5 Privacy 工具测试：PII/密钥扫描与脱敏证据。"""
from __future__ import annotations

from app.agent.executor import TOOL_NAMES
from app.agent.privacy_tools import scan_pii


def test_scan_pii_masks_secrets():
    out = scan_pii("a@corp.test AKIAABCDEFGHIJKLMNOP")
    assert out["count"] == 2
    assert out["risk"] == "high"
    masked = " ".join(f["masked"] for f in out["findings"])
    assert "AKIAABCDEFGHIJKLMNOP" not in masked
    assert "a@corp.test" not in masked


def test_scan_pii_clean():
    out = scan_pii("hello world")
    assert out["count"] == 0
    assert out["risk"] == "info"


def test_privacy_tools_registered():
    assert {"privacy_text_scan", "privacy_file_scan"} <= TOOL_NAMES
