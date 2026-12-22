"""L6 ⑦ 改动 1/2：结构化动作记忆 + 重复反馈。

**为什么有这个模块**（N-39 的工程化解法）

`service._step_history` 只保留最近 20 条 observation，而且只活在进程里：长任务看不到更早
的尝试，于是模型会把已经失败过的动作再提一遍。运行时会按 fingerprint 拒掉它，但拒绝理由
是一句空泛的 `{"error": "duplicate fingerprint", "summary": "同一动作已执行过，已拒绝重复"}` ——
模型既不知道跟**哪一步**重复，也不知道**差在哪**，只能瞎猜，下一步大概率再撞一次。

本模块只做两件事，全部落在 `task_context.context["tried_actions"]`（后端持久化，重启不丢，
不新增表、不改 schema）：

1. **动作记忆**（改动 1）：每步一条
   `{"step": 3, "action": "http_request GET /api/users/1", "result": "403",
     "fingerprint": "ab12", "ok": false, "args": {...}}`
   · 按 fingerprint 去重（同一动作重复执行只留一条，记 `repeats` 计数）
   · 每条压缩成一行（action + 结果 + 步号），不带原始响应体
   · 上限按「去重后全部」而不是 10 条；超过 30 条时按「最近 20 + 失败过的 10」优先保留

2. **重复反馈**（改动 2）：给一个 fingerprint，找出**最接近**的历史动作，并描述差在哪：
   `{"step": 3, "action": "...", "result": "403", "diff": "仅 query 参数不同"}`

红线：本模块是纯函数 + 一个 context 字典键。不碰 models / compile_args / arg_hints / spec，
不产出路由策略、不改 tool_router 评分、不改参数编译。
"""
from __future__ import annotations

import json
from typing import Any, Iterable

CONTEXT_KEY = "tried_actions"
# 上限策略（任务书 B3 改动 1）：去重后超过 MAX_ENTRIES 时按「最近 20 + 失败过的 10」裁剪。
MAX_ENTRIES = 30
KEEP_RECENT = 20
KEEP_FAILED = 10
# 单条动作文本与参数的护栏：记忆只用于提示，不用于重放，所以只留能定位动作的部分。
ACTION_LIMIT = 160
RESULT_LIMIT = 80
ARGS_LIMIT = 400
# 参与 diff 的参数字段（其余字段忽略，避免把 headers 里的噪声算成"不同"）。
DIFF_KEYS = ("url", "method", "body", "params", "query", "headers", "json")

_FAILED_RESULTS = ("error", "denied", "blocked", "invalid_args", "output_schema_invalid",
                   "approval_required", "timeout")


# --------------------------------------------------------------------------- 基础工具

def _text(value: Any, limit: int) -> str:
    return str(value if value is not None else "")[:limit]


def action_text(tool: str, args: dict[str, Any] | None) -> str:
    """把一次工具调用压成一行可读动作：``http_request GET /api/users/1``。"""
    args = args if isinstance(args, dict) else {}
    tool = _text(tool, 40) or "unknown"
    url = _text(args.get("url") or args.get("target") or args.get("host"), ACTION_LIMIT)
    method = _text(args.get("method"), 12).upper()
    if url:
        return f"{tool} {method or 'GET'} {url}"[:ACTION_LIMIT]
    keys = sorted(str(key) for key in args.keys())
    return f"{tool} {','.join(keys)}"[:ACTION_LIMIT] if keys else tool


def result_text(observation: dict[str, Any] | None) -> str:
    """把 observation 压成一行结果：优先 http 状态码，其次错误码，再次摘要。"""
    observation = observation if isinstance(observation, dict) else {}
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    status = data.get("status")
    if status not in (None, ""):
        return _text(status, RESULT_LIMIT)
    error = _text(observation.get("error"), RESULT_LIMIT)
    if error:
        return f"error:{error}"
    summary = _text(observation.get("summary"), RESULT_LIMIT)
    return summary or ("ok" if observation.get("ok") else "no-result")


def failed_result(result: str) -> bool:
    text = str(result or "").lower()
    if text.startswith("error:"):
        return True
    if any(marker in text for marker in _FAILED_RESULTS):
        return True
    head = text[:3]
    return len(head) == 3 and head.isdigit() and head.startswith(("4", "5"))


def bounded_args(args: dict[str, Any] | None) -> dict[str, Any]:
    """只留 diff 需要的字段，且每条有长度上限（记忆不是日志）。"""
    args = args if isinstance(args, dict) else {}
    out: dict[str, Any] = {}
    for key in DIFF_KEYS:
        if key not in args:
            continue
        value = args.get(key)
        if isinstance(value, (dict, list)):
            try:
                text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
            except Exception:  # noqa: BLE001 - 记忆失败不影响主流程
                text = str(value)
            out[key] = text[:ARGS_LIMIT]
        else:
            out[key] = _text(value, ARGS_LIMIT)
    return out


def _entry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    fingerprint = _text(raw.get("fingerprint"), 64)
    action = _text(raw.get("action"), ACTION_LIMIT)
    if not fingerprint or not action:
        return None
    try:
        step = int(raw.get("step") or 0)
    except (TypeError, ValueError):
        step = 0
    try:
        repeats = int(raw.get("repeats") or 0)
    except (TypeError, ValueError):
        repeats = 0
    result = _text(raw.get("result"), RESULT_LIMIT) or "no-result"
    return {
        "step": max(0, step),
        "action": action,
        "result": result,
        "fingerprint": fingerprint,
        "ok": bool(raw.get("ok")),
        "repeats": max(0, repeats),
        "args": bounded_args(raw.get("args")),
    }


# --------------------------------------------------------------------------- 状态读写

def empty_state() -> list[dict[str, Any]]:
    return []


def load_state(context: dict[str, Any] | None) -> list[dict[str, Any]]:
    """从 `task_context.context` 读回动作记忆（容错：脏数据一律丢弃）。"""
    raw = (context or {}).get(CONTEXT_KEY)
    if not isinstance(raw, list):
        return empty_state()
    return _normalize(raw)


def _normalize(entries: Iterable[Any]) -> list[dict[str, Any]]:
    """按 fingerprint 去重（保留第一次的步号，累加 repeats），再按上限裁剪。"""
    by_fp: dict[str, dict[str, Any]] = {}
    for item in entries or []:
        entry = _entry(item)
        if entry is None:
            continue
        kept = by_fp.get(entry["fingerprint"])
        if kept is None:
            by_fp[entry["fingerprint"]] = entry
            continue
        kept["repeats"] = int(kept.get("repeats") or 0) + 1 + int(entry.get("repeats") or 0)
        # 结果取最新一次（"这个动作现在会返回什么"比"第一次返回什么"更有用），
        # 步号保留第一次（duplicate_of 要回答"最早在第几步试过"）。
        kept["result"] = entry["result"]
        kept["ok"] = entry["ok"]
    return _prune(list(by_fp.values()))


def _prune(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """超过 MAX_ENTRIES 时：最近 KEEP_RECENT 条 + 失败过的 KEEP_FAILED 条，按步号排序。"""
    ordered = sorted(entries, key=lambda item: (int(item.get("step") or 0)))
    if len(ordered) <= MAX_ENTRIES:
        return ordered
    recent = ordered[-KEEP_RECENT:]
    kept_fp = {item["fingerprint"] for item in recent}
    failures = [
        item for item in ordered
        if item["fingerprint"] not in kept_fp and (
            not item.get("ok") or failed_result(str(item.get("result") or "")))
    ]
    picked = failures[-KEEP_FAILED:] + recent
    seen: dict[str, dict[str, Any]] = {}
    for item in sorted(picked, key=lambda entry: (int(entry.get("step") or 0))):
        seen[item["fingerprint"]] = item
    return sorted(seen.values(), key=lambda item: (int(item.get("step") or 0)))


def next_step(state: list[dict[str, Any]] | None) -> int:
    """下一步的步号（= 已记录的最大步号 + 1）；空记忆从 1 开始。"""
    steps = [int(item.get("step") or 0) for item in (state or [])]
    return (max(steps) if steps else 0) + 1


def record(state: list[dict[str, Any]] | None, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """追加一条动作（同 fingerprint 只累加 repeats，不新增行）。"""
    normalized = _entry(entry)
    if normalized is None:
        return _normalize(state or [])
    return _normalize(list(state or []) + [normalized])


def merge(context: dict[str, Any] | None, state: list[dict[str, Any]] | None) -> dict[str, Any]:
    """把动作记忆写回 `task_context.context`（保持其他键不变）。"""
    merged = dict(context or {})
    merged[CONTEXT_KEY] = _normalize(state or [])
    return merged


# --------------------------------------------------------------------------- 改动 2：重复反馈

def find(state: list[dict[str, Any]] | None, fingerprint: str) -> dict[str, Any] | None:
    target = _text(fingerprint, 64)
    if not target:
        return None
    for entry in state or []:
        if str(entry.get("fingerprint")) == target:
            return dict(entry)
    return None


def describe_diff(old_args: dict[str, Any] | None, new_args: dict[str, Any] | None) -> str:
    """说清"这次和上次差在哪"，而不是只说"重复了"。"""
    old = bounded_args(old_args)
    new = bounded_args(new_args)
    changed = [key for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)]
    if not changed:
        return "参数完全一致（同一请求再发一次）"
    if changed == ["url"]:
        old_url = str(old.get("url") or "")
        new_url = str(new.get("url") or "")
        if _same_path(old_url, new_url):
            return "仅 query 参数不同"
        return f"路径不同：{_path_of(old_url)} → {_path_of(new_url)}"
    if changed == ["method"]:
        return f"仅 method 不同：{str(old.get('method') or 'GET').upper()} → " \
               f"{str(new.get('method') or 'GET').upper()}"
    if changed == ["body"] or changed == ["json"]:
        return f"仅 {changed[0]} 不同"
    return "字段不同：" + "、".join(f"{key}" for key in changed[:4])


def _split_url(url: str) -> tuple[str, str]:
    text = str(url or "")
    if "?" in text:
        path, _, query = text.partition("?")
        return path, query
    return text, ""


def _same_path(old_url: str, new_url: str) -> bool:
    return _split_url(old_url)[0] == _split_url(new_url)[0]


def _path_of(url: str) -> str:
    path = _split_url(url)[0]
    for prefix in ("http://", "https://"):
        if path.startswith(prefix):
            rest = path[len(prefix):]
            slash = rest.find("/")
            return rest[slash:] if slash >= 0 else "/"
    return path or "/"


def hint_for(entry: dict[str, Any]) -> str:
    step = int(entry.get("step") or 0)
    result = str(entry.get("result") or "")
    where = f"第 {step} 步" if step else "之前"
    if failed_result(result):
        return (f"这一步在{where}试过并失败（{result}），换攻击面或换身份，"
                f"不要只改一个参数再发一次")
    return f"这一步在{where}已经执行过（{result}），重复执行不会产生新证据；换动作"


def duplicate_note(state: list[dict[str, Any]] | None, fingerprint: str,
                   current_args: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """给重复调用返回 `duplicate_of` + `hint`（任务书 B3 改动 2）。"""
    entry = find(state, fingerprint)
    if entry is None:
        return None
    note = {
        "step": int(entry.get("step") or 0),
        "action": str(entry.get("action") or ""),
        "result": str(entry.get("result") or ""),
        "diff": describe_diff(entry.get("args"), current_args),
    }
    note["hint"] = hint_for(entry)
    return note


# --------------------------------------------------------------------------- 提示渲染

def prompt_items(state: list[dict[str, Any]] | None, limit: int = MAX_ENTRIES) -> list[str]:
    """一行一条，给 prompt / payload 用：``3. http_request GET /x → 403``。"""
    out: list[str] = []
    for entry in list(state or [])[:limit]:
        step = int(entry.get("step") or 0)
        suffix = "（已重复）" if int(entry.get("repeats") or 0) > 0 else ""
        out.append(f"{step}. {entry.get('action')} → {entry.get('result')}{suffix}")
    return out
