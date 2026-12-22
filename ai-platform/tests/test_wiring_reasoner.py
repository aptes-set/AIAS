"""门禁 #60 WIRING：compaction 必须被 reasoner **真调用**，不是只出现在 import 文本里。

背景：``app/runtime/compaction.py``（54KB：minor 折叠 / major 四段式 / liveness / cooldown）
曾经只被 ``from . import coldgraph, compaction`` 这种**逗号名字列表**引用 —— 门禁的
``(from|import)\\s+[\\w.]*\\bMOD\\b`` 匹配不到，于是它被算成孤儿。接线做了两件事：

1. ``reasoner.py`` 里 compaction 单独一行显式 import（门禁文本可见），并且新加的
   ``_window_source_tokens`` / ``context_window`` 全部走 ``compaction.<name>`` 模块属性，
   真实调用可被 monkeypatch 命中；
2. ``context_window()`` 把压缩**结果**用进返回的窗口（``lines`` / ``digest`` /
   ``saved_tokens``），并暴露 ``compacted`` / ``compaction`` 标记，下游能直接断言。

本文件因此不满足于"import 存在"，而是逐个钉住行为：
  1. 超预算：压缩入口**真的被调用**（计数 ≥ 1），且返回窗口的 token / 行数**严格小于**
     同一输入的未压缩对照；
  2. 未超预算：压缩入口调用计数 = 0，输出与接线前逐位相同（同一 ctx 两次调用对比 +
     与逐行原始渲染对比 + 旧字段集合一个不少）；
  3. 开关关闭（``AIAS_CONTEXT_COMPACTION=0``）：超预算也不压，窗口是原始行；
  4. 压缩抛异常：回落到未压缩窗口，不抛 500、不返回空视图，标记里写明 fallback；
  5. 门禁文本：``reasoner.py`` 里存在匹配门禁正则的 import 行（#60 的判定依据本身）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import compaction  # noqa: E402
from app.runtime.models import TaskContext  # noqa: E402
from app.runtime.reasoner import (  # noqa: E402
    CONTEXT_COMPACTION_ENV,
    compaction as reasoner_compaction,
    context_events,
    context_window,
    safe_context_window,
)

#: 接线前的窗口字段集合（新增只允许 ``compacted`` / ``compaction``，其余一个都不能少）。
LEGACY_WINDOW_KEYS = frozenset({
    "budget", "mode", "over_budget", "should_compact", "events", "liveness",
    "tokens_before", "tokens_after", "saved_tokens", "compaction_saved_tokens",
    "cold_saved_tokens", "compactions", "digest", "cold", "cold_blocks", "lines",
})
WIRING_KEYS = frozenset({"compacted", "compaction"})

#: 压缩入口：这几个才是"真的压了一刀"，liveness / should_compact 只是判定。
COMPRESSION_ENTRIES = ("compress_view", "minor_compact", "major_compact")

TOOLS = ("http_request", "dns_lookup", "crawl_website", "authz_compare", "sqlmap_scan",
         "security_headers_check", "mutate_compare", "browser_capture")


# ---------------------------------------------------------------- 事件流 / 上下文

def _observation(step: int) -> dict:
    """一步真实观察事件：端点、参数、响应摘要、证据 id 每一步都不同。"""
    tool = TOOLS[step % len(TOOLS)]
    order = 1000 + step * 7
    user = step % 9
    path = f"/api/v{1 + step % 3}/orders/{order}?user_id={user}&trace=t{step:04d}"
    return {
        "step": step, "ts": float(step), "type": "observation", "tool": tool,
        "kind": "observation", "status": "ok",
        "args": {"url": f"https://app.example{path}", "method": "GET",
                 "probe": f"p{step}", "user_id": user},
        "text": (f"HTTP 200 len={1200 + step * 3} ct=application/json endpoint={path} "
                 f"order={order} owner={user} x-request-id=r{step:04d}"),
        "evidence": [f"EV-{step:03d}"],
    }


def _heartbeat(step: int) -> dict:
    """可折叠条目（纯心跳、无证据）：minor 折叠与 cold 判定都要它。"""
    return {
        "step": step, "ts": float(step), "type": "observation", "tool": "heartbeat",
        "kind": "heartbeat", "status": "ok", "args": {"beat": step}, "text": "keepalive",
        "evidence": [],
    }


def event_stream(steps: int) -> list[dict]:
    """每步一条观察 + 每 4 步一条心跳（结构与生产事件流一致）。"""
    events: list[dict] = []
    for step in range(1, steps + 1):
        events.append(_observation(step))
        if step % 4 == 0:
            events.append(_heartbeat(step))
    return events


def make_context(events: list[dict], *, step: int) -> TaskContext:
    """生产形态的 TaskContext：有界摘要 + session 里携带完整事件流。"""
    rows = [event for event in events if event.get("step", 0) <= step]
    observed = [event for event in rows if event.get("evidence")]
    return TaskContext(
        task_id=f"wiring-{step}",
        target="https://app.example",
        user_intent="验证 order 接口的越权（authz.idor）",
        frontier=[{"id": f"H{n}", "dimension": "authz",
                   "status": "open" if n < 3 else "exhausted",
                   "claim": f"用户 A 能读用户 B 的订单 #{1000 + n}"} for n in range(1, 5)],
        evidence_digest=[{"id": event["evidence"][0], "type": "http_exchange",
                          "tool": event["tool"], "summary": event["text"][:180]}
                         for event in observed[-10:]],
        recent_decisions=[{"next_action": f"采集 /api/v1/orders/{1000 + i} 的响应",
                           "required_capability": "authz.idor", "decision": "continue",
                           "frame_id": f"f{i}"} for i in range(max(0, step - 8), step)],
        exhausted_summary=[f"user_id={n} 的遍历已耗尽（403 恒定）" for n in range(1, 4)],
        tree_digest={"total": 4, "open": 3, "verified": 0, "exhausted": 1, "attempts": step},
        session={"events": rows, "now_ts": float(step)},
        budget={"steps": step, "max_steps": 300},
    )


def raw_lines_of(context: TaskContext) -> list[str]:
    """未压缩视图的逐行渲染（与接线前的 ``raw_lines`` 完全同一口径）。"""
    state_events = context.session.get("events") or []
    return [compaction.event_line(event) for event in compaction.normalize_events(state_events)]


def _lines_tokens(lines: list[str]) -> int:
    """视图行 → token，口径与 reasoner 的 ``_lines_tokens`` 一致（同一函数）。"""
    return compaction.estimate_tokens("\n".join(str(line) for line in lines or []))


# ---------------------------------------------------------------- 调用计数夹具

class _CallCounter:
    """给 compaction 的真实压缩入口套一层计数壳（不改行为，只记账）。

    reasoner 里全部走 ``compaction.<name>`` 模块属性，所以 setattr 之后真实调用一定被看到：
    计数 ≥ 1 就是"真的调了"，而不是 import 文本碰巧匹配。
    """

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}
        self.args: list[tuple[str, tuple, dict]] = []

    def install(self, monkeypatch) -> "_CallCounter":
        for name in COMPRESSION_ENTRIES:
            original = getattr(compaction, name)

            def counted(*args, _name=name, _original=original, **kwargs):
                self.calls[_name] = self.calls.get(_name, 0) + 1
                self.args.append((_name, args, kwargs))
                return _original(*args, **kwargs)

            monkeypatch.setattr(compaction, name, counted)
        return self

    @property
    def total(self) -> int:
        return sum(self.calls.values())


def _small_budget() -> int:
    """超预算场景的预算：60 步流约 5k token，这里压到 1.2k（真实越线，不靠 mock）。"""
    return 1200


def _huge_budget() -> int:
    """未超预算场景的预算：足够装下整条流（体积判定一定不越线）。"""
    return 1_000_000


# ---------------------------------------------------------------- 1. 超预算：真调用 + 真变小

def test_over_budget_really_calls_compaction_and_shrinks_the_window(monkeypatch):
    """超预算时压缩入口被真的调用（≥1），且返回窗口严格小于未压缩对照。"""
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    context = make_context(event_stream(60), step=60)
    budget = _small_budget()

    counter = _CallCounter().install(monkeypatch)
    window = context_window(context, budget=budget)

    # 1a 真实调用：压缩入口至少被调一次，且 compress_view 就是那个入口。
    assert counter.total >= 1, counter.calls
    assert counter.calls.get("compress_view", 0) >= 1, counter.calls
    assert window["compaction"]["calls"] >= 1
    assert window["compacted"] is True
    assert window["compaction"]["applied"] is True

    # 1b 同输入对照：关掉压实链路得到未压缩视图（同一 ctx、同一预算）。
    monkeypatch.setenv(CONTEXT_COMPACTION_ENV, "0")
    control = context_window(context, budget=budget)
    assert control["compacted"] is False
    assert control["mode"] == "none"
    assert control["lines"] == raw_lines_of(context)

    # 1c 压缩结果真的进了窗口：token 与行数都严格更小（不是算完丢掉）。
    assert window["tokens_after"] < control["tokens_after"], (
        window["tokens_after"], control["tokens_after"])
    assert len(window["lines"]) < len(control["lines"]), (
        len(window["lines"]), len(control["lines"]))
    assert window["saved_tokens"] > 0
    assert window["digest"] and window["digest"]["events"] > 0
    assert window["lines"] != control["lines"]

    # 1d 预算记账是压缩自己的口径：before 一致，after 变小。
    assert window["tokens_before"] == control["tokens_before"] > budget
    assert window["over_budget"] is True and window["should_compact"] is True


def test_over_budget_window_carries_the_compacted_digest_signature(monkeypatch):
    """窗口里能查到压缩产物（四段式签名），证明用的是 compaction 的真实输出。"""
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    context = make_context(event_stream(60), step=60)
    counter = _CallCounter().install(monkeypatch)
    window = context_window(context, budget=_small_budget())

    assert counter.total >= 1
    assert window["mode"] in ("minor", "major"), window["mode"]
    assert window["digest"]["signature"] in "\n".join(window["lines"])
    assert window["compaction"]["mode"] == window["mode"]
    assert window["compaction"]["saved_tokens"] == window["saved_tokens"]


# ---------------------------------------------------------------- 2. 未超预算：零调用 + 逐位相同

def test_under_budget_makes_zero_compaction_calls_and_keeps_output_identical(monkeypatch):
    """未超预算：压缩入口计数 = 0，输出与接线前逐位相同（同 ctx 两次 + 逐行渲染）。"""
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    context = make_context(event_stream(8), step=8)
    counter = _CallCounter().install(monkeypatch)

    first = context_window(context, budget=_huge_budget())
    second = context_window(context, budget=_huge_budget())

    # 2a 一次压缩入口都没进（liveness / should_compact 只是判定，不算压）。
    assert counter.total == 0, counter.calls
    assert first["compaction"]["calls"] == 0
    assert first["compacted"] is False

    # 2b 同一 ctx 两次调用逐位相同（没有隐藏状态 / 没有随机）。
    assert first == second
    assert first["lines"] == second["lines"]

    # 2c 与未压缩对照逐位相同：行就是原始渲染，记账字段全 0。
    assert first["lines"] == raw_lines_of(context)
    assert first["mode"] == "none"
    assert first["digest"] == {}
    assert first["saved_tokens"] == 0 and first["compactions"] == 0
    assert first["over_budget"] is False
    assert first["tokens_after"] == _lines_tokens(raw_lines_of(context))
    assert first["tokens_before"] <= _huge_budget()

    # 2d 旧字段一个不少（新增只允许两个接线键），未超预算的输出契约没被改。
    assert set(first) - WIRING_KEYS == set(LEGACY_WINDOW_KEYS)


# ---------------------------------------------------------------- 3. 开关关闭：不压

def test_switch_off_never_compacts_even_over_budget(monkeypatch):
    """``AIAS_CONTEXT_COMPACTION=0``：超预算也不压，窗口就是原始行。"""
    monkeypatch.setenv(CONTEXT_COMPACTION_ENV, "0")
    context = make_context(event_stream(60), step=60)
    counter = _CallCounter().install(monkeypatch)

    window = context_window(context, budget=_small_budget())

    assert counter.total == 0, counter.calls
    assert window["over_budget"] is True
    assert window["should_compact"] is False
    assert window["compaction"]["enabled"] is False
    assert window["compacted"] is False
    assert window["mode"] == "none"
    assert window["lines"] == raw_lines_of(context)
    assert window["saved_tokens"] == 0


# ---------------------------------------------------------------- 4. 压缩抛异常：回落

def test_compaction_error_falls_back_to_uncompressed_window(monkeypatch):
    """压缩抛异常时回落未压缩窗口：不抛、不空视图，标记里写明 fallback。"""
    context = make_context(event_stream(60), step=60)
    monkeypatch.setenv(CONTEXT_COMPACTION_ENV, "0")
    control = context_window(context, budget=_small_budget())      # 未压缩对照
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)

    def boom(*args, **kwargs):
        raise RuntimeError("compaction exploded")

    monkeypatch.setattr(compaction, "compress_view", boom)
    window = context_window(context, budget=_small_budget())

    assert window["compacted"] is False
    assert window["compactions"] == 0 and window["saved_tokens"] == 0
    assert window["mode"] == "none"
    # 回落 = 与关掉压实链路的窗口逐位相同（行 / token / 冷块统计都不许变）。
    assert window["lines"] == control["lines"] == raw_lines_of(context)
    assert window["tokens_after"] == control["tokens_after"]
    assert window["cold"]["blocks"] == control["cold"]["blocks"] == 0
    assert "RuntimeError" in window["compaction"]["fallback"]
    assert window["cold"]["reason"].startswith("error:")
    # 聚合入口不许因此返回 None（那等于把这步的历史段整段丢掉）。
    assert safe_context_window(context, budget=_small_budget()) is not None


def test_compaction_error_does_not_leak_state_between_calls(monkeypatch):
    """异常之后恢复正常：下一次调用照常压缩（回退不是粘住的）。"""
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    context = make_context(event_stream(60), step=60)
    original = compaction.compress_view

    monkeypatch.setattr(compaction, "compress_view",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("nope")))
    broken = context_window(context, budget=_small_budget())
    assert broken["compacted"] is False and "ValueError" in broken["compaction"]["fallback"]

    monkeypatch.setattr(compaction, "compress_view", original)
    healed = context_window(context, budget=_small_budget())
    assert healed["compacted"] is True
    assert healed["tokens_after"] < broken["tokens_after"]
    assert healed["compaction"]["fallback"] == ""


# ---------------------------------------------------------------- 5. 接线文本（#60 判定依据）

def test_reasoner_source_matches_the_gate_import_regex():
    """门禁 #60 只查 import 文本：这里直接跑它的正则，接线不是"看起来像"。"""
    # Implementation physically archived in reference/legacy_runtime; follow
    # the compatibility shim's module __file__ instead of the old app path.
    import app.runtime.reasoner as reasoner_module
    source = Path(reasoner_module.__file__).read_text(encoding="utf-8")
    assert re.search(r"(from|import)\s+[\w.]*\bcompaction\b", source), \
        "reasoner.py 缺少门禁可见的 compaction import 行"

    # 且 import 的是同一个模块对象（不是同名影子模块 / 不是重复实现）。
    assert reasoner_compaction is compaction
    assert callable(reasoner_compaction.compress_view)
    assert set(COMPRESSION_ENTRIES) <= set(dir(reasoner_compaction))


def test_context_window_uses_compaction_through_the_module_not_a_shadow_copy(monkeypatch):
    """调用点在运行期真的解析到 compaction 模块属性（monkeypatch 能拦住 → 接线是真的）。"""
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    context = make_context(event_stream(60), step=60)
    seen: list[str] = []

    def spy(state, *, budget=compaction.MAJOR_BUDGET):
        seen.append("compress_view")
        return {"mode": "none", "lines": raw_lines_of(context), "digest": {},
                "tokens_before": 0, "saved_tokens": 0}

    monkeypatch.setattr(compaction, "compress_view", spy)
    window = context_window(context, budget=_small_budget())

    assert seen == ["compress_view"], seen
    assert window["compaction"]["calls"] == 1
    # 压出 mode=none 等于没压：窗口保持原始行，不虚报 compacted。
    assert window["compacted"] is False
    assert window["lines"] == raw_lines_of(context)


@pytest.mark.parametrize("bad_budget", [0, True])
def test_invalid_budget_still_raises_before_any_compaction(monkeypatch, bad_budget):
    """反例：非法预算照旧显式报错（压缩接线的 try/except 不许把它吞掉）。"""
    context = make_context(event_stream(8), step=8)
    counter = _CallCounter().install(monkeypatch)
    with pytest.raises(compaction.InvalidBudgetError):
        context_window(context, budget=bad_budget)
    assert counter.total == 0


def test_window_events_count_matches_the_context_event_stream(monkeypatch):
    """窗口自报的事件数 = 真实事件流（压缩前后都不许改这个数）。"""
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    events = event_stream(60)
    context = make_context(events, step=60)
    window = context_window(context, budget=_small_budget())
    assert window["events"] == len(context_events(context)) == len(events)
