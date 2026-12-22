"""S3-02 压实单测：minor 折叠 / major 四段式 + digest / liveness 三态 / cooldown。

覆盖卡片要求的全部条目：

  · minor：重复事件被折叠、总量下降、摘要里的计数对得上（不是只检查"有个函数"）；
  · major：四段式摘要齐全；digest 的
    total / open / verifying / exhausted / duplicate / frontier / attempts
    与输入逐项一致 —— **这就是门禁 S3-02 要的 digest 测试**；
  · liveness：active / stalled / compactable 三态各一条，用三种不同的事件流换来三个不同
    的结论（真判定，不是常量返回），并断言判定依据（重复率/停滞步数/证据步数）；
  · cooldown：刚压过 → 不再压；超过冷却 → 可压；连压上限生效；自定义冷却步数生效；
    另外验证 ``cold`` 闸门：还在长新证据的活跃流，即使材料和冷却都满足也不压；
  · 压实率可测：同长度上下文压实后 token 估算下降 ≥ 阈值（写死期望区间 0.6~0.95）；
  · 极值：空事件 / 20 万字符的超长事件 / 预算小于最小块 都不炸；
  · 反例：非法预算、非法事件结构、非法 state 显式报错（不静默压出空壳）。

本文件只碰纯函数：不联网、不读时钟、不 patch 任何东西，重复跑结果完全一样。
"""
from __future__ import annotations

import pytest

from app.runtime.compaction import (
    COOLDOWN_STEPS,
    MAX_CONSECUTIVE_RUNS,
    InvalidBudgetError,
    InvalidEventError,
    InvalidStateError,
    apply_compaction,
    compaction_decision,
    compress_view,
    liveness,
    major_compact,
    minor_compact,
    should_compact,
)

DUP_TEXT = "timeout after 30s (attempt failed, retrying same payload)"
SECTIONS = {"state", "proven", "refuted", "frontier"}


# ---------------------------------------------------------------- 事件流构造
def _dup_events(count: int, *, start: int = 1, text: str = DUP_TEXT) -> list[dict]:
    """同工具同参数重复调用 = 最典型的低价值事件（会被折成一行）。"""
    return [{"step": start + i, "tool": "http.get", "args": {"url": "http://target/login"},
             "text": text, "status": "error"} for i in range(count)]


def _evidence_events(count: int, *, start: int, prefix: str = "E") -> list[dict]:
    """每步都带**新证据** = 高价值事件（无论重复与否都不许折）。"""
    return [{"step": start + i, "tool": "http.post", "args": {"url": f"http://target/api/{i}"},
             "evidence_ids": [f"{prefix}{i}"], "text": f"found parameter id={i}"}
            for i in range(count)]


def _recent_dup_stream() -> list[dict]:
    """12 次重复调用 + 6 步新证据 = 18 步（minor 的主用例）。"""
    return _dup_events(12) + _evidence_events(6, start=13)


def _cold_stream() -> list[dict]:
    """6 步新证据 + 24 次重复调用 = 30 步；尾巴全是重复 → 冷、可压。"""
    return _evidence_events(6, start=1) + _dup_events(24, start=7)


def _active_stream() -> list[dict]:
    """20 次无产出的导航 + 20 步新证据，签名全不重复 → 活跃（还在长，不压）。"""
    out: list[dict] = []
    for i in range(20):
        out.append({"step": 2 * i + 1, "tool": "browser.nav",
                    "args": {"url": f"http://target/p{i}"},
                    "text": "page loaded no new finding"})
        out.append({"step": 2 * i + 2, "tool": "http.get", "args": {"url": f"http://target/x{i}"},
                    "evidence_ids": [f"V{i}"], "text": f"new evidence v{i}"})
    return out


def _compactable_stream() -> list[dict]:
    """每组「1 步新证据 + 3 次同一探测」，尾巴只连着 3 条重复 → 可压实但不停滞。"""
    out: list[dict] = []
    step = 1
    for i in range(6):
        out.append({"step": step, "tool": "http.post", "args": {"url": f"http://target/api/{i}"},
                    "evidence_ids": [f"E{i}"], "text": f"found id={i}"})
        step += 1
        for _ in range(3):
            out.append({"step": step, "tool": "http.get", "args": {"url": "http://target/probe"},
                        "text": "no change"})
            step += 1
    return out


def _cold_state(*, step: int = 200, last_step: int = 0, runs: int = 0, generation: int = 0,
                budget: int = 6000) -> dict:
    return {"task_id": "cold", "step": step, "budget": budget, "events": _cold_stream(),
            "attempts": [], "facts": [], "frontier": [],
            "compaction": {"last_step": last_step, "runs": runs, "generation": generation}}


def _major_state(*, step: int = 180, budget: int = 4000, last_step: int = 120,
                 runs: int = 1, generation: int = 1) -> dict:
    """一份"历史里既有结论、也有僵局、还有待验证方向"的真实探索状态。"""
    return {
        "task_id": "T-42", "step": step, "budget": budget, "events": _cold_stream(),
        "attempts": [
            {"id": "H1", "hypothesis": "登录接口存在 bool 注入", "status": "exhausted",
             "tries": 3, "reason": "三种引号均被过滤", "evidence": ["E1", "E2"]},
            {"id": "H2", "hypothesis": "上传接口可绕扩展名", "status": "open",
             "tries": 2, "evidence": ["E3"]},
            {"id": "H3", "hypothesis": "管理后台弱口令", "status": "verifying",
             "tries": 1, "evidence": ["E4"]},
            {"id": "H4", "hypothesis": "旧 CVE 路径穿越", "status": "duplicate",
             "tries": 1, "reason": "与 H1 同源"},
            {"id": "H5", "hypothesis": "JWT none 算法", "status": "refuted",
             "tries": 1, "reason": "服务端强制 alg 白名单"},
        ],
        "facts": [
            {"id": "F1", "claim": "响应时间随 sleep 5 增大 → 存在延时注入", "status": "proven",
             "confidence": "observed", "evidence": ["E1", "E2"]},
            {"id": "F2", "claim": "/admin/api 返回 401", "status": "proven",
             "confidence": "inferred", "evidence": ["E5"]},
            {"id": "F3", "claim": "Upload 只校验 Content-Type", "status": "refuted",
             "confidence": "observed", "evidence": ["E6"]},
        ],
        "frontier": ["继续验证上传绕扩展名 .php.jpg"],
        "compaction": {"last_step": last_step, "runs": runs, "generation": generation},
    }


def _bulk_major_state() -> dict:
    """体积压力 3 倍预算 + 尾巴重复 → compress_view 必须走 major 回源重写。"""
    events = [{"step": i + 1, "tool": "http.get", "args": {"url": f"http://target/big{i}"},
               "evidence_ids": [f"B{i}"], "text": "x" * 160} for i in range(10)]
    events += [{"step": 11 + i, "tool": "http.post", "args": {"url": "http://target/same"},
                "text": "y" * 160} for i in range(10)]
    return {
        "task_id": "bulk", "step": 300, "budget": 300, "events": events,
        "attempts": [{"id": "H1", "hypothesis": "注入", "status": "open", "tries": 2,
                      "evidence": ["B1"]}],
        "facts": [{"id": "F1", "claim": "存在延时注入", "status": "proven",
                   "confidence": "observed", "evidence": ["B0", "B1"]}],
        "frontier": ["继续 x"],
        "compaction": {"last_step": 0, "runs": 0, "generation": 0},
    }


# ---------------------------------------------------------------- minor
def test_minor_folds_repeated_calls_and_counts():
    """同工具同参数的连续调用被折成一行；首条不算重复（它提供了调用上下文）。"""
    result = minor_compact(_recent_dup_stream(), keep_last=4)
    counts = result["counts"]
    assert counts["duplicate"] == 11        # 12 次同调用：首条 silent，其余 11 条重复
    assert counts["silent"] == 1
    assert counts["fold_lines"] == 1
    assert counts["folded"] == 11
    fold = result["folds"][0]
    assert fold["count"] == 11
    assert (fold["first_step"], fold["last_step"]) == (2, 12)
    assert "http.get" in fold["text"] and "timeout" in fold["text"]   # 摘要内容来自输入
    assert result["tokens_after"] < result["tokens_before"]


def test_minor_folds_heartbeat_runs():
    """纯心跳空转整段折掉；带证据的调用原样保留。"""
    events = [{"step": i + 1, "tool": "heartbeat", "kind": "heartbeat", "text": "tick"}
              for i in range(5)]
    events.append({"step": 6, "tool": "shell.exec", "args": {"cmd": "ls"},
                   "text": "exit 0 no output"})
    events.append({"step": 7, "tool": "http.get", "args": {"url": "http://target/x"},
                   "evidence_ids": ["E9"], "text": "200 ok"})
    result = minor_compact(events, keep_last=1)
    assert result["counts"]["heartbeat"] == 5
    assert result["counts"]["folded"] == 5
    assert result["folds"][0]["text"].startswith("[折叠 x5]")
    assert "tick" in result["folds"][0]["text"]
    assert result["tokens_after"] < result["tokens_before"]


def test_minor_keeps_recent_window_verbatim():
    """最近 keep_last 步逐字保留（hot 尾巴不折），折叠只发生在更早的部分。"""
    events = _recent_dup_stream()
    result = minor_compact(events, keep_last=4)
    raw_steps = {item["step"] for item in result["view"] if item["kind"] == "raw"}
    assert {15, 16, 17, 18} <= raw_steps
    assert not any(item["kind"] == "fold" and item["last_step"] >= 15
                   for item in result["view"])
    assert result["keep_last"] == 4


def test_minor_counts_reconcile_with_digest():
    """总量守恒：raw + folded == total（没触发归档时），digest 与 counts 对得上。"""
    result = minor_compact(_recent_dup_stream(), keep_last=4)
    counts, digest = result["counts"], result["digest"]
    assert counts["total"] == 18
    assert counts["kept"] + counts["folded"] == counts["total"]
    assert digest["events"] == counts["total"]
    assert digest["folded"] == counts["folded"]
    assert digest["kept"] == counts["kept"]
    assert digest["archived"] == 0
    assert digest["saved_tokens"] == result["tokens_before"] - result["tokens_after"] > 0
    assert digest["reduction"] == result["reduction"]


# ---------------------------------------------------------------- minor 极值/反例
def test_minor_empty_events_is_safe():
    result = minor_compact([])
    assert result["view"] == [] and result["text"] == ""
    assert result["tokens_before"] == result["tokens_after"] == 0
    assert result["digest"]["events"] == 0
    assert minor_compact(None)["counts"]["total"] == 0


def test_minor_huge_event_does_not_blow_the_budget():
    """20 万字符的单条事件：截断降级把体积压回预算内，不炸也不爆。"""
    result = minor_compact([{"step": 1, "tool": "http.get",
                             "args": {"url": "http://target/h"}, "text": "z" * 200_000}])
    assert result["tokens_before"] > 40_000
    assert result["tokens_after"] < result["tokens_before"]
    assert result["budget_met"] is True


def test_minor_budget_below_min_block_is_survivable():
    """预算比最小块（K=2）还小：降级链会归档老条目，但不丢来源、不抛异常。"""
    result = minor_compact(_dup_events(6), keep_last=0, budget=10)
    assert result["budget_met"] is False       # 物理上压不进 10 token，如实报告
    assert result["view"] and result["text"]
    assert result["tokens_after"] < result["tokens_before"]
    assert result["digest"]["archived"] >= 1   # 归档行带计数，来源可回溯


def test_minor_rejects_illegal_event_structure():
    with pytest.raises(InvalidEventError):
        minor_compact([{"step": 1, "evidence_ids": {"not": "a list"}}])
    with pytest.raises(InvalidEventError):
        minor_compact([{"step": "3"}])
    with pytest.raises(InvalidEventError):
        minor_compact([{"step": 1, "tokens": -1}])
    with pytest.raises(InvalidEventError):
        minor_compact([42])
    with pytest.raises(InvalidEventError):
        minor_compact("not-a-stream")


def test_minor_rejects_illegal_budget():
    for bad in (0, -5, 3.5, "6000", True):
        with pytest.raises(InvalidBudgetError):
            minor_compact([], budget=bad)


# ---------------------------------------------------------------- major
def test_major_four_sections_always_present():
    """四段式（状态/已证实/已证伪/前沿）永远齐全，空的那段写「无」。"""
    result = major_compact(_major_state(), budget=4000)
    assert set(result["sections"]) == SECTIONS
    for title in ("状态", "已证实", "已证伪", "前沿"):
        assert f"## {title}" in result["text"]
    assert result["sections"]["proven"] and result["sections"]["refuted"]
    assert result["sections"]["frontier"]
    assert result["tokens_after"] < result["tokens_before"]        # B-8：真的变小
    blank = major_compact({"step": 0})
    assert set(blank["sections"]) == SECTIONS
    assert "（无）" in blank["text"]


def test_major_digest_counts_match_input():
    """digest 的每个计数字段都必须与输入逐项一致（门禁 S3-02 的核心断言）。"""
    state = _major_state()
    digest = major_compact(state, budget=4000)["digest"]
    attempts, facts, events = state["attempts"], state["facts"], state["events"]
    statuses = [item["status"] for item in attempts]

    for key in ("total", "open", "verifying", "exhausted", "duplicate", "frontier",
                "attempts"):
        assert key in digest
    assert digest["total"] == len(attempts) == 5
    assert digest["open"] == statuses.count("open") == 1
    assert digest["verifying"] == statuses.count("verifying") == 1
    assert digest["exhausted"] == statuses.count("exhausted") == 1
    assert digest["duplicate"] == statuses.count("duplicate") == 1
    assert digest["refuted"] == statuses.count("refuted") == 1
    assert digest["attempts"] == sum(item["tries"] for item in attempts) == 8
    assert digest["frontier"] == len(state["frontier"]) == 1
    assert digest["events"] == len(events) == 30
    assert digest["steps"] == state["step"] == 180
    assert digest["generation"] == state["compaction"]["generation"] + 1 == 2

    evidence = set()
    for record in attempts + facts:
        evidence.update(record.get("evidence") or [])
    for event in events:
        evidence.update(event.get("evidence_ids") or [])
    assert digest["evidence"] == len(evidence) == 7


def test_major_digest_frontier_evidence_and_duplicates():
    state = _major_state()
    digest = major_compact(state, budget=4000)["digest"]
    assert digest["duplicate_events"] == 23      # 24 次同调用里 23 次算重复（首条 silent）
    assert digest["frontier"] == 1
    assert digest["evidence"] == 7
    assert digest["attempts"] == 8


def test_major_digest_signature_tracks_content_changes():
    first = major_compact(_major_state(), budget=4000)["digest"]["signature"]
    again = major_compact(_major_state(), budget=4000)["digest"]["signature"]
    assert first == again and len(first) == 16          # 同输入同签名（无随机/无时钟）
    changed = _major_state()
    changed["facts"][0] = {**changed["facts"][0], "status": "refuted"}
    assert major_compact(changed, budget=4000)["digest"]["signature"] != first


def test_major_summary_lines_come_from_input():
    """摘要不是空壳：每条结论都能在输入里找到原文与来源 id。"""
    result = major_compact(_major_state(), budget=4000)
    proven = "\n".join(result["sections"]["proven"])
    refuted = "\n".join(result["sections"]["refuted"])
    frontier = "\n".join(result["sections"]["frontier"])
    assert "响应时间随 sleep 5 增大" in proven
    assert "#E1" in proven and "observed" in proven
    assert "Upload 只校验 Content-Type" in refuted
    assert "登录接口存在 bool 注入" in refuted          # exhausted 的假设进"已证伪"
    assert "继续验证上传绕扩展名" in frontier
    assert "上传接口可绕扩展名" in frontier              # open 的假设进"前沿"


def test_major_reuses_unchanged_signature():
    """§5.3：内容没变 → 复用上一份 body 且代次不涨（不重新压未变的块）。"""
    state = _major_state()
    first = major_compact(state, budget=4000)
    comp = dict(state["compaction"])
    comp.update({"digest": dict(first["digest"]), "text": first["text"],
                 "sections": first["sections"],
                 "generation": first["digest"]["generation"]})
    second = major_compact({**state, "compaction": comp}, budget=4000)
    assert second["reused"] is True
    assert second["digest"]["signature"] == first["digest"]["signature"]
    assert second["digest"]["generation"] == first["digest"]["generation"]


def test_major_tiny_budget_trims_but_keeps_sections():
    """预算极小时先丢已证伪/已证实，状态段与前沿段永远保留。"""
    result = major_compact(_major_state(), budget=60)
    assert result["truncated"] is True
    assert set(result["sections"]) == SECTIONS
    assert result["sections"]["state"] and result["sections"]["frontier"]
    assert len(result["sections"]["proven"]) == 1
    assert result["tokens_after"] < result["tokens_before"]


# ---------------------------------------------------------------- liveness 三态
def test_liveness_active_stream():
    info = liveness({"step": 500, "budget": 100000, "events": _active_stream(),
                     "compaction": {}})
    assert info["state"] == "active"
    assert info["cold"] is False
    assert info["duplicate_rate"] == 0.0
    assert info["foldable"] == 20          # 有可折材料，但流还在长 → 先不压
    assert info["evidence_steps"] >= 1


def test_liveness_stalled_stream():
    info = liveness(_cold_state())
    assert info["state"] == "stalled"
    assert info["cold"] is True
    assert info["trailing_no_progress"] >= 6
    assert info["duplicate_rate"] == 1.0


def test_liveness_compactable_stream():
    info = liveness({"step": 120, "budget": 6000, "events": _compactable_stream(),
                     "compaction": {}})
    assert info["state"] == "compactable"
    assert info["cold"] is True
    assert info["duplicate_rate"] >= 0.5
    assert 1 <= info["trailing_no_progress"] < 6
    assert info["foldable"] >= 4


# ---------------------------------------------------------------- cooldown
def test_cooldown_blocks_within_window():
    state = _cold_state(step=200, last_step=195, runs=0)
    decision = compaction_decision(state)
    assert decision["allowed"] is False
    assert decision["in_cooldown"] is True
    assert decision["steps_since_last"] == 5
    assert decision["blocked_by"] == ["cooldown"]
    assert should_compact(state) is False


def test_cooldown_expires_after_configured_steps():
    expired = _cold_state(step=200, last_step=100, runs=1)
    assert should_compact(expired) is True          # 100 步 ≥ 默认冷却 60 步
    assert COOLDOWN_STEPS == 60
    short = _cold_state(step=110, last_step=104, runs=0)
    assert should_compact(short, cooldown_steps=5) is True
    assert should_compact(short, cooldown_steps=10) is False


def test_cooldown_run_cap_stops_back_to_back():
    capped = _cold_state(step=400, last_step=0, runs=MAX_CONSECUTIVE_RUNS)
    decision = compaction_decision(capped)
    assert decision["allowed"] is False
    assert decision["blocked_by"] == ["run_cap"]
    assert should_compact(capped) is False
    print_ = _cold_state(step=400, last_step=0, runs=MAX_CONSECUTIVE_RUNS - 1)
    assert should_compact(print_) is True


def test_cooldown_cold_gate_rejects_active_stream():
    """活水闸门：冷却与材料都满足，但流还在长新证据 → 不压（liveness 真的参与了判定）。"""
    state = {"task_id": "live", "step": 500, "budget": 100000,
             "events": _active_stream(), "attempts": [], "facts": [], "frontier": [],
             "compaction": {"last_step": 0, "runs": 0, "generation": 0}}
    decision = compaction_decision(state)
    assert decision["checks"]["cooldown"] is True
    assert decision["checks"]["material"] is True
    assert decision["checks"]["cold"] is False
    assert decision["blocked_by"] == ["cold"]
    assert should_compact(state) is False


# ---------------------------------------------------------------- compress_view
def test_compress_view_mode_none_when_blocked():
    state = {"step": 30, "budget": 6000, "events": _recent_dup_stream(),
             "compaction": {"last_step": 0}}
    view = compress_view(state, budget=6000)
    assert view["mode"] == "none"
    assert view["saved_tokens"] == 0
    assert len(view["view"]) == len(_recent_dup_stream())
    assert view["digest"] == {}
    assert view["reason"].startswith("blocked:")


def test_compress_view_minor_saves_tokens():
    state = _cold_state()
    view = compress_view(state, budget=6000)
    assert view["mode"] == "minor"
    assert view["saved_tokens"] > 0
    assert view["tokens_after"] < view["tokens_before"]
    assert view["digest"]["folded"] >= 1
    assert "\n".join(view["lines"]) == view["text"]


def test_compress_view_major_returns_digest_and_savings():
    view = compress_view(_bulk_major_state(), budget=300)
    assert view["mode"] == "major"
    for key in ("total", "open", "verifying", "exhausted", "duplicate", "frontier",
                "attempts"):
        assert key in view["digest"]
    assert view["digest"]["total"] == 1
    assert view["saved_tokens"] > 0 and view["tokens_after"] < view["tokens_before"]
    assert set(view["sections"]) == SECTIONS
    assert view["generation"] == view["digest"]["generation"]


def test_compaction_ratio_meets_threshold():
    """压实率可测：30 步同长度上下文压实后 token 估算至少降 6 成（写死区间）。"""
    result = minor_compact(_cold_stream(), keep_last=4)
    assert 0.6 <= result["reduction"] <= 0.95
    assert result["saved_tokens"] == result["tokens_before"] - result["tokens_after"] > 0
    assert result["tokens_after"] < result["tokens_before"] // 2


# ---------------------------------------------------------------- 记账 & 入参守卫
def test_apply_compaction_bookkeeping():
    state = _bulk_major_state()
    view = compress_view(state, budget=300)
    updated = apply_compaction(state, view, step=310)
    assert updated is not state
    assert state["compaction"]["runs"] == 0                  # 纯函数：不改入参
    assert updated["compaction"]["runs"] == 1
    assert updated["compaction"]["last_step"] == 310         # 冷却从这一步重新起算
    assert updated["compaction"]["last_mode"] == "major"
    assert updated["compaction"]["generation"] == 1
    assert updated["compaction"]["saved_tokens_total"] == view["saved_tokens"]
    assert updated["events"] and updated["events"] != state["events"]
    assert updated["compaction"]["digest"]["signature"] == view["digest"]["signature"]
    untouched = apply_compaction(state, {"mode": "none"})
    assert untouched["compaction"] == state["compaction"]
    assert untouched["events"] == state["events"]


def test_state_guards():
    with pytest.raises(InvalidStateError):
        major_compact("not-a-state")
    with pytest.raises(InvalidStateError):
        liveness(None)
    with pytest.raises(InvalidStateError):
        compress_view(["not", "a", "state"])
    with pytest.raises(InvalidStateError):
        apply_compaction(_cold_state(), "not-a-result")
    with pytest.raises(InvalidStateError):
        compaction_decision({"step": 1, "compaction": "not-a-mapping"})
