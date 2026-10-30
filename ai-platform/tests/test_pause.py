"""M5 暂停/恢复测试。"""
from __future__ import annotations

import asyncio

import pytest

import app.agent.executor as executor_mod
from app.agent.task_registry import TaskRegistry
from app.collector.captcha import detect_captcha
from app.collector.spec import ResponseSpec


# ---------- captcha 检测 ----------

def test_detect_captcha_hit_with_input():
    resp = ResponseSpec(
        status=200,
        body='<form><input name="captchaCode"/><img src="/captcha.png"></form>',
    )
    out = detect_captcha(resp)
    assert out is not None
    assert out["reason"] == "captcha"
    assert out["payload"]["inputName"] == "captchaCode"


def test_detect_captcha_miss_normal_page():
    resp = ResponseSpec(status=200, body="<html><body>Hello</body></html>")
    assert detect_captcha(resp) is None


def test_detect_captcha_miss_non_200():
    resp = ResponseSpec(status=404, body="captcha not found")
    assert detect_captcha(resp) is None


def test_detect_captcha_miss_keyword_only():
    # 有 "captcha" 文案但没有 input/img，不触发
    resp = ResponseSpec(status=200, body="<p>Please solve captcha later</p>")
    assert detect_captcha(resp) is None


# ---------- TaskRegistry 暂停/恢复 ----------

@pytest.fixture
def registry(tmp_path):
    # tmp_path 是空目录，无需 load_from_disk；TaskRegistry 构造已 mkdir
    return TaskRegistry(str(tmp_path))


@pytest.mark.asyncio
async def test_mark_paused_and_resume(registry):
    task = registry.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    ok = registry.mark_paused(
        task.task_id, reason="captcha",
        payload={"inputName": "captchaCode"},
        hint="请输入验证码", timeout_sec=5,
    )
    assert ok is True
    info = registry.pause_info(task.task_id)
    assert info is not None
    assert info["pauseReason"] == "captcha"
    assert info["pausePayload"]["inputName"] == "captchaCode"

    # 后台延迟 0.05s 后恢复
    async def delayed_resume():
        await asyncio.sleep(0.05)
        registry.mark_resumed(task.task_id, {"resumeType": "captcha", "payload": {"captchaCode": "AB12"}})

    asyncio.create_task(delayed_resume())
    data = await registry.wait_resume(task.task_id, timeout_sec=3)
    assert data is not None
    assert data["payload"]["captchaCode"] == "AB12"
    assert registry.pause_info(task.task_id) is None  # 已恢复


@pytest.mark.asyncio
async def test_wait_resume_timeout(registry):
    task = registry.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    registry.mark_paused(task.task_id, "captcha", {}, "", timeout_sec=1)
    data = await registry.wait_resume(task.task_id, timeout_sec=0.1)
    assert data is None


@pytest.mark.asyncio
async def test_mark_resumed_on_non_paused(registry):
    task = registry.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    # 没有先 pause，mark_resumed 返回 True（幂等），但 pause_info 仍 None
    ok = registry.mark_resumed(task.task_id, {"x": 1})
    assert ok is True
    assert registry.pause_info(task.task_id) is None


# ---------- executor: http_request 验证码检测 ----------

class FakeEngineCaptcha:
    def __init__(self, resp):
        self._resp = resp

    async def execute(self, spec, user_id=0, task_id=""):
        return self._resp


class FakeStore:
    def current(self, user_id=0):
        return None

    def get(self, sid, user_id=0):
        return None


@pytest.mark.asyncio
async def test_http_request_returns_pause(monkeypatch):
    resp = ResponseSpec(
        status=200,
        body='<form><input name="captchaCode"/><img src="/captcha.png"></form>',
    )
    monkeypatch.setattr("app.collector.http_engine.get_engine", lambda: FakeEngineCaptcha(resp), raising=True)
    monkeypatch.setattr("app.collector.session.get_store", lambda: FakeStore(), raising=True)

    from app.agent.executor import execute_tool
    res = await execute_tool("http_request", {"method": "GET", "url": "http://t/login"}, user_id=1, task_id="t")
    assert "__pause__" in res
    assert res["__pause__"]["reason"] == "captcha"
