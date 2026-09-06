"""
Sentinel-X XSS 引擎防误报测试（风格对齐 test_sqli_false_positive.py）

用本地 aiohttp mock 服务器模拟三类目标：
  1. normal    ：参数未回显 -> 不应报告 XSS
  2. escaped   ：参数回显但做了 HTML 转义（含实体/URL 编码 payload 原样回显）
                 -> 不应报告 XSS（防误报核心场景）
  3. reflected ：参数原样回显（真实反射型 XSS）-> 应报告，confidence >= 0.9
  4. dom       ：页面含 innerHTML sink 且原样回显 -> 应报告疑似 DOM XSS

运行：python test_xss_false_positive.py（失败退出码 1）
"""

import asyncio
import sys
from urllib.parse import quote

from aiohttp import web

from core.vuln_engine.xss_engine import XSSEngine


def make_app(mode: str) -> web.Application:
    async def handler(request: web.Request) -> web.Response:
        q = request.query.get("q", "")
        if mode == "reflected":
            # 原样回显（真实反射型 XSS）
            return web.Response(text=f"<html><body>搜索结果: {q}</body></html>", content_type="text/html")
        if mode == "escaped":
            # HTML 转义回显：< > " ' 均编码；payload 不可执行
            escaped = (q.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        .replace('"', "&quot;").replace("'", "&#39;"))
            return web.Response(
                text=f"<html><body><div id='sink-note'>编码输出示例</div>搜索结果: {escaped}</body></html>",
                content_type="text/html",
            )
        if mode == "dom":
            # DOM 型：payload 被转义（反射检测不应命中），但无害探针值原样进入
            # innerHTML sink 上下文（DOM 启发式应命中）
            escaped = (q.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        .replace('"', "&quot;").replace("'", "&#39;"))
            return web.Response(
                text=f"<html><body><script>document.getElementById('out').innerHTML = '{escaped}';</script>"
                     f"<div id='out'></div></body></html>",
                content_type="text/html",
            )
        # normal：不回显参数
        return web.Response(text="<html><body>静态页面，无参数回显</body></html>", content_type="text/html")

    app = web.Application()
    app.router.add_get("/search", handler)
    return app


async def run_engine(port: int, mode: str) -> dict:
    engine = XSSEngine()
    target = f"http://127.0.0.1:{port}/search?q=hello"
    return await engine.scan(target, {"timeout": 10})


async def main() -> int:
    from aiohttp import ClientSession

    failures = []
    runner_by_port = {}

    async def serve(mode: str) -> int:
        port = 18080 + ["normal", "escaped", "reflected", "dom"].index(mode) * 7
        runner = web.AppRunner(make_app(mode))
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        runner_by_port[mode] = runner
        return port

    ports = {mode: await serve(mode) for mode in ("normal", "escaped", "reflected", "dom")}

    try:
        # 1. 正常页面：不应报告
        res = await run_engine(ports["normal"], "normal")
        if res.get("confidence", 0) != 0:
            failures.append(f"normal 场景误报: {res}")
        else:
            print(f"[PASS] normal 未报告 XSS (detail={res.get('detail')})")

        # 2. 转义回显：不应报告（防误报核心）
        res = await run_engine(ports["escaped"], "escaped")
        if res.get("confidence", 0) != 0:
            failures.append(f"escaped 场景误报: {res}")
        else:
            print(f"[PASS] escaped 未报告 XSS (detail={res.get('detail')})")

        # 3. 真实反射型：应报告
        res = await run_engine(ports["reflected"], "reflected")
        if res.get("confidence", 0) >= 0.9 and res.get("evidence", {}).get("type") == "reflected":
            print(f"[PASS] reflected 检出反射型 XSS (confidence={res['confidence']})")
        else:
            failures.append(f"reflected 场景漏报: {res}")

        # 4. DOM 型：应报告疑似
        res = await run_engine(ports["dom"], "dom")
        if res.get("confidence", 0) >= 0.75 and res.get("evidence", {}).get("type") == "dom":
            print(f"[PASS] dom 检出疑似 DOM XSS (confidence={res['confidence']})")
        else:
            failures.append(f"dom 场景漏报: {res}")
    finally:
        for runner in runner_by_port.values():
            await runner.cleanup()

    if failures:
        print("\n===== FAILED =====")
        for f in failures:
            print(f"- {f}")
        return 1
    print("\nAll XSS false-positive checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
