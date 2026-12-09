"""MCP 授权闸门（第二层，N-21）：清单位 + 启用位 + engagement/scope 三道判定。

三条硬规则（全 fail-closed）：

1. **不在清单里 = 不连**。清单（``config/mcp_builtin.json``）之外的名字一律拒，
   这是原有 ``MCP_CONFIG`` 白名单语义的延续，不是新放宽。
2. **没显式启用 = 不连**，但拒绝理由必须带"怎么启用"的命令原文 —— 能力缺口要可发现。
3. **没有 engagement 只给只读**；有 engagement 且目标在 scope 内才放写类工具；
   超 scope / 查不到 scope 一律拒，并写 ``mcp_denied`` 事件（可观测，不静默）。

判定分两跳，因为 stdio server 是"起进程 + 逐次调用"两段：
``decide_start`` 决定"这个 server 能不能起"，``decide_call`` 决定"这一次工具调用
能不能做"。前者不碰网络（起进程前不该等外部 API），scope 校验放在后者。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable

from . import catalog as catalog_mod
from . import state as state_mod

__all__ = [
    "Decision",
    "current_engagement",
    "resolve_server",
    "decide_start",
    "decide_call",
    "async_decide_call",
    "set_scope_checker",
    "get_scope_checker",
    "decision_error",
]

ScopeChecker = Callable[[str, str], "bool | None"]

_scope_checker: ScopeChecker | None = None


def _kernel_context():
    """懒加载 kernel context（app.kernel 的 __init__ 会拉策略链，import 不便宜）。"""
    try:
        from app.kernel.context import get_engagement, get_task_context  # noqa: PLC0415
    except Exception:  # noqa: BLE001 内核不可用时"没有 engagement"= 只读
        return None, "", None
    try:
        task_id, engagement_id = get_task_context()
    except Exception:  # noqa: BLE001
        task_id, engagement_id = "", None
    return get_engagement(), task_id, engagement_id


def current_engagement() -> int | None:
    engagement_id, _, ctx_engagement = _kernel_context()
    if engagement_id is not None:
        return engagement_id
    return ctx_engagement


def current_task_id() -> str:
    _, task_id, _ = _kernel_context()
    return str(task_id or "")


def split_net_target(target: str) -> tuple[str, int]:
    """``host:port`` → (host, port)；不是网络目标（本地路径）→ ("", 0)。"""
    text = str(target or "").strip()
    if not text or "/" in text:
        return "", 0
    host, _, port = text.rpartition(":")
    if not host or not port.isdigit():
        return "", 0
    return host.lower(), int(port)


def _sync_scope_checker(target: str, task_id: str = "") -> bool | None:
    """用**任务 scope**（后端真接口）+ ROE 判定目标是否可放行。

    为什么不用 ``/api/internal/engagements/{id}/allow``：那个端点后端还没有实现
    （404），照它写就是"永远拒绝"。这里复用 pivot 已经在用的两段纯函数
    （``roe_decision`` + ``scope_decision``）读同一个 ``/tasks/{id}/scope``：

    * 没有 task / 取不到 scope / ROE 不 active → ``None``（调用方按拒绝处理）；
    * 目标在 ``allow_hosts``/``allow_ports`` 内 → True，否则 False。
    """
    if not task_id:
        return None
    host, port = split_net_target(target)
    if not host:
        return None
    base = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
    token = os.getenv("INTERNAL_API_TOKEN", "")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Internal-Token"] = token
    try:
        import httpx  # noqa: PLC0415

        from app.runtime.pivot import roe_decision, scope_decision  # noqa: PLC0415

        with httpx.Client(timeout=float(os.getenv("MCP_SCOPE_TIMEOUT", "8")),
                          trust_env=False) as client:
            resp = client.get(f"{base}/api/internal/v1/tasks/{task_id}/scope",
                              headers=headers)
        if resp.status_code != 200:
            return None
        body = resp.json() or {}
        scope = body.get("data") if isinstance(body, dict) else None
        if not isinstance(scope, dict):
            return None
        allowed_roe, _ = roe_decision(scope, host)
        if not allowed_roe:
            return None
        allowed, _ = scope_decision(scope, host, port)
        return bool(allowed)
    except Exception:  # noqa: BLE001 网络/鉴权失败都算"查不到"
        return None


def get_scope_checker() -> ScopeChecker:
    return _scope_checker or _sync_scope_checker


def set_scope_checker(checker: ScopeChecker | None) -> None:
    """测试/离线验收注入点；传 None 恢复默认（真后端）。"""
    global _scope_checker
    _scope_checker = checker


@dataclass
class Decision:
    allow: bool
    code: str
    reason: str = ""
    server: str = ""
    tool: str = ""
    hint: str = ""
    read_only: bool = False
    engagement_id: int | None = None
    target: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "allow": self.allow,
            "code": self.code,
            "reason": self.reason,
            "server": self.server,
            "tool": self.tool,
            "hint": self.hint,
            "read_only": self.read_only,
            "engagement_id": self.engagement_id,
            "target": self.target,
            **({"extra": self.extra} if self.extra else {}),
        }

    def message(self) -> str:
        text = f"{self.code}: {self.reason}" if self.reason else self.code
        if self.hint:
            text = f"{text}\n{self.hint}"
        return text


def decision_error(decision: Decision) -> dict[str, Any]:
    """把拒绝判定转成工具层统一形状（``ok=False`` + ``error`` + ``reason``）。"""
    return {
        "ok": False,
        "error": decision.code,
        "reason": decision.reason,
        "server": decision.server,
        "tool": decision.tool,
        "hint": decision.hint,
    }


def resolve_server(server: str = "", *, command: list[str] | None = None,
                   env: dict[str, str] | None = None,
                   catalog: dict[str, Any] | None = None) -> str:
    """把"进程"对回"清单名"：env 标签 → 显式名字 → command 匹配。

    都匹配不到就返回空串（调用方按"未纳管"处理，见 :func:`decide_start`）。
    """
    label = str((env or {}).get("AIAS_MCP_SERVER") or "").strip()
    if label:
        return label
    candidate = str(server or "").strip()
    if candidate:
        return candidate
    if not command:
        return ""
    data = catalog if catalog is not None else catalog_mod.load_catalog()
    want = [os.path.basename(str(part)) for part in command]
    best_name, best_score = "", 0
    for name, row in (data.get("servers") or {}).items():
        have = [os.path.basename(str(part)) for part in (row.get("command") or [])]
        score = 0
        for left, right in zip(want, have):
            if left != right:
                break
            score += 1
        if score > best_score:
            best_name, best_score = name, score
    # 只匹配到"解释器 + 一个通用参数"（如 npx -y）不算识别：至少要比公共前缀长
    min_score = min(len(want), 3)
    return best_name if best_score >= min_score else ""


def decide_start(server: str, *, command: list[str] | None = None,
                 env: dict[str, str] | None = None,
                 catalog: dict[str, Any] | None = None,
                 state_path: str | None = None) -> Decision:
    """能不能起这个 server。不碰网络：只看清单 + 启用位 + 有没有 engagement。"""
    data = catalog if catalog is not None else catalog_mod.load_catalog()
    name = resolve_server(server, command=command, env=env, catalog=data)
    if not name:
        return Decision(
            allow=True, code="ungoverned",
            reason=("未带 AIAS_MCP_SERVER 标签且不在内置清单里：走既有 MCP_CONFIG 白名单"
                    "（fail-closed 不变），本层不加码"),
            server="", tool="")
    row = (data.get("servers") or {}).get(name)
    if row is None:
        return Decision(
            allow=False, code="not_in_catalog",
            reason=f"MCP server 不在内置清单：{name}（已收录：{sorted(data.get('servers') or {})}）",
            server=name)
    if not state_mod.is_enabled(name, state_path):
        return Decision(
            allow=False, code="mcp_disabled",
            reason=f"MCP server `{name}` 未启用：内置清单默认 enabled=false",
            server=name, hint=catalog_mod.enable_hint(name, path=data.get("path") or None))
    if not row.get("read_only"):
        engagement_id = current_engagement()
        if not engagement_id:
            return Decision(
                allow=False, code="engagement_required",
                reason=(f"MCP server `{name}` 不是只读（含写类工具），必须绑定 engagement 才能连；"
                        "无 engagement 时只允许只读 server（filesystem 读 / git log）"),
                server=name, read_only=False)
    return Decision(allow=True, code="ok", reason="清单内 + 已启用 + 授权满足",
                    server=name, read_only=bool(row.get("read_only")),
                    engagement_id=current_engagement(), target=str(row.get("target") or ""))


def decide_call(server: str, tool: str, *, engagement_id: int | None = None,
                user_id: int = 0, catalog: dict[str, Any] | None = None,
                state_path: str | None = None,
                scope_checker: ScopeChecker | None = None) -> Decision:
    """这一次工具调用能不能做（含 scope 校验）。纯同步：给 stdio 调用路径用。"""
    data = catalog if catalog is not None else catalog_mod.load_catalog()
    name = resolve_server(server, catalog=data)
    tool = str(tool or "")
    if not name:
        return Decision(allow=True, code="ungoverned",
                        reason="未纳管 server（MCP_CONFIG 白名单负责）", tool=tool)
    row = (data.get("servers") or {}).get(name)
    if row is None:
        return Decision(allow=False, code="not_in_catalog",
                        reason=f"MCP server 不在内置清单：{name}", server=name, tool=tool)
    if not state_mod.is_enabled(name, state_path):
        return Decision(allow=False, code="mcp_disabled",
                        reason=f"MCP server `{name}` 未启用：内置清单默认 enabled=false",
                        server=name, tool=tool,
                        hint=catalog_mod.enable_hint(name, path=data.get("path") or None))
    if tool in set(row.get("deny") or []):
        return Decision(allow=False, code="tool_denied",
                        reason=f"工具 `{tool}` 在 {name} 的 deny 列表里（写类工具需要显式放开）",
                        server=name, tool=tool)
    read_only = catalog_mod.is_read_only(row, tool)
    eid = engagement_id if engagement_id is not None else current_engagement()
    if read_only:
        return Decision(allow=True, code="ok", reason="只读工具：无 engagement 也允许",
                        server=name, tool=tool, read_only=True, engagement_id=eid,
                        target=str(row.get("target") or ""))
    if not eid:
        return Decision(
            allow=False, code="engagement_required",
            reason=(f"工具 `{tool}` 不是只读：没有 engagement 时只允许只读工具"
                    "（filesystem 读 / git log）"),
            server=name, tool=tool, read_only=False)
    target = str(row.get("target") or "")
    if not target:
        return Decision(allow=False, code="out_of_scope",
                        reason=f"{name} 未声明 target，无法做 scope 校验（fail-closed）",
                        server=name, tool=tool, engagement_id=eid)
    host, port = split_net_target(target)
    if not host:
        # 本地路径型目标（filesystem 的目录 / git 仓库）：没有网络目标可校验，
        # 授权靠 engagement 本身；不假装做过 scope 校验。
        return Decision(allow=True, code="ok",
                        reason=f"engagement {eid} 已授权（目标 {target} 是本地路径，无网络 scope）",
                        server=name, tool=tool, engagement_id=eid, target=target,
                        extra={"scope_checked": False})
    checker = scope_checker or get_scope_checker()
    try:
        verdict = checker(target, current_task_id())
    except Exception as exc:  # noqa: BLE001 侧信道异常也算查不到
        verdict = None
        reason_extra = f"{type(exc).__name__}: {exc}"
    else:
        reason_extra = ""
    if verdict is None:
        return Decision(allow=False, code="out_of_scope",
                        reason=(f"engagement {eid} 的 scope 查不到，按拒绝处理（fail-closed）"
                                + (f"：{reason_extra}" if reason_extra else "")),
                        server=name, tool=tool, engagement_id=eid, target=target)
    if not verdict:
        return Decision(allow=False, code="out_of_scope",
                        reason=f"目标 {target} 不在 engagement {eid} 的任务 scope 内",
                        server=name, tool=tool, engagement_id=eid, target=target)
    return Decision(allow=True, code="ok",
                    reason=f"engagement {eid} 已授权 + 目标 {host}:{port} 在 scope 内",
                    server=name, tool=tool, engagement_id=eid, target=target)


async def async_decide_call(server: str, tool: str, *, engagement_id: int | None = None,
                            user_id: int = 0, catalog: dict[str, Any] | None = None,
                            state_path: str | None = None,
                            scope_checker: ScopeChecker | None = None) -> Decision:
    """异步口径（验收脚本/编排层用）：scope 校验可换成真后端异步实现。"""
    return decide_call(server, tool, engagement_id=engagement_id, user_id=user_id,
                       catalog=catalog, state_path=state_path, scope_checker=scope_checker)
