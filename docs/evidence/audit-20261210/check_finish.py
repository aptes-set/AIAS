"""审计 #9：AI 侧 /login-handoff/finish 的接线（真 helper + 假 TaskRuntimeClient）。

真：向 helper 抓画面 cookie（helper 容器在跑，画面里已有 auth-lab cookie）
假：TaskRuntimeClient（append_event / transition），避免污染真任务

判定：
  · 抓到 cookie（cookie_count>0）
  · 调用了 transition(task_id, "running")
  · 写了 login_finished 事件
"""
from __future__ import annotations

import asyncio
import importlib
import json
import sys

# app/routers/__init__.py 里 runtime 这个名字被重绑成 APIRouter 对象，
# 所以这里必须用 import_module 拿模块本体。
rt = importlib.import_module("app.routers.runtime")


class FakeClient:
    # 类级状态：router 内部自己 new 一个 TaskRuntimeClient()，实例级状态拿不到
    events: list = []
    transitions: list = []

    async def append_event(self, task_id, event_type, payload):
        FakeClient.events.append((event_type, payload))
        return {"seq": len(FakeClient.events)}

    async def transition(self, task_id, to_state, **kwargs):
        FakeClient.transitions.append((task_id, to_state, kwargs.get("reason")))
        return {"state": to_state}

    async def get_task(self, task_id):
        return {"taskId": task_id, "user_id": 1}


async def main() -> int:
    original = rt.TaskRuntimeClient
    rt.TaskRuntimeClient = FakeClient
    try:
        out = await rt.login_handoff_finish(
            "audit-finish-1",
            rt.LoginHandoffFinishRequest(
                url="http://host.docker.internal:18082/auth-lab/login", resume=True, user_id=1),
        )
    finally:
        rt.TaskRuntimeClient = original
    data = out.get("data") or {}
    print("result:", json.dumps(
        {k: v for k, v in data.items()
         if k in ("ok", "count", "cookie_count", "stored", "resumed", "reason", "note")},
        ensure_ascii=False))
    print("events:", [e[0] for e in FakeClient.events])
    print("transitions:", FakeClient.transitions)
    ok = ((data.get("cookie_count") or 0) > 0
          and data.get("resumed") is True
          and any(t[1] == "running" for t in FakeClient.transitions)
          and any(e[0] == "login_finished" for e in FakeClient.events))
    print(("PASS" if ok else "FAIL") + " #9 finish: 抓 cookie -> 落库 -> 回 running")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
