"""审计 #2 / #11 / #12 的单元级复核（不依赖真任务）。

#2  worker._maybe_login_handoff 命中登录墙时返回 True 并写 login_wall_detected 事件
#11 executor._dispatch_http_request 在没有 current 时自动恢复 screen-login
#12 SessionStore.adopt 把 auth_session 解密内容装回内存 + switch 可成功
"""
from __future__ import annotations

import asyncio
import json
import sys

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (("  " + detail) if detail else ""))


async def t2_worker_handoff() -> None:
    from app.runtime.worker import RuntimeWorker
    import app.agent.login_handoff_tool as tool_mod

    class Client:
        def __init__(self):
            self.events = []

        async def append_event(self, task_id, event_type, payload):
            self.events.append((event_type, payload))
            return {"seq": len(self.events)}

    calls = []

    async def fake_handoff(args, task_id=""):
        calls.append((args, task_id))
        return {"ok": True, "task_state": "waiting_login"}

    original = tool_mod.login_handoff
    tool_mod.login_handoff = fake_handoff
    try:
        worker = RuntimeWorker(client=Client())
        obs = {"tool": "http_request", "ok": True,
               "data": {"url": None, "status": 200,
                        "body": "<html><title>统一身份认证</title><body>请登录 sso_redirect</body></html>"}}
        task = {"target": "https://id.dlmu.edu.cn/login"}
        hit = await worker._maybe_login_handoff("t-audit", task, {"observation": obs})
        check("#2 _maybe_login_handoff 返回 True", hit is True, f"calls={calls}")
        check("#2 写 login_wall_detected 事件",
              any(e[0] == "login_wall_detected" for e in worker.client.events),
              str([e[0] for e in worker.client.events]))
        # 普通页面不应误判
        plain = {"tool": "http_request", "ok": True,
                 "data": {"url": "https://x.test/", "status": 200, "body": "<html>hello</html>"}}
        hit2 = await worker._maybe_login_handoff("t-audit2", {"target": "https://x.test/"},
                                                {"observation": plain})
        check("#2 普通页面不误判", hit2 is False)
    finally:
        tool_mod.login_handoff = original


async def t11_http_request_restore() -> None:
    from app.agent import executor as ex
    from app.collector.session import SessionSpec, get_store, reset_store

    reset_store()
    store = get_store()
    switched = []

    # 用 stub 替换 session_switch：模拟 auth_session 里有 screen-login
    original = ex._dispatch_session_switch

    async def fake_switch(args, user_id=0, task_id=""):
        switched.append((dict(args), task_id))
        sid = args.get("sessionId")
        store.adopt(SessionSpec(session_id=sid, label=sid, cookies={"JSESSIONID": "abc"}), user_id)
        store._current[store._uid(user_id)] = sid
        return {"current": sid}

    ex._dispatch_session_switch = fake_switch
    captured = {}

    class Engine:
        async def execute(self, spec, user_id=0, task_id=""):
            captured["spec"] = spec

            class R:
                status = 200
                headers = {"content-type": "text/plain"}
                body = b"ok"
                set_cookies = []
                text = "ok"
                elapsed_ms = 1
                url = spec.url

                def to_dict(self):
                    return {"status": 200, "url": self.url, "headers": {}, "body_preview": "ok"}

            return R()

    try:
        import app.collector.http_engine as http_engine
        original_engine = http_engine.get_engine
        http_engine.get_engine = lambda: Engine()
        try:
            out = await ex._dispatch_http_request(
                {"url": "http://aias-backend:8080/lab-l2/protected", "method": "GET"},
                user_id=1, task_id="t-audit-11")
        finally:
            http_engine.get_engine = original_engine
        check("#11 current 为空时自动调 session_switch", len(switched) == 1, str(switched[:1]))
        check("#11 恢复后请求带上 session cookie",
              (captured.get("spec").cookies or {}).get("JSESSIONID") == "abc",
              str((captured.get("spec").cookies if captured.get("spec") else None)))
    finally:
        ex._dispatch_session_switch = original
        reset_store()


async def t12_adopt() -> None:
    from app.collector.session import SessionSpec, get_store, reset_store

    reset_store()
    store = get_store()
    store.adopt(SessionSpec(session_id="screen-login", label="screen-login",
                            cookies={"JSESSIONID": "xyz"}), user_id=7)
    got = store.get("screen-login", user_id=7)
    check("#12 adopt 后内存可取到会话", got is not None and got.cookies.get("JSESSIONID") == "xyz")
    res = await store.switch("screen-login", user_id=7)
    check("#12 adopt 后 switch 成功", res.get("current") == "screen-login", json.dumps(res))
    reset_store()


def main() -> int:
    asyncio.run(t2_worker_handoff())
    asyncio.run(t11_http_request_restore())
    asyncio.run(t12_adopt())
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} PASS")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
