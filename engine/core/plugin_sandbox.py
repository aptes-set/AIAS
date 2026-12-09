"""
Sentinel-X 插件轻量进程沙箱。

每个插件在独立子进程中执行，配合资源阈值、执行超时与异常熔断策略：
    - 单插件死循环/发包过载/逻辑异常 -> 父进程超时 kill 子进程，仅该插件失败；
    - 子进程 OOM/CPU 超限被内核终止 -> 父进程拿到非零退出码，转为失败结果；
    - 连续熔断达到阈值后，本引擎进程内禁用该插件（熔断），避免重复浪费资源。

Windows 兼容：使用 asyncio.subprocess（Proactor/Selector 均可运行），
资源阈值由 plugin_worker 在 POSIX 下通过 resource 模块自限。
"""

import asyncio
import json
import os
import sys
import time
from typing import Any, Dict, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# 单插件连续失败达到该次数后熔断（本引擎进程生命周期内不再执行）
CIRCUIT_BREAK_THRESHOLD = 3
# 熔断冷却时间（秒）：超过后允许重试一次以观察插件是否恢复
CIRCUIT_BREAK_COOLDOWN = 1800
# Windows 内存监控采样间隔（秒）
MEMORY_MONITOR_INTERVAL = 1.0


class PluginSandbox:
    """插件沙箱运行器"""

    def __init__(
        self,
        plugin_package: str = "plugins",
        default_timeout: float = 600.0,
        memory_limit_mb: int = 512,
        cpu_seconds: int = 900,
        thread_stack_kb: int = 1024,
        executor_workers: int = 8,
        malloc_arena_max: int = 2,
    ):
        self.plugin_package = plugin_package
        self.default_timeout = default_timeout
        self.memory_limit_mb = memory_limit_mb
        self.cpu_seconds = cpu_seconds
        # 线程预算：RLIMIT_AS 按虚拟地址空间计费，线程栈 + glibc arena 都算在内，
        # 不收敛会导致子进程内 "can't start new thread"（详见 plugin_worker.py）
        self.thread_stack_kb = thread_stack_kb
        self.executor_workers = executor_workers
        self.malloc_arena_max = malloc_arena_max
        # 插件名 -> {"fail_count": int, "tripped_at": float|None}
        self._breaker: Dict[str, Dict[str, Any]] = {}

    # ---------- 熔断 ----------

    def _breaker_state(self, plugin_name: str) -> Dict[str, Any]:
        return self._breaker.setdefault(plugin_name, {"fail_count": 0, "tripped_at": None})

    def is_tripped(self, plugin_name: str) -> bool:
        state = self._breaker_state(plugin_name)
        tripped_at = state.get("tripped_at")
        if tripped_at is None:
            return False
        if time.time() - tripped_at > CIRCUIT_BREAK_COOLDOWN:
            # 冷却期结束，半开一次允许重试
            state.update({"fail_count": CIRCUIT_BREAK_THRESHOLD - 1, "tripped_at": None})
            logger.info(f"插件 {plugin_name} 熔断冷却期结束，允许半开重试")
            return False
        return True

    def _record_success(self, plugin_name: str) -> None:
        self._breaker_state(plugin_name).update({"fail_count": 0, "tripped_at": None})

    def _record_failure(self, plugin_name: str) -> None:
        state = self._breaker_state(plugin_name)
        state["fail_count"] += 1
        if state["fail_count"] >= CIRCUIT_BREAK_THRESHOLD and state.get("tripped_at") is None:
            state["tripped_at"] = time.time()
            logger.warning(f"插件 {plugin_name} 连续失败 {state['fail_count']} 次，触发熔断 "
                           f"({CIRCUIT_BREAK_COOLDOWN}s 后半开重试)")

    # ---------- 沙箱执行 ----------

    async def run(
        self,
        plugin_name: str,
        target: str,
        options: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        在独立子进程中执行插件并返回结果字典。
        失败时返回 {"sandbox_error": "...", "plugin": plugin_name} 结构，不抛异常，
        由调用方决定如何降级。
        """
        if self.is_tripped(plugin_name):
            return {"sandbox_error": f"插件 {plugin_name} 已熔断，跳过执行", "plugin": plugin_name}

        timeout = timeout or self.default_timeout
        # 剥离引擎内部键（回调/事件等不可 JSON 序列化），仅传递业务参数给子进程
        safe_options = {k: v for k, v in (options or {}).items() if not k.startswith("_")}
        payload = json.dumps({"target": target, "options": safe_options}, ensure_ascii=False, default=str)

        cmd = [
            sys.executable, "-m", "core.plugin_worker",
            "--plugin", plugin_name,
            "--plugin-package", self.plugin_package,
            "--memory-limit-mb", str(self.memory_limit_mb),
            "--cpu-seconds", str(self.cpu_seconds),
            "--thread-stack-kb", str(self.thread_stack_kb),
            "--executor-workers", str(self.executor_workers),
        ]

        # glibc 默认按 8*CPU 预留 malloc arena（每个 64MB 虚拟地址），在 worker 的
        # 512MB RLIMIT_AS 下会挤占线程栈余额；环境变量必须在 exec 前注入。
        # 非 glibc 平台会忽略该变量。
        child_env = os.environ.copy()
        if self.malloc_arena_max and self.malloc_arena_max > 0:
            child_env["MALLOC_ARENA_MAX"] = str(self.malloc_arena_max)
        child_env.setdefault("PYTHONUNBUFFERED", "1")

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._engine_root(),
                env=child_env,
            )
        except Exception as e:
            self._record_failure(plugin_name)
            logger.error(f"插件沙箱启动子进程失败: {plugin_name} - {e}")
            return {"sandbox_error": f"沙箱子进程启动失败: {e}", "plugin": plugin_name}

        # 内存监控：Windows 无 RLIMIT_AS（worker 内自限不生效），
        # 由父进程通过 psutil 轮询子进程 RSS，超阈值立即 kill，防止失控插件拖垮引擎
        memory_task: Optional[asyncio.Task] = None
        if HAS_PSUTIL and self.memory_limit_mb > 0:
            memory_task = asyncio.create_task(self._monitor_memory(proc, plugin_name))

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(input=payload.encode("utf-8")), timeout=timeout)
        except asyncio.TimeoutError:
            await self._kill_process(proc)
            self._record_failure(plugin_name)
            logger.warning(f"插件 {plugin_name} 执行超时({timeout}s)，沙箱已终止子进程")
            return {"sandbox_error": f"插件执行超时({timeout}s)，已被沙箱终止", "plugin": plugin_name}
        except asyncio.CancelledError:
            # 外部取消（任务停止/引擎关停）：终止子进程后传播取消
            await self._kill_process(proc)
            raise
        finally:
            if memory_task and not memory_task.done():
                memory_task.cancel()
                try:
                    await memory_task
                except (asyncio.CancelledError, Exception):
                    pass

        # 内存监控任务正常返回 True 表示因超限主动终止了子进程
        if memory_task is not None and memory_task.done() \
                and not memory_task.cancelled() and memory_task.result():
            self._record_failure(plugin_name)
            return {
                "sandbox_error": f"插件内存超过阈值({self.memory_limit_mb}MB)，已被沙箱终止",
                "plugin": plugin_name,
            }

        output = (stdout or b"").decode("utf-8", errors="ignore")
        err = (stderr or b"").decode("utf-8", errors="ignore")

        result = self._parse_result(output, err, proc.returncode, plugin_name)
        if result is None:
            self._record_failure(plugin_name)
            return {
                "sandbox_error": f"插件子进程异常退出(code={proc.returncode}): "
                                 f"{(err.strip() or output.strip())[-500:]}",
                "plugin": plugin_name,
            }

        self._record_success(plugin_name)
        return result

    @staticmethod
    def _parse_result(output: str, err: str, returncode: int, plugin_name: str) -> Optional[Dict[str, Any]]:
        """从 worker 输出中解析最后一条 JSON 行（容忍插件自身的日志输出）"""
        for line in reversed(output.strip().splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(parsed, dict) or "success" not in parsed:
                continue
            if parsed.get("success"):
                data = parsed.get("data")
                if isinstance(data, dict):
                    return data
                return {"result": data}
            # worker 正常退出但插件失败：返回失败详情
            return {"sandbox_error": parsed.get("error", "插件执行失败"), "plugin": plugin_name}
        return None

    async def _monitor_memory(self, proc: asyncio.subprocess.Process, plugin_name: str) -> bool:
        """
        轮询子进程 RSS，超过阈值时 kill 子进程并返回 True；
        进程自然退出（psutil.NoSuchProcess）返回 False。
        """
        try:
            p = psutil.Process(proc.pid)
        except psutil.Error:
            return False
        while True:
            try:
                rss_mb = p.memory_info().rss / 1024 / 1024
                if rss_mb > self.memory_limit_mb:
                    logger.warning(f"插件 {plugin_name} 子进程内存 {rss_mb:.0f}MB 超过阈值 "
                                   f"{self.memory_limit_mb}MB，沙箱终止子进程")
                    await self._kill_process(proc)
                    return True
            except psutil.Error:
                # 进程已退出
                return False
            await asyncio.sleep(MEMORY_MONITOR_INTERVAL)

    @staticmethod
    async def _kill_process(proc: asyncio.subprocess.Process) -> None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        except Exception as e:
            logger.debug(f"终止沙箱子进程失败: {e}")
        try:
            await proc.wait()
        except Exception:
            pass

    @staticmethod
    def _engine_root() -> str:
        """保证子进程以引擎根目录为工作目录，能正确导入 core/plugins 包"""
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
