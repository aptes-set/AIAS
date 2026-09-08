"""
异步任务生命周期工具：
- collect_as_completed: 替代裸的 `for task in asyncio.as_completed(tasks)` 循环，
  在外层协程被取消或任务异常时，取消并等待所有未完成任务后再传播异常，
  避免遗留 pending 任务（"Task was destroyed but it is pending!"）。
- gather_clean: 替代裸的 asyncio.gather，取消时先清理所有子任务。
- run_blocking_with_cleanup: 在线程池中执行阻塞函数，协程被取消时先执行
  回调（如终止子进程），再等待线程结束，避免线程拖住默认执行器关闭。
"""

import asyncio
from typing import Any, Awaitable, Callable, Iterable, List, Optional

from utils.logger import get_logger

logger = get_logger(__name__)


async def cancel_and_wait(tasks: Iterable[asyncio.Task]) -> None:
    """取消所有未完成任务并等待它们真正结束（包括取消后的清理协程）"""
    pending = [t for t in tasks if not t.done()]
    for t in pending:
        t.cancel()
    if not pending:
        return
    try:
        await asyncio.gather(*pending, return_exceptions=True)
    except asyncio.CancelledError:
        # 等待自身被再次取消时，不再传播，保证清理动作完整
        pass


async def collect_as_completed(
    tasks: List[asyncio.Task],
    on_result: Optional[Callable[[Any], None]] = None,
) -> List[Any]:
    """按完成顺序收集任务结果；被取消/异常时清理所有未完成任务后重新抛出"""
    if not tasks:
        return []
    results: List[Any] = []
    try:
        for coro in asyncio.as_completed(tasks):
            result = await coro
            if on_result is not None:
                on_result(result)
            else:
                results.append(result)
        return results
    except (asyncio.CancelledError, Exception):
        await cancel_and_wait(tasks)
        raise


async def gather_clean(
    *aws: Awaitable,
    return_exceptions: bool = True,
) -> List[Any]:
    """asyncio.gather 包装：gather 被取消时等待所有子任务完成取消后再传播"""
    tasks = [a if isinstance(a, asyncio.Task) else asyncio.ensure_future(a) for a in aws]
    if not tasks:
        return []
    try:
        return await asyncio.gather(*tasks, return_exceptions=return_exceptions)
    except BaseException:
        # 取消或任一子任务异常：取消并等待其余子任务后再传播
        await cancel_and_wait(tasks)
        raise


async def run_blocking_with_cleanup(
    fn: Callable,
    *args,
    on_cancel: Optional[Callable[[], None]] = None,
    wait_timeout: float = 30.0,
) -> Any:
    """在线程池执行阻塞函数；协程被取消时先调用 on_cancel（终止子进程等），
    再有限时等待线程退出，最后传播取消"""
    loop = asyncio.get_running_loop()
    fut = loop.run_in_executor(None, lambda: fn(*args))
    try:
        return await fut
    except asyncio.CancelledError:
        if on_cancel is not None:
            try:
                on_cancel()
            except Exception as e:
                logger.warning(f"阻塞任务取消回调执行失败: {e}")
        try:
            await asyncio.wait({fut}, timeout=wait_timeout)
        except asyncio.CancelledError:
            pass
        raise
