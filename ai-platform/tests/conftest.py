"""pytest 全局夹具：测试环境关闭内网鉴权，避免 100+ 用例被 401。

生产环境由 compose 注入 ``AI_REQUIRE_INTERNAL_TOKEN=1`` 开启；
测试进程在导入 app 前显式置 0（个别用例再用 monkeypatch 打开验证中间件本身）。
"""

import os

os.environ["AI_REQUIRE_INTERNAL_TOKEN"] = "0"
os.environ.setdefault("CVE_DB_PATH", os.path.join("data", "cve.db"))
# 单测里的 aiohttp/httpx 本地 fixture 是“内网目标”；生产默认 0（fail-closed）
os.environ.setdefault("ALLOW_INTERNAL_TARGETS", "1")
# P4-1：单测不依赖外部 runner（它要特权内核 + 独立容器），强制走 process 后端；
# 任务沙箱的集成验证见 tests/manual_task_sandbox.py（对运行中的 runner 跑）。
# 注意用赋值而非 setdefault：compose 里 SANDBOX_BACKEND=runner，测试必须自洽。
os.environ["SANDBOX_BACKEND"] = "process"
# P4-3：内核 egress 策略默认打开（compose），单测里关闭以保持既有工具用例可离线；
# 策略本身的用例在 tests/test_egress.py 里显式打开。
os.environ["KERNEL_EGRESS_ENABLED"] = "0"
# P1：生产 compose 默认打开范围/审批/预算；单测必须显式关闭，避免依赖生产开关。
# 需要验证策略的用例自行 monkeypatch 打开。
os.environ["KERNEL_SCOPE_ENABLED"] = "0"
os.environ["KERNEL_APPROVAL_ENABLED"] = "0"
os.environ["KERNEL_BUDGET_ENABLED"] = "0"
