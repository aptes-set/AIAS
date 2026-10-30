"""多轮澄清测试（P1 Step 7）：最多 3 问、按严重度排序、能推断就不问。"""
from __future__ import annotations

from app.intent.clarify import MAX_QUESTIONS, build_clarifications, merge_answers


def _profile(**kw):
    base = {
        "targets": [],
        "tasks": [],
        "goals": [],
        "focus": [],
        "constraints": {},
        "credentials": [],
        "summary": {"headline": "", "detail": ""},
    }
    base.update(kw)
    return base


def test_never_more_than_three_questions():
    items = build_clarifications(_profile(), text="帮我测一下")
    assert len(items) == MAX_QUESTIONS


def test_empty_target_comes_first():
    items = build_clarifications(_profile(), text="帮我测一下")
    assert items[0]["id"] == "target"


def test_target_given_means_not_asked():
    items = build_clarifications(
        _profile(targets=[{"type": "url", "value": "https://app.test"}]),
        text="帮我测 https://app.test",
    )
    assert all(i["id"] != "target" for i in items)


def test_authorization_missing_is_asked():
    items = build_clarifications(
        _profile(targets=[{"type": "url", "value": "https://app.test"}]),
        text="帮我测 https://app.test",
    )
    assert any(i["id"] == "authorization" for i in items)


def test_authorized_text_suppresses_question():
    items = build_clarifications(
        _profile(targets=[{"type": "url", "value": "https://app.test"}]),
        text="已获得书面授权，授权编号 AUTH-1，测 https://app.test",
    )
    assert all(i["id"] != "authorization" for i in items)


def test_credentials_asked_only_when_task_needs_auth():
    """只有"确实要登录"的任务才问凭据；目标/授权/排除/成功标准都已有时才轮到它。"""
    complete = dict(
        targets=[{"type": "url", "value": "https://app.test"}],
        goals=["proof"],
        constraints={"read_only": True},
    )
    base_text = "已获得书面授权 AUTH-1，排除生产支付，只读，测 https://app.test"

    no_auth = build_clarifications(_profile(focus=["sqli"], **complete), text=base_text + " 的注入")
    assert all(i["id"] != "credentials" for i in no_auth)

    with_auth = build_clarifications(_profile(focus=["idor"], **complete), text=base_text + " 的越权")
    assert any(i["id"] == "credentials" for i in with_auth)
    assert len(with_auth) <= MAX_QUESTIONS


def test_each_question_has_why_and_assumption():
    items = build_clarifications(_profile(), text="帮我测一下")
    for item in items:
        assert item["question"]
        assert item["why"]
        assert item["assumption"]
        assert item["skippable"] is True


def test_max_questions_override():
    items = build_clarifications(_profile(), text="帮我测一下", max_questions=1)
    assert len(items) == 1


def test_merge_answers_marks_answered():
    items = build_clarifications(_profile(), text="帮我测一下")
    merged = merge_answers(items, {items[0]["id"]: "https://app.test"})
    assert merged[0]["answered"] is True
    assert merged[0]["answer"] == "https://app.test"
    assert merged[1]["answered"] is False


def test_intent_profile_contains_clarifications():
    from app.intent.planner import analyze_intent

    profile = analyze_intent("帮我测一下这个系统", target="", mode="auto")
    assert "clarifications" in profile
    assert len(profile["clarifications"]) <= MAX_QUESTIONS
