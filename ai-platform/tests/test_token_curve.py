"""S3-03：Reasoner 接上 compaction / coldgraph 之后的 ≥200 步 token 曲线。

这条曲线不是"为了让断言变绿"编出来的：
  * 事件流是真实结构（step / ts / type / tool / kind / status / args / text / evidence），
    每一步都是一次不同的请求与响应摘要，每 4 步夹一次心跳（可折叠条目），
    200+ 步里没有两条是复制粘贴的同一条；
  * 上下文是生产形态（TaskContext：frontier / evidence_digest / recent_decisions /
    exhausted_summary / tree_digest，长任务的历史事件流走 ``session["events"]``）；
  * 采样口径是 ``app.runtime.reasoner.context_window`` 真实算出来的
    "这一步要进 prompt 的历史段 token"（`tokens_after`），不是外部拍的数；
  * 曲线成立依赖 ``context_window`` 里真正的接线：liveness → should_compact →
    超预算才折（coldgraph 冷块 + compaction 四段式）。把这段接线摘掉、或把
    ``AIAS_CONTEXT_COMPACTION`` 关掉，同一批断言就会红（见对照实验）。

覆盖：
  1. 240 步曲线：前 100 步真的在涨；后 100 步不再随步数线性增长（均值/峰值对比、
     末段极差、原始体积仍在涨）；
  2. 对照实验：关压实 / 预算极大 → 同一条流的 token 显著更高（写死倍率区间）；
  3. Reasoner 真调用：小预算下，真正发出去的 payload 里带四段式摘要签名与冷块标记，
     决策不炸，digest 同时进决策审计；
  4. 事件流来源：session 事件流优先、缺省时从上下文字段合成；
  5. 反例：非法预算 / 非法步号必须显式报错（不许静默压成空壳）。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.runtime import coldgraph, compaction
from app.runtime.models import TaskContext
from app.runtime.reasoner import (
    CONTEXT_BUDGET_ENV,
    CONTEXT_BUDGET_DEFAULT,
    CONTEXT_COMPACTION_ENV,
    CONTEXT_DIGEST_KEY,
    CONTEXT_VIEW_KEY,
    COLD_AFTER_ENV,
    COLD_MIN_HITS_ENV,
    Reasoner,
    build_prompt_payload,
    cold_graph,
    cold_settings,
    context_budget,
    context_compaction_enabled,
    context_digest_section,
    context_events,
    context_window,
    payload_bytes,
    safe_context_window,
)

#: 门禁关心的两个 payload 键 + 基础字段必须都在（白名单里也要有）。
CONTROL_KEYS_OK = {CONTEXT_DIGEST_KEY, CONTEXT_VIEW_KEY, "task_id", "target", "frontier"}

# 240 步：> 200（门禁要求的"≥200 步任务"），并且能被 10 整除采样。
STREAM_STEPS = 240
SAMPLE_EVERY = 10
#: 采样预算（token）：240 步的来源体积约 19k，这里刻意压到第 110 步才越线，
#: 这样"前 100 步在涨、后 100 步被压实"两段都真实存在（越线点由预算决定，写死防漂移）。
CURVE_BUDGET = 8200
#: 冷判定阈值（env 覆盖）：逻辑时钟按步号走，>30 步没动且命中 ≥1 次算冷。
COLD_AFTER_S = 30
COLD_MIN_HITS = 1

TOOLS = (
    "http_request", "dns_lookup", "crawl_website", "sandbox_http", "fetch_js_content",
    "authz_compare", "sqlmap_scan", "browser_capture", "security_headers_check",
    "port_scan", "open_redirect_check", "mutate_compare",
)
STATUSES = ("ok", "ok", "ok", "forbidden", "not_found", "redirect")


def _observation(step: int) -> dict:
    """一步真实观察事件：不同端点、不同参数、不同响应摘要、不同证据 id。"""
    tool = TOOLS[step % len(TOOLS)]
    version = 1 + step % 3
    order = 1000 + step * 7
    user = step % 9
    status = STATUSES[step % len(STATUSES)]
    path = f"/api/v{version}/orders/{order}?user_id={user}&trace=t{step:04d}"
    return {
        "step": step, "ts": float(step), "type": "observation", "tool": tool,
        "kind": "observation", "status": "ok" if status == "ok" else status,
        "args": {"url": f"https://app.example{path}", "method": "GET",
                 "timeout": 10, "probe": f"p{step}", "user_id": user},
        "text": (f"HTTP {200 if status == 'ok' else status} len={1200 + step * 3} "
                 f"ct=application/json endpoint={path} order={order} owner={user} "
                 f"x-request-id=r{step:04d} server=nginx/1.24.{step % 7}"),
        "evidence": [f"EV-{step:03d}"],
    }


def _heartbeat(step: int) -> dict:
    """可折叠条目（纯心跳、无证据）：minor 折叠与 liveness 的 stall 判定都要它。"""
    return {
        "step": step, "ts": float(step), "type": "observation", "tool": "heartbeat",
        "kind": "heartbeat", "status": "ok", "args": {"beat": step, "note": f"tick-{step}"},
        "text": "keepalive", "evidence": [],
    }


def event_stream(steps: int = STREAM_STEPS) -> list[dict]:
    """200+ 步的真实事件流：每步一条观察 + 每 4 步一条心跳。"""
    events: list[dict] = []
    for step in range(1, steps + 1):
        events.append(_observation(step))
        if step % 4 == 0:
            events.append(_heartbeat(step))
    return events


def make_context(events: list[dict], *, step: int) -> TaskContext:
    """生产形态的 TaskContext：有界摘要 + session 里携带的完整事件流。"""
    rows = [event for event in events if event.get("step", 0) <= step]
    observed = [event for event in rows if event.get("evidence")]
    return TaskContext(
        task_id=f"s3-03-{step}",
        target="https://app.example",
        user_intent="验证 order 接口的越权（authz.idor）",
        frontier=[
            {"id": f"H{n}", "dimension": "authz",
             "status": "open" if n < 3 else "exhausted",
             "claim": f"用户 A 能读取用户 B 的订单 #{1000 + n}（第 {n} 条越权假设）"}
            for n in range(1, 5)
        ],
        evidence_digest=[
            {"id": event["evidence"][0], "type": "http_exchange", "tool": event["tool"],
             "summary": event["text"][:180]}
            for event in observed[-10:]
        ],
        recent_decisions=[
            {"next_action": f"采集 https://app.example/api/v1/orders/{1000 + index} 的响应",
             "required_capability": "authz.idor", "decision": "continue",
             "frame_id": f"f{index}"}
            for index in range(max(0, step - 8), step)
        ],
        exhausted_summary=[f"user_id={n} 的强制遍历已耗尽（403 恒定）" for n in range(1, 4)],
        tree_digest={"total": 4, "open": 3, "verified": 0, "exhausted": 1, "attempts": step},
        session={"events": rows, "now_ts": float(step)},
        budget={"steps": step, "max_steps": 300},
    )


def _set_curve_env(monkeypatch) -> None:
    """曲线用的环境：预算 + 冷阈值（都是产品里允许 env 覆盖的两个旋钮）。"""
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, str(CURVE_BUDGET))
    monkeypatch.setenv(COLD_AFTER_ENV, str(COLD_AFTER_S))
    monkeypatch.setenv(COLD_MIN_HITS_ENV, str(COLD_MIN_HITS))
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)


def sample_windows(events: list[dict], *, steps: int = STREAM_STEPS,
                   budget: int | None = None) -> list[dict]:
    """每 10 步采一次"喂给模型的估算 token"（= context_window 的 tokens_after）。"""
    out: list[dict] = []
    for step in range(SAMPLE_EVERY, steps + 1, SAMPLE_EVERY):
        window = context_window(make_context(events, step=step), budget=budget)
        out.append({"step": step, "fed": int(window["tokens_after"]),
                    "raw": int(window["tokens_before"]), "mode": str(window["mode"]),
                    "saved": int(window["saved_tokens"]),
                    "compactions": int(window["compactions"]),
                    "blocks": int(window["cold"]["blocks"]),
                    "liveness": str(window["liveness"]["state"])})
    return out


def _mean(values: list[int]) -> float:
    return sum(values) / len(values) if values else 0.0


def _segment(samples: list[dict], *, low: int, high: int) -> dict:
    picked = [row for row in samples if low <= row["step"] <= high]
    assert picked, f"没有落在 {low}..{high} 的采样（{len(samples)} 条）"
    return {"mean": _mean([row["fed"] for row in picked]),
            "peak": max(row["fed"] for row in picked),
            "fed": [row["fed"] for row in picked],
            "raw": [row["raw"] for row in picked],
            "modes": sorted({row["mode"] for row in picked})}


# ---------------------------------------------------------------------------
# 1. 240 步 token 曲线
# ---------------------------------------------------------------------------
def test_200_plus_step_token_curve_grows_then_flattens(monkeypatch):
    """前 100 步真的在涨；后 100 步被压实后不再随步数线性增长。"""
    _set_curve_env(monkeypatch)
    events = event_stream()
    assert STREAM_STEPS >= 200
    samples = sample_windows(events)
    assert len(samples) == STREAM_STEPS // SAMPLE_EVERY == 24

    early = _segment(samples, low=SAMPLE_EVERY, high=100)
    mid = _segment(samples, low=50, high=120)          # 爬升段 + 越线点
    end = _segment(samples, low=140, high=STREAM_STEPS)  # 后 100 步

    # 1a 前 100 步单调不降，而且真的在涨（不是"不变"冒充"不降到 0"）。
    assert all(later >= earlier for earlier, later in zip(early["fed"], early["fed"][1:])), \
        f"前 100 步不是单调不减：{early['fed']}"
    assert early["fed"][0] > 0 and early["fed"][-1] > early["fed"][0] * 5, early["fed"]

    # 1b 越线前是原样视图（mode=none），越线后是压实视图（major）。
    assert early["modes"] == ["none"], early["modes"]
    assert end["modes"] == ["major"], end["modes"]

    # 1c 末段不再线性增长：均值/峰值都被中段压住，末段自身几乎不动。
    assert end["mean"] <= mid["mean"], (end["mean"], mid["mean"])
    assert end["peak"] <= mid["peak"] * 1.2, (end["peak"], mid["peak"])
    assert max(end["fed"]) - min(end["fed"]) <= 0.2 * mid["peak"], end["fed"]

    # 1d 末段的原始体积还在涨（曲线被压平是压实干的，不是历史停止增长）。
    assert end["raw"][-1] > end["raw"][0] * 1.3, end["raw"]
    assert end["peak"] < end["raw"][0] / 5, (end["peak"], end["raw"][0])

    # 1e 总节省 > 0 且压实次数 ≥ 1（每步都记了账，不是只记最后一次）。
    assert sum(row["saved"] for row in samples) > 0
    assert sum(row["compactions"] for row in samples) >= 1
    assert sum(1 for row in samples if row["compactions"]) >= 10

    # 1f 冷块真的产出了（超预算分支里 coldgraph.compress 折出来的块）。
    assert max(row["blocks"] for row in samples) >= 1


def test_curve_leaves_a_cold_block_and_digest_on_every_compacted_step(monkeypatch):
    """压实后的每一步都要带 digest（可回溯）与冷块（冷节点折叠的产物）。"""
    _set_curve_env(monkeypatch)
    events = event_stream()
    window = context_window(make_context(events, step=STREAM_STEPS))
    assert window["over_budget"] is True
    assert window["should_compact"] is True
    assert window["liveness"]["state"] in ("compactable", "stalled"), window["liveness"]
    assert window["mode"] == "major"
    assert window["compactions"] == 1
    assert window["saved_tokens"] > 0
    assert window["digest"]["events"] > 0 and "signature" in window["digest"]
    assert window["cold"]["blocks"] >= 1 and window["cold"]["folded"] > 0
    joined = "\n".join(window["lines"])
    # 四段式摘要的状态行里带签名（digest 的 fingerprint 真的进了视图）。
    assert window["digest"]["signature"] in joined
    # 冷块标记也在视图里（[B1] / [B2] ...）。
    assert "[B" in joined


# ---------------------------------------------------------------------------
# 2. 对照实验：关掉压实，同一条流 token 显著更高
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "switch",
    [
        pytest.param({CONTEXT_COMPACTION_ENV: "0"}, id="compaction-off"),
        pytest.param({CONTEXT_BUDGET_ENV: "10000000"}, id="budget-huge"),
    ],
)
def test_without_compaction_the_same_stream_costs_far_more(monkeypatch, switch):
    """预算极大 / should_compact 恒 False 时，同一条流末段 token 高一个量级。"""
    events = event_stream()

    _set_curve_env(monkeypatch)
    compacted = sample_windows(events)
    compacted_end = _segment(compacted, low=140, high=STREAM_STEPS)

    _set_curve_env(monkeypatch)
    for name, value in switch.items():
        monkeypatch.setenv(name, value)
    control = sample_windows(events)
    control_end = _segment(control, low=140, high=STREAM_STEPS)

    # 关掉之后一步都没压实，视图退化成原样事件行。
    assert all(row["compactions"] == 0 for row in control), [row["compactions"] for row in control]
    assert control_end["modes"] == ["none"], control_end["modes"]
    # 末段还在线性涨（原始流没变），对照组因此比压实后高一个量级。
    assert control_end["raw"][-1] > control_end["raw"][0] * 1.2, control_end["raw"]
    ratio = control_end["mean"] / compacted_end["mean"]
    assert 5.0 <= ratio <= 100.0, f"对照/压实末段倍率 {ratio:.2f} 不在写死区间 [5, 100]"


def test_env_switches_are_the_real_knobs(monkeypatch):
    """预算与冷阈值确实由 env 驱动（有默认值，不是写死）。"""
    monkeypatch.delenv(CONTEXT_BUDGET_ENV, raising=False)
    assert context_budget() == CONTEXT_BUDGET_DEFAULT
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, "1234")
    assert context_budget() == 1234
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, "not-a-number")
    assert context_budget() == CONTEXT_BUDGET_DEFAULT

    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    assert context_compaction_enabled() is True
    monkeypatch.setenv(CONTEXT_COMPACTION_ENV, "0")
    assert context_compaction_enabled() is False

    monkeypatch.delenv(COLD_AFTER_ENV, raising=False)
    monkeypatch.delenv(COLD_MIN_HITS_ENV, raising=False)
    defaults = cold_settings()
    assert defaults["cold_after_s"] == coldgraph.DEFAULT_COLD_AFTER_S
    assert defaults["min_hits"] == coldgraph.DEFAULT_MIN_HITS
    monkeypatch.setenv(COLD_AFTER_ENV, "12.5")
    monkeypatch.setenv(COLD_MIN_HITS_ENV, "3")
    tuned = cold_settings()
    assert tuned["cold_after_s"] == 12.5 and tuned["min_hits"] == 3


# ---------------------------------------------------------------------------
# 3. Reasoner 真调用：payload 里真有压实摘要与冷块
# ---------------------------------------------------------------------------
class _FakeProvider:
    """最小可用的 provider 桩：只记录真正发出去的 (system, payload)。"""

    available = True
    last_usage = {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52}

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def chat_json(self, system: str, payload: dict) -> dict:
        self.calls.append({"system": system, "payload": payload})
        return {
            "current_hypothesis": "H1",
            "claim": "user A 用 B 的 cookie 仍拿到 200",
            "required_capability": "authz.idor",
            "next_action": "用 user B 的会话重放 /api/v1/orders/1007 并对照 user A 的响应",
            "expected_result": "两个身份返回同一订单",
            "decision": "continue",
        }


def test_reasoner_ships_compacted_digest_and_blocks_into_the_prompt(monkeypatch):
    """小预算 + 长流：真正发出去的 payload 里有四段式摘要签名与冷块标记。"""
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, "1200")
    monkeypatch.setenv(COLD_AFTER_ENV, str(COLD_AFTER_S))
    monkeypatch.setenv(COLD_MIN_HITS_ENV, str(COLD_MIN_HITS))
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)

    events = event_stream(120)
    context = make_context(events, step=120)
    provider = _FakeProvider()
    reasoner = Reasoner(provider)
    frame = asyncio.run(reasoner.decide(context))

    assert provider.calls, "reasoner 没有调用 provider"
    payload = provider.calls[0]["payload"]
    assert CONTROL_KEYS_OK <= set(payload), sorted(payload)

    digest = payload[CONTEXT_DIGEST_KEY]
    assert digest["mode"] in ("minor", "major"), digest
    assert digest["over_budget"] is True and digest["should_compact"] is True
    assert digest["saved_tokens"] > 0
    assert digest["tokens_before"] > digest["tokens_after"]
    assert digest["compactions"] >= 1
    assert digest["liveness"] in ("compactable", "stalled")

    view = payload[CONTEXT_VIEW_KEY]
    joined = "\n".join(view)
    # 四段式摘要的签名行（compaction digest 的 fingerprint）真的在 prompt 里。
    assert digest["digest"]["signature"] in joined
    # 冷块标记（coldgraph 折叠出来的块 id 与摘要行）也在。
    assert digest["cold"]["blocks"] >= 1
    assert "[B" in joined and "冷块" in joined
    # 发出去的东西没有把 payload 硬顶爆。
    assert payload_bytes(payload) < 12 * 1024

    # 决策不炸，且压实 digest 同时进了决策审计（last_call）。
    assert frame.next_action and frame.decision == "continue"
    assert reasoner.last_call["fallback"] is False
    assert reasoner.last_call["context"]["mode"] == digest["mode"]
    assert reasoner.last_call["context"]["saved_tokens"] == digest["saved_tokens"]


def test_small_budget_reasoner_still_decides_without_provider(monkeypatch):
    """确定性回落路径也带着压实 digest，且不因为预算小就炸。"""
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, "900")
    monkeypatch.setenv(COLD_AFTER_ENV, str(COLD_AFTER_S))
    monkeypatch.setenv(COLD_MIN_HITS_ENV, str(COLD_MIN_HITS))
    context = make_context(event_stream(80), step=80)
    reasoner = Reasoner()
    frame = asyncio.run(reasoner.decide(context))
    assert frame.next_action
    assert reasoner.last_call["fallback"] is True
    assert reasoner.last_call["context"]["compactions"] >= 1
    assert reasoner.last_call["context"]["saved_tokens"] > 0


def test_payload_under_budget_keeps_the_raw_view(monkeypatch):
    """没超预算时视图保持原样：mode=none、saved_tokens=0、行数与事件数一致。"""
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, "10000000")
    monkeypatch.delenv(CONTEXT_COMPACTION_ENV, raising=False)
    events = event_stream(10)
    context = make_context(events, step=10)
    payload = build_prompt_payload(context)
    digest = payload[CONTEXT_DIGEST_KEY]
    assert digest["mode"] == "none" and digest["saved_tokens"] == 0
    assert digest["compactions"] == 0
    assert digest["over_budget"] is False
    assert len(payload[CONTEXT_VIEW_KEY]) == len(context.session["events"])
    # 原样视图：能逐条对上事件（步号 + 工具名都在行首）。
    first = payload[CONTEXT_VIEW_KEY][0]
    assert "http_request" in first or "dns_lookup" in first or "crawl_website" in first


# ---------------------------------------------------------------------------
# 4. 事件流来源：session 优先，缺省时从上下文现有字段合成
# ---------------------------------------------------------------------------
def test_event_stream_prefers_session_and_falls_back_to_context_fields(monkeypatch):
    events = event_stream(12)
    context = make_context(events, step=12)
    rows = context_events(context)
    assert rows == context.session["events"]

    bare = make_context(events, step=12)
    bare.session = {}
    synthetic = context_events(bare)
    assert synthetic and all(isinstance(row["step"], int) for row in synthetic)
    assert [row["step"] for row in synthetic] == list(range(1, len(synthetic) + 1))
    assert any(row["tool"] == "decision_frame" for row in synthetic)


def test_cold_graph_nodes_come_from_frontier_and_history(monkeypatch):
    context = make_context(event_stream(20), step=20)
    graph = coldgraph.build_view(cold_graph(context))
    ids = graph.sorted_ids()
    assert "H1" in ids and "H4" in ids
    assert sum(1 for node in ids if node.startswith("E")) == len(context.session["events"])


# ---------------------------------------------------------------------------
# 5. 反例：非法预算 / 非法步号
# ---------------------------------------------------------------------------
def test_illegal_budget_and_illegal_step_are_rejected(monkeypatch):
    events = event_stream(20)
    context = make_context(events, step=20)
    with pytest.raises(compaction.InvalidBudgetError):
        context_window(context, budget=0)
    with pytest.raises(compaction.InvalidBudgetError):
        context_window(context, budget=True)

    broken = event_stream(10)
    broken[3]["step"] = -5
    with pytest.raises(compaction.InvalidEventError):
        context_window(make_context(broken, step=10), budget=1000)

    # 但脏上下文不能让决策路径炸：聚合入口吞掉参数/结构错误并记日志。
    assert safe_context_window(make_context(broken, step=10)) is None


def test_context_payload_keys_are_whitelisted():
    """两个新段必须在 PAYLOAD_KEYS 白名单里（否则会被 payload 过滤器丢掉）。"""
    from app.runtime.reasoner import PAYLOAD_KEYS

    assert {CONTEXT_DIGEST_KEY, CONTEXT_VIEW_KEY} <= set(PAYLOAD_KEYS)


def test_digest_section_is_json_serialisable(monkeypatch):
    """digest 段要能进 prompt（JSON 序列化），且不夹带不可序列化对象。"""
    monkeypatch.setenv(CONTEXT_BUDGET_ENV, "1200")
    window = context_window(make_context(event_stream(60), step=60))
    from app.runtime.reasoner import context_digest_section

    section = context_digest_section(window)
    blob = json.dumps(section, ensure_ascii=False)
    assert '"saved_tokens"' in blob and '"mode"' in blob
    assert section["tokens_after"] <= window["tokens_before"]
