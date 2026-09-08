"""
命令执行引擎升级回归测试

覆盖场景：
  1. 正常目标（无命令执行）→ 不误报
  2. 回显检测成功（Linux id 回显 uid=）→ 报告，置信度 ≥ 0.9
  3. 回显检测成功（Windows ipconfig 回显）→ 报告，置信度 ≥ 0.9
  4. 时间盲注成功（sleep 5）→ 报告，置信度 ≥ 0.85
  5. 写文件验证成功（echo pwned_<marker>）→ 报告，置信度 ≥ 0.95
  6. WAF 绕过回显（空格被过滤，使用 ${IFS}）→ 报告（可选，根据实现）

运行：python test_command_engine.py
失败退出码 1
"""

import asyncio
import sys
import time
from typing import Dict, Any

from aiohttp import web

sys.path.insert(0, ".")
from core.vuln_engine.command_engine import CommandExecutionEngine  # noqa: E402


# 正常页面
NORMAL_PAGE = "<html><body><h1>Welcome to the portal</h1><p>This is a public page with no command output.</p></body></html>"


def make_app(mode: str) -> web.Application:
    async def handler(request: web.Request) -> web.Response:
        q = dict(request.query)
        # 获取第一个参数值
        value = ""
        for v in q.values():
            if v:
                value = v
                break

        if mode == "normal":
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "echo_linux":
            # 当值包含 id 命令时返回 uid= 特征
            if "id" in value:
                return web.Response(
                    text="uid=33(www-data) gid=33(www-data) groups=33(www-data)",
                    content_type="text/plain",
                )
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "echo_windows":
            # 当值包含 ipconfig 时返回 Windows IP 配置
            if "ipconfig" in value:
                return web.Response(
                    text="Windows IP Configuration\n\nEthernet adapter Ethernet0:\n   IPv4 Address. . . . . . . . . . . : 192.168.1.100",
                    content_type="text/plain",
                )
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "sleep":
            # 当值包含 sleep 5 时延迟 5 秒
            if "sleep" in value and "5" in value:
                await asyncio.sleep(5)
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "write_file":
            # 当值包含 echo pwned_ 时回显 pwned_<marker>
            marker = ""
            if "pwned_" in value:
                # 提取 marker
                start = value.find("pwned_") + 6
                end = value.find(">", start) if ">" in value[start:] else start + 8
                marker = value[start:end]
                if marker:
                    return web.Response(text=f"pwned_{marker}", content_type="text/plain")
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        return web.Response(text=NORMAL_PAGE, content_type="text/html")

    app = web.Application()
    app.router.add_get("/", handler)
    app.router.add_get("/check", handler)
    return app


async def run_engine(port: int, query: str, options: Dict[str, Any] = None) -> dict:
    engine = CommandExecutionEngine()
    target = f"http://127.0.0.1:{port}{query}"
    return await engine.scan(target, options or {"timeout": 10})


async def main() -> int:
    failures = []
    runners = {}

    async def serve(mode: str, port: int):
        runner = web.AppRunner(make_app(mode))
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        runners[mode] = runner

    ports = {
        "normal": 18201,
        "echo_linux": 18202,
        "echo_windows": 18203,
        "sleep": 18204,
        "write_file": 18205,
    }

    try:
        # 1. 正常目标：不应报告
        await serve("normal", ports["normal"])
        res = await run_engine(ports["normal"], "/check?cmd=hello")
        if res.get("confidence", 0) != 0:
            failures.append(f"normal 场景误报: {res}")
        else:
            print(f"[PASS] normal 未报告命令执行 (detail={res.get('detail')})")

        # 2. 回显检测 Linux：应报告置信度 ≥0.9
        await serve("echo_linux", ports["echo_linux"])
        res = await run_engine(ports["echo_linux"], "/check?cmd=hello")
        if res.get("confidence", 0) >= 0.9 and res.get("evidence", {}).get("type") == "echo":
            print(f"[PASS] echo_linux 检出命令执行回显 (confidence={res['confidence']})")
        else:
            failures.append(f"echo_linux 场景漏报或置信度不足: {res}")

        # 3. 回显检测 Windows：应报告置信度 ≥0.9
        await serve("echo_windows", ports["echo_windows"])
        res = await run_engine(ports["echo_windows"], "/check?cmd=hello")
        if res.get("confidence", 0) >= 0.9 and res.get("evidence", {}).get("type") == "echo":
            print(f"[PASS] echo_windows 检出命令执行回显 (confidence={res['confidence']})")
        else:
            failures.append(f"echo_windows 场景漏报或置信度不足: {res}")

        # 4. 时间盲注：应报告置信度 ≥0.85
        await serve("sleep", ports["sleep"])
        res = await run_engine(ports["sleep"], "/check?cmd=hello", {"timeout": 12})
        if res.get("confidence", 0) >= 0.85 and res.get("evidence", {}).get("type") == "time_based":
            print(f"[PASS] sleep 检出时间盲注 (confidence={res['confidence']})")
        else:
            failures.append(f"sleep 场景漏报或置信度不足: {res}")

        # 5. 写文件验证：应报告置信度 ≥0.95
        await serve("write_file", ports["write_file"])
        res = await run_engine(ports["write_file"], "/check?cmd=hello")
        if res.get("confidence", 0) >= 0.95 and res.get("evidence", {}).get("type") == "write_file":
            print(f"[PASS] write_file 检出写文件验证 (confidence={res['confidence']})")
        else:
            failures.append(f"write_file 场景漏报或置信度不足: {res}")

    finally:
        for runner in runners.values():
            await runner.cleanup()

    if failures:
        print("\n===== FAILED =====")
        for f in failures:
            print(f"- {f}")
        return 1
    print("\nAll command execution engine tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))