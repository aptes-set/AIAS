"""P2-07 Adapter schema v2 校验测试。

覆盖：合法/非法 adapter、字段 key 重复、mapping 悬空引用、transitions 悬空、
id 与文件名不一致、registry strict 模式报错与日志、以及"现有 adapters 全部合法"。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from app.auth import registry
from app.auth.schema import AdapterError, assert_valid_adapter, validate_adapter

ADAPTER_DIR = Path(__file__).resolve().parents[1] / "app" / "auth" / "adapters"


def base_adapter() -> dict[str, Any]:
    """两步骤 + 验证码 + 发送验证码的最小合法 adapter。"""
    return {
        "id": "demo-login",
        "label": "演示登录",
        "login_url": "/demo",
        "version": 2,
        "browser": {"fallback": True, "mode": "host", "biometric_markers": ["刷脸", "face"]},
        "steps": [
            {
                "id": "credentials",
                "title": "账号密码",
                "fields": [
                    {"key": "email", "label": "邮箱", "label_orig": "Email", "type": "email", "required": True},
                    {"key": "password", "label": "密码", "label_orig": "Password", "type": "password", "required": True},
                ],
            },
            {
                "id": "verify",
                "title": "二次验证",
                "fields": [
                    {"key": "captchaCode", "label": "图形验证码", "label_orig": "Captcha", "type": "captcha", "required": True},
                    {"key": "email_code", "label": "邮箱验证码", "label_orig": "Email code", "type": "sms_code", "required": True},
                    {"key": "invite", "label": "邀请码", "label_orig": "Invite", "type": "text", "required": False},
                ],
            },
        ],
        "captcha": {"endpoint": "/demo/captcha", "id_field": "captcha_id", "image_field": "image", "refreshable": True},
        "send_code": {
            "label": "发送邮箱验证码",
            "endpoint": "/demo/send-code",
            "method": "POST",
            "mapping": {"email": "values.email"},
            "cooldown_seconds": 30,
        },
        "submit": {
            "endpoint": "/demo/login",
            "method": "POST",
            "step_param": "step",
            "mapping": {
                "email": "values.email",
                "password": "values.password",
                "captchaId": "captcha.id",
                "captchaCode": "values.captchaCode",
                "email_code": "values.email_code",
                "invite": "values.invite",
            },
            "success": {"path": "ok", "equals": True},
            "transitions": [
                {"from": "credentials", "when": {"path": "next", "equals": "verify"}, "to": "verify"}
            ],
        },
    }


# --------------------------------------------------------------------------- #
# 合法基线 + 现有 adapter
# --------------------------------------------------------------------------- #
def test_base_adapter_is_valid():
    assert validate_adapter(base_adapter(), filename="demo-login.json") == []


def test_shipped_adapters_all_valid():
    """仓库内所有 adapter 必须通过校验（防止配置漂移）。"""
    files = sorted(ADAPTER_DIR.glob("*.json"))
    assert files, "adapters 目录为空"
    problems: dict[str, list[str]] = {}
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = validate_adapter(data, filename=path.name)
        if items:
            problems[path.name] = items
    assert problems == {}


def test_lab_adapter_is_two_step():
    data = json.loads((ADAPTER_DIR / "lab-login.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in data["steps"]] == ["credentials", "verify"]
    assert data["captcha"]["endpoint"] == "/auth-lab/captcha"
    assert data["captcha"]["id_field"] == "captcha_id"
    assert data["send_code"]["endpoint"] == "/auth-lab/send-code"
    assert data["submit"]["transitions"][0]["when"] == {"path": "next", "equals": "verify"}


# --------------------------------------------------------------------------- #
# 非法 adapter
# --------------------------------------------------------------------------- #
def test_missing_required_keys():
    data = base_adapter()
    for key in ("steps", "submit", "version"):
        data.pop(key)
    problems = validate_adapter(data)
    assert any("steps" in p for p in problems)
    assert any("submit" in p for p in problems)
    assert any("version" in p for p in problems)


def test_wrong_version():
    data = base_adapter() | {"version": 1}
    assert any("version" in p for p in validate_adapter(data))


def test_id_must_match_filename():
    problems = validate_adapter(base_adapter(), filename="other.json")
    assert problems and "文件名" in problems[0]


def test_duplicate_field_key_across_steps():
    data = base_adapter()
    data["steps"][1]["fields"].append(
        {"key": "email", "label": "邮箱2", "label_orig": "Email2", "type": "email", "required": False}
    )
    problems = validate_adapter(data)
    assert any("key 重复" in p and "email" in p for p in problems)


def test_mapping_dangling_field_reference():
    data = base_adapter()
    data["submit"]["mapping"]["nickname"] = "values.nickname"  # 没有 nickname 字段
    assert any("不存在的字段" in p and "nickname" in p for p in validate_adapter(data))


def test_mapping_captcha_ref_requires_captcha_block():
    data = base_adapter()
    data.pop("captcha")
    data["steps"][1]["fields"] = [f for f in data["steps"][1]["fields"] if f["type"] != "captcha"]
    data["submit"]["mapping"].pop("captchaId")
    data["submit"]["mapping"].pop("captchaCode")
    data["submit"]["mapping"]["captchaId"] = "captcha.id"
    problems = validate_adapter(data)
    assert any("captcha" in p and "captchaId" in p for p in problems)


def test_transition_target_missing():
    data = base_adapter()
    data["submit"]["transitions"][0]["to"] = "sms"
    assert any("to" in p and "sms" in p for p in validate_adapter(data))


def test_transition_source_missing():
    data = base_adapter()
    data["submit"]["transitions"][0]["from"] = "unknown-step"
    assert any("from" in p and "unknown-step" in p for p in validate_adapter(data))


def test_transition_when_requires_equals():
    data = base_adapter()
    data["submit"]["transitions"][0]["when"] = {"path": "next"}
    assert any("equals" in p for p in validate_adapter(data))


def test_invalid_field_type():
    data = base_adapter()
    data["steps"][0]["fields"][0]["type"] = "username"
    assert any("type 非法" in p for p in validate_adapter(data))


def test_select_requires_options():
    data = base_adapter()
    data["steps"][1]["fields"].append(
        {"key": "question", "label": "安全问题", "label_orig": "Question", "type": "select", "required": True}
    )
    assert any("options" in p for p in validate_adapter(data))


def test_assert_valid_raises_with_all_problems():
    data = base_adapter()
    data["steps"][0]["fields"][0]["type"] = "bad"
    data["submit"]["mapping"]["x"] = "values.x"
    with pytest.raises(AdapterError) as excinfo:
        assert_valid_adapter(data, filename="demo-login.json")
    assert len(excinfo.value.problems) >= 2


def test_browser_biometric_markers_type():
    data = base_adapter()
    data["browser"]["biometric_markers"] = "刷脸"
    assert any("biometric_markers" in p for p in validate_adapter(data))


# --------------------------------------------------------------------------- #
# registry 层
# --------------------------------------------------------------------------- #
@pytest.fixture
def tmp_adapter_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_ADAPTER_DIR", str(tmp_path))
    yield tmp_path
    monkeypatch.delenv("AUTH_ADAPTER_DIR", raising=False)
    registry.reload()


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_load_all_strict_raises_and_logs(tmp_adapter_dir: Path, caplog: pytest.LogCaptureFixture):
    _write(tmp_adapter_dir / "demo-login.json", base_adapter())
    bad = base_adapter() | {"id": "broken-login"}
    bad["steps"][0]["fields"][1]["type"] = "nope"
    _write(tmp_adapter_dir / "broken-login.json", bad)

    caplog.set_level(logging.INFO, logger="app.auth.registry")
    with pytest.raises(registry.AdapterConfigError) as excinfo:
        registry.load_all(strict=True)
    assert "broken-login" in str(excinfo.value)
    # 每个问题都要落日志，便于运维定位
    assert any("broken-login" in record.message or "broken-login" in record.getMessage()
               for record in caplog.records if record.levelno >= logging.ERROR)


def test_load_all_non_strict_skips_invalid(tmp_adapter_dir: Path, caplog: pytest.LogCaptureFixture):
    _write(tmp_adapter_dir / "demo-login.json", base_adapter())
    bad = base_adapter() | {"id": "broken-login"}
    bad.pop("submit")
    _write(tmp_adapter_dir / "broken-login.json", bad)

    caplog.set_level(logging.WARNING, logger="app.auth.registry")
    adapters = registry.load_all(strict=False)
    assert set(adapters) == {"demo-login"}


def test_registry_summary_contains_steps(tmp_adapter_dir: Path):
    _write(tmp_adapter_dir / "demo-login.json", base_adapter())
    registry.reload()
    items = registry.list_adapters()
    assert len(items) == 1
    summary = items[0]
    assert summary["id"] == "demo-login"
    assert summary["version"] == 2
    assert [s["id"] for s in summary["steps"]] == ["credentials", "verify"]
    # v1 兼容字段仍在
    assert [f["key"] for f in summary["fields"]] == ["email", "password"]
    assert summary["has_captcha"] is True
    assert summary["has_send_code"] is True


def test_get_adapter_unknown_id(tmp_adapter_dir: Path):
    _write(tmp_adapter_dir / "demo-login.json", base_adapter())
    registry.reload()
    with pytest.raises(KeyError):
        registry.get_adapter("nope")


def test_reload_restores_real_adapters(tmp_adapter_dir: Path):
    _write(tmp_adapter_dir / "demo-login.json", base_adapter())
    registry.reload()
    assert [a["id"] for a in registry.list_adapters()] == ["demo-login"]
    # 夹具 teardown 会恢复真实目录；这里手动验证一次
    import os

    os.environ.pop("AUTH_ADAPTER_DIR", None)
    registry.reload()
    assert {"aias-local", "lab-login"} <= {a["id"] for a in registry.list_adapters()}
