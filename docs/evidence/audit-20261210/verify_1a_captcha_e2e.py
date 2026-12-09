"""1A 验收：__pause__ 完整状态机（暂停 → 人工 → 恢复），用 auth-lab 真栈跑。

链路（全部真实组件，只有 Reasoner 是桩，避免烧 LLM token）：
  1. 后端建任务，target = http://aias-backend:8080/auth-lab/login
  2. ReasoningRuntime.step（真路由/真执行器/真后端客户端）→ http_request 命中验证码
     → observation.error == captcha_required（NEW-03），且 data.url/status 有值（NEW-02）
  3. RuntimeWorker._maybe_captcha_wait → 任务转 waiting_captcha + captcha_pause 事件
  4. 人工：helper 探测登录页 → 取验证码图 → 从 Redis 读验证码答案 →
     /captcha/answer 填账号密码+验证码并提交 → 站点回「第一步通过」
  5. /login-handoff/finish → 抓 cookie 落 auth_session → 任务回 running
  6. 再跑一步 http_request（同主机、无验证码的 /actuator/health）→ 200 且不再暂停
     （证明"恢复"不是靠状态字段，而是真能继续出证据）

运行：
    docker cp docs/evidence/audit-20261210/verify_1a_captcha_e2e.py aias-ai:/tmp/e2e.py
    docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/e2e.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

import httpx

BACKEND = os.getenv("BACKEND_URL", "http://aias-backend:8080").rstrip("/")
INTERNAL = os.getenv("INTERNAL_API_TOKEN", "local_internal_token_abc")
ADMIN_USER = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASSWORD", "Sentinel@Test2026")
# helper ? aias-ai ???? docker ??????? host.docker.internal:18082 ???????
# ?? target ?????????????????? cookie ????????? host?
LAB_ORIGIN = os.getenv("LAB_ORIGIN", "http://host.docker.internal:18082")
LAB_LOGIN = f"{LAB_ORIGIN}/auth-lab/login"
LAB_EMAIL = "lab@aias.local"
LAB_PASSWORD = "Lab@12345"
HELPER = os.getenv("CAPTCHA_HELPER_URL", "http://host.docker.internal:18800").rstrip("/")
REDIS_URL = os.getenv("REDIS_URL", "")
# ????? **backend** ? RedisTemplate ????? db 0??? AI ? REDIS_URL ??? db 1?
# ????????? db 0??????????????captchaCode ????????
REDIS_CAPTCHA_URL = os.getenv("REDIS_CAPTCHA_URL") or (REDIS_URL.rsplit("/", 1)[0] + "/0" if "//" in REDIS_URL else REDIS_URL)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (("  " + str(detail)[:240]) if detail else ""))


async def api_login() -> str:
    """admin 登录：2026-12 起登录接口带图形验证码（答案同样在 Redis captcha:<id>）。"""
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        cap = (await client.get(f"{BACKEND}/api/captcha")).json() or {}
        captcha_id = str(cap.get("captchaId") or (cap.get("data") or {}).get("captchaId") or "")
        payload = {"username": ADMIN_USER, "password": ADMIN_PASS}
        if captcha_id:
            payload["captchaId"] = captcha_id
            payload["captchaCode"] = await redis_value(f"captcha:{captcha_id}")
        resp = await client.post(f"{BACKEND}/api/auth/login", json=payload)
        body = resp.json()
        token = ((body or {}).get("data") or {}).get("accessToken")
        if not token:
            raise RuntimeError(f"login failed: {resp.status_code} {body}")
        return token


async def redis_value(key: str) -> str:
    from redis import asyncio as aioredis

    client = aioredis.from_url(REDIS_CAPTCHA_URL)
    value = await client.get(key)
    await client.aclose()
    return value.decode() if isinstance(value, bytes) else str(value or "")


async def create_task(token: str) -> str:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        resp = await client.post(f"{BACKEND}/api/v1/tasks",
                                 headers={"Authorization": f"Bearer {token}"},
                                 json={"target": LAB_LOGIN, "mode": "recon",
                                       "scope": {"allowed_capabilities": ["recon.http", "auth.login"],
                                                 "e2e": "AIAS-1A"}})
        body = resp.json()
        task_id = ((body or {}).get("data") or {}).get("taskId")
        if not task_id:
            raise RuntimeError(f"create task failed: {resp.status_code} {body}")
        return str(task_id)


async def task_state(task_id: str) -> str:
    async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
        resp = await client.get(f"{BACKEND}/api/internal/v1/tasks/{task_id}",
                                headers={"X-Internal-Token": INTERNAL})
        body = resp.json() or {}
        data = body.get("data") or body
        return str(data.get("state") or "")


async def task_events(task_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
        resp = await client.get(f"{BACKEND}/api/internal/v1/tasks/{task_id}/events?since=0",
                                headers={"X-Internal-Token": INTERNAL})
        body = resp.json() or {}
        data = body.get("data") or body
        return list(data.get("events") or [])


async def flush_captcha_keys() -> int:
    """清掉历史遗留的 captcha:* 键，保证"只剩刚生成的这一个"。"""
    from redis import asyncio as aioredis

    client = aioredis.from_url(REDIS_CAPTCHA_URL)
    removed = 0
    async for key in client.scan_iter(match="captcha:*"):
        await client.delete(key)
        removed += 1
    await client.aclose()
    return removed


async def captcha_code() -> str:
    """从 Redis 读刚下发的验证码答案（本地靶场专用；生产不会这么做）。"""
    from redis import asyncio as aioredis

    client = aioredis.from_url(REDIS_CAPTCHA_URL)
    keys = [key async for key in client.scan_iter(match="captcha:*")]
    code = ""
    if keys:
        # ?? /auth-lab/captcha ??????????TTL ??????????
        key = max([(await client.ttl(k), k) for k in keys], key=lambda item: item[0])[1]
        value = await client.get(key)
        code = value.decode() if isinstance(value, bytes) else str(value or "")
    await client.aclose()
    return code


async def helper(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
        resp = await client.post(f"{HELPER}{path}", json=payload)
        return resp.json()


class StubReasoner:
    """只产出"用 http_request 打入口"的决策帧；不调 LLM。"""

    def __init__(self, url: str, hypothesis: str = "H1") -> None:
        self.url = url
        self.hypothesis = hypothesis
        self.last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    async def decide(self, context):  # noqa: ANN001
        from app.runtime.models import DecisionFrame, DecisionOption

        return DecisionFrame(
            task_id=context.task_id,
            current_hypothesis=self.hypothesis,
            claim="入口页面需要登录/验证码才能继续",
            gap="没有登录态",
            required_capability="recon.http",
            options=[DecisionOption(action=f"GET {self.url}", expected="200 或登录墙")],
            next_action=f"GET {self.url} 观察响应",
            expected_result="拿到状态码与页面结构",
            risk="low",
        )


async def main() -> int:
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.service import ReasoningRuntime
    from app.runtime.tool_router import ToolRouter
    from app.runtime.worker import RuntimeWorker

    token = await api_login()
    print("admin login ok")
    task_id = await create_task(token)
    print("task:", task_id)

    removed = await flush_captcha_keys()
    print("flushed captcha keys:", removed)

    client = TaskRuntimeClient()
    tree = await client.get_tree(task_id)
    root_id = str(((tree.get("hypotheses") or [{}])[0]).get("id") or "H1")
    runtime = ReasoningRuntime(reasoner=StubReasoner(LAB_LOGIN, root_id), router=ToolRouter(),
                               client=client)
    worker = RuntimeWorker(runtime=runtime, client=client)

    # ---- 1) 第一步：真实 http_request 命中验证码
    result = await runtime.step(task_id, tool_args={"url": LAB_LOGIN, "method": "GET", "timeout": 15})
    observation = result.get("observation") or {}
    data = observation.get("data") or {}
    check("① 步骤执行并返回 observation", bool(observation), observation.get("error") or "ok")
    check("① NEW-02 证据带 url", data.get("url") == LAB_LOGIN, data.get("url"))
    check("① NEW-02 证据带 status", data.get("status") is not None, data.get("status"))
    check("① NEW-03 判定为验证码暂停", observation.get("error") == "captcha_required",
          observation.get("summary"))
    check("① NEW-03 不再记成功", observation.get("ok") is False, observation.get("ok"))

    # ---- 2) 状态机：转 waiting_captcha
    task = await client.get_task(task_id)
    moved = await worker._maybe_captcha_wait(task_id, task, result)
    state = await task_state(task_id)
    check("② worker 接手暂停", moved is True)
    check("② 任务进入 waiting_captcha", state == "waiting_captcha", state)
    events = await task_events(task_id)
    if any(e.get("type") == "captcha_pause" for e in events):
        check("② 写 captcha_pause 事件", True, [e.get("type") for e in events][:8])
    else:
        check("② 写 captcha_pause 事件", False, [e.get("type") for e in events][:8])

    # ---- 3) 人工：探测 + 取图 + 读码 + 提交
    probe = await helper("/probe", {"url": LAB_LOGIN, "task_id": task_id, "settle_ms": 2000})
    check("③ helper 探测到登录页", probe.get("ok") is True, probe.get("title"))
    session_id = str(probe.get("session_id") or "")
    grab = await helper("/captcha/grab", {"session_id": session_id, "task_id": task_id,
                                          "selector": "#captcha-img", "reload": True})
    check("③ 取到验证码图", grab.get("ok") is True and str(grab.get("image", "")).startswith("data:image"),
          grab.get("source"))
    code = await captcha_code()
    check("③ 从 Redis 读到验证码答案", bool(code), code)
    answer = await helper("/captcha/answer", {
        "session_id": session_id, "task_id": task_id,
        "fields": {"username": LAB_EMAIL, "password": LAB_PASSWORD, "captcha": code},
        "submit": True, "settle_ms": 2500,
    })
    body_text = str(answer.get("body_text_head") or "")
    check("③ 人工登录提交成功（站点回第一步通过）", "第一步通过" in body_text, body_text[:120].replace("\n", " "))

    # ---- 4) finish：抓 cookie → 落 auth_session → 回 running
    from app.routers import runtime as _router_mod  # noqa: F401  (import 只是为了确保路由模块可用)

    import importlib

    rt = importlib.import_module("app.routers.runtime")
    finish = await rt.login_handoff_finish(
        task_id, rt.LoginHandoffFinishRequest(url=LAB_LOGIN, resume=True, user_id=1,
                                              session_id=session_id))
    fdata = finish.get("data") or {}
    check("④ finish 抓到 cookie", int(fdata.get("cookie_count") or 0) > 0, fdata.get("cookie_count"))
    check("④ finish 落库 auth_session", bool(fdata.get("auth_session_id")), fdata.get("auth_session_id"))
    check("④ finish 把任务放回 running", fdata.get("resumed") is True, fdata.get("note"))
    state = await task_state(task_id)
    check("④ 任务状态 = running", state == "running", state)

    # ---- 5) 恢复：再跑一步，打同主机无验证码的地址
    before = len(await task_events(task_id))
    result2 = await runtime.step(task_id, tool_args={
        "url": f"{LAB_ORIGIN}/actuator/health", "method": "GET", "timeout": 15})
    obs2 = result2.get("observation") or {}
    data2 = obs2.get("data") or {}
    after_events = await task_events(task_id)
    check("⑤ 恢复后还能继续出证据", data2.get("status") == 200, data2.get("status"))
    check("⑤ 恢复后不再是验证码暂停", obs2.get("error") != "captcha_required", obs2.get("error") or "ok")
    check("⑤ 证据带 url", data2.get("url") == f"{LAB_ORIGIN}/actuator/health", data2.get("url"))
    check("⑤ 新增了 tool_call/observation 事件", len(after_events) > before,
          f"{before} -> {len(after_events)}")

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} PASS  task={task_id}")
    print(json.dumps({"task_id": task_id, "state": state}, ensure_ascii=False))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
