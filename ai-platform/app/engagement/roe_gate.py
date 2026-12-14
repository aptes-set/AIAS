"""ROE 工具层闸门（ROE-02 / ROE-03，N-29）。

为什么需要第二道闸：P13 的 :class:`app.kernel.policy.ScopePolicy` 只在
``KERNEL_SCOPE_ENABLED=1`` 且 ``ctx.extra["engagement_id"]`` 存在时才查"目标在不在
范围里"；而**没有交战的任务**它按"未挂交战=放行"处理（老行为）。执行点因此有一
个洞：公共任务（无授权）照样能调 ``http_request`` 打内网。N-29 要堵的就是它。

本模块把"三族动作工具"单独拎出来，在任何请求发出**之前**判一次 ROE：

    construct  造请求/造状态：http_request / sandbox_http / raw_http /
               execute_code / session_create / browser_capture / crawl_website /
               file_upload / sqlmap_scan / nuclei_scan ...
    logic      业务逻辑与状态机：mutate_compare / infer_state_machine ...
    authz      身份与越权：credential_use / session_switch ...

判定（fail-closed，任何一条不满足都拒绝，不降级成提示）：

    1. 没有交战 → 只允许"只读公网知识查询"（CVE/知识库/检索类），动作一律拒绝；
    2. 有交战 → 用 ``app.engagement.is_target_allowed`` 判目标是否在范围内；
       校验器返回 None（后端不可达/查不到）**同样拒绝**——"查不到"不等于"允许"。

开关：``KERNEL_ROE_ENABLED=1``（与 ScopePolicy 的 ``KERNEL_SCOPE_ENABLED`` 同一个
"默认关、compose 打开"的约定；单测里没人开，所以既有用例行为不变）。也可以在
调用点显式注入：``invoke_tool(name, args, ctx, policies=[RoeToolGate(enabled=True)])``。

**不做的事**：不建连接、不发请求、不改结果、不决定用什么工具。它只回
``Decision.allow()`` / ``Decision.deny(rule, reason)``。
"""
from __future__ import annotations

import inspect
import logging
import os
from typing import Any, Awaitable, Callable

from app.kernel.types import Decision

logger = logging.getLogger(__name__)

FAMILY_CONSTRUCT = "construct"
FAMILY_LOGIC = "logic"
FAMILY_AUTHZ = "authz"

#: 动作工具 → 族。**只列"会向目标发起动作"的工具**；纯分析/知识类不进表。
TOOL_FAMILIES: dict[str, str] = {
    # construct：造请求 / 造会话 / 造文件
    "http_request": FAMILY_CONSTRUCT,
    "sandbox_http": FAMILY_CONSTRUCT,
    "raw_http": FAMILY_CONSTRUCT,
    "crawl_website": FAMILY_CONSTRUCT,
    "browser_capture": FAMILY_CONSTRUCT,
    "execute_code": FAMILY_CONSTRUCT,
    "session_create": FAMILY_CONSTRUCT,
    "file_upload": FAMILY_CONSTRUCT,
    "sqlmap_scan": FAMILY_CONSTRUCT,
    "nuclei_scan": FAMILY_CONSTRUCT,
    "protocol_probe": FAMILY_CONSTRUCT,
    # logic：业务逻辑 / 状态机 / 参数变异
    "mutate_compare": FAMILY_LOGIC,
    "infer_state_machine": FAMILY_LOGIC,
    # authz：身份与越权
    "credential_use": FAMILY_AUTHZ,
    "session_switch": FAMILY_AUTHZ,
    # S1-06：同一请求两套身份的响应对比（工具实现在 app/agent/authz_tools.py，
    # 由 tools.py 显式登记；判定原语复用 app/runtime/authz_compare.py）
    "authz_compare": FAMILY_AUTHZ,
}

#: 无交战时**允许**的只读公网知识查询（白纸黑字列出来，避免"没列到就是允许"）。
KNOWLEDGE_TOOLS: frozenset[str] = frozenset({
    "search_knowledge", "cve_search", "cve_get", "cpe_search", "kev_lookup",
    "epss_lookup", "web_search", "advisory_search", "exploit_search",
    "community_search", "tool_search", "evidence_get", "decode_base64",
    "decode_js_strings", "analyze_js", "analyze_crypto", "analyze_dataflow",
    "analyze_dev_mindset", "analyze_psychology", "regex_search", "extract_urls",
})

ENV_ENABLED = "KERNEL_ROE_ENABLED"
RULE_NO_ENGAGEMENT = "roe.no_engagement"
RULE_OUT_OF_SCOPE = "roe.out_of_scope"
RULE_CHECKER_UNAVAILABLE = "roe.checker_unavailable"

Checker = Callable[[int, int, str], Awaitable[bool | None]]


async def _await_maybe(value: Any) -> Any:
    """同步/异步实现都接受（测试里常写 lambda，线上是 async 客户端）。"""
    if inspect.isawaitable(value):
        return await value
    return value


def roe_enabled() -> bool:
    return str(os.getenv(ENV_ENABLED, "0")).strip().lower() in ("1", "true", "yes", "on")


def family_of(tool: str) -> str:
    """工具的族（空串 = 不在动作族里）。"""
    return TOOL_FAMILIES.get(str(tool or ""), "")


def _target_of(args: dict[str, Any]) -> str:
    for key in ("url", "target", "host"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


async def _default_engagement_resolver(user_id: int, task_id: str) -> Any:
    """任务挂了哪个交战：交给 engagement 客户端（后端不可达 → None）。"""
    from app.engagement.client import task_engagement_id

    try:
        return await task_engagement_id(user_id, int(task_id))
    except (TypeError, ValueError):
        # 5.0 的任务 id 是 UUID，后端的 scan-task 内部接口只认数字 → 不猜
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("resolve engagement failed task=%s: %s", task_id, exc)
        return None


class RoeToolGate:
    """构造/逻辑/越权三族工具的 ROE 前置闸门（duck-typed Policy）。"""

    name = "roe"
    env_flag = ENV_ENABLED
    fail_closed = True

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        checker: Checker | None = None,
        engagement_resolver: Callable[[int, str], Awaitable[Any]] | None = None,
    ) -> None:
        self._enabled = enabled
        self.checker = checker
        self.engagement_resolver = engagement_resolver

    @property
    def enabled(self) -> bool:
        return roe_enabled() if self._enabled is None else bool(self._enabled)

    async def _resolve_engagement(self, inv: Any) -> Any:
        extra = getattr(inv.ctx, "extra", None) or {}
        if "engagement_id" in extra:
            return extra.get("engagement_id")
        resolver = self.engagement_resolver or _default_engagement_resolver
        try:
            return await _await_maybe(resolver(inv.ctx.user_id, inv.ctx.task_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("engagement resolver raised: %s", exc)
            return None

    async def check(self, inv: Any) -> Decision:
        if not self.enabled:
            return Decision.allow()
        tool = str(getattr(inv, "name", "") or "")
        family = family_of(tool)
        if not family:
            # 不在动作族：知识/分析类本来就只读，放行（未分类工具保持历史行为）
            return Decision.allow()

        engagement_id = await self._resolve_engagement(inv)
        if engagement_id in (None, "", 0, "0"):
            return Decision.deny(
                RULE_NO_ENGAGEMENT,
                f"{tool}（{family} 族）需要交战授权：无授权任务只允许只读公网知识查询",
            )

        target = _target_of(inv.effective_args or {})
        if not target:
            return Decision.allow()  # 没有出站目标，没有可判的东西

        checker = self.checker
        if checker is None:
            from app.engagement.client import is_target_allowed

            checker = is_target_allowed
        try:
            allowed = await _await_maybe(
                checker(int(engagement_id), inv.ctx.user_id, target)
            )
        except Exception:  # noqa: BLE001
            logger.exception("roe checker raised tool=%s", tool)
            return Decision.deny(RULE_CHECKER_UNAVAILABLE, "ROE 校验异常，按拒绝处理")
        if allowed is None:
            return Decision.deny(
                RULE_CHECKER_UNAVAILABLE,
                "ROE 校验服务不可用，按拒绝处理（fail-closed）",
            )
        if not allowed:
            return Decision.deny(
                RULE_OUT_OF_SCOPE, f"{tool} 的目标 {target} 不在交战授权范围内"
            )
        return Decision.allow()


def install_default_gate(*, chain: list[Any] | None = None) -> list[Any]:
    """把闸门追加到内核策略链并生效（给"想在本进程打开"的调用方用）。

    只做 append，不替换既有四条策略；重复调用不会重复挂载。
    """
    from app.kernel import invoke as invoke_module

    policies = list(chain if chain is not None else invoke_module.current_policies())
    if any(isinstance(item, RoeToolGate) or getattr(item, "name", "") == "roe" for item in policies):
        return policies
    policies.append(RoeToolGate())
    invoke_module.set_policies(policies)
    return policies


__all__ = [
    "ENV_ENABLED",
    "FAMILY_AUTHZ",
    "FAMILY_CONSTRUCT",
    "FAMILY_LOGIC",
    "KNOWLEDGE_TOOLS",
    "RoeToolGate",
    "RULE_CHECKER_UNAVAILABLE",
    "RULE_NO_ENGAGEMENT",
    "RULE_OUT_OF_SCOPE",
    "TOOL_FAMILIES",
    "family_of",
    "install_default_gate",
    "roe_enabled",
]
