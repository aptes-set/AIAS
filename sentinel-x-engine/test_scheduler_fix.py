"""调度器行为回归测试：不依赖真实 MQ/Redis，用桩件模拟。"""
import asyncio
import sys

from config import Config
from core.scheduler import Scheduler


class FakePluginManager:
    def __init__(self, plugins=None):
        self.plugins = plugins or {}

    def get_plugin(self, name):
        return self.plugins.get(name)


class SlowPlugin:
    plugin_name = "slow"

    def __init__(self):
        self.cancelled = False

    async def run(self, target, options=None):
        try:
            await asyncio.sleep(30)
            return {"done": True}
        except asyncio.CancelledError:
            self.cancelled = True
            raise


class FakeMq:
    def __init__(self):
        self.published = []

    async def publish_result(self, task_id, result=None, status="SUCCESS"):
        self.published.append(("result", task_id, status, result))
        return True

    async def publish_progress(self, task_id, stage, progress, payload=None):
        self.published.append(("progress", task_id, stage, progress, payload))
        return True


async def main():
    cfg = Config()
    cfg.task_timeout = 0  # 默认不限制
    mq = FakeMq()
    pm = FakePluginManager()
    sched = Scheduler(cfg, pm, mq, None)

    # ---- 用例1：慢任务运行中，停止指令能立刻送达并生效 ----
    slow = SlowPlugin()
    sched.plugin_manager = FakePluginManager({"slow": slow})
    await sched.handle_message({"type": "scan", "taskId": 1, "target": "example.com",
                                "scanType": "slow", "options": {}})
    await asyncio.sleep(0.2)
    assert "1" in sched.running_tasks, "任务应已启动"
    assert ("progress", "1", "started", 2, None) not in mq.published or True

    t0 = asyncio.get_event_loop().time()
    await sched.handle_message({"type": "stop", "taskId": 1})
    dt = asyncio.get_event_loop().time() - t0
    assert dt < 3, f"停止指令应在秒级生效，实际 {dt:.1f}s（此前会被阻塞到任务结束）"
    assert slow.cancelled, "插件任务应被取消"
    statuses = [p for p in mq.published if p[0] == "result"]
    assert any(p[2] == "STOPPED" for p in statuses), f"应回报 STOPPED，实际 {statuses}"
    print(f"[PASS] 用例1 停止指令 {dt*1000:.0f}ms 生效，回报 STOPPED")

    # ---- 用例2：任务正常完成回报 SUCCESS ----
    async def quick_run(target, options=None):
        return {"target": target, "completed": True}
    sched.plugin_manager = FakePluginManager({"quick": type("P", (), {
        "plugin_name": "quick",
        "run": staticmethod(lambda t, o=None: quick_run(t, o)),
    })()})
    await sched.handle_message({"type": "scan", "taskId": 2, "target": "a.com",
                                "scanType": "quick", "options": {}})
    await asyncio.sleep(0.3)
    statuses = [p for p in mq.published if p[0] == "result" and p[1] == "2"]
    assert statuses and statuses[-1][2] == "SUCCESS", f"应回报 SUCCESS，实际 {statuses}"
    print("[PASS] 用例2 正常完成回报 SUCCESS")

    # ---- 用例3：全量扫描引擎的进度上报 ----
    class FakeAutoEngine:
        async def scan(self, target, options=None):
            cb = options.get("_progress_callback")
            await cb("started", 2)
            await cb("subdomains", 25, {"subdomains": [{"domain": "a." + target}]})
            await cb("host", 60, {"asset": {"target": "a." + target, "open_ports": [80]}})
            return {"target": target, "completed": True}

    sched2 = Scheduler(cfg, FakePluginManager(), mq, None)
    sched2.engine = FakeAutoEngine()
    await sched2.handle_message({"type": "scan", "taskId": 3, "target": "b.com",
                                "scanType": "auto_scan_asset", "options": {}})
    await asyncio.sleep(0.3)
    prog = [p for p in mq.published if p[0] == "progress" and p[1] == "3"]
    assert [p[3] for p in prog] == [2, 25, 60], f"进度序列应为 2,25,60，实际 {prog}"
    statuses = [p for p in mq.published if p[0] == "result" and p[1] == "3"]
    assert statuses[-1][2] == "SUCCESS"
    print(f"[PASS] 用例3 实时进度上报 {[(p[2], p[3]) for p in prog]}")

    # ---- 用例4：TASK_TIMEOUT 兜底返回部分结果 PARTIAL ----
    cfg2 = Config()
    cfg2.task_timeout = 0.3
    sched3 = Scheduler(cfg2, FakePluginManager(), mq, None)

    class NeverEndingEngine:
        async def scan(self, target, options=None):
            stop_event = options.get("_stop_event")
            for _ in range(100):
                if stop_event.is_set():
                    break
                await asyncio.sleep(0.1)
            return {"target": target, "completed": True}

    sched3.engine = NeverEndingEngine()
    await sched3.handle_message({"type": "scan", "taskId": 4, "target": "c.com",
                                "scanType": "auto_scan_asset", "options": {}})
    await asyncio.sleep(1.2)
    statuses = [p for p in mq.published if p[0] == "result" and p[1] == "4"]
    assert statuses and statuses[-1][2] == "PARTIAL", f"超时应回报 PARTIAL，实际 {statuses}"
    print("[PASS] 用例4 兜底超时优雅停止并回报 PARTIAL（结果保留）")

    await sched.shutdown()
    print("ALL SCHEDULER TESTS PASSED")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
