"""P5 报告九段合成（**纯函数，无 IO**）。

契约：`docs/contracts/v8/P5-P6-P12A-CONTRACT.md` §3。

铁律（写死在代码里，不靠调用方自觉）：

- 九个中文标题、顺序固定（``SECTION_TITLES``）；
- 没数据的段落写 ``insufficient_data：<原因>``，**不得编造**；
- 只消费 ``task_*`` 持久化数据（task/scope/context/tree/attempt/evidence/finding/poc/claim/
  experiment）；**不读** ``task_event.type='thinking'``，正文最后再过一遍 ``scrub_reasoning`` 兜底；
- PoC 段必须给 request/response 摘要、复现步骤、期望结果、confidence、evidence_ids。

``compose_report(data) -> {"markdown", "sections", "five_lens"}``
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.report.poc import (
    as_text,
    build_poc_markdown,
    fence,
    index_pocs_by_finding,
    normalize_evidence_ids,
    truncate,
)

__all__ = [
    "SECTION_TITLES",
    "FIVE_LENS_KEYS",
    "SEVERITY_ORDER",
    "INSUFFICIENT",
    "insufficient",
    "scrub_reasoning",
    "compose_report",
]

# 契约 §3：固定顺序，改顺序等于改契约
SECTION_TITLES: tuple[tuple[str, str], ...] = (
    ("executive_summary", "一、执行摘要"),
    ("scope_authorization", "二、范围与授权"),
    ("run_policy_budget", "三、运行策略与预算"),
    ("attack_surface", "四、攻击面与目标模型"),
    ("findings_detail", "五、发现详情"),
    ("attack_chain", "六、攻击链"),
    ("evidence_chain", "七、证据链附录"),
    ("risk_remediation", "八、风险与修复建议"),
    ("conclusion_next", "九、结论与后续动作"),
)

FIVE_LENS_KEYS: tuple[str, ...] = (
    "attack_surface",
    "dataflow",
    "code_audit",
    "business",
    "evidence_chain",
)

SEVERITY_ORDER: tuple[str, ...] = ("critical", "high", "medium", "low", "info")

INSUFFICIENT = "insufficient_data"

_LIST_LIMIT = 20
_TABLE_LIMIT = 50
_PAYLOAD_SAMPLES = 5


def insufficient(reason: str) -> str:
    """统一的“没数据”写法（契约 §3：不得编造）。"""
    return f"{INSUFFICIENT}：{reason}"


# --------------------------------------------------------------- 小工具

def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, Mapping):
        return [value]
    return []


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in _as_list(value) if isinstance(item, Mapping)]


def _text(value: Any) -> str:
    return as_text(value).strip()


def _pick(source: Mapping[str, Any], *keys: str) -> Any:
    """按顺序取第一个“有内容”的 key；同时兼容 backend 的 camelCase / snake_case。"""
    for key in keys:
        if key in source:
            value = source.get(key)
            if value not in (None, "", [], {}):
                return value
    return None


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt_num(value: float | None) -> str:
    if value is None:
        return "未记录"
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}"


def _compact(value: Any, limit: int = 300) -> str:
    """单行化：dict/list 走紧凑 JSON，用于“快照/工具锁”这类不该撑开三行的字段。"""
    if isinstance(value, (Mapping, list, tuple)):
        try:
            text = json.dumps(value, ensure_ascii=False, separators=(", ", ": "), default=str)
        except Exception:  # noqa: BLE001
            text = as_text(value)
    else:
        text = _text(value)
    return truncate(text, limit)


def _cell(value: Any, limit: int = 80) -> str:
    """表格单元：转义竖线/换行，防止把表格撑坏。"""
    text = _text(value).replace("|", "\\|").replace("\n", " ")
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text or "—"


def _kv_lines(source: Mapping[str, Any], *, limit: int = 200) -> list[str]:
    """键值列表：标量直出，标量数组逗号连接，嵌套结构走 JSON 再截断。"""
    lines: list[str] = []
    for key in sorted(source.keys(), key=str):
        value = source.get(key)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, (list, tuple)) and all(
                not isinstance(item, (Mapping, list, tuple)) for item in value):
            text = ", ".join(_text(item) for item in value if _text(item))
        elif isinstance(value, str):
            text = value.strip()
        else:
            text = as_text(value)
        if not text:
            continue
        lines.append(f"- `{key}`：{truncate(text, limit)}")
    return lines


def _severity(value: Any) -> str:
    text = _text(value).lower()
    return text if text in SEVERITY_ORDER else "info"


def _status_counts(items: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        key = _text(_pick(item, "status", "state", "outcome")).lower() or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return counts


def _count_text(counts: Mapping[str, int], order: Sequence[str] | None = None) -> str:
    keys = list(order or ()) + sorted(k for k in counts if k not in (order or ()))
    parts = [f"{key} {counts[key]}" for key in keys if counts.get(key)]
    return " / ".join(parts) if parts else "0"


def _claim_of(hypotheses: Mapping[str, dict[str, Any]], hypothesis_id: Any) -> str:
    node = hypotheses.get(_text(hypothesis_id))
    if not node:
        return _text(hypothesis_id) or "(未登记假设)"
    return _text(_pick(node, "claim", "title")) or _text(hypothesis_id)


# --------------------------------------------------------------- thinking 兜底

_THINK_BLOCK = re.compile(r"<thinking>.*?</thinking>", re.IGNORECASE | re.DOTALL)
_THINK_LINE = re.compile(
    r"^[ \t]*(?:thinking|reasoning|chain[-_ ]of[-_ ]thought|思考|推理|推理草稿|内心独白)[ \t]*[:：].*$",
    re.IGNORECASE | re.MULTILINE,
)


def scrub_reasoning(text: str) -> str:
    """报告正文不得包含 thinking / 推理草稿（契约 §3）。用于最终 markdown 兜底。"""
    out = _THINK_BLOCK.sub("", text or "")
    out = _THINK_LINE.sub("", out)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip() + "\n"


# --------------------------------------------------------------- 数据整形

def _split_findings(findings: Sequence[Mapping[str, Any]]) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (进入报告的 finding, 无证据被过滤的 confirmed, rejected)。

    契约/PLAN 验收线：`verified 必有 PoC；无证据 finding 不出现`。
    因此 status=confirmed 且 evidence_ids 为空的一律不进正文，只报数量（不隐藏事实）。
    """
    visible: list[dict[str, Any]] = []
    hidden_no_evidence: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for item in findings:
        finding = dict(item)
        status = _text(_pick(finding, "status")).lower()
        evidence_ids = normalize_evidence_ids(
            _pick(finding, "evidence_ids", "evidenceIds"))
        if status == "rejected":
            rejected.append(finding)
            continue
        if status == "confirmed" and not evidence_ids:
            hidden_no_evidence.append(finding)
            continue
        visible.append(finding)
    visible.sort(key=lambda f: (SEVERITY_ORDER.index(_severity(_pick(f, "severity"))),
                                _text(_pick(f, "title"))))
    return visible, hidden_no_evidence, rejected


# --------------------------------------------------------------- 九段

def _s1_summary(ctx: dict[str, Any]) -> list[str]:
    task = ctx["task"]
    kind = ctx["kind"]
    findings = ctx["findings"]
    hidden = ctx["findings_hidden"]
    rejected = ctx["findings_rejected"]
    evidence = ctx["evidence"]
    attempts = ctx["attempts"]
    pocs = ctx["pocs"]
    claims = ctx["claims"]
    experiments = ctx["experiments"]

    task_id = _text(_pick(task, "id", "task_id", "taskId")) or _text(ctx["task_id"])
    target = _text(_pick(task, "target_url", "targetUrl", "target"))
    mode = _text(_pick(task, "mode"))
    state = _text(_pick(task, "state"))
    auth_ref = _text(_pick(task, "authorization_ref", "authorizationRef"))

    if not any((task_id, target, mode, state)) and not findings and not evidence:
        return [insufficient("任务元数据、finding 与 evidence 均为空（backend 未返回数据）")]

    lines = [f"- 任务：`{task_id}`" if task_id else f"- 任务：{insufficient('task.id 未登记')}"]
    lines.append(f"- 目标：{target or insufficient('task.target_url 未登记')}")
    lines.append(f"- 模式 / 状态：{mode or '—'} / {state or '—'}")
    lines.append(
        "- 报告类型：" + ("final（可交付）" if kind == "final"
                          else "incomplete（未完成收尾，仅覆盖已完成部分）"))
    lines.append(f"- 授权引用：{auth_ref or insufficient('authorization_ref 未登记')}")

    if findings:
        sev_counts: dict[str, int] = {}
        for finding in findings:
            key = _severity(_pick(finding, "severity"))
            sev_counts[key] = sev_counts.get(key, 0) + 1
        status_counts = _status_counts(findings)
        lines.append(f"- 发现：{_count_text(status_counts, ('confirmed', 'candidate'))}"
                     f"（严重度：{_count_text(sev_counts, SEVERITY_ORDER)}）")
    else:
        lines.append("- 发现：" + insufficient("task_finding 为空（未产生可报告的发现）"))
    if hidden:
        lines.append(f"- 已过滤：{len(hidden)} 条 confirmed finding 缺 evidence_ids，"
                     "按“无证据不出现”规则不进入正文")
    if rejected:
        lines.append(f"- 已排除：{len(rejected)} 条 rejected finding")

    verified_pocs = sum(1 for poc in pocs if str(poc.get("verified")) in ("1", "True", "true"))
    lines.append(f"- 证据：evidence {len(evidence)} 条；attempt {len(attempts)} 条；"
                 f"PoC {len(pocs)} 个（verified {verified_pocs}）")
    if claims or experiments:
        claim_text = _count_text(_status_counts(claims),
                                 ("supported", "refuted", "open", "unknown"))
        experiment_text = _count_text(_status_counts(experiments),
                                      ("confirmed", "refuted", "inconclusive", "error"))
        lines.append(f"- claim：{claim_text}；experiment：{experiment_text}")

    confirmed = [f for f in findings if _text(_pick(f, "status")).lower() == "confirmed"]
    if confirmed:
        lines.append("")
        lines.append("**关键结论（来自 task_finding.status=confirmed）**")
        lines.append("")
        for finding in confirmed[:3]:
            lines.append(f"- [{_severity(_pick(finding, 'severity'))}] "
                         f"{_text(_pick(finding, 'title')) or '(未命名 finding)'}")
    elif findings:
        lines.append("")
        lines.append("- 尚无 confirmed finding：本报告不宣称任何已确认漏洞"
                     f"（{insufficient('task_finding.status 全部为 candidate')}）")
    return lines


def _s2_scope(ctx: dict[str, Any]) -> list[str]:
    task = ctx["task"]
    scope = ctx["scope"]
    mode = _text(_pick(task, "mode"))
    auth_ref = _text(_pick(task, "authorization_ref", "authorizationRef"))
    if not scope and not auth_ref:
        return [insufficient("task_scope 与 authorization_ref 均为空，无法证明授权边界")]

    lines: list[str] = []
    lines.append(f"- authorization_ref：{auth_ref or insufficient('未登记授权引用')}")
    lines.append(f"- 运行模式：{mode or '—'}")
    if scope:
        lines.append("")
        lines.append("**task_scope 快照**")
        lines.append("")
        lines.extend(_kv_lines(scope) or [f"- {insufficient('task_scope 为空对象')}"])
    else:
        lines.append("")
        lines.append(f"- task_scope：{insufficient('backend 未返回 task_scope')}")

    locks = _pick(scope, "tool_locks", "toolLocks", "allowed_tools", "allowedTools", "tools")
    if locks:
        lines.append(f"- 工具锁：{_compact(locks)}")
    else:
        lines.append(f"- 工具锁：{insufficient('task_scope 未记录 tool_locks')}")
    budget = ctx["context"].get("budget")
    lines.append(f"- 预算快照：{_compact(budget) if budget else insufficient('task_context.budget 未记录')}"
                 "（逐项对比见第三段）")
    return lines


def _s3_budget(ctx: dict[str, Any]) -> list[str]:
    context = ctx["context"]
    budget = _as_dict(context.get("budget"))
    steps = _num(_pick(context, "steps", "steps_spent", "stepsSpent"))
    seconds = _num(_pick(context, "seconds", "seconds_spent", "secondsSpent"))
    tokens = _num(_pick(context, "tokens", "tokens_spent", "tokensSpent"))

    budget_steps = _num(_pick(budget, "steps", "max_steps", "maxSteps", "step_budget"))
    budget_seconds = _num(_pick(budget, "seconds", "max_seconds", "maxSeconds",
                                "time_budget", "timeBudget"))
    budget_tokens = _num(_pick(budget, "tokens", "max_tokens", "maxTokens", "token_budget"))

    if not budget and steps is None and seconds is None and tokens is None:
        return [insufficient("task_context 未记录 budget/steps/seconds/tokens（无预算快照）")]

    lines = ["| 项目 | 预算 | 实际 | 剩余 |", "|---|---|---|---|"]
    for label, cap, used in (("步数", budget_steps, steps),
                             ("时长（秒）", budget_seconds, seconds),
                             ("token", budget_tokens, tokens)):
        remaining = (cap - used) if (cap is not None and used is not None) else None
        lines.append(f"| {label} | {_fmt_num(cap)} | {_fmt_num(used)} | {_fmt_num(remaining)} |")
    lines.append("")
    mode = _text(_pick(ctx["task"], "mode")) or _text(
        _pick(budget, "mode", "stop_mode", "stopMode", "budget_mode", "budgetMode"))
    lines.append(f"- 预算模式：{mode or insufficient('未记录 mode')}")
    over = []
    for label, cap, used in (("步数", budget_steps, steps),
                             ("时长", budget_seconds, seconds),
                             ("token", budget_tokens, tokens)):
        if cap is not None and used is not None and used > cap:
            over.append(label)
    if over:
        lines.append(f"- 超预算项：{', '.join(over)}（实际值 > 预算，报告需注明未完成原因）")
    else:
        lines.append("- 超预算项：无（实际值未超过已记录预算）" if budget or steps is not None
                     else f"- 超预算项：{insufficient('无预算可比对')}")
    stop = _pick(ctx["context"], "stop_reason", "stopReason", "stop_condition", "stopCondition")
    if stop:
        lines.append(f"- 停止条件：{truncate(stop, 200)}")
    return lines


def _s4_surface(ctx: dict[str, Any]) -> list[str]:
    tree = ctx["tree"]
    target = _as_dict(tree.get("target"))
    hypotheses = ctx["hypotheses"]
    if not target and not hypotheses:
        return [insufficient("task_tree 未记录 target/hypotheses（目标模型尚未建立）")]

    lines: list[str] = []
    if target:
        lines.append("**目标模型（task_tree.target）**")
        lines.append("")
        lines.extend(_kv_lines(target) or [f"- {insufficient('target 为空对象')}"])
        lines.append("")
    else:
        lines.append(f"- 目标模型：{insufficient('task_tree.target 未记录')}")
        lines.append("")

    if hypotheses:
        counts = _status_counts(hypotheses)
        lines.append(f"**假设（task_tree.hypotheses，共 {len(hypotheses)} 条）**："
                     f"{_count_text(counts, ('open', 'verifying', 'verified', 'exhausted', 'rejected'))}")
        lines.append("")
        for node in hypotheses[:_LIST_LIMIT]:
            claim = _text(_pick(node, "claim", "title")) or "(无 claim)"
            dimension = _text(_pick(node, "dimension")) or "—"
            status = _text(_pick(node, "status")) or "—"
            confidence = _fmt_num(_num(_pick(node, "confidence")))
            evidence_ids = normalize_evidence_ids(_pick(node, "evidence_ids", "evidenceIds"))
            evidence_text = ", ".join(evidence_ids) if evidence_ids else "无证据"
            lines.append(f"- [{status}/{dimension}] {claim}"
                         f"（confidence={confidence}，evidence={evidence_text}）")
        if len(hypotheses) > _LIST_LIMIT:
            lines.append(f"- …另有 {len(hypotheses) - _LIST_LIMIT} 条假设未展开")
    else:
        lines.append(f"- 假设：{insufficient('task_tree.hypotheses 为空')}")
    return lines


def _s5_findings(ctx: dict[str, Any]) -> list[str]:
    findings = ctx["findings"]
    hidden = ctx["findings_hidden"]
    poc_index = ctx["poc_index"]
    pocs = ctx["pocs"]
    used_poc_keys: set[str] = set()

    if not findings and not pocs:
        return [insufficient("task_finding 与 task_poc 均为空（没有可报告的发现与 PoC）")]

    lines: list[str] = []
    if hidden:
        lines.append(f"- 已过滤 {len(hidden)} 条 confirmed finding：缺 evidence_ids，"
                     "按“无证据 finding 不出现”规则不写入详情")
        lines.append("")

    for number, finding in enumerate(findings, start=1):
        finding_id = _text(_pick(finding, "id", "finding_id", "findingId"))
        title = _text(_pick(finding, "title")) or "(未命名 finding)"
        severity = _severity(_pick(finding, "severity"))
        status = _text(_pick(finding, "status")) or "unknown"
        evidence_ids = normalize_evidence_ids(_pick(finding, "evidence_ids", "evidenceIds"))
        lines.append(f"### 5.{number} [{severity}] {title}")
        lines.append("")
        lines.append(f"- finding_id：`{finding_id}`" if finding_id
                     else f"- finding_id：{insufficient('backend 未返回 finding.id')}")
        lines.append(f"- 状态：{status}")
        hypothesis_id = _text(_pick(finding, "hypothesis_id", "hypothesisId"))
        if hypothesis_id:
            claim_label = _claim_of(ctx["hypotheses_by_id"], hypothesis_id)
            lines.append(f"- 关联假设：{claim_label}（`{hypothesis_id}`）")
        lines.append("- evidence_ids：" + (", ".join(f"`{item}`" for item in evidence_ids)
                                           if evidence_ids else insufficient("finding 未绑定证据")))

        linked: list[dict[str, Any]] = []
        poc_id = _text(_pick(finding, "poc_id", "pocId"))
        if poc_id:
            linked.extend(poc_index.get("poc:" + poc_id, []))
        if finding_id:
            for poc in poc_index.get("finding:" + finding_id, []):
                if poc not in linked:
                    linked.append(poc)
        lines.append("")
        if linked:
            for ordinal, poc in enumerate(linked, start=1):
                key = _text(_pick(poc, "id", "poc_id", "pocId")) or f"{finding_id}#{ordinal}"
                used_poc_keys.add(key)
                lines.extend(build_poc_markdown(poc, level=4, ordinal=ordinal))
        else:
            lines.append("#### PoC")
            lines.append("")
            lines.append(insufficient("该 finding 未关联 task_poc；confirmed 必须有 verified PoC，"
                                      "本段不得表述为已复现"))
            lines.append("")
        lines.append("")

    orphans = []
    for poc in pocs:
        key = _text(_pick(poc, "id", "poc_id", "pocId"))
        if key and key in used_poc_keys:
            continue
        orphans.append(poc)
    if orphans:
        lines.append(f"### 5.{len(findings) + 1} 未绑定 finding 的 PoC（{len(orphans)} 个）")
        lines.append("")
        for ordinal, poc in enumerate(orphans, start=1):
            lines.extend(build_poc_markdown(poc, level=4, ordinal=ordinal))
    return lines


def _s6_chain(ctx: dict[str, Any]) -> list[str]:
    tree = ctx["tree"]
    hypotheses_by_id = ctx["hypotheses_by_id"]
    chain = (_as_list(tree.get("chain")) or _as_list(tree.get("attack_chain"))
             or _as_list(ctx["raw"].get("attack_chain")))
    edges = _as_list(tree.get("edges"))
    if not chain and not edges:
        return [insufficient("task_tree 中没有 chain/edges（攻击链尚未成链，不做推测）")]

    lines: list[str] = []
    if chain:
        lines.append(f"**攻击链节点（{len(chain)} 段，来自 task_tree.chain）**")
        lines.append("")
        for index, node in enumerate(chain, start=1):
            if not isinstance(node, Mapping):
                lines.append(f"{index}. {truncate(node, 200)}")
                continue
            label = _text(_pick(node, "claim", "title", "name", "step", "id")) or "(未命名节点)"
            status = _text(_pick(node, "status")) or "—"
            confidence = _fmt_num(_num(_pick(node, "confidence")))
            lines.append(f"{index}. {label}（status={status}，confidence={confidence}）")
            precondition = _text(_pick(node, "precondition"))
            effect = _text(_pick(node, "effect"))
            if precondition:
                lines.append(f"   - 前置条件：{precondition}")
            if effect:
                lines.append(f"   - 效果：{effect}")
        lines.append("")
    if edges:
        lines.append(f"**攻击链边（task_tree.edges，共 {len(edges)} 条）**")
        lines.append("")
        for index, edge in enumerate(edges, start=1):
            if not isinstance(edge, Mapping):
                continue
            source = _claim_of(hypotheses_by_id, _pick(edge, "from", "source"))
            dest = _claim_of(hypotheses_by_id, _pick(edge, "to", "target"))
            edge_type = _text(_pick(edge, "type")) or "—"
            status = _text(_pick(edge, "status")) or "—"
            confidence = _fmt_num(_num(_pick(edge, "confidence")))
            lines.append(f"{index}. {source} → {dest}"
                         f"（type={edge_type}，status={status}，confidence={confidence}）")
            precondition = _text(_pick(edge, "precondition"))
            effect = _text(_pick(edge, "effect"))
            if precondition:
                lines.append(f"   - 前置：{precondition}")
            if effect:
                lines.append(f"   - 效果：{effect}")
    return lines


def _s7_evidence(ctx: dict[str, Any]) -> list[str]:
    attempts = ctx["attempts"]
    evidence = ctx["evidence"]
    if not attempts and not evidence:
        return [insufficient("task_attempt 与 task_evidence 均为空（没有可附录的证据链）")]

    lines: list[str] = []
    if attempts:
        lines.append(f"**attempt（{len(attempts)} 条，最多列 {_TABLE_LIMIT} 条）**")
        lines.append("")
        lines.append("| attempt_id | 工具 | 状态 | 假设 | 时间 |")
        lines.append("|---|---|---|---|---|")
        for attempt in attempts[:_TABLE_LIMIT]:
            lines.append("| {id} | {tool} | {status} | {hyp} | {at} |".format(
                id=f"`{_cell(_pick(attempt, 'id', 'attempt_id', 'attemptId'), 40)}`",
                tool=_cell(_pick(attempt, "tool"), 24),
                status=_cell(_pick(attempt, "status"), 16),
                hyp=_cell(_pick(attempt, "hypothesis_id", "hypothesisId"), 16),
                at=_cell(_pick(attempt, "created_at", "createdAt"), 24),
            ))
        if len(attempts) > _TABLE_LIMIT:
            lines.append(f"| … | 另有 {len(attempts) - _TABLE_LIMIT} 条 | | | |")
        lines.append("")
    else:
        lines.append(f"- attempt：{insufficient('task_attempt 为空')}")
        lines.append("")

    if evidence:
        lines.append(f"**evidence（{len(evidence)} 条，最多列 {_TABLE_LIMIT} 条）**")
        lines.append("")
        lines.append("| evidence_id | 类型 | 来源 | 摘要 | 时间 |")
        lines.append("|---|---|---|---|---|")
        for item in evidence[:_TABLE_LIMIT]:
            lines.append("| {id} | {type} | {source} | {summary} | {at} |".format(
                id=f"`{_cell(_pick(item, 'id', 'evidence_id', 'evidenceId'), 40)}`",
                type=_cell(_pick(item, "type", "evidence_type", "evidenceType"), 20),
                source=_cell(_pick(item, "source"), 40),
                summary=_cell(_pick(item, "summary"), 60),
                at=_cell(_pick(item, "created_at", "createdAt"), 24),
            ))
        if len(evidence) > _TABLE_LIMIT:
            lines.append(f"| … | 另有 {len(evidence) - _TABLE_LIMIT} 条 | | | |")
        lines.append("")

        sampled = [item for item in evidence if _pick(item, "payload") is not None][:_PAYLOAD_SAMPLES]
        if sampled:
            lines.append(f"**抽样 payload（前 {len(sampled)} 条）**")
            lines.append("")
            for item in sampled:
                lines.append(f"`{_text(_pick(item, 'id', 'evidence_id', 'evidenceId'))}`：")
                lines.append("")
                lines.append(fence(truncate(_pick(item, "payload"), 400), "json"))
                lines.append("")
        else:
            lines.append(f"- 抽样 payload：{insufficient('evidence.payload 全部为空')}")
    else:
        lines.append(f"- evidence：{insufficient('task_evidence 为空')}")
    return lines


_FIX_KEYS = ("remediation", "fix", "fix_suggestion", "fixSuggestion", "suggestion", "advice")


def _s8_risk(ctx: dict[str, Any]) -> list[str]:
    findings = ctx["findings"]
    hidden = ctx["findings_hidden"]
    if not findings:
        extra = []
        if hidden:
            extra.append(f"{len(hidden)} 条 confirmed finding 缺证据被过滤")
        if ctx["claims"]:
            extra.append("存在 claim 但无 finding")
        reason = "没有 finding 数据，无法给出风险分级与修复建议"
        if extra:
            reason += "（" + "；".join(extra) + "）"
        return [insufficient(reason)]

    lines: list[str] = []
    for severity in SEVERITY_ORDER:
        group = [f for f in findings if _severity(_pick(f, "severity")) == severity]
        if not group:
            continue
        lines.append(f"### {severity}（{len(group)} 条）")
        lines.append("")
        for finding in group:
            title = _text(_pick(finding, "title")) or "(未命名 finding)"
            finding_id = _text(_pick(finding, "id", "finding_id", "findingId"))
            fix = _text(_pick(finding, *_FIX_KEYS))
            evidence_ids = normalize_evidence_ids(_pick(finding, "evidence_ids", "evidenceIds"))
            lines.append(f"- {title}（`{finding_id}`）")
            if fix:
                lines.append(f"  - 修复建议：{fix}")
            else:
                lines.append("  - 修复建议：" + insufficient(
                    "finding 未记录 remediation/fix 字段；需依据第五段 PoC 人工确认修复方案"))
            lines.append("  - 关联证据：" +
                         (", ".join(f"`{item}`" for item in evidence_ids)
                          if evidence_ids else insufficient("无证据")))
        lines.append("")
    lines.append("> 分级口径：severity 直接取 task_finding.severity，未做主观上调；"
                 "修复建议只引用 finding 中已记录的字段，不臆造方案。")
    return lines


def _s9_conclusion(ctx: dict[str, Any]) -> list[str]:
    kind = ctx["kind"]
    reason = ctx["reason"]
    findings = ctx["findings"]
    pocs = ctx["pocs"]
    evidence = ctx["evidence"]
    hypotheses = ctx["hypotheses"]
    experiments = ctx["experiments"]
    claims = ctx["claims"]

    if not any((reason, findings, evidence, hypotheses, claims, experiments)):
        head = [insufficient("任务没有收尾原因、证据、假设与实验数据（只能用 kind 占位）"), ""]
    else:
        head = []

    lines: list[str] = list(head)
    if kind == "final":
        lines.append("- 判定：**final** — 证据与 PoC 已满足可交付条件，可按第五/七段复核")
    else:
        lines.append("- 判定：**incomplete** — "
                     + (f"收尾原因：{reason}" if reason else insufficient("未提供 reason"))
                     + "；本报告只覆盖已经落到 task_* 的数据，未完成部分不计入结论")

    verified = sum(1 for poc in pocs if str(poc.get("verified")) in ("1", "True", "true"))
    confirmed = sum(1 for f in findings if _text(_pick(f, "status")).lower() == "confirmed")
    lines.append(f"- 覆盖范围：confirmed finding {confirmed} 条；PoC {len(pocs)} 个"
                 f"（verified {verified}）；evidence {len(evidence)} 条")

    actions: list[str] = []
    for node in hypotheses:
        status = _text(_pick(node, "status")).lower()
        if status in ("open", "verifying"):
            actions.append(f"继续验证假设：{_text(_pick(node, 'claim', 'title'))}")
    for experiment in experiments:
        outcome = _text(_pick(experiment, "outcome")).lower()
        if outcome in ("inconclusive", "error"):
            label = _text(_pick(experiment, "summary")) or _text(_pick(experiment, "method")) \
                or _text(_pick(experiment, "id"))
            actions.append(f"复测实验（{outcome}）：{label}")
    for claim in claims:
        status = _text(_pick(claim, "status")).lower()
        if status in ("open", "unknown"):
            label = _text(_pick(claim, "statement")) or _text(_pick(claim, "claim_key")) \
                or _text(_pick(claim, "id"))
            actions.append(f"待定 claim（{status}）：{label}")
    if kind != "final":
        actions.append("resume 任务或重跑后 regenerate 报告，替换本 incomplete 快照")

    lines.append("")
    lines.append("**后续动作**")
    lines.append("")
    if actions:
        for action in actions[:_LIST_LIMIT]:
            lines.append(f"- {action}")
        if len(actions) > _LIST_LIMIT:
            lines.append(f"- …另有 {len(actions) - _LIST_LIMIT} 项未展开")
    else:
        lines.append(f"- {insufficient('未记录未完成的假设/claim/实验，无可派生的后续动作')}")
    return lines


# --------------------------------------------------------------- five_lens

def _lens(verdict: str, evidence_ids: Iterable[Any], confidence: float) -> dict[str, Any]:
    ids = []
    for item in evidence_ids:
        text = _text(item)
        if text and text not in ids:
            ids.append(text)
    if verdict.startswith(INSUFFICIENT):
        return {"verdict": verdict, "evidence_ids": ids, "confidence": 0.0}
    return {"verdict": verdict, "evidence_ids": ids,
            "confidence": round(max(0.0, min(1.0, float(confidence))), 2)}


def _evidence_of_types(evidence: Sequence[Mapping[str, Any]],
                       needles: Sequence[str]) -> list[str]:
    ids: list[str] = []
    for item in evidence:
        kind = _text(_pick(item, "type", "evidence_type", "evidenceType")).lower()
        if any(needle in kind for needle in needles):
            value = _text(_pick(item, "id", "evidence_id", "evidenceId"))
            if value and value not in ids:
                ids.append(value)
    return ids


def _five_lens(ctx: dict[str, Any]) -> dict[str, Any]:
    evidence = ctx["evidence"]
    hypotheses = ctx["hypotheses"]
    tree = ctx["tree"]
    target = _as_dict(tree.get("target"))
    findings = ctx["findings"]
    attempts = ctx["attempts"]
    claims = ctx["claims"]

    surface_evidence = _evidence_of_types(
        evidence, ("http", "url", "crawl", "port", "dns", "oob", "session", "route"))
    if target or hypotheses:
        verdict = (f"task_tree 记录了目标模型"
                   f"（{len(target)} 个字段）与 {len(hypotheses)} 条假设")
        surface = _lens(verdict, surface_evidence, 0.4 + 0.1 * min(len(hypotheses), 4))
    else:
        surface = _lens(insufficient("task_tree 无 target/hypotheses"), [], 0.0)

    exchanges = _evidence_of_types(evidence, ("http", "exchange", "session", "dataflow"))
    if len(exchanges) >= 3:
        dataflow = _lens(f"已捕获 {len(exchanges)} 条请求/响应证据，可支撑数据流判断",
                         exchanges, 0.7)
    else:
        dataflow = _lens(insufficient(
            f"仅 {len(exchanges)} 条请求/响应证据（需 ≥3 才能建立数据流）"), exchanges, 0.0)

    code_ids = _evidence_of_types(
        evidence, ("js", "source", "code", "static", "frontend", "bundle"))
    if code_ids:
        code_audit = _lens(f"已取得 {len(code_ids)} 条源码/JS 证据并据此审计", code_ids, 0.6)
    else:
        code_audit = _lens(insufficient("没有源码/JS 证据，代码审计未发生"), [], 0.0)

    business_ids: list[str] = []
    business_dim = [h for h in hypotheses
                    if _text(_pick(h, "dimension")).lower() in ("business", "logic")]
    for node in business_dim:
        business_ids.extend(normalize_evidence_ids(_pick(node, "evidence_ids", "evidenceIds")))
    if business_dim or claims:
        business = _lens(
            f"记录了 {len(business_dim)} 条业务维度假设与 {len(claims)} 条 claim",
            business_ids, 0.4 + 0.1 * min(len(business_dim), 3))
    else:
        business = _lens(insufficient("无业务维度假设与 claim"), [], 0.0)

    chain_ids = []
    for finding in findings:
        chain_ids.extend(normalize_evidence_ids(_pick(finding, "evidence_ids", "evidenceIds")))
    for attempt in attempts:
        chain_ids.extend(normalize_evidence_ids(_pick(attempt, "evidence_ids", "evidenceIds")))
    if chain_ids:
        evidence_chain = _lens(
            f"{len(attempts)} 条 attempt 与 {len(chain_ids)} 条证据 ID 可回溯到 finding",
            chain_ids, 0.5 + 0.1 * min(len(findings), 3))
    elif evidence:
        evidence_chain = _lens(
            f"有 {len(evidence)} 条 evidence，但尚未绑定到 finding/attempt",
            [i for i in (_text(_pick(e, "id", "evidence_id", "evidenceId")) for e in evidence) if i],
            0.3)
    else:
        evidence_chain = _lens(insufficient("没有 evidence 记录"), [], 0.0)

    return {
        "attack_surface": surface,
        "dataflow": dataflow,
        "code_audit": code_audit,
        "business": business,
        "evidence_chain": evidence_chain,
    }


# --------------------------------------------------------------- 入口

def _context(data: Mapping[str, Any]) -> dict[str, Any]:
    task = _as_dict(data.get("task"))
    scope = _as_dict(data.get("scope"))
    context = _as_dict(data.get("context"))
    tree = _as_dict(data.get("tree"))
    hypotheses = _dicts(tree.get("hypotheses")) or _dicts(data.get("hypotheses"))
    attempts = _dicts(data.get("attempts")) or _dicts(tree.get("attempts"))
    evidence = _dicts(data.get("evidence"))
    findings_raw = _dicts(data.get("findings"))
    findings, hidden, rejected = _split_findings(findings_raw)
    pocs = _dicts(data.get("pocs"))
    claims = _dicts(data.get("claims"))
    experiments = _dicts(data.get("experiments"))
    kind = _text(data.get("kind")).lower()
    if kind not in ("final", "incomplete"):
        kind = "incomplete"
    return {
        "raw": dict(data),
        "task": task,
        "task_id": _text(data.get("task_id")),
        "scope": scope,
        "context": context,
        "tree": tree,
        "hypotheses": hypotheses,
        "hypotheses_by_id": {_text(_pick(h, "id")): h for h in hypotheses
                            if _text(_pick(h, "id"))},
        "attempts": attempts,
        "evidence": evidence,
        "findings": findings,
        "findings_hidden": hidden,
        "findings_rejected": rejected,
        "pocs": pocs,
        "poc_index": index_pocs_by_finding(pocs),
        "claims": claims,
        "experiments": experiments,
        "kind": kind,
        "reason": _text(data.get("reason")),
    }


_BUILDERS: tuple[tuple[str, Callable[[dict[str, Any]], list[str]]], ...] = (
    ("executive_summary", _s1_summary),
    ("scope_authorization", _s2_scope),
    ("run_policy_budget", _s3_budget),
    ("attack_surface", _s4_surface),
    ("findings_detail", _s5_findings),
    ("attack_chain", _s6_chain),
    ("evidence_chain", _s7_evidence),
    ("risk_remediation", _s8_risk),
    ("conclusion_next", _s9_conclusion),
)


def compose_report(data: Mapping[str, Any] | None) -> dict[str, Any]:
    """把任务数据合成为九段报告。

    入参 ``data``（见契约 §3 / report_tools._collect_task_data）：
    ``{task, scope, context, tree, attempts, evidence, findings, pocs, claims,
    experiments, kind, reason}``。缺键一律按“没数据”处理，不抛异常。
    """
    ctx = _context(_as_dict(data))
    blocks: list[str] = []
    sections: list[dict[str, Any]] = []
    for order, (key, builder) in enumerate(_BUILDERS, start=1):
        title = dict(SECTION_TITLES)[key]
        try:
            lines = builder(ctx)
        except Exception as exc:  # noqa: BLE001 单段渲染失败不能拖垮整份报告
            lines = [insufficient(f"该段落渲染失败：{type(exc).__name__}: {exc}")]
        body = "\n".join(lines).strip() or insufficient("该段落没有任何数据")
        blocks.append(f"## {title}\n\n{body}\n")
        sections.append({"key": key, "title": title, "order": order})
    markdown = scrub_reasoning("\n".join(blocks))
    return {"markdown": markdown, "sections": sections, "five_lens": _five_lens(ctx)}
