"""策略链（ADR-004 第 2~5 步）。

每条策略都是**可插拔、可关闭**的：
- 默认 ``enabled=False``，只观察不改行为（保证重构不改变现有行为）；
- 打开方式：``KERNEL_SCOPE_ENABLED=1`` 等环境变量，或测试里直接构造链。

四类策略与阶段对应：
- ScopePolicy     P1  Engagement 的 targets/exclusions
- ApprovalPolicy  P1  高风险原语挂起等审批
- BudgetPolicy    P1  请求/时间/token 三线
- EgressPolicy    P4  唯一出站口 + 白名单

``ApprovalPolicy.check`` 的调用顺序（A4 接线后）：

    intervention（资产级 ``app.intercept.asset_intercept`` /
                  意图级 ``app.intercept.intent_intervention``）
        → classify（参数级危险分级）
        → intercept gate（``InterceptGate`` 挂起/三选一）
        → approval（既有 ``requires_approval`` 后端审批）

资产级/意图级策略默认不注入（``asset_policy=None`` / ``intent_policy=None``），
此时 ``_intervention`` 立即返回 ``None``，``check`` 逐字走原有链路。

注意：策略**只能**返回 Decision，不能执行工具，也不能改结果。
"""
from __future__ import annotations

import logging
import os
import uuid
from urllib.parse import urlparse

from app.kernel.types import Decision, Invocation

logger = logging.getLogger(__name__)


def _flag(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip() in ("1", "true", "True", "yes")


class Policy:
    """策略基类：默认放行。

    ``fail_closed``：策略自身抛异常时，是"放行"还是"拒绝"。
    安全类策略（范围/审批）必须 fail-closed —— 否则一个策略 bug 会变成"治理全部失效"。
    """

    name = "base"
    env_flag = ""
    fail_closed = False

    @property
    def enabled(self) -> bool:
        return _flag(self.env_flag) if self.env_flag else False

    async def check(self, inv: Invocation) -> Decision:  # pragma: no cover - 抽象
        return Decision.allow()


class ScopePolicy(Policy):
    """范围/排除项检查（P1）。

    三档行为：
    - **未挂交战**（``engagement_id`` 为空）：放行，保持历史任务行为；
    - **挂了交战但没有校验器**：拒绝（fail-closed）——"查不到范围"不等于"在范围内"；
    - **校验器返回 None**（后端不可达）：拒绝。

    校验器签名：``async (engagement_id, user_id, target) -> bool | None``。
    """

    name = "scope"
    env_flag = "KERNEL_SCOPE_ENABLED"
    fail_closed = True

    def __init__(self, allowed_targets: set[str] | None = None,
                 exclusions: set[str] | None = None,
                 checker=None) -> None:
        self.allowed_targets = {t.lower() for t in (allowed_targets or set())}
        self.exclusions = {t.lower() for t in (exclusions or set())}
        # 可注入：默认走 app.engagement.is_target_allowed（测试里换成桩）
        self.checker = checker

    def _target_of(self, inv: Invocation) -> str:
        args = inv.effective_args or {}
        for key in ("url", "target", "host"):
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    async def check(self, inv: Invocation) -> Decision:
        if not self.enabled:
            return Decision.allow()
        target = self._target_of(inv)
        if not target:
            return Decision.allow()  # 纯分析类工具没有目标可查

        for bad in self.exclusions:
            if bad and bad in target.lower():
                return Decision.deny("scope.exclusion", f"目标命中排除项：{bad}")

        engagement_id = inv.ctx.extra.get("engagement_id")
        if engagement_id in (None, "", 0):
            # 未挂交战：仍允许用 allowed_targets 做静态白名单（老配置兼容）
            if self.allowed_targets and not any(t in target.lower() for t in self.allowed_targets):
                return Decision.deny("scope.not_allowed", "目标不在允许列表内")
            return Decision.allow()

        if self.checker is None:
            return Decision.deny(
                "scope.no_checker",
                "任务挂了交战但范围校验器不可用（fail-closed）",
            )
        try:
            allowed = await self.checker(engagement_id, inv.ctx.user_id, target)
        except Exception:  # noqa: BLE001
            logger.exception("scope checker raised")
            return Decision.deny("scope.checker_error", "范围校验异常，按拒绝处理")
        if allowed is None:
            return Decision.deny(
                "scope.checker_unavailable",
                "范围校验服务不可用，按拒绝处理（fail-closed）",
            )
        if not allowed:
            return Decision.deny("scope.not_allowed", "目标不在交战范围内或已被排除")
        return Decision.allow()


class ReadOnlyPolicy(Policy):
    """ROE read_only：只允许 read 副作用；write/exec 一律拒绝（P1 欠账）。

    没有 read_only 上下文时完全不干预；不依赖环境开关，避免"忘了开"。
    """

    name = "read_only"
    fail_closed = True

    @property
    def enabled(self) -> bool:
        return True

    async def check(self, inv: Invocation) -> Decision:
        if not inv.ctx.extra.get("read_only"):
            return Decision.allow()
        if inv.spec.side_effects != "read":
            return Decision.deny(
                "roe.read_only",
                f"{inv.name} 的副作用是 {inv.spec.side_effects}，ROE 为只读",
            )
        # HTTP 类工具的 ToolSpec 统一标 read（GET 是常态），但 POST/PUT/PATCH
        # 仍会改目标状态；只读 ROE 必须按实际 method 再拦一次。
        args = inv.effective_args or {}
        method = str(args.get("method") or "").upper()
        if inv.name in ("http_request", "sandbox_http") and method and method not in (
                "GET", "HEAD", "OPTIONS", "TRACE"):
            return Decision.deny(
                "roe.read_only_method",
                f"ROE 为只读，拒绝 {inv.name} 的 {method} 请求",
            )
        # raw_http 直接发原始报文，无法可靠判定方法；只读场景整类拒绝。
        if inv.name == "raw_http":
            return Decision.deny("roe.read_only_raw", "ROE 为只读，拒绝 raw_http 原始报文")
        return Decision.allow()


# --------------------------------------------------------------------- intercept
# 危险动作人工在环（``app.intercept``）的接线点：
# 参数级分级（DangerClassifier）→ high/critical 才交给 InterceptGate 挂起。
# 门实例默认**懒建**（首次真的遇到危险动作才建），因此安全动作的路径与
# 接线前逐位一致：classifier 判为 safe/low 时直接落回下面的原有逻辑。
_INTERCEPT_GATE = None
_INTERCEPT_CLASSIFIER = None


def get_intercept_classifier():
    """进程级惰性单例：``DangerClassifier``（默认规则表）。

    延迟导入只在真的要做危险分级时发生：``policy.py`` 被 import 时不牵连
    ``app.intercept.*``，因此内核启动路径一个字节都没变重。
    """
    global _INTERCEPT_CLASSIFIER
    if _INTERCEPT_CLASSIFIER is None:
        from app.intercept.intercept_rules import DangerClassifier

        _INTERCEPT_CLASSIFIER = DangerClassifier()
    return _INTERCEPT_CLASSIFIER


def get_intercept_gate():
    """进程级惰性单例：``InterceptGate``（首次进入危险动作时才建）。"""
    global _INTERCEPT_GATE
    if _INTERCEPT_GATE is None:
        from app.intercept.intercept_gate import InterceptGate

        _INTERCEPT_GATE = InterceptGate(classifier=get_intercept_classifier())
    return _INTERCEPT_GATE


def set_intercept_gate(gate) -> None:
    """替换人工在环门（测试/灰度注入）。传 None → 下次调用重新懒建。"""
    global _INTERCEPT_GATE
    _INTERCEPT_GATE = gate


def set_intercept_classifier(classifier) -> None:
    """替换危险分级器（测试/灰度注入）。传 None → 下次调用重新懒建。"""
    global _INTERCEPT_CLASSIFIER
    _INTERCEPT_CLASSIFIER = classifier


def _intercept_target(inv: Invocation) -> str:
    """危险分级用的"目标"：与 ScopePolicy 同源的 url/target/host，多认 path。"""
    args = inv.effective_args or {}
    for key in ("url", "target", "host", "endpoint", "path"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _intervention_target(inv: Invocation) -> str:
    """干预层目标：与 ``ScopePolicy._target_of`` 同口径（url/target/host）。"""
    args = inv.effective_args or {}
    for key in ("url", "target", "host"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _decision_field(decision, name: str, default=""):
    """读干预层 Decision 字段（兼容对象与映射）。"""
    if isinstance(decision, dict):
        return decision.get(name, default)
    return getattr(decision, name, default)


def _map_intervention_decision(
    layer: str, outcome, *, fallback_id: str, inv: Invocation,
) -> Decision | None:
    """把资产级/意图级 ``Decision`` 映射成内核 ``Decision``。

    - ``allow`` → ``None``（不接管，继续原链）；
    - ``deny`` / ``stop`` → ``Decision.deny``，rule（code）与 reason 都带 rule id；
    - ``ask`` / ``suspend`` / ``pause`` / ``wait`` / ``force_report`` / ``report``
      → ``Decision.defer``（approval_id 取 request_id 或意图 id）；
    - 未知 kind → fail-closed 拒绝。
    """
    kind = str(_decision_field(outcome, "kind", "") or "").strip().lower()
    if not kind or kind == "allow":
        return None
    rule_id = str(_decision_field(outcome, "rule_id", "") or "").strip()
    reason = str(_decision_field(outcome, "reason", "") or "")
    if rule_id and rule_id not in reason:
        reason = f"{reason}（规则 {rule_id}）" if reason else f"规则 {rule_id}"
    code = f"{layer}.{kind}"
    if rule_id:
        code += f":{rule_id}"

    if kind in ("deny", "stop"):
        return Decision.deny(code, reason or "干预策略拒绝该调用")

    if kind in ("ask", "suspend", "pause", "wait", "force_report", "report"):
        request_id = str(_decision_field(outcome, "request_id", "") or "").strip()
        approval_id = (
            request_id
            or fallback_id
            or rule_id
            or str(inv.ctx.extra.get("approval_id") or "")
            or f"{inv.ctx.task_id}:{inv.name}"
        )
        return Decision.defer(
            code,
            approval_id=approval_id,
            reason=reason or "干预策略要求挂起，等待人工决策",
        )

    return Decision.deny(
        f"{layer}.unknown:{kind}",
        reason or f"未知干预结论 {kind!r}，按拒绝处理（fail-closed）",
    )


class ApprovalPolicy(Policy):
    """高风险动作审批（P1）+ 危险动作人工在环（S5.6-01 接线）。

    打开前：全部放行（现有行为）。
    打开后：``spec.requires_approval`` 且未在 ``ctx.approved`` /
    ``ctx.extra["approved_actions"]`` 里 → 挂起。

    ``check`` 的**第一步**是参数级危险分级（``DangerClassifier.classify``）：
    high/critical 的动作交给 ``InterceptGate.before_call``，按门的结论映射成
    既有 ``Decision`` 语义（allowed → allow；suspended → defer + request_id；
    其余 → deny）。safe/low 动作不进这道门，继续走下面的原有审批逻辑，
    因此**没有危险动作时行为逐位不变**。

    ``gate`` / ``classifier`` 可构造注入；默认走模块级懒建单例。

    A4 干预层（``asset_policy`` / ``intent_policy``）同样构造注入，默认 ``None``：
    不注入时 ``_intervention`` 直接返回 ``None``，既有调用点零行为变化。
    两个策略对象都不是懒建单例——只有显式注入才会生效。
    """

    name = "approval"
    env_flag = "KERNEL_APPROVAL_ENABLED"
    fail_closed = True

    def __init__(self, gate=None, *, classifier=None, intercept_enabled: bool = True,
                 asset_policy=None, intent_policy=None) -> None:
        # 无参构造保持可用（既有调用点全都这么用）
        self._gate = gate
        self._classifier = classifier
        self.intercept_enabled = bool(intercept_enabled)
        # A4：资产级/意图级干预策略；None = 不启用（逐字走原路径）
        self._asset_policy = asset_policy
        self._intent_policy = intent_policy

    # ---------------------------------------------------------- 注入入口
    @property
    def gate(self):
        return self._gate if self._gate is not None else get_intercept_gate()

    @property
    def classifier(self):
        return (
            self._classifier
            if self._classifier is not None
            else get_intercept_classifier()
        )

    @property
    def asset_policy(self):
        """注入的资产级策略；``None`` 表示该层未启用。"""
        return self._asset_policy

    @property
    def intent_policy(self):
        """注入的意图级策略；``None`` 表示该层未启用。"""
        return self._intent_policy

    # ---------------------------------------------------------- 干预层接线
    def _intervention(self, inv: Invocation) -> Decision | None:
        """资产级/意图级干预前置层。返回 None = 不接管，继续走原链。

        调用顺序在 ``intercept()``（危险分级 + gate）**之前**：
        资产级先看目标资产（``url``/``target``/``host``，与 ``ScopePolicy`` 同口径），
        意图级再看 ``inv.ctx.extra`` 里的 ``intent_id`` / ``intent_kind``。
        任一层给出非 allow 结论即刻返回；策略自身异常按 fail-closed 拒绝。
        """
        # A4-04：任务级人工拦截规则（block 在进资产/意图策略与危险分级前直接拒绝）。
        target = _intervention_target(inv)
        task_id = str(getattr(getattr(inv, "ctx", None), "task_id", "") or "")
        if task_id and target:
            try:
                from app.runtime.task_intercept_rules import evaluate_task_intercept

                hit = evaluate_task_intercept(task_id, target)
            except Exception as exc:  # noqa: BLE001 - fail-closed
                logger.exception("task intercept rules failed tool=%s", inv.name)
                return Decision.deny(
                    "task_intercept.error",
                    f"任务级拦截规则异常，按拒绝处理（fail-closed）：{exc}",
                )
            if hit is not None and hit.action == "block":
                return Decision.deny(
                    f"task_intercept.block:{hit.id}",
                    f"任务级拦截规则 {hit.id}（{hit.kind}:{hit.pattern}）禁止该调用",
                )

        if self._asset_policy is None and self._intent_policy is None:
            return None

        if self._asset_policy is not None:
            if target:
                try:
                    from app.intercept.asset_intercept import asset_view

                    view = asset_view(target)
                    outcome = self._asset_policy.check(view, tool=inv.name)
                except Exception as exc:  # noqa: BLE001 - fail-closed
                    logger.exception("asset intercept policy failed tool=%s", inv.name)
                    return Decision.deny(
                        "asset_intercept.error",
                        f"资产级干预策略异常，按拒绝处理（fail-closed）：{exc}",
                    )
                mapped = _map_intervention_decision(
                    "asset_intercept", outcome,
                    fallback_id="", inv=inv,
                )
                if mapped is not None:
                    return mapped

        if self._intent_policy is not None:
            extra = inv.ctx.extra or {}
            intent_id = str(extra.get("intent_id") or "").strip()
            intent_kind = str(extra.get("intent_kind") or "").strip()
            if intent_id or intent_kind:
                intent: dict[str, str] = {}
                if intent_id:
                    intent["intent_id"] = intent_id
                if intent_kind:
                    intent["intent_kind"] = intent_kind
                try:
                    # 用意图模块自己的字段口径归一（小写、跳过节点类别噪声）。
                    from app.intercept.intent_intervention import intent_kind as _intent_kind_of

                    normalized = _intent_kind_of(intent)
                    if normalized:
                        intent["intent_kind"] = normalized
                    else:
                        intent.pop("intent_kind", None)
                    outcome = self._intent_policy.before_attempt(intent)
                except Exception as exc:  # noqa: BLE001 - fail-closed
                    logger.exception("intent intervention policy failed tool=%s", inv.name)
                    return Decision.deny(
                        "intent_intervention.error",
                        f"意图级干预策略异常，按拒绝处理（fail-closed）：{exc}",
                    )
                mapped = _map_intervention_decision(
                    "intent_intervention", outcome,
                    fallback_id=intent_id, inv=inv,
                )
                if mapped is not None:
                    return mapped
        return None

    # ---------------------------------------------------------- intercept 接线
    def intercept(self, inv: Invocation) -> Decision | None:
        """危险动作走 InterceptGate。返回 None = 不接管，交给既有逻辑。"""
        if not self.intercept_enabled:
            return None
        from app.intercept.intercept_rules import CRITICAL, HIGH

        args = dict(inv.effective_args or {})
        target = _intercept_target(inv)
        verdict = self.classifier.classify(inv.name, args, target)
        if verdict.danger not in (HIGH, CRITICAL):
            return None  # safe/low：零副作用，行为与接线前一致
        try:
            outcome = self.gate.before_call(
                inv.name, args, target, task_id=inv.ctx.task_id,
            )
        except Exception as exc:  # noqa: BLE001 - fail-closed，语义同 Policy.fail_closed
            logger.exception("intercept gate failed tool=%s", inv.name)
            return Decision.deny(
                "intercept.error",
                f"人工在环门异常，按拒绝处理（fail-closed）：{exc}",
            )
        if outcome.allowed:
            # allowed / allowed_low / remembered 都等价于"可以执行"
            return Decision.allow()
        if outcome.suspended:
            return Decision.defer(
                "intercept.suspended",
                approval_id=outcome.request_id,
                reason=outcome.note or "危险动作已挂起，等待人工决策",
            )
        return Decision.deny(
            "intercept.rejected", outcome.note or "人工在环门拒绝了该动作"
        )

    async def check(self, inv: Invocation) -> Decision:
        # 顺序：intervention（资产/意图）→ classify → intercept gate → approval
        intervened = self._intervention(inv)
        if intervened is not None:
            return intervened
        intercepted = self.intercept(inv)
        if intercepted is not None:
            return intercepted
        if not self.enabled:
            return Decision.allow()
        if not inv.spec.requires_approval:
            return Decision.allow()
        if inv.name in inv.ctx.approved:
            return Decision.allow()
        approved_actions = inv.ctx.extra.get("approved_actions") or ()
        if inv.name in approved_actions:
            return Decision.allow()
        # P1：真正落一条 pending 审批，而不是返回合成 id。
        # 只有拿到后端 id 才算"已挂起"；创建失败按 fail-closed 拒绝。
        approval_id = ""
        task_id = inv.ctx.task_id
        try:
            task_int = int(task_id)
        except (TypeError, ValueError):
            # 5.0 LLM-Core 的 task_id 是 UUID；审批表需要 Long。
            # 用稳定哈希映射，保证“同一任务同一审批键”可被前端审批/恢复。
            task_int = (
                uuid.uuid5(uuid.NAMESPACE_URL, f"aias:{task_id}").int
                % 9_000_000_000_000_000_000
            ) if task_id else 0
        if task_int > 0 and inv.ctx.user_id:
            try:
                from app.engagement import create_approval

                record = await create_approval(
                    inv.ctx.user_id,
                    task_id=task_int,
                    action=inv.name,
                    risk_level=inv.spec.risk or "high",
                    phase=str(inv.ctx.phase or ""),
                    payload={
                        "args": inv.effective_args,
                        "planHash": inv.ctx.extra.get("plan_hash", ""),
                    },
                )
                if isinstance(record, dict) and record.get("id") is not None:
                    approval_id = str(record["id"])
            except Exception:  # noqa: BLE001
                logger.exception("create approval failed tool=%s", inv.name)
        if not approval_id:
            approval_id = str(inv.ctx.extra.get("approval_id") or f"{inv.ctx.task_id}:{inv.name}")
        return Decision.defer(
            "approval.required",
            approval_id=approval_id,
            reason=f"{inv.name} 属 {inv.spec.risk} 风险动作，需人工批准",
        )


class BudgetPolicy(Policy):
    """请求/时间/token 预算（P1）。打开前只计数。"""

    name = "budget"
    env_flag = "KERNEL_BUDGET_ENABLED"

    def __init__(self, max_calls: int = 0) -> None:
        self.max_calls = int(max_calls or 0)

    async def check(self, inv: Invocation) -> Decision:
        # 有 task_id 时按 task 共享计数（跨多次 execute_tool）；没有时保持
        # InvocationContext 局部的旧语义，方便单测/嵌入式调用。
        if inv.ctx.task_id:
            from app.kernel.context import bump_budget

            used = bump_budget(inv.ctx.task_id)
        else:
            used = inv.ctx.bump("kernel.calls")
        if not self.enabled:
            return Decision.allow()
        if self.max_calls and used > self.max_calls:
            return Decision.deny("budget.calls", f"调用次数超限（{used}>{self.max_calls}）")
        return Decision.allow()


class EgressPolicy(Policy):
    """出站白名单（P4-3）：唯一出口的第一道闸门。

    打开后（``KERNEL_EGRESS_ENABLED=1``）对**所有**带出站目标的工具调用做检查：

    - ``url``：按 URL 校验（scheme/主机/私网解析/IP 直连都查）；
    - ``host``/``target``：按 ``host:port`` 校验（raw_http 等）；
    - 无出站目标（纯分析类）直接放行。

    拒绝时返回 ``Decision.deny("egress.blocked", ...)``，并写审计（放行也写，
    这样才能回答"它到底访问过哪里"）。策略自身异常按 fail-closed 拒绝。
    """

    name = "egress"
    env_flag = "KERNEL_EGRESS_ENABLED"
    fail_closed = True

    @staticmethod
    def _target(args: dict) -> tuple[str, str, int] | None:
        url = args.get("url")
        if isinstance(url, str) and url.strip():
            return ("url", url.strip(), 0)
        host = args.get("host") or args.get("target")
        if isinstance(host, str) and host.strip():
            raw_port = args.get("port")
            try:
                port = int(raw_port) if raw_port is not None else 0
            except (TypeError, ValueError):
                port = 0
            return ("host", host.strip(), port)
        return None

    async def check(self, inv: Invocation) -> Decision:
        if not self.enabled:
            return Decision.allow()

        target = self._target(inv.effective_args or {})
        if target is None:
            return Decision.allow()

        from app.security import audit
        from app.security.egress import (
            EgressBlocked,
            check_egress,
            check_url,
            resolve_target_host,
            resolve_target_url,
        )

        kind, value, port = target
        host = value
        url = ""
        try:
            if kind == "url":
                # 允许 LLM 用 target/相对路径；解析后再校验
                url = resolve_target_url(value)
                host = urlparse(url).hostname or value
                check_url(url)
                audit.record(
                    "egress.allow", task_id=inv.ctx.task_id, tool=inv.name,
                    host=host, url=url, rule="egress.allow",
                )
            else:
                host = resolve_target_host(value)
                check_egress(host, port)
                audit.record(
                    "egress.allow", task_id=inv.ctx.task_id, tool=inv.name,
                    host=host, port=port or None, rule="egress.allow",
                )
        except EgressBlocked as exc:
            audit.record(
                "egress.deny", task_id=inv.ctx.task_id, tool=inv.name,
                host=host, port=port or None, url=url or None,
                rule="egress.blocked", reason=str(exc),
            )
            logger.info("kernel.egress denied tool=%s target=%s reason=%s",
                        inv.name, value, exc)
            return Decision.deny("egress.blocked", str(exc))
        return Decision.allow()


# 默认链在 build_policy_chain() 里构造（ScopePolicy 需要延迟导入校验器），
# 这里不再保留模块级实例，避免"看似有校验器、实际没有"的误会。


def build_approval_policy() -> ApprovalPolicy:
    """A4-02：装配默认 ApprovalPolicy，注入 HTTP 路由使用的资产级/意图级策略单例。

    规则 CRUD 走 ``/api/v1/asset-intercept/rules`` 与
    ``/api/v1/intent-intervention/rules``；默认策略链若只 new 一个空的
    ``ApprovalPolicy()``，路由里建的规则永远不会被内核看到。这里把两个惰性单例
    接进同一个 ApprovalPolicy（它们本身共享 InterceptAudit 审计），做到
    "UI 建规则 → 下一次工具调用立刻生效"。
    """
    from app.routers.asset_intercept_api import get_policy as get_asset_policy
    from app.routers.intent_intervention_api import get_policy as get_intent_policy

    return ApprovalPolicy(
        asset_policy=get_asset_policy(),
        intent_policy=get_intent_policy(),
    )


def build_policy_chain(policies: list[Policy] | None = None) -> list[Policy]:
    """构造策略链。默认四件套；KERNEL_APPROVAL_ENABLED=1 时追加 ApprovalPolicy。

    ScopePolicy 默认接真实的范围校验器（``app.engagement.is_target_allowed``）。
    用延迟导入：避免 kernel 与 HTTP 客户端在 import 阶段互相牵扯。
    ``KERNEL_APPROVAL_ENABLED=0``（测试默认）保持原有四件套，行为逐字不变。
    """
    if policies is not None:
        return list(policies)
    from app.engagement.client import is_target_allowed

    chain: list[Policy] = [
        ScopePolicy(checker=is_target_allowed),
        ReadOnlyPolicy(),
        BudgetPolicy(max_calls=int(os.getenv("KERNEL_BUDGET_MAX_CALLS", "0") or 0)),
        EgressPolicy(),
    ]
    if ApprovalPolicy().enabled:
        chain.append(build_approval_policy())
    return chain
