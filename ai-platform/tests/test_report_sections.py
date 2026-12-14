"""S1-05：报告章节映射 + 负结论章节 + B 系列 section 映射的验收用例。

这些用例都是**真断言**：跑的是 ``app.agent.report`` 的确定性渲染，
读的是 findings 的真实字段（status / severity / title / negative 理由 / evidence_ids），
不 mock 渲染、不 patch 断言对象。
"""
from __future__ import annotations

import pytest

from app.agent.report import (
    B_METRIC_SECTIONS,
    NOT_COLLECTED,
    SECTION_MAP,
    SECTION_ORDER,
    SECTION_TITLES,
    build_negative_section,
    finalize_from_task,
    render_sections,
    summarize_findings,
)


# --------------------------------------------------------------------------- #
# 1. SECTION_MAP：≥8 章，含 negative / refuted，B 系列指向真实章节
# --------------------------------------------------------------------------- #
def test_section_map_has_at_least_eight_sections_with_negative_and_refuted():
    assert len(SECTION_MAP) >= 8
    assert "negative" in SECTION_MAP
    assert "refuted" in SECTION_MAP
    assert set(SECTION_MAP) == set(SECTION_ORDER)

    orders = [entry["order"] for entry in SECTION_MAP.values()]
    assert orders == sorted(orders)
    assert orders == list(range(1, len(SECTION_MAP) + 1))

    for key, entry in SECTION_MAP.items():
        assert entry["key"] == key
        # 标题走常量，中英都要有
        assert entry["title_zh"] == SECTION_TITLES[key][0]
        assert entry["title_en"] == SECTION_TITLES[key][1]
        assert entry["title_zh"].strip()
        assert entry["title_en"].strip()
        # 每章必须写清内容来源
        assert entry["source"].strip()


def test_b_metric_sections_point_at_known_sections():
    assert sorted(B_METRIC_SECTIONS) == [f"b0{i}" for i in range(1, 9)]
    for metric, section in B_METRIC_SECTIONS.items():
        assert section in SECTION_MAP, f"{metric} 指到未登记章节 {section}"
    # 关键锚点：S1-08 / S1-10 的 bench 按这个读
    assert B_METRIC_SECTIONS["b01"] == "evidence"
    assert B_METRIC_SECTIONS["b02"] == "negative"
    assert B_METRIC_SECTIONS["b08"] == "compliance"


# --------------------------------------------------------------------------- #
# 2. 负结论：逐条列出被推翻的假设 + 每条 negative 理由
# --------------------------------------------------------------------------- #
class _Task:
    hint = "拿到flag"
    report = None
    events = [
        {"type": "thinking", "content": "先试 union 注入"},
        {"type": "tool_call", "name": "http_request"},
        {"type": "tool_result", "result": {"exchange_id": "42"}},
    ]
    tree = {
        "target": {"url": "http://target.local/", "user_intent": "找 flag"},
        "hypotheses": [
            {"id": "H1", "claim": "union 注入可读取 flag", "status": "exhausted",
             "evidence_ids": ["42"], "failure_count": 3},
            {"id": "H2", "claim": "jwt 可伪造 admin", "status": "verified",
             "evidence_ids": ["43"]},
        ],
        "edges": [
            {"id": "e:1", "from": "hyp:1", "to": "target:1", "relation": "pivot",
             "status": "exhausted", "claim": "union 注入可读取 flag",
             "reason": "payload 全部被 403 拦截，列数对齐失败",
             "evidence_ids": ["42"]},
        ],
    }


_REFUTED_FINDINGS = [
    {
        "id": "f1",
        "title": "登录接口存在布尔盲注",
        "vuln_type": "sqli",
        "location": "/api/login?user=",
        "severity": "high",
        "status": "refuted",
        "evidence_ids": ["ex-101", "ex-102"],
        "negative": [
            "布尔与时间盲注在 3 个参数上响应长度完全一致",
            "报错页被 WAF 统一改写，没有任何数据库指纹",
        ],
    },
    {
        "id": "f2",
        "title": "上传接口可直接解析 php",
        "severity": "medium",
        "status": "confirmed",
        "evidence_ids": ["ex-201"],
    },
]


def test_build_negative_section_lists_each_refuted_hypothesis_and_every_reason():
    out = build_negative_section(_REFUTED_FINDINGS)

    refuted = _REFUTED_FINDINGS[0]
    assert SECTION_TITLES["negative"][0] in out
    # 被推翻的假设标题必须逐条出现
    assert refuted["title"] in out
    # 每条 negative 理由都必须能查到（不是只断言非空）
    for reason in refuted["negative"]:
        assert reason in out
    # 反证证据要绑定出来
    for evidence_id in refuted["evidence_ids"]:
        assert evidence_id in out
    # confirmed 的发现不能混进负结论
    assert _REFUTED_FINDINGS[1]["title"] not in out
    assert "refuted" in out
    # 计数口径（共检查 2 项，其中 1 项被推翻）
    assert "2 项 finding" in out
    assert "1 项被推翻" in out


def test_build_negative_section_never_returns_blank_and_reports_check_count():
    items = [
        {"id": "c1", "title": "疑似越权读取他人订单", "status": "candidate",
         "severity": "medium"},
        {"id": "c2", "title": "疑似 JWT 未校验签名", "status": "inconclusive"},
    ]
    out = build_negative_section(items)

    assert out.strip()
    assert "无被推翻假设" in out
    # 检查计数必须带出来（N=2），且给出候选未定条数
    assert "已检查 2 项" in out
    assert "2 项候选未定" in out
    assert items[0]["title"] not in out  # 候选没被推翻，不进负结论条目

    empty = build_negative_section([])
    assert "无被推翻假设" in empty
    assert "已检查 0 项" in empty


# --------------------------------------------------------------------------- #
# 3. render_sections：按 SECTION_MAP 顺序产出，缺数据标“未采集”
# --------------------------------------------------------------------------- #
def test_render_sections_marks_not_collected_instead_of_silently_skipping():
    findings = [{"id": "f9", "title": "疑似命令注入", "status": "candidate"}]
    rendered = render_sections(findings)

    assert list(rendered) == list(SECTION_ORDER)
    # 没有任何 evidence_ids 也没有 events → evidence 章节必须是“未采集”
    assert NOT_COLLECTED in rendered["evidence"]
    assert SECTION_TITLES["evidence"][0] in rendered["evidence"]
    # refuted：没有任何被推翻假设 → 未采集
    assert NOT_COLLECTED in rendered["refuted"]
    # negative 永远有内容，不给“未采集”
    assert NOT_COLLECTED not in rendered["negative"]
    assert "无被推翻假设" in rendered["negative"]
    # summary 真读了 findings：candidate 1
    assert "candidate 1" in rendered["summary"]
    assert "疑似命令注入" in rendered["findings"]

    # 未登记的 key 也要显式标记，不许静默丢
    partial = render_sections(findings, sections=["negative", "nope"])
    assert list(partial) == ["negative", "nope"]
    assert NOT_COLLECTED in partial["nope"]


def test_render_sections_only_requested_subset_in_map_order():
    rendered = render_sections(_REFUTED_FINDINGS, task=_Task(),
                              sections=["appendix", "negative", "summary"])
    assert list(rendered) == ["summary", "negative", "appendix"]
    assert "登录接口存在布尔盲注" in rendered["negative"]
    assert "b01→evidence" in rendered["appendix"]
    assert "http_request" in rendered["appendix"]


# --------------------------------------------------------------------------- #
# 4. summarize_findings：真读 status / severity 字段
# --------------------------------------------------------------------------- #
def test_summarize_findings_counts_statuses_and_highest_severity():
    findings = [
        {"title": "a", "status": "confirmed", "severity": "high"},
        {"title": "b", "status": "verified", "severity": "critical"},
        {"title": "c", "status": "candidate", "severity": "low"},
        {"title": "d", "status": "inconclusive", "severity": "中危"},
        {"title": "e", "status": "refuted", "severity": "medium"},
        {"title": "f", "status": "error"},
    ]
    stats = summarize_findings(findings)

    assert stats["total"] == 6
    assert stats["confirmed"] == 2  # confirmed + verified
    assert stats["candidate"] == 2  # candidate + inconclusive
    assert stats["refuted"] == 1
    assert stats["other"] == 1  # error
    assert stats["highest_severity"] == "critical"
    assert stats["highest_severity_count"] == 1
    # "中危" 归一成 medium，所以 medium 计数是 medium + 中危 = 2
    assert stats["severity_counts"]["medium"] == 2
    assert stats["unknown_severity"] == 1
    assert "confirmed 2" in stats["headline"]

    # 没有任何 severity 时最高严重度是显式的 insufficient_data，不是 ""
    empty = summarize_findings([])
    assert empty["highest_severity"] == ""
    assert "insufficient_data" in empty["headline"]


# --------------------------------------------------------------------------- #
# 5. finalize_from_task：真跑一次，负结论章节必须在输出里（既有内容不许坏）
# --------------------------------------------------------------------------- #
def test_finalize_from_task_appends_negative_section():
    out = finalize_from_task(_Task(), "用户主动停止")

    negative_title = SECTION_TITLES["negative"][0]
    assert negative_title in out
    assert out.count(negative_title) == 1
    # 被推翻的假设与原因来自 tree 的 pivot 边
    assert "union 注入可读取 flag" in out
    assert "payload 全部被 403 拦截，列数对齐失败" in out
    # 既有行为保持：收尾头、五位一体、已验证假设、exchange 编号
    assert "收尾原因：用户主动停止" in out
    assert "## 五位一体分析" in out
    assert "### 已验证假设" in out
    assert "jwt 可伪造 admin" in out
    assert "42" in out
    # 负结论追加在末尾，不插到正文中间
    assert out.rstrip().endswith("后续步骤不应重复尝试同一条路径。")


# --------------------------------------------------------------------------- #
# 6. 非法结构：给出可读错误（不是静默当空）
# --------------------------------------------------------------------------- #
def test_invalid_findings_structure_raises_readable_error():
    with pytest.raises(TypeError) as exc:
        summarize_findings("not-a-list")
    message = str(exc.value)
    assert "findings 必须是 list[dict]" in message
    assert "str" in message

    with pytest.raises(TypeError) as exc:
        render_sections([{"title": "ok"}, "bad-item"])
    assert "findings[1] 必须是 dict" in str(exc.value)
    assert "str" in str(exc.value)

    with pytest.raises(TypeError):
        build_negative_section([{"status": "refuted"}, 42])

    with pytest.raises(TypeError):
        render_sections([], sections=123)
