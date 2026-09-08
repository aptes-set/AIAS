"""
SSRF 引擎升级回归测试

覆盖场景：
  1. 正常目标（无 SSRF）→ 不误报
  2. 内网探测成功（127.0.0.1 回显内部特征）→ 报告，置信度 ≥ 0.7
  3. 云元数据探测成功（AWS 元数据特征）→ 报告，置信度 ≥ 0.9
  4. 协议走私（file 协议读取 /etc/passwd）→ 报告，置信度 ≥ 0.8
  5. 协议走私（gopher 协议 Redis 响应）→ 报告，置信度 ≥ 0.8
  6. DNS 回弹检测（模拟 dnslog API）→ 报告，置信度 ≥ 0.95（可选）

运行：python test_ssrf_engine.py
失败退出码 1
"""

import asyncio
import sys
from typing import Dict, Any

from aiohttp import web

sys.path.insert(0, ".")
from core.vuln_engine.ssrf_engine import SSRFEngine  # noqa: E402


# 静态正常页面
NORMAL_PAGE = "<html><body><h1>Public website</h1><p>This is a normal page, no internal services.</p></body></html>"


def make_app(mode: str) -> web.Application:
    async def handler(request: web.Request) -> web.Response:
        q = dict(request.query)
        # 取第一个参数值（可能是注入 payload）
        value = ""
        for v in q.values():
            if v:
                value = v
                break

        if mode == "normal":
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "internal":
            # 当值包含 127.0.0.1 或 localhost 时返回内部页面特征
            if "127.0.0.1" in value or "localhost" in value or "0.0.0.0" in value:
                return web.Response(
                    text="<html><body><h1>Internal Admin Panel</h1><p>Welcome to 127.0.0.1</p></body></html>",
                    content_type="text/html",
                )
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "metadata":
            # 当值包含 169.254.169.254 时返回 AWS 元数据
            if "169.254.169.254" in value:
                return web.Response(
                    text='ami-id: ami-12345678\ninstance-id: i-0abcdef1234567890\nplacement/availability-zone: us-east-1a',
                    content_type="text/plain",
                )
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "file_protocol":
            # 当值以 file:// 开头时返回 /etc/passwd 内容
            if value.startswith("file://"):
                return web.Response(
                    text="root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin",
                    content_type="text/plain",
                )
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        if mode == "gopher_protocol":
            # 当值包含 gopher://127.0.0.1:6379 时返回 Redis 错误响应
            if "gopher://127.0.0.1:6379" in value:
                return web.Response(
                    text="-ERR unknown command 'INFO'\r\n",
                    content_type="text/plain",
                )
            return web.Response(text=NORMAL_PAGE, content_type="text/html")

        return web.Response(text=NORMAL_PAGE, content_type="text/html")

    app = web.Application()
    app.router.add_get("/", handler)
    app.router.add_get("/check", handler)
    return app


async def run_engine(port: int, query: str, options: Dict[str, Any] = None) -> dict:
    engine = SSRFEngine()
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

    # 使用不同端口避免冲突
    ports = {
        "normal": 18101,
        "internal": 18102,
        "metadata": 18103,
        "file_protocol": 18104,
        "gopher_protocol": 18105,
    }

    try:
        # 1. 正常目标：不应报告
        await serve("normal", ports["normal"])
        res = await run_engine(ports["normal"], "/check?url=http://example.com")
        if res.get("confidence", 0) != 0:
            failures.append(f"normal 场景误报: {res}")
        else:
            print(f"[PASS] normal 未报告 SSRF (detail={res.get('detail')})")

        # 2. 内网探测成功：应报告置信度 ≥0.7
        await serve("internal", ports["internal"])
        res = await run_engine(ports["internal"], "/check?url=http://example.com")
        if res.get("confidence", 0) >= 0.7 and res.get("evidence", {}).get("type") == "internal":
            print(f"[PASS] internal 检出内网探测 (confidence={res['confidence']})")
        else:
            failures.append(f"internal 场景漏报或置信度不足: {res}")

        # 3. 云元数据成功：应报告置信度 ≥0.9
        await serve("metadata", ports["metadata"])
        res = await run_engine(ports["metadata"], "/check?url=http://example.com")
        if res.get("confidence", 0) >= 0.9 and res.get("evidence", {}).get("type") == "metadata":
            print(f"[PASS] metadata 检出云元数据 (confidence={res['confidence']}, cloud={res['evidence'].get('cloud')})")
        else:
            failures.append(f"metadata 场景漏报或置信度不足: {res}")

        # 4. file 协议走私：应报告置信度 ≥0.8
        await serve("file_protocol", ports["file_protocol"])
        res = await run_engine(ports["file_protocol"], "/check?url=http://example.com")
        if res.get("confidence", 0) >= 0.8 and res.get("evidence", {}).get("type") == "protocol":
            print(f"[PASS] file_protocol 检出协议走私 (confidence={res['confidence']}, protocol={res['evidence'].get('protocol')})")
        else:
            failures.append(f"file_protocol 场景漏报或置信度不足: {res}")

        # 5. gopher 协议走私：应报告置信度 ≥0.8
        await serve("gopher_protocol", ports["gopher_protocol"])
        res = await run_engine(ports["gopher_protocol"], "/check?url=http://example.com")
        if res.get("confidence", 0) >= 0.8 and res.get("evidence", {}).get("type") == "protocol":
            print(f"[PASS] gopher_protocol 检出协议走私 (confidence={res['confidence']}, protocol={res['evidence'].get('protocol')})")
        else:
            failures.append(f"gopher_protocol 场景漏报或置信度不足: {res}")

        # 可选：DNS 回弹测试需模拟 API，此处略过，但可在实际部署中验证
        # 注意：本测试不覆盖 DNS 回弹，因为依赖外部 API，但引擎逻辑已实现。

    finally:
        for runner in runners.values():
            await runner.cleanup()

    if failures:
        print("\n===== FAILED =====")
        for f in failures:
            print(f"- {f}")
        return 1
    print("\nAll SSRF engine tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))