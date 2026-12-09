"""P4.5：worker 预算与续跑（预算=询问用户，不是替用户停）。

背景（用户实测质疑）：worker 原来用进程内计数器 + 硬上限 6 步，到点直接
`finalize("runtime step budget reached")`——推理只跑 6 步就被掐断；计数器还不落库，
重启/换 worker 就重置，既太少又不可靠。

现在：
- 预算分三类：步数 / 秒数 / token，默认 400 步、7200 秒、4,000,000 token（可用环境变量覆盖）
- 计数落 backend task_context（GET/PUT /api/internal/v1/tasks/{id}/context），重启可续
- 只有预算耗尽、用户停止、或 LLM 明确 ready_to_report 才 finalize，且 reason 写明是哪一类
- 每 tick 仍只走 1 步（避免阻塞），但不再因为“步数=6”终止任务

S5（BYOK）：
- 每步先取 `GET .../tasks/{id}/ai-config`；configured=True 时把这套凭据放进
  `providers.context`（只包住这一次 step，结束即复位 use(None)），provider 层就会用用户的 key；
- configured=False 时走 env（原行为）；env 也没有 key → 任务转 `waiting_user` +
  事件 `llm_credentials_missing`（不 finalize、不重试），让用户去「设置 → AI 配置」填 Key；
- `RUNTIME_PAUSE_FILE`（默认 /tmp/runtime.pause）存在时 tick 直接返回，供真栈验收时
  让容器内 worker 让位给手工驱动。
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time

from app.kernel.context import task_context
from app.providers.context import UserCredentials, use as use_user_creds

from .client import TaskRuntimeClient
from .reasoner import Reasoner
from .service import ReasoningRuntime

logger = logging.getLogger(__name__)

LEASE_PREFIX = "runtime:lease:"


def _engagement_of(task: dict) -> int | None:
    """任务 → 交战 id（P14 租户来源）；字段缺失/非法一律 None（= public 任务）。

    backend TaskView 的字段名是 camelCase 的 ``engagementId``；
    兼容一次 ``engagement_id``（内部/老版本分页接口）。
    """
    raw = task.get("engagementId", task.get("engagement_id"))
    if raw in (None, "", 0, "0"):
        return None
    try:
        value = int(float(str(raw)))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None

# 验收开关：文件存在 → tick 什么都不做（容器内 worker 让位）
DEFAULT_PAUSE_FILE = "/tmp/runtime.pause"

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


def pause_file() -> str:
    """验收用暂停文件路径（RUNTIME_PAUSE_FILE 可覆盖，默认 /tmp/runtime.pause）。"""
    return (os.getenv("RUNTIME_PAUSE_FILE", DEFAULT_PAUSE_FILE) or "").strip()


def paused() -> bool:
    """文件存在即暂停。路径为空视为不暂停（显式关掉这个开关）。"""
    path = pause_file()
    if not path:
        return False
    try:
        return os.path.exists(path)
    except OSError:  # 路径异常不阻塞推理
        return False


def _is_llm_auth_error(exc: BaseException) -> bool:
    """Is this exception an LLM credential problem (not a transient failure)?

    Why it matters: the tick's `except` used to log and retry forever, so a wrong
    key left the task in ``running`` while every step failed (BYOK-04). Only
    authentication/authorisation signals count as credential problems — network
    errors, 5xx and timeouts must keep retrying.
    """
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        status = getattr(exc.response, "status_code", 0)
        if status in (401, 403):
            return True
    name = type(exc).__name__.lower()
    if any(token in name for token in ("autherror", "authentication", "unauthorized",
                                       "permissiondenied", "invalidapikey")):
        return True
    text = str(exc).lower()
    markers = (
        "invalid api key", "incorrect api key", "invalid_api_key", "api key not valid",
        "api key is invalid", "invalid key", "authentication fails",
        "unauthorized", "authentication failed", "authenticationerror",
        "error code: 401", "error code: 403",
        "401 client error", "403 client error", "permission denied for model",
    )
    return any(marker in text for marker in markers)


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
        # 暂停日志只打一次，避免 2s 一行的刷屏
        self._pause_logged = False
        # 自动登录墙接管的失败计数（避免 helper 抖动时每个 tick 都重试）
        self._login_handoff_attempts: dict[str, int] = {}
        # 验证码转等待的尝试计数（避免每 tick 重复 transition/事件）
        self._captcha_attempts: dict[str, int] = {}
        # 已经因为缺 key 转过 waiting_user 的任务（后端 transition 抖动时防重复事件）
        self.credentials_pending: set[str] = set()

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

    async def _maybe_login_handoff(self, task_id: str, task: dict, result: dict) -> bool:
        """扫描时遇到登录墙 → 自动转人工登录。返 True 表示本 tick 不再推进。

        为什么放在 worker 而不是 executor：
          · 不改任何工具的行为，也不改 tool_router 的路由；
          · 只在"检测到登录墙"这一个事件上切换任务状态（waiting_login/waiting_captcha）；
          · 探测失败不阻塞扫描（只写一条事件，继续跑），避免 helper 抖动拖死任务。
        """
        from app.captcha.detect import detect_login_wall

        observation = result.get("observation") or {}
        wall = detect_login_wall(observation, str(task.get("target") or ""))
        if not wall:
            return False
        # 同一任务连续失败 2 次就不再试（helper 挂了别把 tick 刷爆）
        attempts = self._login_handoff_attempts.get(task_id, 0)
        if attempts >= 2:
            return False
        self._login_handoff_attempts[task_id] = attempts + 1

        url = wall.get("url") or str(task.get("target") or "")
        if not url.startswith("http"):
            return False
        try:
            from app.agent.login_handoff_tool import login_handoff

            out = await login_handoff(
                {"url": url, "label": "auto-detected login wall"}, task_id=task_id)
        except Exception as exc:  # noqa: BLE001 探测失败不能拖死扫描
            logger.warning("auto login handoff %s failed: %s", task_id, exc)
            out = {"ok": False, "error": type(exc).__name__, "reason": str(exc)[:200]}

        try:
            await self.client.append_event(task_id, "login_wall_detected", {
                "detected": wall,
                "handoff_ok": bool(out.get("ok")),
                "reason": str(out.get("reason") or "")[:300],
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("login_wall_detected event %s failed: %s", task_id, exc)

        if out.get("ok"):
            logger.info("auto login handoff %s -> %s (url=%s)",
                        task_id, out.get("task_state"), url)
            return True
        return False

    async def _maybe_captcha_wait(self, task_id: str, task: dict, result: dict) -> bool:
        """验证码拦截 → 转 waiting_captcha（返 True 表示本 tick 不再推进该任务）。

        背景（2026-12-10 审计 NEW-03）：`http_request` 命中验证码时只回一个
        `__pause__` 标记，新 runtime 没人认，于是被记成"成功但空"的证据。
        service 现在把它翻成 `error=captcha_required`；这里负责把状态机推过去，
        让人能接手（画面登录/人工填码），而不是让模型继续盲打。
        """
        observation = (result or {}).get("observation") or {}
        if str(observation.get("error") or "") != "captcha_required":
            return False
        if self._captcha_attempts.get(task_id, 0) >= 2:  # 已经在等人，别每 tick 刷事件
            return False
        self._captcha_attempts[task_id] = self._captcha_attempts.get(task_id, 0) + 1
        pause = observation.get("pause") or {}
        try:
            await self.client.transition(task_id, "waiting_captcha", actor="runtime",
                                         reason="captcha detected in http response")
        except Exception as exc:  # noqa: BLE001 状态已变/后端抖动都不该拖死任务
            logger.warning("captcha wait transition %s failed: %s", task_id, exc)
            return False
        try:
            await self.client.append_event(task_id, "captcha_pause", {
                "kind": pause.get("kind"),
                "reason": str(pause.get("reason") or "")[:300],
                "url": (observation.get("data") or {}).get("url"),
                "hint": observation.get("hint"),
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("captcha_pause event %s failed: %s", task_id, exc)
        return True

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

    # ---------------------------------------------------------------- S5 BYOK

    async def _get_ai_config(self, task_id: str) -> dict:
        """取任务的用户 AI 配置；客户端没实现/接口异常都按“未配置”处理。"""
        getter = getattr(self.client, "get_task_ai_config", None)
        if getter is None:
            return {"configured": False}
        try:
            data = await getter(task_id)
        except Exception as exc:  # noqa: BLE001 兜底：任何异常都不能让 tick 崩
            logger.warning("runtime ai-config %s failed: %s", task_id, exc)
            return {"configured": False}
        return data if isinstance(data, dict) else {"configured": False}

    @staticmethod
    def _user_credentials(ai_config: dict | None) -> UserCredentials | None:
        """configured=True 且真有 key 才构造 UserCredentials，否则 None（= 走 env）。"""
        cfg = ai_config or {}
        if not cfg.get("configured"):
            return None
        api_key = str(cfg.get("api_key") or "").strip()
        if not api_key:
            return None
        return UserCredentials(
            provider=str(cfg.get("provider") or "").strip() or None,
            api_key=api_key,
            base_url=str(cfg.get("base_url") or "").strip() or None,
            model=str(cfg.get("model") or "").strip() or None,
        )

    def _llm(self):
        """runtime → reasoner → LLMClient；测试桩可能没有这条链。"""
        runtime = getattr(self, "runtime", None)
        reasoner = getattr(runtime, "reasoner", None)
        llm = getattr(reasoner, "llm", None)
        if llm is None:
            llm = getattr(runtime, "llm", None)
        return llm

    def _env_credentials_available(self) -> bool:
        """env 里到底有没有可用的 LLM key（不猜：问 LLMClient 自己的解析器）。

        `_resolve_credentials()` 无 contextvar 时就是 env 解析口径：
        DEEPSEEK_API_KEY 合法 → 用 deepseek；否则看 self.api_key。
        解析器缺失（测试桩）或说不清时按“有”处理 —— 宁可让 step 自己报错，
        也不要在无法证明缺 key 的时候误把任务挂起。
        """
        llm = self._llm()
        if llm is None:
            return True
        resolver = getattr(llm, "_resolve_credentials", None)
        if callable(resolver):
            try:
                resolved = resolver()
                return bool(resolved and str(resolved[0] or "").strip())
            except Exception:  # noqa: BLE001 解析失败 = 没凭据
                pass
        api_key = str(getattr(llm, "api_key", "") or "").strip()
        if api_key:
            return True
        return bool((os.getenv("DEEPSEEK_API_KEY") or "").strip())

    async def _handoff_missing_credentials(self, task_id: str, ai_config: dict | None = None) -> None:
        """无 BYOK 且 env 无 key：转 waiting_user + 事件，不 finalize、不重试。"""
        cfg = ai_config or {}
        payload = {
            "reason": "llm_credentials_missing",
            "configured": False,
            "provider": str(cfg.get("provider") or ""),
            "model": str(cfg.get("model") or ""),
            "action": "open_ai_settings",
            "hint": "去「设置 → AI 配置」填写你的 API Key（BYOK，费用由你自行承担）",
            "retry": False,
        }
        task_id = str(task_id)
        if task_id in self.credentials_pending:
            return
        try:
            await self.client.append_event(task_id, "llm_credentials_missing", payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime append llm_credentials_missing %s failed: %s", task_id, exc)
        try:
            await self.client.transition(
                task_id, "waiting_user", actor="runtime",
                reason="llm_credentials_missing: 未配置 AI Key，等待用户在「设置→AI 配置」填写",
                metadata=payload,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime pause for missing credentials %s failed: %s", task_id, exc)
        self.credentials_pending.add(task_id)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        logger.info("runtime paused task=%s reason=llm_credentials_missing", task_id)

    async def _handoff_invalid_credentials(self, task_id: str, exc: BaseException) -> None:
        """LLM 鉴权失败（401/403/无效 key）→ waiting_user + 事件，不 finalize、不空转。

        与"从未配置 key"区分：事件 reason=llm_credentials_invalid，前端文案要提示
        "Key 无效/无权限，请重新填写"，而不是"还没配置"。
        """
        payload = {
            "reason": "llm_credentials_invalid",
            "configured": True,
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "action": "open_ai_settings",
            "hint": "AI Key 无效或无权限：去「设置 → AI 配置」重新填写后恢复任务",
            "retry": False,
        }
        task_id = str(task_id)
        if task_id in self.credentials_pending:
            return
        try:
            await self.client.append_event(task_id, "llm_credentials_invalid", payload)
        except Exception as append_exc:  # noqa: BLE001
            logger.warning("runtime append llm_credentials_invalid %s failed: %s",
                           task_id, append_exc)
        try:
            await self.client.transition(
                task_id, "waiting_user", actor="runtime",
                reason="llm_credentials_invalid: AI Key 无效或无权限，等待用户重新填写",
                metadata=payload,
            )
        except Exception as transition_exc:  # noqa: BLE001
            logger.warning("runtime pause for invalid credentials %s failed: %s",
                           task_id, transition_exc)
        self.credentials_pending.add(task_id)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        logger.info("runtime paused task=%s reason=llm_credentials_invalid", task_id)

    # ---------------------------------------------------------------- 主循环

    async def tick(self) -> None:
        if paused():
            if not self._pause_logged:
                logger.info("runtime worker paused: %s exists (tick returns immediately)", pause_file())
                self._pause_logged = True
            return
        self._pause_logged = False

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

            # S5：先决定这个任务用谁的凭据（BYOK 优先，env 兜底）。
            # 两者都没有就没必要往下走 —— 直接交还用户，不白烧一步、不 finalize。
            ai_config = await self._get_ai_config(task_id)
            user_creds = self._user_credentials(ai_config)
            if user_creds is None and not self._env_credentials_available():
                await self._handoff_missing_credentials(task_id, ai_config)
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
                # 只包住这一次 step：退出 with 就等价于 use(None)，不会漏给下一个任务。
                # user_creds=None → get_current() 为 None → provider 层走 env（原行为）。
                # P14：任务上下文决定检索租户（engagement:<id> / public），
                # 检索与机制查询都在这个上下文里工作，缺上下文才 fail-closed。
                with task_context(task_id, _engagement_of(task)):
                    with use_user_creds(user_creds):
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
                # 登录墙：转人工（命中则本 tick 不再推进这个任务）
                # 2026-12-10 审计 NEW-08：这里原来是 `return`，会连带跳过本 tick 的其它任务。
                if await self._maybe_login_handoff(task_id, task, result):
                    await self._save_state(task_id, state)
                    self.steps[task_id] = int(state["steps"])
                    continue
                # 验证码：同样转人工（waiting_captcha），不再把"空证据"记成成功
                if await self._maybe_captcha_wait(task_id, task, result):
                    await self._save_state(task_id, state)
                    self.steps[task_id] = int(state["steps"])
                    continue
                await self._apply_step_result(task_id, state, result)
                # P4.5：先刷新 service 在这次 step 里写过的 context，再保存计数，
                # 否则旧副本会把停滞计数/机制计数覆盖掉（重启即失效）。
                await self._refresh_context(task_id, state)
                await self._save_state(task_id, state)
                self.steps[task_id] = int(state["steps"])
            except Exception as exc:
                logger.warning("runtime step %s failed: %s", task_id, exc)
                # N-18 / BYOK-04：LLM 鉴权失败（错 key / 无权限）不能原地空转。
                # 之前这里只记日志，任务停在 running 且还在产出 evidence —— 用户看到"在跑"，
                # 其实每一步都用错 key。现在转 waiting_user + 事件，让用户去改 key；
                # 其余异常（网络抖动、后端 5xx）保持原行为（下个 tick 重试）。
                if _is_llm_auth_error(exc):
                    await self._handoff_invalid_credentials(task_id, exc)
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
