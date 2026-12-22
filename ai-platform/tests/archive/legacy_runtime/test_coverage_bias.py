"""EXP-01..03 / DEV-03 单测：探索偏置（覆盖度提示 + 停滞给具体端点）。

这里测的是"决策上下文里到底多了什么"，以及"这些提示只提示、不强制"：

1. 已探测端点按 **path 归一化**（``/api/users/1`` 与 ``/api/users/2`` 是同一面）；
2. 未探测候选从已抓 HTML/JS 的 ``href/src/action`` 与路径字面量里提取，
   并且剔掉已经打过的；
3. 连续 2 步同一 path → 停滞提示（带具体未探测端点，见 ``stagnation.py``）；
4. 提示可关（``include_coverage=False`` / ``RUNTIME_COVERAGE_ENABLED=0``），
   关掉后 projection 形状不变（只是 coverage 空）；
5. 同一 path 连续 10 步不会把上下文搞崩（不强制换工具 → 不出死循环）。
"""
from __future__ import annotations

import json

import pytest

from app.runtime import projection as projection_module
from app.runtime import stagnation
from app.runtime.projection import normalize_path, project


def _observation(url: str, body: str = "", links: list[str] | None = None) -> dict:
    return {
        "tool": "http_request",
        "ok": True,
        "data": {
            "status": 200,
            "url": url,
            "body_preview": body,
            "links": links or [],
        },
    }


STEP_PAGE = (
    '<html><body>'
    '<a href="/step1">start</a>'
    '<script src="/static/app.js"></script>'
    '<script>fetch("/api/orders/1"); const next = "/api/admin/users";</script>'
    "</body></html>"
)


# --------------------------------------------------------------------------- #
# EXP-01 归一化
# --------------------------------------------------------------------------- #
def test_normalize_path_folds_ids_and_drops_query():
    assert normalize_path("http://h:1/api/users/1?x=2") == "/api/users/{id}"
    assert normalize_path("/api/users/42") == "/api/users/{id}"
    assert normalize_path("api/users/42/") == "/api/users/{id}"
    assert normalize_path("http://h/") == "/"
    assert normalize_path("") == ""
    assert normalize_path("/api/orders/2b7f0c1d-1111-2222-3333-444455556666") == (
        "/api/orders/{id}"
    )


# --------------------------------------------------------------------------- #
# EXP-02 已探测 / 未探测候选
# --------------------------------------------------------------------------- #
def test_coverage_lists_explored_and_unexplored_from_html_and_js():
    context = {
        "observations": [
            _observation("http://lab:18191/", STEP_PAGE, ["/step1", "/login"]),
            _observation("http://lab:18191/step1"),
        ],
        "budget": {"steps": 2},
    }
    result = project(context, max_chars=10**6)
    coverage = result["coverage"]

    assert coverage["explored"] == ["/", "/step1"]
    # /step1 打过 → 不在候选里；HTML 的 href/src 和 JS 里的路径都要出现
    assert "/step1" not in coverage["unexplored"]
    assert "/static/app.js" in coverage["unexplored"]
    assert "/api/orders/{id}" in coverage["unexplored"]
    assert "/api/admin/users" in coverage["unexplored"]
    assert "/login" in coverage["unexplored"]


def test_coverage_is_empty_without_observations():
    result = project(None, max_chars=10**6)
    assert result["coverage"] == {"explored": [], "unexplored": []}


def test_coverage_can_be_switched_off(monkeypatch):
    context = {"observations": [_observation("http://lab/", STEP_PAGE)]}
    off = project(context, max_chars=10**6, include_coverage=False)
    assert off["coverage"] == {"explored": [], "unexplored": []}
    monkeypatch.setenv(projection_module.ENV_COVERAGE, "0")
    assert project(context, max_chars=10**6)["coverage"] == {
        "explored": [], "unexplored": []
    }


# --------------------------------------------------------------------------- #
# EXP-03 停滞提示
# --------------------------------------------------------------------------- #
def test_stagnation_hint_after_two_steps_on_the_same_path():
    same = [
        _observation("http://lab:18191/api/users/1"),
        _observation("http://lab:18191/api/users/2"),
    ]
    coverage = project({"observations": same}, max_chars=10**6)["coverage"]
    assert coverage["stagnation"]["path"] == "/api/users/{id}"
    assert coverage["stagnation"]["steps"] == 2
    assert "停滞" in coverage["stagnation"]["hint"]


def test_stagnation_hint_not_triggered_on_distinct_paths():
    distinct = [
        _observation("http://lab:18191/"),
        _observation("http://lab:18191/login"),
    ]
    coverage = project({"observations": distinct}, max_chars=10**6)["coverage"]
    assert "stagnation" not in coverage


def test_stagnation_hint_names_concrete_unexplored_endpoints():
    observations = [
        _observation("http://lab:18191/api/users/1", STEP_PAGE),
        _observation("http://lab:18191/api/users/2", STEP_PAGE),
    ]
    coverage = project({"observations": observations}, max_chars=10**6)["coverage"]
    hint = coverage["stagnation"]["hint"]
    assert "/api/admin/users" in hint, hint
    assert "未探测候选" in hint


def test_stagnation_module_renders_endpoints():
    text = stagnation.hint_text(3, ["/a", "/b", "/a"])
    assert "换假设" in text and "换工具族" in text
    assert "/a" in text and "/b" in text


def test_observe_keeps_unexplored_for_next_hint():
    state, event = stagnation.observe(
        stagnation.empty_state(), [], limit=3, unexplored=["/api/admin/users"]
    )
    assert event is None
    assert state["unexplored"] == ["/api/admin/users"]
    state, event = stagnation.observe(state, [], limit=3, unexplored=["/api/admin/users"])
    state, event = stagnation.observe(state, [], limit=3, unexplored=["/api/admin/users"])
    assert event is not None
    assert "/api/admin/users" in event["hint"]
    assert event["unexplored"] == ["/api/admin/users"]
    # 从任务上下文读回后提示依然具体
    restored = stagnation.load_state(stagnation.merge({}, state))
    assert "/api/admin/users" in stagnation.hint_active(restored, 3)


# --------------------------------------------------------------------------- #
# EXP-03 不强制换工具：同一 path 连续 10 步仍可收敛
# --------------------------------------------------------------------------- #
def test_ten_steps_on_one_path_stay_bounded_and_hinted():
    observations = [
        _observation(f"http://lab:18191/api/users/{index}", STEP_PAGE)
        for index in range(10)
    ]
    result = project(
        {"observations": observations, "budget": {"steps": 10, "max_steps": 2000}},
        max_chars=2000,
    )
    assert "target" in result and "budget" in result
    assert len(json.dumps(result, ensure_ascii=False)) <= 2000
    assert result["coverage"]["stagnation"]["steps"] == 10


# --------------------------------------------------------------------------- #
# 偏置效果：离线回放（不跑真 LLM）
# --------------------------------------------------------------------------- #
def _agent_pick(context: dict, last: dict, *, seeded: int) -> str:
    """一个极简"模型"：优先跟未探测候选，其次重复页面上现有的链接。

    这不是路由策略——它模拟的是"上下文里有没有可选的下一步"。没有 coverage
    时模型只能看到当前页面上的链接，于是在同一批端点上打转。
    """
    coverage = context.get("coverage") or {}
    candidates = [item for item in coverage.get("unexplored") or [] if item]
    if not candidates:
        links = (last.get("data") or {}).get("links") or []
        candidates = [normalize_path(item) for item in links if item]
        candidates = candidates[seeded % len(candidates):] + candidates[:seeded % len(candidates)] if candidates else []
    return candidates[0] if candidates else ""


def _agent_run(*, include_coverage: bool, seeded: int) -> list[str]:
    pages = {
        "/": _observation(
            "http://lab:18191/", STEP_PAGE, ["/step1", "/login"]
        ),
    }
    last = pages["/"]
    observations = [last]
    visited = ["/"]
    for _ in range(4):
        context = project(
            {"observations": observations, "budget": {"steps": len(visited)}},
            max_chars=10**6,
            include_coverage=include_coverage,
        )
        nxt = _agent_pick(context, last, seeded=seeded)
        if not nxt or nxt in visited:
            break
        visited.append(nxt)
        last = _observation(f"http://lab:18191{nxt}", "", [])
        observations.append(last)
    return visited


def test_coverage_bias_raises_reachable_endpoint_count():
    with_hint = [len(_agent_run(include_coverage=True, seeded=seed)) for seed in range(3)]
    without = [len(_agent_run(include_coverage=False, seeded=seed)) for seed in range(3)]
    assert all(count <= 2 for count in without), without
    assert sum(1 for count in with_hint if count >= 3) >= 2, with_hint
    assert max(with_hint) > max(without)
