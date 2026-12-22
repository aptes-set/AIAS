"""P4.5 上下文投影：把「任务上下文」压成**有界**投影再喂给 Reasoner。

00-PLAN P4.5：「上下文投影：按预算裁剪 target/tree/机制/打开实验（P5 表结构就位后做）」。
投影只放摘要与 id，详情留在 evidence/tree 里按 id 懒加载（后续步骤/工具再取）。

输出固定段（缺数据就空着，不编造）：

    target            目标 / scope 摘要
    tree              假设或状态摘要（仅 id + 一句话）
    mechanism         已命中机制 / 工具族计数
    open_experiments  P5 claim/experiment 摘要（不存在则为空）
    recent_evidence   最近 K 条 id + type
    coverage          EXP-01..03：已探测端点（按 path 归一化）/ 未探测候选 /
                      停滞提示（第 7 段，2026-12-10 探索偏置加入）
    budget            预算使用量 vs 额度

coverage 段的数据来源（按优先级，全部是"已发生过的事实"，不许猜）：

    context["observations"] | ["history"] | ["steps"]     前序 observation 序列
    context["probed"] | ["explored_paths"]                显式已探测列表
    context["target"]["attack_surface"] | ["candidates"]  已抓到的候选
    observation.data.links + body_preview 里的 href/src/action/路径字面量

`RUNTIME_COVERAGE_ENABLED=0` 或 `project(..., include_coverage=False)` 可关掉
（验收脚本用它做"有提示 vs 无提示"的对照）。

`project(context)` 是纯函数：给定同一份输入与同一个字符预算，结果稳定；
字符预算默认 4000（`RUNTIME_PROJECTION_MAX_CHARS` 可覆盖），超限按优先级裁剪，
`target` 与 `budget` 是必需字段，永远保留。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable
from urllib.parse import urlparse

DEFAULT_MAX_CHARS = 4000
ENV_MAX_CHARS = "RUNTIME_PROJECTION_MAX_CHARS"
ENV_ENABLED = "RUNTIME_PROJECTION_ENABLED"
ENV_COVERAGE = "RUNTIME_COVERAGE_ENABLED"

KEY_ORDER: tuple[str, ...] = (
    "target",
    "tree",
    "mechanism",
    "open_experiments",
    "recent_evidence",
    "coverage",
    "budget",
)
REQUIRED_KEYS: tuple[str, ...] = ("target", "budget")

DEFAULT_TREE_LIMIT = 12
DEFAULT_MECHANISM_LIMIT = 8
DEFAULT_EXPERIMENT_LIMIT = 6
DEFAULT_EVIDENCE_LIMIT = 8
DEFAULT_EXPLORED_LIMIT = 12
DEFAULT_UNEXPLORED_LIMIT = 12

#: 连续这么多步都在同一个 path → 提示"当前假设停滞，考虑换面"。
DEFAULT_STAGNATION_REPEAT = 2

_CLAIM_CHARS = 120
_TOKEN_CHARS = 80

# 从 HTML/JS 里捞候选端点：属性值 + 裸路径字面量。
_ATTR_RE = re.compile(
    r"""(?:href|src|action|data-url|data-href)\s*=\s*["']([^"'>\s]{1,300})["']""",
    re.I,
)
_PATH_LITERAL_RE = re.compile(r"""["'`](/[A-Za-z0-9_\-./~%{}$]{2,120})["'`]""")
_NUM_SEG_RE = re.compile(r"^(?:\d{1,12}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{16,})$")


# ----------------------------------------------------------------- 环境开关


def projection_enabled() -> bool:
    """`RUNTIME_PROJECTION_ENABLED`，默认 1（开启）。"""
    raw = os.getenv(ENV_ENABLED, "1")
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


def projection_max_chars() -> int:
    """字符预算，默认 4000，可用 `RUNTIME_PROJECTION_MAX_CHARS` 覆盖。"""
    raw = os.getenv(ENV_MAX_CHARS, "")
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        value = DEFAULT_MAX_CHARS
    return max(1, value)


# ----------------------------------------------------------------- 工具函数


def _text(value: Any, limit: int = _TOKEN_CHARS) -> str:
    return " ".join(str(value or "").split())[:limit]


def _as_mapping(context: Any) -> dict[str, Any]:
    if context is None:
        return {}
    if isinstance(context, dict):
        return context
    dump = getattr(context, "model_dump", None)
    if callable(dump):
        try:
            return dict(dump())
        except Exception:  # pragma: no cover - defensive
            return {}
    return {}


def _first(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, "", [], {}):
            return data[key]
    return None


def _string_list(value: Any, limit: int, item_limit: int = _TOKEN_CHARS) -> list[str]:
    out: list[str] = []
    for item in value or []:
        text = _text(item, item_limit)
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


# ----------------------------------------------------------------- 六段构建


def _target_section(data: dict[str, Any]) -> dict[str, Any]:
    raw = _first(data, "target_summary", "target", "target_model") or {}
    section: dict[str, Any] = {}
    if isinstance(raw, str):
        section["summary"] = _text(raw, 240)
    elif isinstance(raw, dict):
        summary = _first(raw, "summary", "target", "url", "name", "host")
        if summary is not None:
            section["summary"] = _text(summary, 240)
        tech = _string_list(raw.get("tech_stack"), 8, 40)
        if tech:
            section["tech_stack"] = tech
        surface = _string_list(raw.get("attack_surface"), 8, 80)
        if surface:
            section["attack_surface"] = surface
    scope = data.get("scope") if isinstance(data.get("scope"), dict) else {}
    scope_summary: dict[str, Any] = {}
    if "read_only" in scope:
        scope_summary["read_only"] = bool(scope.get("read_only"))
    if scope.get("max_risk"):
        scope_summary["max_risk"] = _text(scope.get("max_risk"), 20)
    caps = _string_list(scope.get("allowed_capabilities"), 6, 40)
    if caps:
        scope_summary["allowed_capabilities"] = caps
    denied = _string_list(scope.get("denied_domains"), 6, 40)
    if denied:
        scope_summary["denied_domains"] = denied
    if scope_summary:
        section["scope"] = scope_summary
    return section


def _tree_section(data: dict[str, Any], limit: int) -> dict[str, Any]:
    raw = _first(data, "tree", "tree_summary", "tree_digest") or {}
    items: list[dict[str, str]] = []
    counts: dict[str, Any] = {}
    if isinstance(raw, dict):
        hypotheses = raw.get("hypotheses") or raw.get("items")
        if isinstance(hypotheses, list):
            for entry in hypotheses:
                if not isinstance(entry, dict):
                    continue
                claim = _text(_first(entry, "claim", "title", "statement") or "", _CLAIM_CHARS)
                if not claim:
                    continue
                item = {"id": _text(entry.get("id"), 60), "claim": claim}
                status = _text(entry.get("status"), 20)
                if status:
                    item["status"] = status
                items.append(item)
                if len(items) >= limit:
                    break
        for key in ("total", "open", "verifying", "verified", "exhausted", "rejected", "candidate"):
            if key in raw and isinstance(raw[key], (int, float)):
                counts[key] = raw[key]
    elif isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                claim = _text(_first(entry, "claim", "title") or "", _CLAIM_CHARS)
                if not claim:
                    continue
                item = {"id": _text(entry.get("id"), 60), "claim": claim}
                status = _text(entry.get("status"), 20)
                if status:
                    item["status"] = status
                items.append(item)
            else:
                claim = _text(entry, _CLAIM_CHARS)
                if claim:
                    items.append({"id": "", "claim": claim})
            if len(items) >= limit:
                break
    section: dict[str, Any] = {"items": items}
    if counts:
        section["counts"] = counts
    # TREE-03：结论回注的边必须"看得见"，否则下一步又要重新推一遍。
    # 只放 id/状态/证据条数——详情按 id 懒加载。
    edges: list[dict[str, Any]] = []
    raw_edges = raw.get("edges") if isinstance(raw, dict) else None
    if isinstance(raw_edges, list):
        for entry in raw_edges:
            if not isinstance(entry, dict) or not entry.get("evidence_ids"):
                continue
            edges.append({
                "id": _text(entry.get("id"), 60),
                "status": _text(entry.get("status"), 20),
                "evidence": len(entry.get("evidence_ids") or []),
            })
            if len(edges) >= 6:
                break
    if edges:
        section["edges"] = edges
    return section


def _mechanism_section(data: dict[str, Any], limit: int) -> dict[str, Any]:
    raw = _first(data, "mechanism", "mechanisms", "tool_counts", "tool_history") or {}
    counts: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        pairs = [(str(k), v) for k, v in raw.items()]
    elif isinstance(raw, list):
        pairs = []
        for entry in raw:
            if isinstance(entry, dict):
                pairs.append((str(_first(entry, "tool", "name", "mechanism") or ""), entry.get("count")))
            else:
                pairs.append((str(entry), 1))
    else:
        pairs = []
    cleaned: list[tuple[str, int]] = []
    for name, value in pairs:
        name = _text(name, 40)
        if not name:
            continue
        try:
            count = int(value or 0)
        except (TypeError, ValueError):
            count = 0
        cleaned.append((name, max(0, count)))
    cleaned.sort(key=lambda item: (-item[1], item[0]))
    for name, count in cleaned[:limit]:
        counts.append({"tool": name, "count": count})
    return {"families": counts, "total": sum(count for _, count in cleaned)}


def _experiments_section(data: dict[str, Any], limit: int) -> list[dict[str, str]]:
    raw = _first(data, "open_experiments", "experiments", "claims") or []
    items: list[dict[str, str]] = []
    if isinstance(raw, dict):
        raw = list(raw.values())
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict):
            summary = _text(_first(entry, "summary", "claim", "statement", "method") or "", _CLAIM_CHARS)
            if not summary:
                continue
            item = {"id": _text(_first(entry, "id", "claim_id", "claim_key"), 60), "summary": summary}
            status = _text(entry.get("status") or entry.get("outcome"), 20)
            if status:
                item["status"] = status
            items.append(item)
        else:
            summary = _text(entry, _CLAIM_CHARS)
            if summary:
                items.append({"id": "", "summary": summary})
        if len(items) >= limit:
            break
    return items


def _evidence_section(data: dict[str, Any], limit: int) -> list[dict[str, str]]:
    raw = _first(data, "recent_evidence", "evidence", "evidence_digest") or []
    items: list[dict[str, str]] = []
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict):
            evidence_id = _text(_first(entry, "id", "evidence_id") or "", 60)
            if not evidence_id:
                continue
            items.append({"id": evidence_id, "type": _text(entry.get("type"), 40)})
        else:
            text = _text(entry, 60)
            if text:
                items.append({"id": text, "type": ""})
    return items[-limit:] if limit > 0 else []


def _budget_section(data: dict[str, Any]) -> dict[str, Any]:
    raw = data.get("budget") if isinstance(data.get("budget"), dict) else {}
    used: dict[str, Any] = {}
    limits: dict[str, Any] = {}
    for key in ("steps", "seconds", "tokens"):
        if key in raw and isinstance(raw[key], (int, float)):
            used[key] = raw[key]
        for alias in (f"max_{key}", f"{key}_limit", f"max_{key}_per_task"):
            if alias in raw and isinstance(raw[alias], (int, float)):
                limits[key] = raw[alias]
                break
    section: dict[str, Any] = {"used": used}
    if limits:
        section["limits"] = limits
    return section


def coverage_enabled() -> bool:
    """`RUNTIME_COVERAGE_ENABLED`，默认 1；关掉 = 不喂探索偏置（做对照用）。"""
    raw = os.getenv(ENV_COVERAGE, "1")
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


# ----------------------------------------------------------------- 覆盖度（EXP）

def normalize_path(value: Any) -> str:
    """URL / 路径 → 归一化 path：去掉 query、去尾斜杠、把数字与 uuid 段折成 ``{id}``。

    为什么折 ``{id}``：``/api/users/1`` 和 ``/api/users/2`` 是**同一个攻击面**，
    不折的话"连续 5 步都在打同一个接口"会被算成 5 个不同端点，停滞检测永远不触发。
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        try:
            path = urlparse(raw).path or "/"
        except ValueError:
            path = raw
    elif raw.startswith("//"):
        try:
            path = urlparse("http:" + raw).path or "/"
        except ValueError:
            path = raw
    else:
        path = raw.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        path = "/" + path
    segments = [("{" + "id" + "}") if _NUM_SEG_RE.match(seg) else seg
                for seg in path.split("/") if seg]
    return "/" + "/".join(segments) if segments else "/"


def _observations(data: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("observations", "history", "steps"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _obs_payload(observation: dict[str, Any]) -> dict[str, Any]:
    payload = observation.get("data")
    return payload if isinstance(payload, dict) else {}


def _obs_url(observation: dict[str, Any]) -> str:
    payload = _obs_payload(observation)
    for key in ("url", "final_url", "target"):
        value = payload.get(key) or observation.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _dedupe(values: list[str], limit: int) -> list[str]:
    out: list[str] = []
    for value in values:
        text = str(value or "")
        if text and text not in out:
            out.append(text)
    return out[-limit:] if limit > 0 else []


def _candidates_from_observation(observation: dict[str, Any]) -> list[str]:
    payload = _obs_payload(observation)
    found: list[str] = []
    links = payload.get("links") or payload.get("urls") or []
    if isinstance(links, list):
        found.extend(str(item) for item in links if isinstance(item, (str, int)))
    body = str(payload.get("body_preview") or observation.get("body_preview") or "")
    if body:
        found.extend(match.group(1) for match in _ATTR_RE.finditer(body))
        found.extend(match.group(1) for match in _PATH_LITERAL_RE.finditer(body))
    return found


def _explicit_list(data: dict[str, Any], *keys: str) -> list[str]:
    out: list[str] = []
    for key in keys:
        value = data.get(key)
        if isinstance(value, str):
            out.append(value)
        elif isinstance(value, list):
            out.extend(str(item) for item in value if isinstance(item, (str, int)))
    return out


def _coverage_section(
    data: dict[str, Any],
    *,
    explored_limit: int = DEFAULT_EXPLORED_LIMIT,
    unexplored_limit: int = DEFAULT_UNEXPLORED_LIMIT,
    stagnation_repeat: int = DEFAULT_STAGNATION_REPEAT,
) -> dict[str, Any]:
    """已探测 / 未探测 / 停滞提示——三段都只来自"已发生的观察"。"""
    observations = _observations(data)

    explored_raw: list[str] = []
    for observation in observations:
        url = _obs_url(observation)
        if url:
            explored_raw.append(url)
    explored_raw.extend(_explicit_list(data, "probed", "explored_paths", "visited"))
    explored = _dedupe([normalize_path(item) for item in explored_raw], explored_limit)

    candidate_raw: list[str] = []
    for observation in observations:
        candidate_raw.extend(_candidates_from_observation(observation))
    target = data.get("target") if isinstance(data.get("target"), dict) else {}
    candidate_raw.extend(_string_list(target.get("attack_surface"), 40, 120))
    candidate_raw.extend(_explicit_list(data, "candidates", "endpoint_candidates"))
    seen = set(explored)
    unexplored = _dedupe(
        [normalize_path(item) for item in candidate_raw
         if normalize_path(item) and normalize_path(item) not in seen],
        unexplored_limit,
    )

    section: dict[str, Any] = {"explored": explored, "unexplored": unexplored}

    # 停滞提示：尾部连续同一 path。只提示，不换工具、不终止任务。
    tail: list[str] = []
    for observation in observations:
        url = _obs_url(observation)
        if url:
            tail.append(normalize_path(url))
    repeat = 0
    if tail:
        last = tail[-1]
        for path in reversed(tail):
            if path != last:
                break
            repeat += 1
    if tail and repeat >= max(2, int(stagnation_repeat)):
        hint = (
            f"连续 {repeat} 步都在 {tail[-1]}：当前假设停滞，考虑换面"
            "（同域未探测路径 / 换个参数或方法 / 换身份）"
        )
        if unexplored:
            hint += "；未探测候选：" + "、".join(unexplored[:6])
        section["stagnation"] = {
            "path": tail[-1],
            "steps": repeat,
            "hint": hint,
        }
    return section


def project(
    context: Any,
    *,
    max_chars: int | None = None,
    tree_limit: int = DEFAULT_TREE_LIMIT,
    mechanism_limit: int = DEFAULT_MECHANISM_LIMIT,
    experiment_limit: int = DEFAULT_EXPERIMENT_LIMIT,
    evidence_limit: int = DEFAULT_EVIDENCE_LIMIT,
    explored_limit: int = DEFAULT_EXPLORED_LIMIT,
    unexplored_limit: int = DEFAULT_UNEXPLORED_LIMIT,
    stagnation_repeat: int = DEFAULT_STAGNATION_REPEAT,
    include_coverage: bool | None = None,
) -> dict[str, Any]:
    """把上下文压成有界投影（纯函数；不读网络、不写状态、不做决策）。"""
    data = _as_mapping(context)
    limit = int(max_chars if max_chars is not None else projection_max_chars())
    limit = max(1, limit)
    coverage_on = coverage_enabled() if include_coverage is None else bool(include_coverage)

    projection: dict[str, Any] = {
        "target": _target_section(data),
        "tree": _tree_section(data, max(0, tree_limit)),
        "mechanism": _mechanism_section(data, max(0, mechanism_limit)),
        "open_experiments": _experiments_section(data, max(0, experiment_limit)),
        "recent_evidence": _evidence_section(data, max(0, evidence_limit)),
        "coverage": (
            _coverage_section(
                data,
                explored_limit=max(0, explored_limit),
                unexplored_limit=max(0, unexplored_limit),
                stagnation_repeat=stagnation_repeat,
            )
            if coverage_on
            else {"explored": [], "unexplored": []}
        ),
        "budget": _budget_section(data),
    }
    if _size(projection) <= limit:
        return projection

    return _trim(projection, limit)


# ----------------------------------------------------------------- 优先级裁剪


def _drop_optional(projection: dict[str, Any], key: str) -> None:
    projection.pop(key, None)


def _trim_steps() -> list[Callable[[dict[str, Any]], None]]:
    """按优先级裁剪：先砍「可再取回」的细节，最后才动 target。"""

    def clear_experiments(p: dict[str, Any]) -> None:
        if p.get("open_experiments"):
            p["open_experiments"] = []

    def shrink_tree_1(p: dict[str, Any]) -> None:
        tree = p.get("tree")
        if isinstance(tree, dict) and isinstance(tree.get("items"), list):
            tree["items"] = [
                {**item, "claim": _text(item.get("claim"), 60)}
                for item in tree["items"][:6]
            ]

    def shrink_mechanism(p: dict[str, Any]) -> None:
        mech = p.get("mechanism")
        if isinstance(mech, dict) and isinstance(mech.get("families"), list):
            mech["families"] = mech["families"][:4]

    def shrink_evidence(p: dict[str, Any]) -> None:
        if isinstance(p.get("recent_evidence"), list):
            p["recent_evidence"] = p["recent_evidence"][-4:]

    def shrink_coverage(p: dict[str, Any]) -> None:
        coverage = p.get("coverage")
        if not isinstance(coverage, dict):
            return
        if isinstance(coverage.get("explored"), list):
            coverage["explored"] = coverage["explored"][-6:]
        if isinstance(coverage.get("unexplored"), list):
            coverage["unexplored"] = coverage["unexplored"][:4]
        hint = coverage.get("stagnation")
        if isinstance(hint, dict) and hint.get("hint"):
            hint["hint"] = _text(hint["hint"], 60)

    def drop_coverage(p: dict[str, Any]) -> None:
        _drop_optional(p, "coverage")

    def shrink_tree_2(p: dict[str, Any]) -> None:
        tree = p.get("tree")
        if isinstance(tree, dict) and isinstance(tree.get("items"), list):
            tree["items"] = [
                {**item, "claim": _text(item.get("claim"), 40)}
                for item in tree["items"][:3]
            ]

    def shrink_evidence_2(p: dict[str, Any]) -> None:
        if isinstance(p.get("recent_evidence"), list):
            p["recent_evidence"] = p["recent_evidence"][-2:]

    def drop_experiments(p: dict[str, Any]) -> None:
        _drop_optional(p, "open_experiments")

    def drop_tree(p: dict[str, Any]) -> None:
        _drop_optional(p, "tree")

    def drop_mechanism(p: dict[str, Any]) -> None:
        _drop_optional(p, "mechanism")

    def drop_evidence(p: dict[str, Any]) -> None:
        _drop_optional(p, "recent_evidence")

    def shrink_target_details(p: dict[str, Any]) -> None:
        target = p.get("target")
        if isinstance(target, dict):
            target.pop("tech_stack", None)
            target.pop("attack_surface", None)
            scope = target.get("scope")
            if isinstance(scope, dict):
                if isinstance(scope.get("allowed_capabilities"), list):
                    scope["allowed_capabilities"] = scope["allowed_capabilities"][:3]
                scope.pop("denied_domains", None)

    return [
        clear_experiments,
        shrink_tree_1,
        shrink_mechanism,
        shrink_evidence,
        shrink_coverage,
        shrink_tree_2,
        shrink_evidence_2,
        drop_experiments,
        drop_coverage,
        drop_tree,
        drop_mechanism,
        drop_evidence,
        shrink_target_details,
    ]


def _trim(projection: dict[str, Any], limit: int) -> dict[str, Any]:
    trimmed = {**projection, "truncated": True}
    for step in _trim_steps():
        if _size(trimmed) <= limit:
            return trimmed
        step(trimmed)
    # 仍然超预算：逐步截断 target.summary（必需字段保留，只是变短）。
    target = trimmed.get("target")
    if not isinstance(target, dict):
        target = {}
        trimmed["target"] = target
    summary = str(target.get("summary") or "")
    for cap in (120, 60, 30, 10, 0):
        if _size(trimmed) <= limit:
            return trimmed
        target["summary"] = summary[:cap]
    trimmed["budget"] = trimmed.get("budget") if isinstance(trimmed.get("budget"), dict) else {}
    if _size(trimmed) <= limit:
        return trimmed
    # 最后兜底：只留必需字段（预算极小的时候连 target 摘要都留不住）。
    minimal = {"target": {"summary": ""}, "budget": trimmed["budget"], "truncated": True}
    return minimal if _size(minimal) <= limit else {"target": {}, "budget": {}}
