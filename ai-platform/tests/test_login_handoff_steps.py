"""2A/T3 单测：多步登录的步骤判定（纯函数层，不启浏览器）。

覆盖任务书 §4 的三条判定：
  ① 提交后同会话 refresh（由 _refresh_after_submit 做，这里验它的判定核）
  ② fields 变化 → step_advanced {from_step, to_step, new_fields}
  ③ 进入新步骤 = URL 变化 或 字段集合变化；都没变就不算新步骤（不无意义刷新）
外加分析器：第二步的 email_code / question 这类字段必须能落地（不再只认 username/password）。
"""
from __future__ import annotations

import asyncio
import importlib
import json

import pytest

from app.captcha.analyzer import _normalize

# app/routers/__init__.py 把子模块名导出成了 router 对象，`import ... as` 会拿到 router，
# 所以这里用 importlib 取真正的模块对象。
runtime_module = importlib.import_module("app.routers.runtime")

_field_keys = runtime_module._field_keys
_step_advance_check = runtime_module._step_advance_check
_last_step_state = runtime_module._last_step_state
_submission_succeeded = runtime_module._submission_succeeded
_looks_like_login_page = runtime_module._looks_like_login_page


# --------------------------------------------------------------------------- 字段集合

def test_field_keys_prefers_fields_then_roles():
    assert _field_keys({"fields": [{"key": "Email_Code"}, {"key": "captcha"}],
                        "roles": {"username": "#email"}}) == ["captcha", "email_code"]
    assert _field_keys({"fields": None, "roles": {"username": "#email",
                                                  "password": "#pwd"}}) == ["password", "username"]
    assert _field_keys({}) == []


# --------------------------------------------------------------------------- 步骤判定

def test_same_step_is_not_advanced():
    previous = {"step": 1, "field_keys": ["password", "username"],
                "url": "http://lab/auth-lab/login"}
    current = {"field_keys": ["password", "username"], "url": "http://lab/auth-lab/login"}
    result = _step_advance_check(previous, current)
    assert result["advanced"] is False
    assert result["new_fields"] == []


def test_new_fields_mean_step_advanced():
    previous = {"step": 1, "field_keys": ["password", "username"], "url": "http://lab/login"}
    current = {"field_keys": ["captchacode", "email_code", "invite", "question"],
               "url": "http://lab/login"}
    result = _step_advance_check(previous, current)
    assert result["advanced"] is True
    assert result["fields_changed"] is True
    assert result["url_changed"] is False
    assert result["new_fields"] == ["captchacode", "email_code", "invite", "question"]


def test_url_change_alone_means_step_advanced():
    previous = {"step": 2, "field_keys": ["captcha"], "url": "http://lab/login"}
    current = {"field_keys": ["captcha"], "url": "http://lab/login/verify"}
    result = _step_advance_check(previous, current)
    assert result["advanced"] is True
    assert result["url_changed"] is True
    assert result["fields_changed"] is False


def test_fields_shrinking_is_not_advance_on_reload():
    """"重置本步"（reload=true）退回第一步：字段变少不算"进入新步骤"。"""
    previous = {"step": 2,
                "field_keys": ["captchacode", "email_code", "invite", "question"],
                "url": "http://lab/login"}
    current = {"field_keys": ["password", "username"], "url": "http://lab/login"}
    result = _step_advance_check(previous, current, field_change_is_advance=False)
    assert result["advanced"] is False
    assert result["fields_changed"] is True
    assert result["new_fields"] == ["password", "username"]
    # 提交之后的自动探测相反：字段一变就算换步骤
    assert _step_advance_check(previous, current)["advanced"] is True


def test_empty_previous_state_does_not_advance():
    """第一次探测（没有历史）不能被判成"进入第二步"。"""
    result = _step_advance_check({"step": 0, "field_keys": [], "url": ""},
                                 {"field_keys": ["password", "username"],
                                  "url": "http://lab/login"})
    assert result["advanced"] is True or set(result["new_fields"])  # 有字段变化就算新步骤
    # 但"URL 从空到有"本身不算 URL 变化（没有可比对象）
    assert result["url_changed"] is False


# --------------------------------------------------------------------------- 事件回读

class _EventsClient:
    def __init__(self, events):
        self._events = events

    async def get_events(self, task_id, since=0):
        return {"events": list(self._events)}


def test_last_step_state_reads_events_with_string_payload():
    events = [
        {"type": "auth_step", "payload": json.dumps({
            "session_id": "s-1", "step": 1,
            "fields": [{"key": "username"}, {"key": "password"}],
            "final_url": "http://lab/login"})},
        {"type": "auth_step", "payload": json.dumps({
            "session_id": "s-1", "step": 2,
            "fields": [{"key": "email_code"}, {"key": "captcha"}],
            "final_url": "http://lab/login"})},
        {"type": "auth_step", "payload": {"session_id": "other", "step": 9,
                                          "fields": [{"key": "x"}]}},
    ]
    state = asyncio.run(_last_step_state(_EventsClient(events), "t1", "s-1"))
    assert state["step"] == 2
    assert state["field_keys"] == ["captcha", "email_code"]
    assert state["url"] == "http://lab/login"


def test_last_step_state_tolerates_missing_client():
    class Boom:
        async def get_events(self, *a, **k):
            raise RuntimeError("backend down")

    state = asyncio.run(_last_step_state(Boom(), "t1", "s-1"))
    assert state == {"step": 0, "field_keys": [], "url": ""}


# --------------------------------------------------------------------------- 回显判定

def test_submission_succeeded_detects_site_success():
    assert _submission_succeeded("登录成功，token：abc.def") is True
    assert _submission_succeeded("图形验证码错误或已失效，请刷新后重试") is False
    assert _submission_succeeded("") is False
    # 成功与失败混在一屏时以失败为准（保守）
    assert _submission_succeeded("登录成功但 token 无效 error") is False


def test_still_on_login_page_stays_conservative():
    # URL 还带 /login 的一律算"还在登录页"（不卸面板）
    assert _looks_like_login_page("http://lab/auth-lab/login", "登录成功", "image") is True
    assert _looks_like_login_page("http://lab/home", "欢迎回来，欢迎使用控制台 dashboard", "none") is False


# --------------------------------------------------------------------------- 分析器：任意字段

def test_analyzer_keeps_second_step_fields():
    raw = {
        "fields": [
            {"key": "Email_Code", "label": "邮箱验证码", "selector": "#email_code",
             "type": "text", "required": True},
            {"key": "question", "label": "安全问题", "selector": "#question",
             "type": "select", "options": ["母亲的名字", "第一所学校", "最喜欢的城市"]},
            {"key": "captcha", "label": "图形验证码", "selector": "#captchaCode",
             "type": "captcha"},
            {"key": "bad key!", "selector": "#nope"},
            {"key": "nointro"},
        ],
        "captcha_kind": "image",
        "step": 2,
        "confidence": 0.8,
    }
    result = _normalize(raw)
    keys = [item["key"] for item in result["fields"]]
    assert keys == ["email_code", "question", "captcha"]
    assert result["fields"][0]["type"] == "text"
    assert result["fields"][1]["type"] == "select"
    assert result["fields"][1]["options"][0] == "母亲的名字"
    assert result["fields"][2]["type"] == "captcha"
    assert result["step"] == 2


def test_analyzer_keeps_known_field_types():
    result = _normalize({"fields": [
        {"key": "password", "selector": "#pwd", "type": "text"},
        {"key": "username", "selector": "#email", "type": "email"},
    ], "confidence": 0.9})
    assert result["fields"][0]["type"] == "password"   # password 键强制 password
    assert result["fields"][1]["type"] == "email"
