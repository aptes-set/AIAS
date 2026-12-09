"""
Sentinel-X 插件沙箱子进程 Worker。

以独立进程运行单个插件：主引擎通过 `python -m core.plugin_worker` 启动本模块，
插件崩溃、死循环、内存泄漏都被隔离在子进程内，不会污染主引擎。

进程协议：
    输入：命令行参数 --plugin <plugin_name>，JSON 任务经 stdin 传入
          {"target": "...", "options": {...}}
    输出：stdout 最后一个非空行必须是 JSON 结果（前面允许插件自身的日志输出）
          {"success": true, "data": {...}} 或 {"success": false, "error": "..."}

资源限制（POSIX 生效，Windows 下尽力而为跳过）：
    - RLIMIT_AS：限制子进程可用虚拟内存（地址空间）
    - RLIMIT_CPU：限制 CPU 时间，超限由内核 SIGXCPU 终止
    - 执行超时由父进程控制（asyncio.wait_for + kill）

线程预算（S0：`RuntimeError: can't start new thread` 修复）：
    RLIMIT_AS 限制的是虚拟地址空间而不是 RSS。glibc 下每个线程默认预留
    64MB malloc arena（MALLOC_ARENA_MAX 默认 8*CPU）与 8MB 线程栈，而
    `load_plugins()` 全量导入 24 个插件已占约 149MB 地址空间——512MB 上限下
    第 6 个线程就会触顶，插件内 aiohttp DNS 解析 / asyncio 子进程回收线程
    创建失败即抛 RuntimeError。因此：
      1) 只按需导入目标插件（load_plugin），基座地址空间从 ~149MB 降到 ~48MB；
      2) 显式收窄线程栈（--thread-stack-kb），默认 1MB；
      3) 父进程注入 MALLOC_ARENA_MAX 收敛 arena 预留；
      4) 默认线程池显式限流（--executor-workers），不再按 CPU 核数扩容。
    实测：512MB RLIMIT_AS 下，修复前第 6 个线程失败；修复后可稳定创建
    200+ 线程。内存隔离本身（RLIMIT_AS 硬上限 + 父进程 RSS 轮询 + 超时 kill）
    保持不变。
"""

import argparse
import asyncio
import json
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

DEFAULT_THREAD_STACK_KB = 1024
DEFAULT_EXECUTOR_WORKERS = 8
MIN_THREAD_STACK_KB = 256


def _apply_resource_limits(memory_limit_mb: int, cpu_seconds: int) -> None:
    """POSIX 下应用资源阈值；任何失败都不阻断插件执行"""
    try:
        import resource
        if memory_limit_mb and memory_limit_mb > 0:
            memory_bytes = memory_limit_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    except Exception:
        # Windows 无 resource 模块或权限不足：由父进程超时/内存监控兜底
        pass


def _apply_thread_budget(stack_kb: int) -> None:
    """收窄本进程后续创建线程的栈大小。

    RLIMIT_AS 已按地址空间计费，默认 8MB 线程栈在 512MB 上限下会显著压缩
    可用线程数；1MB 栈足以覆盖 aiohttp/requests 等库的正常调用深度。
    """
    try:
        size_kb = int(stack_kb)
    except (TypeError, ValueError):
        size_kb = DEFAULT_THREAD_STACK_KB
    if size_kb <= 0:
        return
    try:
        threading.stack_size(max(MIN_THREAD_STACK_KB, size_kb) * 1024)
    except (ValueError, RuntimeError):
        # 平台不支持自定义栈大小时保持默认，由父进程 RSS 监控兜底
        pass


def _load_plugin(plugin_package: str, plugin_name: str):
    """按需加载目标插件；不存在返回 None"""
    from core.plugin_manager import PluginManager

    pm = PluginManager(plugin_package=plugin_package)
    return pm.load_plugin(plugin_name)


def _run_awaitable(coro_factory, executor_workers: int):
    """在显式限流的默认线程池上运行插件协程。

    aiohttp 的 DNS 解析（ThreadedResolver）与 asyncio 的子进程回收
    （ThreadedChildWatcher）都走 loop 的默认 executor。默认池按
    min(32, cpu+4) 懒扩容，容器内 32 核会一次性拉起大量线程栈，
    这里按 --executor-workers 固定上限。
    """

    async def _main():
        loop = asyncio.get_running_loop()
        if executor_workers and executor_workers > 0:
            loop.set_default_executor(
                ThreadPoolExecutor(max_workers=executor_workers, thread_name_prefix="plugin-exec")
            )
        return await coro_factory()

    return asyncio.run(_main())


def main() -> int:
    parser = argparse.ArgumentParser(description="Sentinel-X 插件沙箱 Worker")
    parser.add_argument("--plugin", required=True, help="插件名称（plugin_name）")
    parser.add_argument("--plugin-package", default="plugins", help="插件包名")
    parser.add_argument("--memory-limit-mb", type=int, default=512, help="内存阈值(MB)")
    parser.add_argument("--cpu-seconds", type=int, default=600, help="CPU 时间阈值(秒)")
    parser.add_argument("--thread-stack-kb", type=int, default=DEFAULT_THREAD_STACK_KB,
                        help="线程栈大小(KB)，0 表示不干预（保持系统默认）")
    parser.add_argument("--executor-workers", type=int, default=DEFAULT_EXECUTOR_WORKERS,
                        help="默认线程池大小，0 表示保持 asyncio 默认")
    args = parser.parse_args()

    # 资源阈值与线程预算必须在导入插件、创建任何线程之前生效
    _apply_resource_limits(args.memory_limit_mb, args.cpu_seconds)
    _apply_thread_budget(args.thread_stack_kb)

    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as e:
        print(json.dumps({"success": False, "error": f"任务参数不是合法 JSON: {e}"}))
        return 2

    target = payload.get("target", "")
    options = payload.get("options") or {}

    try:
        plugin = _load_plugin(args.plugin_package, args.plugin)
        if plugin is None:
            print(json.dumps({"success": False, "error": f"插件不存在: {args.plugin}"}))
            return 2

        result = plugin.run(target, options)
        import inspect
        if inspect.isawaitable(result):
            # 协程对象延迟到限流事件循环内再创建等待关系
            result = _run_awaitable(lambda: result, args.executor_workers)

        print(json.dumps({"success": True, "data": result}, ensure_ascii=False, default=str))
        return 0
    except Exception as e:
        # 保留 traceback 到 stderr（父进程会截取末 500 字符进 sandbox_error），
        # 便于区分"插件业务失败"和"沙箱自身线程/资源不足"
        traceback.print_exc(file=sys.stderr)
        print(json.dumps({"success": False, "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
