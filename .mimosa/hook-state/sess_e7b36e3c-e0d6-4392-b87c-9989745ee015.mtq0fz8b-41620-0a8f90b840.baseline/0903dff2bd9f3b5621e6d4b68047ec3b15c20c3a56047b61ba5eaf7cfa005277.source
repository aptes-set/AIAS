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
    - RLIMIT_AS：限制子进程可用虚拟内存
    - RLIMIT_CPU：限制 CPU 时间，超限由内核 SIGXCPU 终止
    - 执行超时由父进程控制（asyncio.wait_for + kill）
"""

import argparse
import json
import sys


def _apply_resource_limits(memory_limit_mb: int, cpu_seconds: int) -> None:
    """POSIX 下应用资源阈值；任何失败都不阻断插件执行"""
    try:
        import resource
        memory_bytes = memory_limit_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    except Exception:
        # Windows 无 resource 模块或权限不足：由父进程超时/内存监控兜底
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Sentinel-X 插件沙箱 Worker")
    parser.add_argument("--plugin", required=True, help="插件名称（plugin_name）")
    parser.add_argument("--plugin-package", default="plugins", help="插件包名")
    parser.add_argument("--memory-limit-mb", type=int, default=512, help="内存阈值(MB)")
    parser.add_argument("--cpu-seconds", type=int, default=600, help="CPU 时间阈值(秒)")
    args = parser.parse_args()

    _apply_resource_limits(args.memory_limit_mb, args.cpu_seconds)

    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as e:
        print(json.dumps({"success": False, "error": f"任务参数不是合法 JSON: {e}"}))
        return 2

    target = payload.get("target", "")
    options = payload.get("options") or {}

    try:
        from core.plugin_manager import PluginManager

        pm = PluginManager(plugin_package=args.plugin_package)
        pm.load_plugins()
        plugin = pm.get_plugin(args.plugin)
        if plugin is None:
            print(json.dumps({"success": False, "error": f"插件不存在: {args.plugin}"}))
            return 2

        result = plugin.run(target, options)
        import inspect
        if inspect.isawaitable(result):
            import asyncio
            result = asyncio.run(result)

        print(json.dumps({"success": True, "data": result}, ensure_ascii=False, default=str))
        return 0
    except Exception as e:
        print(json.dumps({"success": False, "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
