"""P14 多租户上下文：把"请求头 / 任务上下文"翻译成 ``RetrievalActor``。

为什么单独一层：
- 判定（ACL/租户匹配）在 ``app/kb/governance.py``，身份来源在 HTTP 头和任务上下文，
  两件事混在一个文件里就没法分别单测；
- 以前 ``get_actor()`` 在没有上下文时返回 ``public``，等于"跨租户永远看得见"。
  现在身份必须**有出处**：``X-Tenant`` 头，或者正在跑的任务（其 engagement）。

取值规则（写死，见 docs/evidence/acceptance/tenant-decisions.md）：
    tenant = engagement:<id>   # 任务挂在交战下
    tenant = public            # 无交战的任务 / 显式声明 public 的内部调用
    无来源                     # → fail-closed（检索/机制查询拒绝，不降级 public）

头约定（backend / engine → AI）：
    X-Tenant    租户名（engagement:<id> 或 public）
    X-Roles     角色码，逗号分隔（如 ADMIN,USER）
    X-User-Id   用户 id（已有头，这里只用于构造 actor.user_id）
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterable

from app.kb.governance import (
    PUBLIC_TENANT,
    RetrievalActor,
    TenantRequired,
    current_actor,
    resolve_actor,
    tenant_for_engagement,
)

__all__ = [
    "TENANT_HEADER",
    "ROLES_HEADER",
    "USER_HEADER",
    "actor_from_headers",
    "actor_from_task_context",
    "resolve_request_actor",
    "current_or_resolved_actor",
    "default_actor_scope",
    "tenant_middleware",
    "tenant_error_payload",
    "outbound_tenant_headers",
    "public_actor",
]

TENANT_HEADER = "x-tenant"
ROLES_HEADER = "x-roles"
USER_HEADER = "x-user-id"


def _header(headers: Any, name: str) -> str:
    """大小写不敏感取头（Starlette Headers 已小写，dict 不一定）。"""
    try:
        value = headers.get(name)
    except Exception:  # noqa: BLE001 不是 Mapping 就当没有
        return ""
    if value:
        return str(value).strip()
    try:
        for key, val in dict(headers).items():
            if str(key).lower() == name and val:
                return str(val).strip()
    except Exception:  # noqa: BLE001
        return ""
    return ""


def actor_from_headers(headers: Any) -> RetrievalActor | None:
    """只看请求头：有 X-Tenant 才有身份，否则 None（不猜、不兜底 public）。"""
    tenant = _header(headers, TENANT_HEADER)
    if not tenant:
        return None
    return resolve_actor(
        tenant=tenant,
        user_id=_header(headers, USER_HEADER),
        roles=_header(headers, ROLES_HEADER),
    )


def actor_from_task_context() -> RetrievalActor | None:
    """只看任务上下文：有 task 才有身份（无交战的任务 = public，合法）。"""
    from app.kernel.context import get_task_context

    task_id, engagement_id = get_task_context()
    if not task_id:
        return None
    return resolve_actor(engagement_id=engagement_id)


def resolve_request_actor(headers: Any = None) -> RetrievalActor | None:
    """请求头优先，其次任务上下文；都没有 → None（调用方 fail-closed）。"""
    actor = actor_from_headers(headers) if headers is not None else None
    return actor or actor_from_task_context()


async def tenant_middleware(request, call_next):
    """把请求头里的租户身份装进 ContextVar，请求结束还原。

    无头也无任务上下文时不拦（多数端点不需要租户）；只有真正走到检索/机制查询时
    才由 ``require_actor`` 拒绝——这样 fail-closed 落在**判定点**，不误伤健康检查。
    """
    from app.kb.governance import reset_actor, set_actor

    actor = resolve_request_actor(request.headers)
    if actor is None:
        return await call_next(request)
    token = set_actor(actor)
    try:
        return await call_next(request)
    finally:
        reset_actor(token)


def tenant_error_payload(exc: TenantRequired) -> dict:
    """统一的失败体（HTTP 400 / 工具返回值共用同一形状）。"""
    return {"ok": False, "error": "tenant_required", "reason": exc.reason}


def outbound_tenant_headers(roles: Iterable[str] | None = None) -> dict[str, str]:
    """AI → backend 内部调用要带的租户头（无身份时不带，让对端也 fail-closed）。"""
    who = current_actor()
    if who is not None:
        return {
            "X-Tenant": who.tenant,
            "X-Roles": ",".join(roles if roles is not None else who.roles),
        }
    from app.kernel.context import get_task_context

    task_id, engagement_id = get_task_context()
    if task_id:
        return {"X-Tenant": tenant_for_engagement(engagement_id), "X-Roles": ""}
    return {}


def public_actor() -> RetrievalActor:
    """显式公共身份（脚本/夹具用；产品路径不要用它兜底）。"""
    return RetrievalActor(tenant=PUBLIC_TENANT, user_id="", roles=())


def current_or_resolved_actor() -> RetrievalActor | None:
    """当前 actor > 任务上下文（engagement）> None。

    给"工具层"用：工具既可能被 HTTP 带着 X-Tenant 调，也可能在 worker 的任务
    上下文里被调；两条路都必须能拿到身份，拿不到才轮到调用方 fail-closed。
    """
    return current_actor() or actor_from_task_context()


@contextmanager
def default_actor_scope(purpose: str = ""):
    """给**进程内默认路径**（chat / 分析器 / 单测）显式建立 public 身份。

    语义边界（重要，别搞混）：
    - 对外检索 API（``/api/v1/search``、``/api/v1/knowledge/search``）**不**用这个，
      它们缺 X-Tenant 一律拒绝（N2 负向）；
    - 内部服务（chat RAG / analyzer / dev_mindset / vuln_analysis）没有 HTTP 身份
      来源，按"公共租户"运行——但必须是**显式**的 public actor，不能再靠
      ``get_actor()`` 的隐式兜底（那种兜底会把"该拒绝"也变成"能读"）。

    已有 actor 或任务上下文时原样沿用，绝不把高租户降级成 public。
    """
    from app.kb.governance import acting_as

    existing = current_or_resolved_actor()
    if existing is not None:
        with acting_as(existing):
            yield existing
        return
    with acting_as(public_actor()):
        yield public_actor()
