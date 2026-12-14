"""
Agent 任务注册表（TaskRegistry）。

设计：
- 内存 dict 保存活跃任务（30 分钟内）+ 已完成任务
- 每个任务落盘一个 JSON 文件（data/agent_tasks/{task_id}.json）
- 服务重启时从 JSON 目录加载历史任务
- 30 分钟 TTL 只清内存（JSON 保留直到用户删）

与 planner 集成：
- run_agent_in_background 循环把事件写入 registry.append_event
- registry 内部自动按频率落盘
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# =====================================================
# 配置
# =====================================================

MEMORY_TTL_SECONDS = 1800       # 内存保留 30 分钟
FLUSH_EVERY_N_EVENTS = 25       # 每 25 个新事件落盘一次（降低全量 JSON 重写频率）
CLEANUP_INTERVAL_SECONDS = 300  # 清理协程每 5 分钟跑一次
MAX_EVENTS = 1500               # 单任务事件环形上限
MAX_EVENT_CHARS = 16000         # 单事件序列化上限（防止 500KB 工具结果反复落盘）
MAX_PLAYBOOK_STEPS = 200
MAX_HYPOTHESES = 200
RUNNING_STALE_SECONDS = 2700    # 45 分钟无事件 → 判定卡死


def _shrink_event(event: dict) -> dict:
    """Bound one event's size before it enters the in-memory ring.

    Tool results (HAR, JS bundle, full HTML) used to be stored verbatim and then
    re-serialized on every flush.  Keep the first 2 KB of oversized fields and
    mark the event truncated; the full evidence still lives in http_exchange.
    """
    try:
        if len(json.dumps(event, ensure_ascii=False, default=str)) <= MAX_EVENT_CHARS:
            return event
    except Exception:  # noqa: BLE001
        return {"type": event.get("type"), "truncated": True,
                "timestamp": event.get("timestamp")}
    out = dict(event)
    result = out.get("result")
    if isinstance(result, dict):
        small = {}
        for k, v in result.items():
            if isinstance(v, str) and len(v) > 2000:
                small[k] = v[:2000] + f"...[truncated {len(v) - 2000} chars]"
            elif isinstance(v, (dict, list)):
                s = json.dumps(v, ensure_ascii=False, default=str)
                small[k] = s[:2000] + ("..." if len(s) > 2000 else "")
            else:
                small[k] = v
        out["result"] = small
    if len(json.dumps(out, ensure_ascii=False, default=str)) > MAX_EVENT_CHARS:
        out = {"type": out.get("type"), "content": str(out.get("content", ""))[:1000],
               "truncated": True, "timestamp": out.get("timestamp")}
    return out


# =====================================================
# 数据结构
# =====================================================

@dataclass
class AgentTask:
    task_id: str
    user_id: int
    url: str
    hint: str
    mode: str
    state: str                       # created|planning|running|paused|finalizing|done|stopped|failed
    created_at: float
    updated_at: float
    events: list = field(default_factory=list)
    report: Optional[str] = None
    report_id: Optional[str] = None
    report_kind: str = ""          # final | incomplete
    error: Optional[str] = None
    events_flushed: int = 0
    tree: dict = field(default_factory=dict)
    stop_requested: bool = False
    finalize_reason: Optional[str] = None

    # M5 暂停/恢复
    paused_at: Optional[float] = None
    pause_reason: Optional[str] = None      # captcha | high_risk | extra_account
    pause_payload: Optional[dict] = None
    resume_hint: Optional[str] = None
    timeout_at: Optional[float] = None

    # M8: 假设池（从 tool_result 事件收集）
    hypotheses: list = field(default_factory=list)

    # M9: 剧本步骤池
    playbook: list = field(default_factory=list)
    # M9.7 档位B：精确断点恢复
    resume_mode: bool = False
    playbook_cursor: int = 1

    # 运行期字段（不落盘）
    intervene_queue: Optional[asyncio.Queue] = None
    asyncio_task: Optional[asyncio.Task] = None
    resume_event: Optional[asyncio.Event] = None
    resume_data: Optional[dict] = None

    def to_dict(self) -> dict:
        """序列化到 JSON（剔除运行期字段）"""
        d = asdict(self)
        d.pop("intervene_queue", None)
        d.pop("asyncio_task", None)
        d.pop("resume_event", None)
        d.pop("resume_data", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "AgentTask":
        return cls(
            task_id=d["task_id"],
            user_id=d["user_id"],
            url=d["url"],
            hint=d.get("hint", ""),
            mode=d.get("mode", "auto"),
            state=d.get("state", "running"),
            created_at=d.get("created_at", 0.0),
            updated_at=d.get("updated_at", 0.0),
            events=d.get("events", []),
            hypotheses=d.get("hypotheses", []),
            playbook=d.get("playbook", []),
            resume_mode=d.get("resume_mode", False),
            playbook_cursor=d.get("playbook_cursor", 1),
            report=d.get("report"),
            report_id=d.get("report_id"),
            report_kind=d.get("report_kind", ""),
            error=d.get("error"),
            events_flushed=d.get("events_flushed", 0),
            tree=d.get("tree", {}),
            stop_requested=d.get("stop_requested", False),
            finalize_reason=d.get("finalize_reason"),
        )


# =====================================================
# TaskRegistry
# =====================================================

class TaskRegistry:
    def __init__(self, data_dir: str):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._tasks: dict[str, AgentTask] = {}
        self._lock = asyncio.Lock()

    # ---------- 生命周期 ----------
    async def load_from_disk(self) -> None:
        """启动时扫描 JSON 目录，加载所有任务"""
        count = 0
        for path in self.data_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                task = AgentTask.from_dict(data)
                # 启动时如果状态是 running → 说明上次服务被强杀，标记为 failed
                if task.state == "running":
                    task.state = "failed"
                    task.error = "任务因服务重启中断"
                    task.updated_at = time.time()
                    self._write_json(task)
                self._tasks[task.task_id] = task
                count += 1
            except Exception as e:
                logger.warning("加载任务失败 path=%s err=%s", path, e)
        logger.info("Agent 任务注册表加载完成: %d 个任务", count)

    async def cleanup_loop(self) -> None:
        """后台协程：清理内存里 >30 分钟且已完成的任务"""
        while True:
            try:
                await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
                await self._cleanup_once()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("cleanup_loop 异常: %s", e)

    async def _cleanup_once(self) -> None:
        async with self._lock:
            now = time.time()
            to_remove = []
            for tid, task in self._tasks.items():
                if task.state != "running" and (now - task.updated_at) > MEMORY_TTL_SECONDS:
                    to_remove.append(tid)
                elif task.state == "running" and (now - task.updated_at) > RUNNING_STALE_SECONDS:
                    # 卡死回收：长时间没有事件的任务不应永远 running
                    task.state = "failed"
                    task.error = "任务心跳超时（超过 45 分钟无事件，已自动标记失败）"
                    task.updated_at = now
                    try:
                        self._write_json(task)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("卡死任务落盘失败 task_id=%s err=%s", tid, e)
            for tid in to_remove:
                self._tasks.pop(tid, None)
            if to_remove:
                logger.info("清理内存任务 %d 个", len(to_remove))

    # ---------- CRUD ----------
    def create_task(self, user_id: int, url: str, hint: str, mode: str) -> AgentTask:
        task_id = uuid.uuid4().hex
        now = time.time()
        task = AgentTask(
            task_id=task_id,
            user_id=user_id,
            url=url,
            hint=hint,
            mode=mode,
            state="planning",
            created_at=now,
            updated_at=now,
        )
        task.intervene_queue = asyncio.Queue()
        try:
            from app.agent.tree import initial_tree

            task.tree = initial_tree(url, hint)
        except Exception:  # noqa: BLE001
            task.tree = {}
        self._tasks[task_id] = task
        self._write_json(task)
        logger.info("创建任务 task_id=%s user_id=%s url=%s", task_id, user_id, url)
        return task

    def get(self, task_id: str) -> Optional[AgentTask]:
        return self._tasks.get(task_id)

    def list_by_user(self, user_id: int) -> list[AgentTask]:
        return [t for t in self._tasks.values() if t.user_id == user_id]

    # ---------- 事件更新 ----------
    def append_event(self, task_id: str, event: dict) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        event = dict(event)
        event.setdefault('timestamp', time.time())
        event = _shrink_event(event)
        task.events.append(event)
        task.updated_at = time.time()
        if event.get("type") == "tree" and isinstance(event.get("tree"), dict):
            task.tree = event["tree"]
        if len(task.events) > MAX_EVENTS:
            dropped = len(task.events) - MAX_EVENTS
            task.events = task.events[-MAX_EVENTS:]
            task.events_flushed = max(0, task.events_flushed - dropped)

        # M9: 从 tool_result.label 收集剧本步骤
        if event.get("type") == "tool_result":
            _r = event.get("result") or {}
            if isinstance(_r, dict):
                _lbl = _r.get("label") or ""
                if isinstance(_lbl, str) and _lbl.startswith("playbook:"):
                    _parts = _lbl.split(":")
                    if len(_parts) >= 4:
                        _step_status = "completed"
                        if _r.get("error"):
                            _step_status = "failed"
                        elif _r.get("status") and int(_r.get("status")) >= 400:
                            _step_status = "failed"
                        task.playbook.append({
                            "scenario": _parts[1],
                            "step": _parts[2],
                            "action": ":".join(_parts[3:]),
                            "exchangeId": _r.get("exchange_id"),
                            "status": _r.get("status"),
                            "stepStatus": _step_status,
                            "error": _r.get("error"),
                            "timestamp": event.get("timestamp"),
                        })
                        # 更新 cursor
                        try:
                            _n = int(_parts[2].replace("step", ""))
                            if _n >= task.playbook_cursor:
                                task.playbook_cursor = _n + 1
                        except ValueError:
                            pass

        # M8.5: 从 verify:<hypothesis_id> label 回填 evidence_ids
        if event.get("type") == "tool_result":
            _r = event.get("result") or {}
            _lbl = _r.get("label") or ""
            if isinstance(_lbl, str) and _lbl.startswith("verify:"):
                _hyp_id = _lbl[len("verify:"):].strip()
                _eid = _r.get("exchange_id")
                if _hyp_id and _eid:
                    for _h in task.hypotheses:
                        if _h.get("hypothesis_id") == _hyp_id:
                            if _eid not in _h.setdefault("evidence_ids", []):
                                _h["evidence_ids"].append(_eid)
                            if _h.get("status") in (None, "pending"):
                                _h["status"] = "verifying"
                            break

        # M8: 从 tool_result 中收集假设
        if event.get("type") == "tool_result":
            r = event.get("result") or {}
            if isinstance(r, dict) and r.get("hypothesis_id"):
                task.hypotheses.append({
                    "hypothesis_id": r["hypothesis_id"],
                    "tool": event.get("name"),
                    "dimension": r.get("dimension") or event.get("name"),
                    "content": (r.get("explanation") or r.get("risk_type")
                                or r.get("algorithm") or r.get("risk_level") or "")[:500],
                    "confidence": r.get("confidence") or 0.0,
                    "verification_suggestion": r.get("verification_suggestion"),
                    "tool_hint": r.get("tool_hint"),
                    "status": r.get("status", "pending"),
                    "evidence_ids": r.get("evidence_ids", []),
                })
        if len(task.playbook) > MAX_PLAYBOOK_STEPS:
            task.playbook = task.playbook[-MAX_PLAYBOOK_STEPS:]
            task.playbook_cursor = min(task.playbook_cursor, len(task.playbook))
        if len(task.hypotheses) > MAX_HYPOTHESES:
            task.hypotheses = task.hypotheses[-MAX_HYPOTHESES:]
        # 每 N 个事件增量落盘
        if len(task.events) - task.events_flushed >= FLUSH_EVERY_N_EVENTS:
            self._write_json(task)
            task.events_flushed = len(task.events)

    def mark_running(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        task.state = "running"
        task.updated_at = time.time()
        self._write_json(task)

    def mark_done(self, task_id: str, report: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        task.state = "done"
        try:
            from app.agent.report import augment_report

            task.report = augment_report(report, task)
        except Exception:  # noqa: BLE001
            task.report = report
        import uuid as _uuid

        task.report_id = task.report_id or _uuid.uuid4().hex
        task.report_kind = "final"
        task.updated_at = time.time()
        self._write_json(task)
        try:
            from app.agent.learning import save_lesson

            save_lesson(task)
        except Exception:  # noqa: BLE001
            pass
        logger.info("任务完成 task_id=%s report_len=%d", task_id, len(report or ""))

    def mark_finalizing(self, task_id: str, reason: str = "") -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        if task.state in ("done", "stopped", "failed"):
            return
        task.state = "finalizing"
        task.finalize_reason = reason or task.finalize_reason
        task.updated_at = time.time()
        self._write_json(task)

    def mark_failed(self, task_id: str, error: str, report: str | None = None) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        task.state = "failed"
        task.error = error
        task.finalize_reason = error
        if report:
            try:
                from app.agent.report import augment_report

                task.report = augment_report(report, task)
            except Exception:  # noqa: BLE001
                task.report = report
            import uuid as _uuid

            task.report_id = task.report_id or _uuid.uuid4().hex
            task.report_kind = "incomplete"
        task.updated_at = time.time()
        self._write_json(task)
        try:
            from app.agent.learning import save_lesson

            save_lesson(task)
        except Exception:  # noqa: BLE001
            pass
        logger.warning("任务失败 task_id=%s error=%s", task_id, error)

    def mark_stopped(self, task_id: str, reason: str = "用户主动停止",
                     report: str | None = None) -> None:
        """用户主动停止：任何非终态都应能进入 stopped，并保留报告。"""
        task = self._tasks.get(task_id)
        if task is None:
            return
        if task.state in ("done", "failed"):
            return
        task.state = "stopped"
        task.error = reason
        task.finalize_reason = reason
        if report:
            try:
                from app.agent.report import augment_report

                task.report = augment_report(report, task)
            except Exception:  # noqa: BLE001
                task.report = report
            import uuid as _uuid

            task.report_id = task.report_id or _uuid.uuid4().hex
            task.report_kind = "incomplete"
        task.updated_at = time.time()
        self._write_json(task)
        try:
            from app.agent.learning import save_lesson

            save_lesson(task)
        except Exception:  # noqa: BLE001
            pass
        logger.info("任务已停止 task_id=%s report=%s", task_id, bool(task.report))

    def set_tree(self, task_id: str, tree: dict) -> None:
        task = self._tasks.get(task_id)
        if task is None or not isinstance(tree, dict):
            return
        task.tree = tree
        task.updated_at = time.time()

    def get_tree(self, task_id: str) -> dict:
        task = self._tasks.get(task_id)
        return (task.tree if task else {}) or {}

    def set_stop_requested(self, task_id: str, reason: str = "") -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        task.stop_requested = True
        task.finalize_reason = reason or task.finalize_reason
        task.updated_at = time.time()

    def cancel_task(self, task_id: str) -> bool:
        """取消正在运行的任务（调 asyncio.Task.cancel）"""
        task = self._tasks.get(task_id)
        if task is None or task.asyncio_task is None:
            return False
        if task.asyncio_task.done():
            return False
        try:
            task.asyncio_task.cancel()
            logger.info("已发送取消信号 task_id=%s", task_id)
            return True
        except Exception as e:
            logger.warning("取消任务失败 task_id=%s err=%s", task_id, e)
            return False

    # ---------- 删除 ----------
    def delete(self, task_id: str) -> bool:
        # S8-04 接线：删除前先归档（导出 zip + 写索引行），失败**不阻断**删除。
        # 为什么放在最前面：任务 JSON 还在磁盘上、内存任务还没弹出，此刻拿到的
        # 是「最完整的一份」（含尚未落盘的最新事件）；一旦 pop / 删文件之后再归档，
        # 就只能从残留文件里捞数据了。fail-open 由 auto_archive_task 自己保证，
        # 这里再包一层 try 是为了连「import 都失败」也不能让删除挂掉。
        _archived_task = self._tasks.get(task_id)
        if _archived_task is not None:
            try:
                from app.archive.archive_service import auto_archive_task

                auto_archive_task(
                    _archived_task.to_dict(),
                    tasks_dir=self.data_dir,
                    label=f"auto:delete:{task_id[:8]}",
                )
            except Exception as _exc:  # noqa: BLE001 - 归档失败不阻断删除
                logger.warning("删除前归档失败（继续删除）task_id=%s err=%s",
                               task_id, _exc)
        task = self._tasks.pop(task_id, None)
        if task is None:
            return False
        # 删除必须同时取消后台任务，否则会继续消耗用户 BYOK 额度且无法再停止
        try:
            if task.asyncio_task is not None and not task.asyncio_task.done():
                task.asyncio_task.cancel()
        except Exception as e:  # noqa: BLE001
            logger.warning("删除任务时取消失败 task_id=%s err=%s", task_id, e)
        try:
            path = self.data_dir / f"{task_id}.json"
            if path.exists():
                path.unlink()
        except Exception as e:
            logger.warning("删除 JSON 失败 task_id=%s err=%s", task_id, e)
        logger.info("删除任务 task_id=%s", task_id)
        return True

    # ---------- 干预 ----------
    def push_intervention(self, task_id: str, message: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task.intervene_queue is None:
            return False
        try:
            task.intervene_queue.put_nowait(message)
            return True
        except Exception:
            return False

    # ---------- M5 暂停/恢复 ----------
    def mark_paused(self, task_id: str, reason: str, payload: dict,
                    hint: str, timeout_sec: int) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        now = time.time()
        task.paused_at = now
        task.pause_reason = reason
        task.pause_payload = payload or {}
        task.resume_hint = hint or ""
        task.timeout_at = now + int(timeout_sec)
        task.resume_event = asyncio.Event()
        task.resume_data = None
        task.state = "paused"
        task.updated_at = now
        self._write_json(task)
        logger.info("任务暂停 task_id=%s reason=%s timeout=%ss", task_id, reason, timeout_sec)
        return True

    def mark_resumed(self, task_id: str, resume_data: dict) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        task.resume_data = resume_data or {}
        task.paused_at = None
        task.pause_reason = None
        task.pause_payload = None
        task.resume_hint = None
        task.timeout_at = None
        if task.state == "paused":
            task.state = "running"
        task.updated_at = time.time()
        if task.resume_event is not None:
            task.resume_event.set()
        self._write_json(task)
        logger.info("任务恢复 task_id=%s data_keys=%s", task_id, list((resume_data or {}).keys()))
        return True

    async def wait_resume(self, task_id: str, timeout_sec: int) -> Optional[dict]:
        task = self._tasks.get(task_id)
        if task is None or task.resume_event is None:
            return None
        try:
            await asyncio.wait_for(task.resume_event.wait(), timeout=timeout_sec)
            return task.resume_data
        except asyncio.TimeoutError:
            logger.warning("任务暂停超时 task_id=%s", task_id)
            return None

    def pause_info(self, task_id: str) -> Optional[dict]:
        task = self._tasks.get(task_id)
        if task is None or task.paused_at is None:
            return None
        return {
            "pausedAt": task.paused_at,
            "pauseReason": task.pause_reason,
            "pausePayload": task.pause_payload or {},
            "resumeHint": task.resume_hint or "",
            "timeoutAt": task.timeout_at,
        }

    # ---------- M9.7 档位B：断点恢复 ----------
    def restart_task(self, task_id: str) -> bool:
        """标记任务进入恢复模式，计算 cursor。"""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if not task.playbook:
            return False
        # 找出最后一个 completed 的 step 序号
        last_done = 0
        for s in task.playbook:
            if s.get("stepStatus") == "completed":
                try:
                    n = int(str(s.get("step", "")).replace("step", ""))
                    last_done = max(last_done, n)
                except ValueError:
                    pass
        task.playbook_cursor = last_done + 1
        task.resume_mode = True
        task.state = "running"
        task.report = None
        task.error = None
        task.updated_at = time.time()
        self._write_json(task)
        logger.info("任务进入恢复模式 task_id=%s cursor=%s", task_id, task.playbook_cursor)
        return True

    def get_resume_context(self, task_id: str) -> dict | None:
        """返回恢复上下文，供 run_agent 初始化。"""
        task = self._tasks.get(task_id)
        if task is None or not task.resume_mode:
            return None
        completed = [s for s in task.playbook if s.get("stepStatus") == "completed"]
        return {
            "resume_mode": True,
            "cursor": task.playbook_cursor,
            "completed": completed,
            "total": len(task.playbook),
        }

    # ---------- 落盘 ----------
    def _write_json(self, task: AgentTask) -> None:
        try:
            path = self.data_dir / f"{task.task_id}.json"
            path.write_text(
                json.dumps(task.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning("落盘失败 task_id=%s err=%s", task.task_id, e)

    async def flush_all(self) -> None:
        """关停时把所有内存任务落盘"""
        for task in self._tasks.values():
            self._write_json(task)
        logger.info("flush_all: 落盘 %d 个任务", len(self._tasks))


# =====================================================
# 单例
# =====================================================

_registry: Optional[TaskRegistry] = None


async def init_registry(data_dir: str) -> TaskRegistry:
    global _registry
    _registry = TaskRegistry(data_dir)
    await _registry.load_from_disk()
    return _registry


def get_registry() -> TaskRegistry:
    if _registry is None:
        raise RuntimeError("TaskRegistry 未初始化")
    return _registry
