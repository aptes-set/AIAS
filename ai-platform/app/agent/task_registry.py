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
FLUSH_EVERY_N_EVENTS = 10       # 每 10 个新事件落盘一次
CLEANUP_INTERVAL_SECONDS = 300  # 清理协程每 5 分钟跑一次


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
    state: str                       # "running" | "done" | "failed"
    created_at: float
    updated_at: float
    events: list = field(default_factory=list)
    report: Optional[str] = None
    error: Optional[str] = None
    events_flushed: int = 0

    # M5 暂停/恢复
    paused_at: Optional[float] = None
    pause_reason: Optional[str] = None      # captcha | high_risk | extra_account
    pause_payload: Optional[dict] = None
    resume_hint: Optional[str] = None
    timeout_at: Optional[float] = None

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
            report=d.get("report"),
            error=d.get("error"),
            events_flushed=d.get("events_flushed", 0),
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
            state="running",
            created_at=now,
            updated_at=now,
        )
        task.intervene_queue = asyncio.Queue()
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
        task.events.append(event)
        task.updated_at = time.time()
        # 每 N 个事件增量落盘
        if len(task.events) - task.events_flushed >= FLUSH_EVERY_N_EVENTS:
            self._write_json(task)
            task.events_flushed = len(task.events)

    def mark_done(self, task_id: str, report: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        task.state = "done"
        task.report = report
        task.updated_at = time.time()
        self._write_json(task)
        logger.info("任务完成 task_id=%s report_len=%d", task_id, len(report or ""))

    def mark_failed(self, task_id: str, error: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        task.state = "failed"
        task.error = error
        task.updated_at = time.time()
        self._write_json(task)
        logger.warning("任务失败 task_id=%s error=%s", task_id, error)

    def mark_stopped(self, task_id: str, reason: str = "用户主动停止") -> None:
        """用户主动停止：状态改为 stopped"""
        task = self._tasks.get(task_id)
        if task is None:
            return
        if task.state == "running":
            task.state = "stopped"
            task.error = reason
            task.updated_at = time.time()
            self._write_json(task)
            logger.info("任务已停止 task_id=%s", task_id)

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
        task = self._tasks.pop(task_id, None)
        if task is None:
            return False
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
