"""B4-01 regression suite: notify template preview + existing silence/priority primitives."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.notify.notifier import SilenceWindow
from app.notify.notify_models import NotifyError
from app.notify.notify_preview import preview_template
from app.notify.notify_priority import PriorityScheduler
from app.notify.notify_templates import TemplateError, default_body_template


def test_preview_default_and_custom_templates():
    res = preview_template("webhook", context={"target": "https://x.test", "task_name": "T1"})
    assert res["ok"] is True and res["channel_kind"] == "webhook"
    assert "https://x.test" in res["body"] and "T1" in res["body"]
    assert res["subject"] == ""  # webhook 没有默认 subject

    email = preview_template("email", context={"target": "https://x.test"})
    assert email["ok"] is True and "[AIAS]" in email["subject"]
    assert "{{target}}" not in email["body"]
    assert default_body_template("webhook") in res["body_template"]

    custom = preview_template("wecom", template="任务 {{task_name}} 状态 {{event_kind}}",
                              context={"task_name": "渗透任务"})
    assert custom["ok"] is True and "渗透任务" in custom["body"]
    assert "-" in custom["body"]  # 未提供的白名单变量用默认占位


def test_preview_reports_template_errors():
    missing = preview_template("webhook", template="{{target}} {{unknown_var}}")
    assert missing["ok"] is False and "unknown_var" in missing["missing"]
    assert "白名单" in missing["error"] or "变量" in missing["error"]
    malformed = preview_template("webhook", template="{{target")
    assert malformed["ok"] is False and "未闭合" in malformed["error"]
    with pytest.raises(NotifyError):
        preview_template("not-a-channel", template="x")


def test_preview_http_route_and_existing_primitives():
    notify_api = importlib.import_module("app.routers.notify_api")
    app = FastAPI()
    app.include_router(notify_api.router)
    client = TestClient(app)
    res = client.post("/api/v1/notify/templates/preview",
                      json={"kind": "email", "template": "Hi {{task_name}}",
                            "context": {"task_name": "T"}})
    # router 无前缀，按 notify_api 实际挂载路径请求
    if res.status_code == 404:
        res = client.post("/notify/templates/preview",
                          json={"kind": "email", "template": "Hi {{task_name}}",
                                "context": {"task_name": "T"}})
    assert res.status_code == 200, res.text
    assert res.json()["body"] == "Hi T"
    bad = client.post("/notify/templates/preview", json={"kind": "nope"})
    assert bad.status_code == 422

    # B4 既有的静默/优先级原语仍在（模板预览不改变投递策略）
    window = SilenceWindow(clock=lambda: 100.0)
    allowed, wait = window.allow("k", window=60, now=100.0)
    assert allowed is True and wait == 0
    allowed2, suppressed = window.allow("k", window=60, now=110.0)
    assert allowed2 is False and suppressed == 1
    assert PriorityScheduler is not None
