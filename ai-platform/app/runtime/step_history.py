"""B3（N-39）：跨步骤占位符摘要落 ``task_context``，重启可续。

**为什么有这个模块**

``service._step_history`` 只活在进程里：``aias-ai`` 一重启，``{{stepN.x}}`` 立刻变成
``placeholder_undefined``，长链路的第 N 步就断在重启点（N-39）。而 ``task_event`` /
``task_tree`` 里虽然每一步都有记录，形状却是"事件流"，不是 "第几步的 observation"，不能
直接喂给 :mod:`app.runtime.placeholder`。

本模块把**每一步 observation 的摘要**（不是全文）落进
``task_context.context["step_history"]``::

    {"step": 4, "url": "https://app.example/api/orders", "method": "GET",
     "status": 200, "keys": ["body_preview", "headers", "links", "status", "url"]}

* 上限 20 条（:data:`MAX_ENTRIES`），单条序列化后 ≤2 KB（:data:`ENTRY_BYTES`）
* **按 step 覆盖**：同一步重复执行时替换旧条目，不追加（重复不是新的一步）
* 只落解析占位符需要的字段：``url`` / ``method`` / ``status`` / ``data`` 顶层键名。
  **不落响应体全文**（体积 + 脱敏风险，任务书 B3 步骤 3）。

因此取舍要写清：``{{step1.body.token}}`` 这类"取响应体字段**值**"的引用，在同一进程内
照旧可用（内存里是完整 observation），但**跨重启**后取不到值 —— 落盘的是键**名**不是值。
这是任务书明确选的取舍；不做"把 body 也存下来"这种把 2 KB 上限撑爆的实现。

步号 ↔ 下标对齐（不能省）

:mod:`app.runtime.placeholder` 用 ``history[step-1]`` 取"第 step 步"。落盘裁剪后窗口
可能是 6..25：如果直接把 20 条塞进 list，``{{step1.url}}`` 会读到**第 6 步**的值 ——
这是"给错值"，比报错更糟（任务书 B3 步骤 5 / 验收 A3-4）。所以
:func:`history_for_placeholders` 按**步号**铺位：第 step 步放在下标 ``step-1``，
窗口外/被裁掉的步位用空表 ``{}`` 占位。空占位取任何字段都取不到，
:mod:`placeholder` 会抛 ``placeholder_undefined`` + ``available``，正好等于
"越界引用必须显式报错"。

红线：纯函数 + 一个 context 字典键。不碰 ``models.py`` / ``compile_args`` /
``arg_hints`` / ``tool_router`` 评分 / spec，不新增表、不新增列。
与 :mod:`app.runtime.action_memory` 的 ``tried_actions`` **并存**（不同 key，互不覆盖）。
"""
from __future__ import annotations

import json
from typing import Any, Iterable

CONTEXT_KEY = "step_history"
# 任务书 B3 步骤 1：上限 20 条、单条 ≤2KB、按 step 覆盖。
MAX_ENTRIES = 20
ENTRY_BYTES = 2048

# 单字段护栏：摘要只用于解析占位符，不是日志副本。
URL_LIMIT = 400
METHOD_LIMIT = 12
STATUS_LIMIT = 32
KEYS_LIMIT = 30
KEY_LIMIT = 64
# 超限时的逐级收缩顺序（先缩 url，再缩 keys，最后退化成只有步号）。
_URL_SHRINK = (200, 120, 60, 0)
_KEYS_SHRINK = (10, 5, 3, 1, 0)

_STATUS_TYPES = (int, str)


# --------------------------------------------------------------------------- 基础工具

def _text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    return str(value)[:limit]


def _step_of(raw: Any) -> int:
    try:
        step = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return step if step > 0 else 0


def _status_of(raw: Any) -> Any:
    """状态码只认 int / 短字符串；其余（dict/None/大对象）一律丢弃。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        return text[:STATUS_LIMIT] if text else None
    return None


def _size(entry: dict[str, Any]) -> int:
    try:
        return len(json.dumps(entry, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return ENTRY_BYTES + 1


def _keys_of(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for item in raw:
        text = _text(item, KEY_LIMIT)
        if text and text not in out:
            out.append(text)
        if len(out) >= KEYS_LIMIT:
            break
    return out


def _fit(entry: dict[str, Any]) -> dict[str, Any]:
    """把单条压到 ≤ :data:`ENTRY_BYTES`（UTF-8 字节数，中文按 3 字节算）。"""
    if _size(entry) <= ENTRY_BYTES:
        return entry
    for limit in _URL_SHRINK:
        entry["url"] = entry["url"][:limit]
        if _size(entry) <= ENTRY_BYTES:
            return entry
    for keep in _KEYS_SHRINK:
        entry["keys"] = entry["keys"][:keep]
        if _size(entry) <= ENTRY_BYTES:
            return entry
    entry["method"] = entry["method"][:8]
    entry["status"] = _status_of(entry.get("status"))
    if _size(entry) <= ENTRY_BYTES:
        return entry
    # 兜底：只留步号（仍然是"这一步存在过"的事实，不会给出错值）。
    return {"step": entry["step"]}


# --------------------------------------------------------------------------- 写入

def summarize(
    observation: dict[str, Any] | None,
    *,
    step: int,
    args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把一步 observation 压成可落盘的摘要（任务书 B3 步骤 1/3）。

    ``url`` / ``method`` 优先取 observation（工具实际打到的地址，含重定向后的
    ``final_url``），没有时回落到本次 ``args``（编译后的参数），再没有就留空。
    留空而不是编一个默认值：空字段在 :func:`history_for_placeholders` 里被剔除，
    引用它会得到 ``placeholder_undefined``，而不是一个看起来像真的错值。

    ``keys`` 是 ``observation.data`` 的顶层键名（``status`` / ``url`` /
    ``body_preview`` / ``headers`` …）：告诉模型"这一步有哪些字段可引用"。
    """
    observation = observation if isinstance(observation, dict) else {}
    args = args if isinstance(args, dict) else {}
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}

    url = _text(
        data.get("url") or data.get("final_url")
        or args.get("url") or args.get("target") or args.get("host"),
        URL_LIMIT,
    )
    if "{{" in url and "}}" in url:
        # 占位符没解析成功（这一步报 placeholder_undefined）：落一个没解析的表达式
        # 等于落了个会二次解析的假 URL，宁可留空 —— 引用它会显式报 undefined。
        url = ""
    method = _text(data.get("method") or args.get("method"), METHOD_LIMIT).upper()
    status = _status_of(data.get("status"))

    entry = {
        "step": _step_of(step),
        "url": url,
        "method": method,
        "status": status,
        # 键名排序：落盘形状稳定，diff/证据对照时不会因为字典顺序抖动
        "keys": _keys_of(sorted(str(key) for key in data.keys())),
    }
    return _fit(entry)


def _entry(raw: Any) -> dict[str, Any] | None:
    """规范化一条落盘记录（脏数据一律丢弃，不抛异常）。"""
    if not isinstance(raw, dict):
        return None
    step = _step_of(raw.get("step"))
    if not step:
        return None
    return _fit({
        "step": step,
        "url": _text(raw.get("url"), URL_LIMIT),
        "method": _text(raw.get("method"), METHOD_LIMIT).upper(),
        "status": _status_of(raw.get("status")),
        "keys": _keys_of(raw.get("keys")),
    })


def _normalize(entries: Iterable[Any]) -> list[dict[str, Any]]:
    """按 step 去重（后者覆盖前者），按步号有序，只保留最近 :data:`MAX_ENTRIES` 步。"""
    by_step: dict[int, dict[str, Any]] = {}
    for item in entries or []:
        entry = _entry(item)
        if entry is None:
            continue
        by_step[entry["step"]] = entry
    ordered = [by_step[step] for step in sorted(by_step)]
    return ordered[-MAX_ENTRIES:]


# --------------------------------------------------------------------------- 读写

def empty_state() -> list[dict[str, Any]]:
    return []


def load_state(context: dict[str, Any] | None) -> list[dict[str, Any]]:
    """从 ``task_context.context`` 读回摘要（容错：脏数据一律丢弃）。"""
    raw = (context or {}).get(CONTEXT_KEY)
    if not isinstance(raw, list):
        return empty_state()
    return _normalize(raw)


def record(state: list[dict[str, Any]] | None, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """记录一步：同一步**覆盖**（不是追加），随后裁剪到最近 20 条。"""
    item = _entry(entry)
    if item is None:
        return _normalize(list(state or []))
    return _normalize(list(state or []) + [item])


def merge(context: dict[str, Any] | None, state: list[dict[str, Any]] | None) -> dict[str, Any]:
    """把摘要写回 ``task_context.context``（其他键原样保留：tried_actions 等）。"""
    merged = dict(context or {})
    merged[CONTEXT_KEY] = _normalize(state or [])
    return merged


# --------------------------------------------------------------------------- 回读 → 占位符历史

def _view(entry: dict[str, Any]) -> dict[str, Any]:
    """落盘条目 → ``placeholder`` 眼里的 observation 形状（空字段剔除）。

    剔除空值是刻意的：``{"url": ""}`` 会被 ``_step_lookup`` 命中并替换成空串
    （"静默空"），而归属于"这一步没有这个字段"的引用必须显式报错。
    """
    view: dict[str, Any] = {"step": entry["step"]}
    for key in ("url", "method"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            view[key] = value
    if entry.get("status") not in (None, ""):
        view["status"] = entry["status"]
    keys = entry.get("keys") or []
    if keys:
        view["keys"] = list(keys)
    return view


def history_for_placeholders(
    entries: list[dict[str, Any]] | None = None,
    *,
    cache: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """重建给 :func:`app.runtime.placeholder.resolve_args` 用的 ``history`` 列表。

    * 下标对齐：``out[step-1]`` 就是第 ``step`` 步
    * ``cache``（= ``service._step_history``，step → 完整 observation）优先：
      同一进程里跑过的步骤带着 ``body_preview``，跨步骤的 body 取值照旧可用
    * 落盘窗口外的步位留空表 ``{}``：引用它 → ``placeholder_undefined``（A3-4）
    """
    by_step: dict[int, dict[str, Any]] = {}
    for item in entries or []:
        entry = _entry(item)
        if entry is not None:
            by_step[entry["step"]] = _view(entry)
    for step, observation in (cache or {}).items():
        step_number = _step_of(step)
        if step_number and isinstance(observation, dict):
            by_step[step_number] = dict(observation)
    if not by_step:
        return []
    top = max(by_step)
    history: list[dict[str, Any]] = [{} for _ in range(top)]
    for step, item in by_step.items():
        history[step - 1] = item
    return history


def step_numbers(entries: list[dict[str, Any]] | None) -> list[int]:
    """当前窗口里的步号（升序）；排障/证据用。"""
    return [int(item["step"]) for item in _normalize(entries or [])]
