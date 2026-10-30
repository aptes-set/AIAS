"""pytest 全局夹具：测试环境关闭内网鉴权，避免 100+ 用例被 401。

生产环境由 compose 注入 ``AI_REQUIRE_INTERNAL_TOKEN=1`` 开启；
测试进程在导入 app 前显式置 0（个别用例再用 monkeypatch 打开验证中间件本身）。
"""

import os

os.environ["AI_REQUIRE_INTERNAL_TOKEN"] = "0"
os.environ.setdefault("CVE_DB_PATH", os.path.join("data", "cve.db"))
# 单测里的 aiohttp/httpx 本地 fixture 是“内网目标”；生产默认 0（fail-closed）
os.environ.setdefault("ALLOW_INTERNAL_TARGETS", "1")
