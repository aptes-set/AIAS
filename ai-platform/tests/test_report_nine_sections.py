"""P5 九段报告纯函数测试（契约 §3）。

覆盖：九段齐全/顺序固定、无数据写 insufficient_data、含 PoC 段（request/response/复现/
期望/confidence/evidence_ids）、无证据 confirmed 被过滤、正文无 thinking、five_lens 结构。
"""
from __future__ import annotations

import re

from app.report.nine_sections import (
    FIVE_LENS_KEYS,
    SECTION_TITLES,
    compose_report,
    scrub_reasoning,
)

TITLES = [title for _, title in SECTION_TITLES]


def _tree(**overrides):
    tree = {
        "target": {"base_url": "http://lab.local:18100", "stack": "fastapi"},
        "hypotheses": [
            {"id": "h-1", "claim": "GraphQL introspection 开启", "dimension": "business",
             "status": "verified", "confidence": 0.9, "evidence_ids": ["ev-1"]},
            {"id": "h-2", "claim": "kid 路径遍历", "dimension": "authz",
             "status": "open", "confidence": 0.4, "evidence_ids": []},
        ],
        "attempts": [
            {"id": "a-1", "tool": "http_request", "status": "success",
             "hypothesis_id": "h-1", "created_at": "2026-12-09T03:00:00"},
        ],
        "edges": [
            {"from": "h-1", "to": "h-2", "type": "pivot", "status": "candidate",
             "precondition": "introspection 可用", "effect": "拿到 mutation 清单",
             "confidence": 0.5, "evidence_ids": ["ev-1"]},
        ],
    }
    tree.update(overrides)
    return tree


def _sample_data(**overrides):
    data = {
        "task": {"id": "t-1", "target_url": "http://lab.local:18100", "mode": "continuous",
                 "state": "stopped", "authorization_ref": "ENG-2026-001"},
        "scope": {"hosts": ["lab.local"], "ports": [18100],
                  "tool_locks": ["http_request", "oob_probe"]},
        "context": {"budget": {"steps": 2000, "seconds": 21600, "tokens": 8000000},
                    "steps": 12, "seconds": 340, "tokens": 12000},
        "tree": _tree(),
        "attempts": [{"id": "a-1", "tool": "http_request", "status": "success",
                      "hypothesis_id": "h-1", "created_at": "2026-12-09T03:00:00"}],
        "evidence": [
            {"id": "ev-1", "type": "http_exchange", "source": "POST /graphql",
             "summary": "introspection 返回 200", "payload": {"status": 200}},
            {"id": "ev-2", "type": "js_bundle", "source": "GET /app.js",
             "summary": "发现隐藏 API", "payload": {"line": "debug"}},
            {"id": "ev-3", "type": "session", "source": "login", "summary": "token"},
        ],
        "findings": [
            {"id": "f-1", "title": "GraphQL introspection 开放", "severity": "medium",
             "status": "confirmed", "evidence_ids": ["ev-1"], "poc_id": "p-1",
             "remediation": "生产环境关闭 introspection"},
        ],
        "pocs": [
            {"id": "p-1", "finding_id": "f-1", "name": "graphql introspection",
             "request_raw": "POST /graphql HTTP/1.1\nHost: lab.local",
             "response_raw": "HTTP/1.1 200 OK\n\n{\"data\":{\"__schema\":{}}}",
             "reproduce_steps": ["1) 取 token", "2) 发 introspection 查询"],
             "expected_result": "返回 __schema.types 非空", "evidence_ids": ["ev-1"],
             "confidence": "high", "verified": 1},
        ],
        "claims": [{"id": "c-1", "claim_key": "gql", "statement": "introspection enabled",
                    "status": "supported"}],
        "experiments": [{"id": "e-1", "method": "http", "outcome": "inconclusive",
                         "summary": "idor 不稳定"}],
        "kind": "final",
        "reason": "模型 ready_to_report",
    }
    data.update(overrides)
    return data


def _section_body(markdown: str, title: str) -> str:
    marker = f"## {title}"
    start = markdown.index(marker)
    rest = markdown[start + len(marker):]
    nxt = rest.find("\n## ")
    return rest if nxt < 0 else rest[:nxt]


def test_nine_sections_present_and_ordered():
    result = compose_report(_sample_data())
    markdown = result["markdown"]

    positions = [markdown.index(f"## {title}") for title in TITLES]
    assert positions == sorted(positions), "九段顺序必须与契约 §3 一致"
    assert len(re.findall(r"^## ", markdown, re.M)) == 9, "多出/缺少二级标题"

    assert [item["key"] for item in result["sections"]] == [key for key, _ in SECTION_TITLES]
    assert [item["title"] for item in result["sections"]] == TITLES
    assert [item["order"] for item in result["sections"]] == list(range(1, 10))


def test_empty_data_writes_insufficient_data_per_section():
    markdown = compose_report({})["markdown"]
    for title in TITLES:
        body = _section_body(markdown, title)
        assert "insufficient_data：" in body, f"第「{title}」段缺数据时未写 insufficient_data"


def test_partial_data_does_not_fabricate_findings_or_chain():
    markdown = compose_report({
        "task": {"id": "t-9", "target_url": "http://x.local"},
        "kind": "incomplete",
        "reason": "用户 stop",
    })["markdown"]
    detail = _section_body(markdown, "五、发现详情")
    chain = _section_body(markdown, "六、攻击链")
    assert "insufficient_data：task_finding 与 task_poc 均为空" in detail
    assert "insufficient_data：task_tree 中没有 chain" in chain


def test_poc_section_has_request_response_steps_expected_confidence_evidence():
    markdown = compose_report(_sample_data())["markdown"]
    detail = _section_body(markdown, "五、发现详情")

    for token in ("request 摘要", "response 摘要", "复现步骤", "期望结果",
                  "confidence：high", "evidence_ids"):
        assert token in detail, f"PoC 段缺 {token}"
    assert "POST /graphql HTTP/1.1" in detail
    assert "HTTP/1.1 200 OK" in detail
    assert "`ev-1`" in detail
    assert "1. 取 token" in detail
    assert "2. 发 introspection 查询" in detail


def test_confirmed_without_evidence_is_filtered_out():
    markdown = compose_report({
        "task": {"id": "t-2", "target_url": "http://x.local"},
        "findings": [{"id": "f-9", "title": "NO_EVIDENCE_FINDING", "severity": "high",
                      "status": "confirmed", "evidence_ids": []}],
        "kind": "final",
    })["markdown"]
    assert "NO_EVIDENCE_FINDING" not in markdown
    assert "无证据" in markdown
    assert "insufficient_data：没有 finding 数据" in _section_body(markdown, "八、风险与修复建议")


def test_five_lens_contract_shape():
    lens = compose_report(_sample_data())["five_lens"]
    assert set(lens) == set(FIVE_LENS_KEYS)
    for key, value in lens.items():
        assert set(value) == {"verdict", "evidence_ids", "confidence"}, key
        assert 0.0 <= float(value["confidence"]) <= 1.0
        assert isinstance(value["evidence_ids"], list)
    assert lens["code_audit"]["verdict"].startswith("insufficient_data") is False  # 有 js_bundle 证据
    assert "ev-2" in lens["code_audit"]["evidence_ids"]

    empty = compose_report({})["five_lens"]
    for key, value in empty.items():
        assert value["verdict"].startswith("insufficient_data"), key
        assert value["confidence"] == 0.0


def test_dataflow_needs_three_exchanges():
    one = compose_report(_sample_data(evidence=[
        {"id": "ev-1", "type": "http_exchange", "summary": "1"},
    ]))["five_lens"]["dataflow"]
    assert one["verdict"].startswith("insufficient_data")

    many = compose_report(_sample_data(evidence=[
        {"id": f"ev-{index}", "type": "http_exchange", "summary": str(index)}
        for index in range(1, 4)
    ]))["five_lens"]["dataflow"]
    assert many["verdict"].startswith("insufficient_data") is False
    assert many["confidence"] > 0


def test_report_never_contains_thinking():
    data = _sample_data(
        tree=_tree(thinking="SECRET_REASONING_MUST_NOT_LEAK"),
        events=[{"type": "thinking", "content": "SECRET_REASONING_MUST_NOT_LEAK"}],
        reason="SECRET_REASONING_MUST_NOT_LEAK",
    )
    markdown = compose_report(data)["markdown"]
    assert "SECRET_REASONING_MUST_NOT_LEAK" not in markdown
    assert "thinking" not in markdown.lower()
    assert "<thinking>" not in markdown


def test_scrub_reasoning_removes_blocks_and_lines():
    dirty = "<thinking>秘密推理</thinking>\n## 一、执行摘要\nthinking: 不要出现\n正文保留\n"
    cleaned = scrub_reasoning(dirty)
    assert "秘密推理" not in cleaned
    assert "不要出现" not in cleaned
    assert "正文保留" in cleaned


def test_budget_section_renders_table_numbers():
    body = _section_body(compose_report(_sample_data())["markdown"], "三、运行策略与预算")
    assert "| 项目 | 预算 | 实际 | 剩余 |" in body
    assert "| 步数 | 2000 | 12 | 1988 |" in body
    assert "| token | 8000000 | 12000 | 7988000 |" in body


def test_conclusion_marks_incomplete_with_reason():
    body = _section_body(compose_report({
        "task": {"id": "t-3"},
        "evidence": [{"id": "ev-1", "type": "http_exchange", "summary": "x"}],
        "kind": "incomplete",
        "reason": "预算耗尽",
    })["markdown"], "九、结论与后续动作")
    assert "**incomplete**" in body
    assert "预算耗尽" in body
