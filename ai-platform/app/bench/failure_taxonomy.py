"""P6 失败分类：把工具/任务失败归到稳定码，供复跑策略与回归统计使用。

原则：只做**确定性**文本/字段匹配；不猜根因。未知一律 `unknown`，不丢原始错误。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

#: code -> (label, retryable)
TAXONOMY: dict[str, tuple[str, bool]] = {
    "scope_blocked": ("越界/范围拒绝", False),
    "approval_required": ("等待审批", False),
    "read_only": ("ROE 只读拒绝", False),
    "egress_blocked": ("出站被拒", False),
    "rate_limited": ("限流", True),
    "timeout": ("超时", True),
    "connection": ("连接失败", True),
    "auth_failed": ("认证失败", False),
    "not_found": ("目标不存在", False),
    "parse_error": ("解析失败", False),
    "tool_missing": ("工具未实现/缺失", False),
    "tool_error": ("工具执行错误", True),
    "no_signal": ("无可用信号/证据", False),
    "false_positive": ("误报/被证否", False),
    "budget_exhausted": ("预算用尽", False),
    "target_error": ("目标端错误", True),
    "unknown": ("未分类", False),
}


@dataclass
class Failure:
    code: str
    label: str
    retryable: bool
    detail: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def _text(payload) -> str:
    if isinstance(payload, dict):
        parts = [str(payload.get(k) or "") for k in
                 ("error", "rule", "reason", "status", "message", "detail")]
        return " ".join(parts).lower()
    return str(payload or "").lower()


def classify_failure(payload) -> Failure:
    """从工具结果/错误文本/状态码推断失败码。"""
    if isinstance(payload, dict):
        if payload.get("pending_approval") or payload.get("approval_required"):
            return _make("approval_required", payload)
        if payload.get("blocked") and "read_only" in _text(payload):
            return _make("read_only", payload)
        if payload.get("blocked") or payload.get("guard_blocked"):
            return _make("scope_blocked", payload)
        status = payload.get("status")
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = 0
        if status == 429:
            return _make("rate_limited", payload)
        if status in (401, 403):
            return _make("auth_failed", payload)
        if status == 404:
            return _make("not_found", payload)
        if status in (502, 503, 504):
            return _make("target_error", payload)
    text = _text(payload)
    rules = (
        ("read_only", ("roe.read_only", "read-only", "只读")),
        ("egress_blocked", ("egress", "egress_blocked", "出站")),
        ("scope_blocked", ("scope", "out_of_scope", "越界", "范围")),
        ("approval_required", ("pending_approval", "approval", "待审批", "审批")),
        ("rate_limited", ("rate limit", "429", "限流", "too many")),
        ("timeout", ("timeout", "timed out", "超时")),
        ("connection", ("connection", "connect", "refused", "unreachable", "dns")),
        ("auth_failed", ("401", "403", "unauthorized", "forbidden", "认证")),
        ("not_found", ("404", "not found", "不存在")),
        ("parse_error", ("parse", "json decode", "解析")),
        ("tool_missing", ("not implemented", "tool not found", "未实现", "missing tool")),
        ("no_signal", ("no signal", "no evidence", "无信号", "无证据", "inconclusive")),
        ("false_positive", ("false positive", "误报", "证否", "negated")),
        ("budget_exhausted", ("budget", "预算用尽", "limit reached")),
        ("target_error", ("500", "502", "503", "504", "server error")),
    )
    for code, needles in rules:
        if any(needle in text for needle in needles):
            return _make(code, payload)
    return _make("unknown", payload)


def _make(code: str, payload) -> Failure:
    label, retryable = TAXONOMY.get(code, TAXONOMY["unknown"])
    return Failure(code=code, label=label, retryable=retryable, detail=_text(payload)[:300])


def summarize(failures: list[Failure]) -> dict:
    counts: dict[str, int] = {}
    for item in failures:
        counts[item.code] = counts.get(item.code, 0) + 1
    return {"total": len(failures), "by_code": counts,
            "retryable": sum(1 for f in failures if f.retryable)}
