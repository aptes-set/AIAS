import asyncio
import sys
from concurrent.futures import ThreadPoolExecutor

from config import Config
from core.db_manager import DBManager
from core.heartbeat import HeartbeatManager
from core.load_control import LoadControl
from core.mq_client import AsyncMqClient
from core.plugin_manager import PluginManager
from core.scheduler import Scheduler
from utils.async_utils import cancel_and_wait
from utils.logger import get_logger

logger = get_logger(__name__)

# Windows 下默认的 Proactor 事件循环不支持部分异步 API（如 add_reader），
# 切换为 Selector 事件循环策略，避免 aiohttp/asyncio 抛出 NotImplementedError
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def load_config() -> Config:
    return Config()


def load_plugin_manager(config: Config) -> PluginManager:
    pm = PluginManager(plugin_package=config.plugin_dir)
    pm.load_plugins()
    return pm


async def main() -> None:
    logger.info("启动 Sentinel-X Python 扫描引擎")

    config = load_config()

    # 显式限定默认线程池：asyncio.to_thread / loop.run_in_executor 全引擎共享该池。
    # 容器内 os.cpu_count()=32 会让默认 ThreadPoolExecutor 懒扩容到 32 线程（每线程
    # 8MB 栈 + glibc arena 常驻），既浪费资源也让线程预算不可控；这里按
    # ENGINE_EXECUTOR_WORKERS 固定上限。
    loop = asyncio.get_running_loop()
    loop.set_default_executor(
        ThreadPoolExecutor(
            max_workers=max(4, int(getattr(config, 'engine_executor_workers', 16))),
            thread_name_prefix="engine-exec",
        )
    )

    db_manager = DBManager(config)
    plugin_manager = load_plugin_manager(config)

    if not plugin_manager.list_plugins():
        logger.warning("未加载到任何插件，请检查 plugins 目录")

    mq_client = AsyncMqClient(config)
    if not await mq_client.connect():
        logger.error("RabbitMQ 连接失败，退出")
        sys.exit(1)

    scheduler = Scheduler(config, plugin_manager, mq_client, db_manager)

    # 启动心跳
    heartbeat = HeartbeatManager(config, scheduler)
    await heartbeat.start()

    # 启动负载控制：轮询 Java 下发的限速指令（双向闭环消费端）
    load_control = LoadControl(config)
    await load_control.start()
    scheduler.load_control = load_control

    # 退出信号 -> asyncio.Event；清理逻辑只执行一次，统一在 finally 中 await
    stop_event = asyncio.Event()

    def _on_signal(sig_name: str):
        logger.info(f"收到退出信号 {sig_name}，准备关闭")
        loop.call_soon_threadsafe(stop_event.set)

    if sys.platform == "win32":
        import signal
        # Windows 的 Selector 循环不支持 add_signal_handler；
        # SIGINT 对应 Ctrl+C，SIGBREAK 对应 Ctrl+Break
        signal.signal(signal.SIGINT, lambda *_: _on_signal("SIGINT"))
        signal.signal(signal.SIGBREAK, lambda *_: _on_signal("SIGBREAK"))
    else:
        import signal
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _on_signal, sig.name)

    stop_waiter = asyncio.create_task(stop_event.wait())
    consume_task: asyncio.Task = None

    async def _safe_step(name: str, coro) -> None:
        """清理步骤互相独立：单步失败不阻断后续清理"""
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"清理步骤 [{name}] 失败: {e}", exc_info=True)

    async def cleanup():
        # 1. 停止接收新消息，并等待消费循环退出
        await _safe_step("停止消息消费", mq_client.stop_consuming())
        if consume_task and not consume_task.done():
            done, pending = await asyncio.wait({consume_task}, timeout=5)
            if pending:
                logger.warning("消费循环未在超时内退出，强制取消")
                consume_task.cancel()
                await cancel_and_wait([consume_task])
        # 放弃等待 stop_waiter，避免遗留 pending 任务
        stop_waiter.cancel()
        await cancel_and_wait([stop_waiter])
        # 2. 停止心跳与负载控制
        await _safe_step("停止心跳", heartbeat.stop())
        await _safe_step("停止负载控制", load_control.stop())
        # 3. 取消并等待所有扫描任务及其子任务
        await _safe_step("关闭调度器", scheduler.shutdown())
        # 4. 关闭 MQ 连接
        await _safe_step("关闭 RabbitMQ", mq_client.close())
        # 5. 关闭 Redis 连接池
        if hasattr(db_manager, "close"):
            await _safe_step("关闭 Redis 连接池", db_manager.close())

    try:
        consume_task = asyncio.create_task(
            mq_client.start_consuming(scheduler.handle_message)
        )
        done, _ = await asyncio.wait(
            {consume_task, stop_waiter}, return_when=asyncio.FIRST_COMPLETED
        )
        if consume_task in done and consume_task.exception():
            exc = consume_task.exception()
            if isinstance(exc, KeyboardInterrupt):
                logger.info("收到键盘中断，退出")
            else:
                logger.error(f"消费循环异常退出: {exc}", exc_info=exc)
    except KeyboardInterrupt:
        logger.info("收到键盘中断，退出")
    finally:
        # 清理流程放入独立任务并用 shield 保护：即使主协程在清理中途被取消
        # （如 asyncio.run 收尾取消 main 任务），也保证 scheduler.shutdown()、
        # MQ/Redis/心跳的关闭完整执行，且在事件循环关闭前等待其结束
        cleanup_task = asyncio.create_task(cleanup())
        try:
            await asyncio.shield(cleanup_task)
        except asyncio.CancelledError:
            logger.warning("清理流程被中断，等待正在执行的清理步骤完成")
            try:
                await cleanup_task
            except asyncio.CancelledError:
                logger.error("清理流程最终未能完成，可能遗留未释放资源")
            else:
                logger.info("清理流程已完成")
            raise
        logger.info("所有资源已清理，程序退出")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
