"""P4.5：worker 预算与续跑（预算=询问用户，不是替用户停）。

背景（用户实测质疑）：worker 原来用进程内计数器 + 硬上限 6 步，到点直接
`finalize("runtime step budget reached")`——推理只跑 6 步就被掐断；计数器还不落库，
重启/换 worker 就重置，既太少又不可靠。

现在：
- 预算分三类：步数 / 秒数 / token，默认 400 步、7200 秒、4,000,000 token（可用环境变量覆盖）
- 计数落 backend task_context（GET/PUT /api/internal/v1/tasks/{id}/context），重启可续
- 只有预算耗尽、用户停止、或 LLM 明确 ready_to_report 才 finalize，且 reason 写明是哪一类
- 每 tick 仍只走 1 步（避免阻塞），但不再因为“步数=6”终止任务
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time

from .client import TaskRuntimeClient
from .reasoner import Reasoner
from .service import ReasoningRuntime

logger = logging.getLogger(__name__)

LEASE_PREFIX = "runtime:lease:"

# 预算默认值：宁可多花 token，也不偷工减料（用户明确要求）
DEFAULT_MAX_STEPS = 400
DEFAULT_MAX_SECONDS = 7200
DEFAULT_MAX_TOKENS = 4_000_000


def enabled() -> bool:
    """RUNTIME_WORKER_ENABLED=1 时才在 ai 服务内跑 worker（默认 0，避免测试/演示意外起）。

    `app/main.py` 的 lifespan 直接 `from app.runtime.worker import enabled`：
    这个函数缺了，真栈里 worker 会因为 ImportError 被 except 吞掉而永远不启动
    （RUNTIME_WORKER_ENABLED=1 形同虚设），预算/续跑也就不可能生效。
    """
    raw = os.getenv("RUNTIME_WORKER_ENABLED", "0").strip().lower()
    return raw not in ("0", "", "false", "off", "no")


class RuntimeWorker:
    def __init__(self, runtime: ReasoningRuntime | None = None, client: TaskRuntimeClient | None = None,
                 interval: float | None = None, max_steps: int | None = None,
                 redis: object | None = None):
        self.client = client or TaskRuntimeClient()
        if runtime is None:
            from app.llm import LLMClient
            runtime = ReasoningRuntime(reasoner=Reasoner(LLMClient()), client=self.client)
        self.runtime = runtime
        self.interval = float(interval if interval is not None else os.getenv("RUNTIME_WORKER_INTERVAL", "2"))
        # 兼容旧变量：显式传 max_steps 或旧的 RUNTIME_WORKER_MAX_STEPS 仍被尊重，
        # 但默认值从 6 提到 400（6 步会把推理掐死）。
        self.max_steps = int(
            max_steps
            if max_steps is not None
            else os.getenv("RUNTIME_MAX_STEPS_PER_TASK",
                           os.getenv("RUNTIME_WORKER_MAX_STEPS", str(DEFAULT_MAX_STEPS)))
        )
        self.max_seconds = int(os.getenv("RUNTIME_MAX_SECONDS_PER_TASK", str(DEFAULT_MAX_SECONDS)))
        self.max_tokens = int(os.getenv("RUNTIME_MAX_TOKENS_PER_TASK", str(DEFAULT_MAX_TOKENS)))
        self.steps: dict[str, int] = {}
        self.active: set[str] = set()
        self.task: asyncio.Task | None = None
        self.worker_id = os.getenv("RUNTIME_WORKER_ID") or f"{socket.gethostname()}:{os.getpid()}"
        self.lease_seconds = int(os.getenv("RUNTIME_WORKER_LEASE_SECONDS", "30"))
        # Injected (tests use an in-memory fake); None means "resolve on demand".
        self.redis = redis

    def lease_key(self, task_id: str) -> str:
        return f"{LEASE_PREFIX}{task_id}"

    # ---------------------------------------------------------------- 预算/状态

    def budgets(self, context: dict | None = None) -> dict[str, int]:
        """额度优先取 task_context.context.budget（用户 resume 时会追加 chunk）。"""
        budget = (context or {}).get("budget") if isinstance((context or {}).get("budget"), dict) else {}
        return {
            "steps": int(budget.get("steps_limit") or self.max_steps),
            "seconds": int(budget.get("seconds_limit") or self.max_seconds),
            "tokens": int(budget.get("tokens_limit") or self.max_tokens),
        }

    def budget_mode(self) -> str:
        # 默认 continuous：目标没完成就一直跑；只有“token 耗尽 / 模型说没手段 / 用户停”才停
        return os.getenv("RUNTIME_BUDGET_MODE", "continuous").strip().lower()

    async def _load_state(self, task_id: str) -> dict[str, object]:
        """从 backend 读任务状态；没有 context API 的测试桩按 0 处理（不阻断）。"""
        data: dict = {}
        getter = getattr(self.client, "get_context", None)
        if getter is not None:
            try:
                data = await getter(task_id) or {}
            except Exception as exc:  # noqa: BLE001 后端抖动时按本地计数继续，不终止任务
                logger.warning("runtime get_context %s failed: %s", task_id, exc)
        context = data.get("context") if isinstance(data.get("context"), dict) else {}
        now = time.time()
        last_ts = float(context.get("last_ts") or 0) or now
        steps = int(data.get("steps") or self.steps.get(task_id, 0) or 0)
        seconds = int(data.get("seconds_spent") or 0) + max(0, int(now - last_ts))
        tokens = int(data.get("tokens_spent") or 0)
        return {"steps": steps, "seconds": seconds, "tokens": tokens,
                "context": context, "last_ts": now}

    def _budget_exhausted(self, state: dict[str, object], limits: dict[str, int]) -> str:
        tokens_over = int(state["tokens"]) >= limits["tokens"]
        if self.budget_mode() == "continuous":
            # 用户要求：目标没完成前一直跑；唯一硬资源是 token
            return f"tokens({state['tokens']}/{limits['tokens']})" if tokens_over else ""
        if int(state["steps"]) >= limits["steps"]:
            return f"steps({state['steps']}/{limits['steps']})"
        if int(state["seconds"]) >= limits["seconds"]:
            return f"seconds({state['seconds']}/{limits['seconds']})"
        if tokens_over:
            return f"tokens({state['tokens']}/{limits['tokens']})"
        return ""

    async def _save_state(self, task_id: str, state: dict[str, object]) -> None:
        setter = getattr(self.client, "put_context", None)
        if setter is None:
            return
        context = dict(state.get("context") or {})
        context["last_ts"] = time.time()
        try:
            await setter(
                task_id,
                context=context,
                steps=int(state["steps"]),
                seconds_spent=int(state["seconds"]),
                tokens_spent=int(state["tokens"]),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime put_context %s failed: %s", task_id, exc)

    async def _refresh_context(self, task_id: str, state: dict[str, object]) -> None:
        """P4.5：service 一步内可能已写过 context（停滞计数/机制计数/证据摘要）。

        不刷新就保存，worker 会拿 tick 开始时的旧副本把它覆盖掉 —— 停滞计数
        重启后归零正是这么来的。这里只取 context（不动 steps/seconds/tokens，
        那是本进程的账）。
        """
        getter = getattr(self.client, "get_context", None)
        if getter is None:
            return
        try:
            data = await getter(task_id) or {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime refresh context %s failed: %s", task_id, exc)
            return
        context = data.get("context") if isinstance(data, dict) else None
        if isinstance(context, dict):
            state["context"] = dict(context)

    async def _apply_step_result(self, task_id: str, state: dict[str, object],
                                 result: dict | None) -> None:
        """P4.5：把 LLM usage 记进 token 预算，并把 decision 映射成状态/事件。

        - blocked            → 转 waiting_user（模型“没手段了”= 请用户介入，不是自行结束）
        - ready_to_report    → 记事件，由 P5 的 ReportFinalizer 收尾出报告
        - continue / need_*  → 继续跑
        """
        usage = (result or {}).get("usage") or {}
        try:
            spent = int(usage.get("total_tokens") or 0)
        except (TypeError, ValueError):
            spent = 0
        if spent > 0:
            state["tokens"] = int(state["tokens"]) + spent
        frame = (result or {}).get("frame") or {}
        decision = str(frame.get("decision") or "").strip().lower()
        if decision == "blocked":
            try:
                await self.client.append_event(task_id, "decision_blocked", {
                    "claim": frame.get("claim"), "gap": frame.get("gap"),
                    "reason": frame.get("stop_condition"),
                })
                await self.client.transition(task_id, "waiting_user", actor="runtime",
                                             reason="decision_blocked: 模型判断当前无可用手段")
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime blocked handoff %s failed: %s", task_id, exc)
        elif decision == "ready_to_report":
            try:
                await self.client.append_event(task_id, "ready_to_report", {
                    "claim": frame.get("claim"), "stop_condition": frame.get("stop_condition"),
                })
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime ready_to_report event %s failed: %s", task_id, exc)

    async def _handle_budget_overrun(self, task_id: str, detail: str,
                                     state: dict[str, object], limits: dict[str, int]) -> bool:
        """超预算的处理。返回 True 表示本 tick 不再推进该任务。

        默认 ask：转 waiting_user 让用户决定（不 finalize、不拒绝工作）；
        auto_extend：把额度按 chunk 追加后继续；off：完全忽略；hard_stop：逃生阀。
        """
        mode = self.budget_mode()
        usage = {
            "steps": int(state["steps"]), "seconds": int(state["seconds"]),
            "tokens": int(state["tokens"]), "limits": limits, "detail": detail,
        }
        if mode == "off":
            return False
        if mode == "continuous":
            # 只有 token 耗尽才打扰用户；steps/seconds 只是长跑提示
            try:
                await self.client.append_event(task_id, "token_budget_exhausted", usage)
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime append token event %s failed: %s", task_id, exc)
            try:
                await self.client.transition(task_id, "waiting_user", actor="runtime",
                                             reason=f"token_budget_exhausted:{detail}", metadata=usage)
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime pause for tokens %s failed: %s", task_id, exc)
            await self._release(task_id)
            self.steps.pop(task_id, None)
            return True
        if mode == "auto_extend":
            budget = dict((state.get("context") or {}).get("budget") or {})
            budget["steps_limit"] = limits["steps"] + self.max_steps
            budget["seconds_limit"] = limits["seconds"] + self.max_seconds
            budget["tokens_limit"] = limits["tokens"] + self.max_tokens
            context = dict(state.get("context") or {})
            context["budget"] = budget
            state["context"] = context
            await self._save_state(task_id, state)
            logger.info("runtime budget auto-extended task=%s -> %s", task_id, budget)
            return False
        if os.getenv("RUNTIME_HARD_STOP", "0").strip() in ("1", "true", "True"):
            try:
                await self.client.finalize(task_id, f"budget_exhausted:{detail}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime finalize %s failed: %s", task_id, exc)
            await self._release(task_id)
            self.steps.pop(task_id, None)
            return True
        # ask（默认）：暂停等用户，不是替用户停止
        try:
            await self.client.append_event(task_id, "budget_exceeded", usage)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime append budget event %s failed: %s", task_id, exc)
        try:
            await self.client.transition(task_id, "waiting_user", actor="runtime",
                                         reason=f"budget_exceeded:{detail}", metadata=usage)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime pause for budget %s failed: %s", task_id, exc)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        return True

    # ---------------------------------------------------------------- 主循环

    async def tick(self) -> None:
        tasks = []
        for state in ("planning", "running"):
            try:
                tasks.extend(await self.client.list_tasks(state, 50))
            except Exception as exc:
                logger.warning("runtime worker list %s failed: %s", state, exc)
        for task in tasks:
            task_id = str(task.get("taskId") or "")
            if task.get("mode") == "login":
                # Direct local-login tasks are human handoffs; never scan them.
                continue
            if not task_id or task_id in self.active:
                continue
            if not await self._claim(task_id):
                continue

            state = await self._load_state(task_id)
            limits = self.budgets(state.get("context") if isinstance(state.get("context"), dict) else None)
            over = self._budget_exhausted(state, limits)
            if over:
                handled = await self._handle_budget_overrun(task_id, over, state, limits)
                if handled:
                    continue

            self.active.add(task_id)
            try:
                result = await self.runtime.step(
                    task_id,
                    budget={**{k: int(state[k]) for k in ("steps", "seconds", "tokens")},
                            **{f"max_{k}": v for k, v in self.budgets().items()}},
                    user_intent=os.getenv(
                        "RUNTIME_USER_INTENT",
                        "按树前沿验证；优先产出可复现证据；未完成目标不要停",
                    ),
                )
                state["steps"] = int(state["steps"]) + 1
                await self._apply_step_result(task_id, state, result)
                # P4.5：先刷新 service 在这次 step 里写过的 context，再保存计数，
                # 否则旧副本会把停滞计数/机制计数覆盖掉（重启即失效）。
                await self._refresh_context(task_id, state)
                await self._save_state(task_id, state)
                self.steps[task_id] = int(state["steps"])
            except Exception as exc:
                logger.warning("runtime step %s failed: %s", task_id, exc)
            finally:
                self.active.discard(task_id)

    async def _redis_client(self):
        """Resolve a Redis client; None means "no cross-instance lease"."""
        if self.redis is not None:
            return self.redis
        url = os.getenv("REDIS_URL")
        if not url:
            return None
        try:
            import redis.asyncio as redis

            self.redis = redis.from_url(url, decode_responses=True)
        except Exception as exc:
            logger.warning("runtime lease unavailable, fail-open (no redis client): %s", exc)
            return None
        return self.redis

    async def _claim(self, task_id: str) -> bool:
        """Cross-instance lease; fail-open only when Redis is unreachable."""
        client = await self._redis_client()
        if client is None:
            return True
        key = self.lease_key(task_id)
        try:
            if await client.set(key, self.worker_id, nx=True, ex=self.lease_seconds):
                return True
            return (await client.get(key)) == self.worker_id
        except Exception as exc:
            logger.warning(
                "runtime lease claim failed for %s, fail-open: %s", task_id, exc
            )
            return True

    async def _release(self, task_id: str) -> None:
        client = await self._redis_client()
        if client is None:
            return
        key = self.lease_key(task_id)
        try:
            if (await client.get(key)) == self.worker_id:
                await client.delete(key)
        except Exception as exc:
            logger.warning("runtime lease release failed for %s: %s", task_id, exc)

    async def run_forever(self) -> None:
        logger.info(
            "ReasoningRuntime worker started interval=%s budgets=%s",
            self.interval, self.budgets(),
        )
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("runtime worker tick failed")
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
            self.task = None
