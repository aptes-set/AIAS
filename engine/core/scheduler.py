import asyncio
import json
import logging
import time
from typing import Dict, Any, Optional, Set

from config import Config
from core.auto_scan_engine import AutoScanEngine
from core.plugin_sandbox import PluginSandbox
from utils.async_utils import gather_clean
from utils.logger import get_logger

logger = get_logger(__name__)


class Scheduler:
    def __init__(self, config: Config, plugin_manager, mq_client, db_manager, load_control=None):
        """
        :param config: 配置对象
        :param plugin_manager: 插件管理器，用于按 scanType 分发单类型扫描任务
        :param mq_client: 消息队列客户端
        :param db_manager: 数据库管理器（本类中未使用，保留以匹配调用签名）
        :param load_control: 负载控制状态（接收 Java 下发的限速指令），可为 None
        """
        self.config = config
        self.plugin_manager = plugin_manager
        self.mq_client = mq_client
        self.db_manager = db_manager
        self.load_control = load_control
        self.engine = AutoScanEngine(config)
        self.running_tasks: Dict[str, asyncio.Task] = {}
        # 单任务超时（秒），0 = 不限制。网络慢/目标响应慢不应导致任务被误杀，
        # 任务的结束由用户停止指令、引擎关停或（可选的）TASK_TIMEOUT 兜底决定。
        self.task_timeout = float(getattr(config, 'task_timeout', 0) or 0)
        self._shutdown_done = False  # shutdown 幂等标记
        # fire-and-forget 的 handle_task 外壳任务，持有引用防止被 GC
        self._handler_tasks: Set[asyncio.Task] = set()
        # 插件进程沙箱：单插件异常/死循环被隔离在子进程内
        self.sandbox = PluginSandbox(
            plugin_package=config.plugin_dir,
            default_timeout=float(getattr(config, 'sandbox_plugin_timeout', 600)),
            memory_limit_mb=int(getattr(config, 'sandbox_memory_limit_mb', 512)),
            cpu_seconds=int(getattr(config, 'sandbox_cpu_seconds', 900)),
            thread_stack_kb=int(getattr(config, 'sandbox_thread_stack_kb', 1024)),
            executor_workers=int(getattr(config, 'sandbox_executor_workers', 8)),
            malloc_arena_max=int(getattr(config, 'sandbox_malloc_arena_max', 2)),
        )

    async def handle_message(self, message: Dict[str, Any]):
        """
        处理从 MQ 消息队列接收到的消息（由 mq_client.start_consuming 调用）。
        消息格式示例：{'type': 'scan', 'taskId': '123', 'target': 'example.com', 'options': {...}}
        停止指令：{'type': 'stop', 'taskId': '123'}
        """
        try:
            task_type = message.get('type')
            task_id = message.get('taskId') or message.get('task_id')
            if not task_id:
                logger.error(f"消息缺少 taskId: {message}")
                return

            if task_type == 'stop':
                await self._handle_stop(str(task_id))
                return

            # 负载感知（消费端）：达到限速上限时排队等待空闲槽位，
            # 避免引擎过载；等待有上限，不会永久阻塞消息循环。
            await self._wait_for_slot(str(task_id))

            # 扫描任务必须 fire-and-forget：handle_task 会等待扫描结束，
            # 若在此处同步 await，消息循环被占住，且 prefetch=1 导致
            # 后续的停止指令永远无法送达——这正是"停止任务不生效"的根因。
            handler = asyncio.create_task(self.handle_task(str(task_id), message))
            self._handler_tasks.add(handler)
            handler.add_done_callback(self._handler_tasks.discard)
        except Exception as e:
            logger.error(f"处理消息时发生异常: {e}", exc_info=True)

    async def _wait_for_slot(self, task_id: str) -> None:
        """负载控制：活跃任务达到上限时等待；最多等待 60 秒后放行"""
        max_concurrent = self.config.max_workers
        delay = 0.0
        if self.load_control is not None:
            max_concurrent = self.load_control.max_concurrent_tasks
            delay = self.load_control.dispatch_delay

        waited = 0.0
        while len(self.running_tasks) >= max_concurrent and waited < 60:
            if waited == 0:
                logger.info(f"任务 {task_id} 等待空闲槽位（活跃 {len(self.running_tasks)}/{max_concurrent}）")
            await asyncio.sleep(1)
            waited += 1
            # 等待期间跟随最新限速指令
            if self.load_control is not None:
                max_concurrent = self.load_control.max_concurrent_tasks
        if delay > 0:
            # 按下发速率平滑消费，避免瞬时并发峰值
            await asyncio.sleep(min(delay, 10.0))

    async def handle_task(self, task_id: str, message: Dict[str, Any]):
        """处理单个扫描任务（异步执行，不阻塞消息循环）"""
        target = message.get('target')
        scan_type = message.get('scanType') or message.get('scan_type') or ''
        if not target:
            logger.error(f"任务 {task_id} 缺少 target")
            await self._mark_task_failed(task_id, "缺少 target")
            return

        options = dict(message.get('options') or {})
        options['_task_id'] = task_id
        options['_checkpoint_callback'] = self._checkpoint_callback

        # 停止事件：收到停止/超时信号后置位，引擎停止启动新任务但不中断已启动任务
        stop_event = asyncio.Event()
        options['_stop_event'] = stop_event

        # 实时进度上报回调：引擎在关键阶段调用，进度与增量结果实时推给后端
        async def progress_cb(stage: str, progress: int, payload: Any = None):
            await self._emit_progress(task_id, stage, progress, payload)

        options['_progress_callback'] = progress_cb

        async def _run_scan():
            # 按扫描类型分发到对应插件（端口扫描只跑端口、目录扫描只跑目录……），
            # 避免所有类型都跑全量流水线导致单模块故障拖垮全部任务；
            # 无匹配插件或一键扫描资产时走全量自动扫描引擎。
            # 单类型插件任务走进程沙箱执行：插件崩溃/死循环仅影响自身，
            # 沙箱执行失败（如无法创建子进程）时回退进程内执行兜底。
            plugin = self.plugin_manager.get_plugin(scan_type) if scan_type else None
            if plugin is not None:
                logger.info(f"任务 {task_id} 使用插件 {scan_type} 执行")
                if getattr(self.config, 'sandbox_enabled', True):
                    sandbox_result = await self.sandbox.run(scan_type, target, options)
                    if "sandbox_error" not in sandbox_result:
                        return sandbox_result
                    logger.warning(f"任务 {task_id} 沙箱执行失败，回退进程内执行: "
                                   f"{sandbox_result['sandbox_error']}")
                return await plugin.run(target, options)
            return await self.engine.scan(target, options)

        scan_task = asyncio.create_task(_run_scan())
        self.running_tasks[task_id] = scan_task
        logger.info(f"开始处理任务 {task_id}, 类型: {scan_type or 'auto'}, 目标: {target}")

        try:
            if self.task_timeout > 0:
                done, _ = await asyncio.wait({scan_task}, timeout=self.task_timeout)
                if scan_task not in done:
                    # 超过兜底时限：优雅停止（不再启动新任务），等待自然结束后返回部分结果，
                    # 不取消任务，保证已扫到的内容全部回传
                    logger.warning(f"任务 {task_id} 超过兜底时限 {self.task_timeout}s，优雅停止并等待部分结果")
                    stop_event.set()
                    result = await scan_task
                    result['completed'] = False  # 标记未完整执行，供前端展示
                    await self._mark_task_completed(task_id, result, success=False)
                    return
            result = await scan_task
            logger.info(f"任务 {task_id} 完成")
            await self._mark_task_completed(task_id, result)
        except asyncio.CancelledError:
            # 任务被停止指令/shutdown 取消：结果上报由 _handle_stop/shutdown 负责
            logger.warning(f"任务 {task_id} 被取消")
            raise
        except Exception as e:
            logger.error(f"任务 {task_id} 执行异常: {e}")
            await self._mark_task_failed(task_id, str(e))
        finally:
            self.running_tasks.pop(task_id, None)

    async def _handle_stop(self, task_id: str):
        """处理停止任务命令：取消扫描任务并回报 STOPPED 状态"""
        task = self.running_tasks.get(task_id)
        if task and not task.done():
            logger.info(f"收到停止命令，取消任务 {task_id}")
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.warning(f"任务 {task_id} 取消时异常: {e}")
        else:
            logger.info(f"任务 {task_id} 不存在或已完成，仅回报状态")
        await self._publish_status(task_id, "STOPPED", "任务被手动停止")

    async def shutdown(self):
        """优雅关闭调度器：取消所有运行中的任务并等待其结束；幂等，可重复调用"""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        logger.info("正在关闭调度器...")

        tasks = [t for t in self.running_tasks.values() if not t.done()]
        self.running_tasks.clear()

        if tasks:
            # 先统一发出取消信号，再一次性等待所有任务结束。
            # 取消信号会传播到 AutoScanEngine.scan / PortScanEngine 内部，
            # 由其取消并等待各自的子任务（端口扫描、多进程收尾等）后再退出。
            # gather_clean 保证即使 shutdown 自身被取消，也会先等待子任务结束后再传播
            for t in tasks:
                t.cancel()
            results = await gather_clean(*tasks, return_exceptions=True)
            for r in results:
                if isinstance(r, asyncio.CancelledError):
                    continue
                if isinstance(r, Exception):
                    logger.error(f"关闭调度器时任务异常结束: {r}")

        # 取消 handle_task 外壳任务（它们在等待已取消的扫描任务，很快结束）
        handlers = [t for t in self._handler_tasks if not t.done()]
        for t in handlers:
            t.cancel()
        if handlers:
            await gather_clean(*handlers, return_exceptions=True)

        # 关闭引擎内部持有的 Redis 客户端（断点续扫），
        # 避免事件循环关闭时遗留未释放连接导致 "Event loop is closed"
        redis_client = getattr(self.engine, "redis_client", None)
        if redis_client is not None:
            try:
                await redis_client.aclose()
            except Exception as e:
                logger.warning(f"关闭引擎 Redis 客户端失败: {e}")

        logger.info("调度器已关闭")

    async def _checkpoint_callback(self, task_id: str, stage: str, data: Any):
        """外部检查点回调，可扩展"""
        pass

    async def _emit_progress(self, task_id: str, stage: str, progress: int, payload: Any = None):
        """实时上报任务进度与增量结果；失败只记日志，不影响扫描"""
        try:
            await self.mq_client.publish_progress(task_id, stage, progress, payload)
        except AttributeError:
            logger.warning("mq_client 未实现 publish_progress，跳过进度上报")
        except Exception as e:
            logger.warning(f"上报进度失败 task={task_id} stage={stage}: {e}")

    async def _mark_task_completed(self, task_id: str, result: Dict[str, Any], success: bool = True):
        """标记任务完成：完整完成 -> SUCCESS，部分完成 -> PARTIAL（结果仍然全量回传）"""
        status = "SUCCESS" if success else "PARTIAL"
        logger.info(f"任务 {task_id} 最终状态: {status}")
        try:
            await self.mq_client.publish_result(task_id, result, status)
        except Exception as e:
            logger.error(f"发布结果失败: {e}")
        # 完整成功后清理该任务的全部检查点（与任务生命周期绑定）；
        # 部分完成/停止的任务保留检查点，供断点续扫恢复
        if success:
            try:
                deleted = await self.engine.cleanup_checkpoints(str(task_id))
                if deleted:
                    logger.info(f"任务 {task_id} 已清理 {deleted} 个检查点")
            except Exception as e:
                logger.warning(f"清理任务 {task_id} 检查点失败: {e}")

    async def _mark_task_failed(self, task_id: str, error: str):
        """标记任务失败"""
        logger.error(f"任务 {task_id} 失败: {error}")
        await self._publish_status(task_id, "FAILED", error)

    async def _publish_status(self, task_id: str, status: str, error: str):
        try:
            await self.mq_client.publish_result(task_id, {"error": error}, status)
        except Exception as e:
            logger.error(f"发布任务状态 {status} 失败: {e}")
