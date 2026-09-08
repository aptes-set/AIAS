"""SQL注入检测引擎防误报回归测试：本地 mock 服务器模拟 4 类目标。"""
import asyncio
import sys

from aiohttp import web

sys.path.insert(0, ".")
from core.vuln_engine.sql_injection_engine import SQLInjectionEngine  # noqa: E402

PAGE = "<html><body><h1>Portal admin username dashboard</h1><p>Welcome to the site, lots of content here. " + \
       "x" * 300 + "</p></body></html>"
PAGE_TRUE = PAGE  # 恒真注入返回与基线相同的页面
PAGE_FALSE = "<html><body>error</body></html>"


async def make_app(mode: str) -> web.Application:
    async def handler(request: web.Request) -> web.Response:
        q = dict(request.query)
        value = q.get("id") or q.get("cat") or q.get("q") or ""

        if mode == "slow":
            # 慢目标：任何请求都延迟 6s（旧引擎会把所有参数误报为 SQLi）
            await asyncio.sleep(6)
            return web.Response(text=PAGE, content_type="text/html")

        if mode == "real_sleep":
            # 真实时间盲注：id 参数的值包含 SLEEP 时延迟 5s
            if "SLEEP" in value.upper():
                await asyncio.sleep(5)
            return web.Response(text=PAGE, content_type="text/html")

        if mode == "boolean":
            # 真实布尔盲注：恒真返回正常页，恒假返回极短错误页
            if "'1'='1" in value or '1"="1' in value:
                return web.Response(text=PAGE_TRUE, content_type="text/html")
            if "'1'='2" in value or '1"="2' in value:
                return web.Response(text=PAGE_FALSE, content_type="text/html")
            return web.Response(text=PAGE, content_type="text/html")

        return web.Response(text=PAGE, content_type="text/html")

    app = web.Application()
    app.router.add_get("/item", handler)
    app.router.add_get("/", handler)
    return app


async def run_engine_against(port: int, path_qs: str) -> dict:
    engine = SQLInjectionEngine()
    return await engine.scan(f"http://127.0.0.1:{port}{path_qs}", {"timeout": 12})


async def main():
    results = {}

    # 场景1：慢目标（6s 响应，无注入）——修复前 100% 误报，修复后必须为 0
    app = await make_app("slow")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18081)
    await site.start()
    r = await run_engine_against(18081, "/item?id=1&cat=2")
    results["slow_no_fp"] = (r.get("confidence", 0) == 0, r.get("detail"))
    await runner.cleanup()

    # 场景2：真实时间盲注（SLEEP 生效）——必须检出，且 3 次延迟一致
    app = await make_app("real_sleep")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18082)
    await site.start()
    r = await run_engine_against(18082, "/item?id=1")
    ev = r.get("evidence") or {}
    ok = (r.get("confidence", 0) > 0 and isinstance(ev.get("elapsed_seconds"), list)
          and len(ev["elapsed_seconds"]) == 3 and ev.get("database") == "mysql")
    results["real_sleep_detected"] = (ok, r.get("detail"), ev.get("elapsed_seconds"))
    await runner.cleanup()

    # 场景3：真实布尔盲注——必须检出
    app = await make_app("boolean")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18083)
    await site.start()
    r = await run_engine_against(18083, "/item?id=1")
    results["boolean_detected"] = (r.get("confidence", 0) > 0 and "布尔盲注" in (r.get("detail") or ""),
                                   r.get("detail"))
    await runner.cleanup()

    # 场景4：普通快速站点（页面含 admin/username 等词）——修复前联合查询必误报，修复后必须为 0
    app = await make_app("normal")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18084)
    await site.start()
    r = await run_engine_against(18084, "/item?id=7&q=test")
    results["normal_no_fp"] = (r.get("confidence", 0) == 0, r.get("detail"))
    await runner.cleanup()

    print("\n===== 测试结果 =====")
    failed = False
    for name, payload in results.items():
        ok = payload[0]
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {payload[1:]}")
        failed = failed or not ok
    if failed:
        sys.exit(1)
    print("ALL SQLI FP-REGRESSION TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
