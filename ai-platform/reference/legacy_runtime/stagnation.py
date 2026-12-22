"""P4.5 停滞检测：连续 N 步没有新证据 → 换假设/换机制，**不终止任务**。

00-PLAN P4.5 的口径（见 `docs/00-PLAN.md` 第「停滞检测」条）：
    · 停滞检测：连续 N 步无新证据 → 写 stagnation 事件让模型换假设（不终止任务）

因此本模块只做三件事，且**没有** finalize / waiting_user / 任何状态迁移：

1. 计数：连续无新证据的步数，落在 `task_context.context["stagnation"]`，
   重启后仍有效（worker/service 从 backend 读回来继续算）。
2. 事件：到达阈值时给出一次 `stagnation` 事件 payload
   `{"consecutive_steps": N, "hint": "..."}`。
3. 提示：把「换假设 / 换机制 / 换工具族」注入下一步 Reasoner 上下文。
   EXP-03（2026-12-10 探索偏置）：光说"换面"没用——模型不知道换到哪去，于是在
   原地重试同一条 path。所以提示升级为**给出具体的未探测端点列表**：
   ``hint_text(steps, unexplored=["/admin/users", "/api/orders/{id}"])``。
   端点由 ``projection.coverage``（已探测/未探测）算出；本模块只把它拼进提示词，
   **不产出路由策略、不挑工具、不判生死**——"换哪条"由模型决定。

什么是「新证据」：本步工具**自己**报出来的 evidence id（`observation.evidence_ids`
在运行时补写 `tool_result` 之前的值）。运行时为记账新造的 `tool_result` 行不算新证据——
否则每步都会"看起来有产出"，停滞检测永远不会触发，正是 P4.5 要修的那类假进展。
"""
from __future__ import annotations

import os
from typing import Any, Iterable

CONTEXT_KEY = "stagnation"
DEFAULT_STAGNATION_STEPS = 3
ENV_STAGNATION_STEPS = "RUNTIME_STAGNATION_STEPS"
# 只保留最近若干条已见 evidence id：上下文要小，且陈旧 id 本来也不会再出现。
SEEN_EVIDENCE_LIMIT = 200

HINT = (
    "连续 {steps} 步没有新证据：换假设（换一个攻击面/维度）、换机制（同类工具换判定方式）、"
    "换工具族（例如 http → browser / execute_code / oob），不要重复上一步动作；任务不终止，继续推进。"
)
# EXP-03：把"换面"落到具体端点，否则模型只能原地重试同一条 path。
HINT_ENDPOINTS = (
    "未探测候选（尚未打过，任选其一继续验证同一假设）：{endpoints}；"
    "不要重复当前 path。"
)
ENDPOINT_LIMIT = 6


def stagnation_limit() -> int:
    """阈值 N，默认 3，可用 `RUNTIME_STAGNATION_STEPS` 覆盖。"""
    raw = os.getenv(ENV_STAGNATION_STEPS, "")
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        value = DEFAULT_STAGNATION_STEPS
    return max(1, value)


def hint_text(steps: int, unexplored: Iterable[Any] | None = None) -> str:
    """停滞提示；给了 ``unexplored`` 就附上具体未探测端点（EXP-03）。"""
    base = HINT.format(steps=max(1, int(steps or 0)))
    endpoints = _dedupe(unexplored or [])[:ENDPOINT_LIMIT]
    if not endpoints:
        return base
    return base + " " + HINT_ENDPOINTS.format(endpoints="、".join(endpoints))


def empty_state() -> dict[str, Any]:
    return {
        "consecutive_steps": 0,
        "seen_evidence_ids": [],
        "triggers": 0,
        "hint": "",
        "unexplored": [],
    }


def load_state(context: dict[str, Any] | None) -> dict[str, Any]:
    """从 `task_context.context` 读回计数（容错：任何脏数据都按 0 处理）。"""
    raw = (context or {}).get(CONTEXT_KEY)
    if not isinstance(raw, dict):
        return empty_state()
    try:
        consecutive = int(raw.get("consecutive_steps") or 0)
    except (TypeError, ValueError):
        consecutive = 0
    try:
        triggers = int(raw.get("triggers") or 0)
    except (TypeError, ValueError):
        triggers = 0
    seen: list[str] = []
    for item in raw.get("seen_evidence_ids") or []:
        text = str(item or "").strip()
        if text:
            seen.append(text)
    return {
        "consecutive_steps": max(0, consecutive),
        "seen_evidence_ids": seen[-SEEN_EVIDENCE_LIMIT:],
        "triggers": max(0, triggers),
        "hint": str(raw.get("hint") or ""),
        # EXP-03：未探测端点跟着计数一起落库，重启后提示依然具体。
        "unexplored": _dedupe(raw.get("unexplored") or [])[:ENDPOINT_LIMIT],
    }


def hint_active(
    state: dict[str, Any] | None,
    limit: int | None = None,
    unexplored: Iterable[Any] | None = None,
) -> str:
    """达到阈值后「每一步」都注入提示，直到拿到新证据。

    ``unexplored`` 不传时用状态里记住的那份（由上一次 ``observe`` 写入）。
    """
    state = state or empty_state()
    limit = limit or stagnation_limit()
    consecutive = int(state.get("consecutive_steps") or 0)
    if consecutive >= limit:
        endpoints = list(unexplored) if unexplored is not None else list(
            state.get("unexplored") or []
        )
        return hint_text(consecutive, endpoints)
    return ""


def _dedupe(values: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def observe(
    state: dict[str, Any] | None,
    evidence_ids: Iterable[Any] | None,
    *,
    limit: int | None = None,
    unexplored: Iterable[Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """推进一次计数，返回 (新状态, 事件 payload 或 None)。

    - 本步出现了**没见过的** evidence id → 计数归零（恢复有新证据）。
    - 否则计数 +1；当计数正好是阈值整数倍时给出一次事件（N=3 时第 3 步恰好 1 条）。
    - ``unexplored``：本步算出的未探测端点，写进事件与状态（提示要具体）。
    """
    limit = max(1, int(limit or stagnation_limit()))
    current = state or empty_state()
    seen = _dedupe(current.get("seen_evidence_ids") or [])
    produced = _dedupe(evidence_ids or [])
    fresh = [item for item in produced if item not in seen]
    endpoints = _dedupe(unexplored) if unexplored is not None else _dedupe(
        current.get("unexplored") or []
    )
    endpoints = endpoints[:ENDPOINT_LIMIT]

    if fresh:
        consecutive = 0
    else:
        consecutive = int(current.get("consecutive_steps") or 0) + 1

    triggers = int(current.get("triggers") or 0)
    event: dict[str, Any] | None = None
    if not fresh and consecutive >= limit and consecutive % limit == 0:
        triggers += 1
        event = {"consecutive_steps": consecutive,
                 "hint": hint_text(consecutive, endpoints)}
        if endpoints:
            event["unexplored"] = endpoints

    merged_seen = (seen + fresh)[-SEEN_EVIDENCE_LIMIT:]
    new_state = {
        "consecutive_steps": consecutive,
        "seen_evidence_ids": merged_seen,
        "triggers": triggers,
        "hint": hint_text(consecutive, endpoints) if consecutive >= limit else "",
        "unexplored": endpoints,
    }
    return new_state, event


def merge(context: dict[str, Any] | None, state: dict[str, Any] | None) -> dict[str, Any]:
    """把计数写回 `task_context.context`（保持其他键不变）。"""
    merged = dict(context or {})
    merged[CONTEXT_KEY] = dict(state or empty_state())
    return merged
