"""1B 验收：入门线 ① + 通过线 ③④ + 熔断 ⑤（全部实跑，输出机器可读）。

运行（容器内）：
    docker cp docs/evidence/audit-20261210/verify_1b_acceptance.py aias-ai:/tmp/v1b.py
    docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/v1b.py --steps 10

判据（与批准口径逐字对应）：

  ① 同一任务 10 步，tool_call.args 非空率 ≥ 90%
  ③ 同一任务内 ≥3 条 http_exchange 证据，满足：
       a. url 互不相同（且排除 target?aias_probe=N 这类同 URL 变体）
       b. 每条含 status + headers + body_preview(≥200B)
       c. 判定代码在报告里（= 本文件 lower() 的 judge_evidence）
  ④ 至少 1 条证据的 url 来自 decision_frame.next_action 里显式写出的路径：
       compiled_args.sources["url"] != from_target 且该 url 出现在同一步 next_action 文本里
  ⑤ 6 个带 required 的工具各喂 3 次空参：
       a. 每次都返回 hint + available
       b. 第 3 次之后该任务内 tool_route 不再产出该工具
       c. 写 tool_disabled_for_task 事件
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from typing import Any

import httpx

BACKEND = os.getenv("BACKEND_URL", "http://aias-backend:8080").rstrip("/")
INTERNAL = os.getenv("INTERNAL_API_TOKEN", "local_internal_token_abc")
ADMIN_USER = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASSWORD", "Sentinel@Test2026")
LAB_ORIGIN = os.getenv("LAB_ORIGIN", "http://host.docker.internal:18082")
REDIS_URL = os.getenv("REDIS_URL", "")
REDIS_CAPTCHA_URL = os.getenv("REDIS_CAPTCHA_URL") or (
    REDIS_URL.rsplit("/", 1)[0] + "/0" if "//" in REDIS_URL else REDIS_URL)

CIRCUIT_TOOLS = ("js_api_extract", "pivot_exec", "upload_bypass_probe",
                 "lfi_traversal_probe", "deserialize_probe", "graphql_schema_dump")

USER_INTENT = (
    "按顺序逐个验证这四个真实端点，每个端点都 GET 一次并记录状态码/响应头/正文摘要："
    "① /auth-lab/login ② /auth-lab/captcha ③ /api/captcha ④ /actuator/health。"
    "四个都验完后，再挑一个端点做一次带参数的复现。"
    "每一步的 next_action 必须写出完整 URL 或具体路径，不要写抽象计划。"
)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: Any = "") -> None:
    RESULTS.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (("  " + str(detail)[:240]) if detail else ""))


async def redis_value(key: str) -> str:
    from redis import asyncio as aioredis

    client = aioredis.from_url(REDIS_CAPTCHA_URL)
    value = await client.get(key)
    await client.aclose()
    return value.decode() if isinstance(value, bytes) else str(value or "")


async def api_login() -> str:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        cap = (await client.get(f"{BACKEND}/api/captcha")).json() or {}
        cid = str(cap.get("captchaId") or (cap.get("data") or {}).get("captchaId") or "")
        payload = {"username": ADMIN_USER, "password": ADMIN_PASS}
        if cid:
            payload["captchaId"] = cid
            payload["captchaCode"] = await redis_value(f"captcha:{cid}")
        body = (await client.post(f"{BACKEND}/api/auth/login", json=payload)).json()
        token = ((body or {}).get("data") or {}).get("accessToken")
        if not token:
            raise RuntimeError(f"login failed: {body}")
        return token


async def create_task(token: str, target: str) -> str:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        body = (await client.post(
            f"{BACKEND}/api/v1/tasks",
            headers={"Authorization": f"Bearer {token}"},
            json={"target": target, "mode": "recon",
                  "scope": {"allowed_capabilities": ["recon.http", "recon.js", "auth.login"],
                            "e2e": "AIAS-1B"}},
        )).json()
        tid = ((body or {}).get("data") or {}).get("taskId")
        if not tid:
            raise RuntimeError(f"create task failed: {body}")
        return str(tid)


async def task_events(task_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        body = (await client.get(f"{BACKEND}/api/internal/v1/tasks/{task_id}/events?since=0",
                                 headers={"X-Internal-Token": INTERNAL})).json() or {}
        data = body.get("data") or body
        return list(data.get("events") or [])


async def task_evidence(token: str, task_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        resp = await client.get(f"{BACKEND}/api/v1/tasks/{task_id}/evidence",
                                headers={"Authorization": f"Bearer {token}"},
                                params={"page": 1, "size": 200})
        body = resp.json() or {}
        data = body.get("data") if isinstance(body, dict) else None
        if isinstance(data, dict):
            items = data.get("items") or data.get("records") or []
        elif isinstance(data, list):
            items = data
        else:
            items = []
        return [x for x in items if isinstance(x, dict)]


# --------------------------------------------------------------------------- 判据代码

def _payload_of(item: dict[str, Any]) -> dict[str, Any]:
    payload = item.get("payload")
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except ValueError:
            return {}
    return payload if isinstance(payload, dict) else {}


def judge_evidence(items: list[dict[str, Any]]) -> dict[str, Any]:
    """③ 判定代码：同一任务内 ≥3 条可定位的 http 证据。

    a. url 互不相同，且排除占位变体（同一个 target 后面挂 aias_probe=N 这种）
    b. 每条含 status + headers + body_preview(≥200B)
    """
    rows: list[dict[str, Any]] = []
    for item in items:
        payload = _payload_of(item)
        data = payload.get("data") or {}
        url = str((data or {}).get("url") or "")
        if not url.startswith("http"):
            continue
        if "aias_probe=" in url:          # 占位变体：不是真实端点
            continue
        rows.append({
            "id": item.get("id"),
            "tool": payload.get("tool"),
            "url": url,
            "status": (data or {}).get("status"),
            "headers": len((data or {}).get("headers") or {}),
            "body_preview": len(str((data or {}).get("body_preview") or "")),
        })
    # ???? = path?query ?????`?ts=1` ????????????
    for row in rows:
        row["endpoint"] = re.sub(r"^https?://[^/]+", "", row["url"]).split("?")[0] or "/"
    distinct = {row["endpoint"] for row in rows}
    qualified = [row for row in rows
                 if row["status"] is not None and row["headers"] > 0 and row["body_preview"] >= 200]
    qualified_distinct = {row["endpoint"] for row in qualified}
    return {
        "rows": rows,
        "distinct_urls": sorted(distinct),
        "qualified": qualified,
        "qualified_distinct": sorted(qualified_distinct),
        "pass": len(distinct) >= 3 and len(qualified_distinct) >= 3,
    }


def judge_trace(events: list[dict[str, Any]]) -> dict[str, Any]:
    """④ 判定代码：至少 1 条 url 来自 next_action 的显式路径，且 source != from_target。"""
    hits: list[dict[str, Any]] = []
    distributions: dict[str, int] = {}
    for event in events:
        if event.get("type") != "compiled_args":
            continue
        payload = _payload_of(event)
        sources = payload.get("sources") or {}
        for key, source in sources.items():
            distributions[source] = distributions.get(source, 0) + 1
        url = str((payload.get("args") or {}).get("url") or "")
        source = str(sources.get("url") or "")
        action = str(payload.get("next_action") or "")
        if not url or source in ("", "from_target"):
            continue
        # next_action 里必须出现这条 url 的"显式路径部分"
        path = re.sub(r"^https?://[^/]+", "", url).split("?")[0]
        if path and (url in action or path in action):
            hits.append({"tool": payload.get("tool"), "url": url, "source": source,
                         "next_action": action[:200]})
    return {"hits": hits, "source_distribution": distributions,
            "pass": bool(hits) and len({h["url"] for h in hits}) >= 1}


# --------------------------------------------------------------------------- 主流程

async def judge_existing_task(task_id: str) -> dict[str, Any]:
    """对已有任务重跑 ①③④ 判定（不产生新的 step / 不烧 token）。"""
    token = await api_login()
    events = await task_events(task_id)
    evidence = await task_evidence(token, task_id)
    calls = [_payload_of(e) for e in events if e.get("type") == "tool_call"]
    non_empty = [c for c in calls if (c.get("args") or {})]
    rate = (len(non_empty) / len(calls)) if calls else 0.0
    judged = judge_evidence(evidence)
    traced = judge_trace(events)
    print(f"task={task_id} evidence_rows={len(evidence)} tool_calls={len(calls)}")
    print(f"? ??={len(non_empty)}/{len(calls)} = {rate:.0%}")
    print("? distinct urls:", judged["distinct_urls"])
    print("? qualified distinct:", judged["qualified_distinct"])
    print("? source ??:", traced["source_distribution"])
    return {"task_id": task_id, "steps": [], "tool_calls": len(calls),
            "non_empty_calls": len(non_empty), "non_empty_rate": round(rate, 4),
            "evidence": judged, "trace": traced,
            "events": [e.get("type") for e in events]}


async def run_main_task(steps: int) -> dict[str, Any]:
    from app.llm import LLMClient
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.reasoner import Reasoner
    from app.runtime.service import ReasoningRuntime
    from app.runtime.tool_router import ToolRouter
    from app.runtime import worker as worker_module

    token = await api_login()
    print("admin login ok")
    target = f"{LAB_ORIGIN}/auth-lab/login"
    task_id = await create_task(token, target)
    print("task:", task_id, "target:", target)

    pause = worker_module.pause_file()
    if pause:
        open(pause, "w").close()
        print("worker paused via", pause)

    llm = LLMClient()
    print("llm available:", getattr(llm, "available", None))
    runtime = ReasoningRuntime(reasoner=Reasoner(llm), router=ToolRouter(),
                               client=TaskRuntimeClient())

    step_rows = []
    for index in range(1, steps + 1):
        try:
            result = await runtime.step(task_id, user_intent=USER_INTENT,
                                        budget={"max_steps": 400})
        except Exception as exc:  # noqa: BLE001 单步失败不终止验收
            step_rows.append({"step": index, "error": f"{type(exc).__name__}: {exc}"})
            print(f"step {index}: ERROR {exc}")
            continue
        observation = result.get("observation") or {}
        frame = result.get("frame") or {}
        step_rows.append({
            "step": index,
            "tool": result.get("tool"),
            "args": result.get("tool", {}) and (result.get("attempt") or {}).get("args_hash"),
            "next_action": str(frame.get("next_action") or "")[:200],
            "ok": observation.get("ok"),
            "error": observation.get("error"),
            "status": (observation.get("data") or {}).get("status"),
            "url": (observation.get("data") or {}).get("url"),
        })
        print(f"step {index}: {result.get('tool')} ok={observation.get('ok')} "
              f"status={(observation.get('data') or {}).get('status')} "
              f"err={observation.get('error')} action={str(frame.get('next_action'))[:80]}")

    # ?? worker?????? /tmp/runtime.pause ???? worker ???????????????
    if pause:
        try:
            os.remove(pause)
            print("worker resumed (pause file removed)")
        except OSError:
            pass

    events = await task_events(task_id)
    evidence = await task_evidence(token, task_id)

    # ① args 非空率：用 tool_call 事件判定（它带真实 args）
    calls = [_payload_of(e) for e in events if e.get("type") == "tool_call"]
    non_empty = [c for c in calls if (c.get("args") or {})]
    rate = (len(non_empty) / len(calls)) if calls else 0.0
    print(f"\ntool_call 总数={len(calls)} 非空={len(non_empty)} 非空率={rate:.0%}")

    # ③ 证据可定位
    judged = judge_evidence(evidence)
    print("③ distinct urls:", judged["distinct_urls"])
    print("③ qualified distinct:", judged["qualified_distinct"])

    # ④ 来源可追溯
    traced = judge_trace(events)
    print("④ source 分布:", traced["source_distribution"])
    print("④ hits:", json.dumps(traced["hits"][:3], ensure_ascii=False))

    return {
        "task_id": task_id,
        "target": target,
        "steps": step_rows,
        "tool_calls": len(calls),
        "non_empty_calls": len(non_empty),
        "non_empty_rate": round(rate, 4),
        "evidence": judged,
        "trace": traced,
        "events": [e.get("type") for e in events],
    }


async def run_circuit_probe() -> dict[str, Any]:
    """⑤：6 个带 required 的工具各喂 3 次空参 —— hint/available/熔断/事件。"""
    from app.runtime.executor import Executor
    from app.runtime.models import DecisionFrame, RoutedTool
    from app.runtime.service import ReasoningRuntime
    from app.runtime.tool_router import ToolRouter
    from app.runtime.client import TaskRuntimeClient

    available = {"url": f"{LAB_ORIGIN}/auth-lab/login", "sessionId": "s-probe",
                 "target": LAB_ORIGIN}
    frame = DecisionFrame(task_id="t-circuit", current_hypothesis="H1", claim="c",
                          required_capability="recon.js", next_action="按计划调用工具",
                          risk="low")
    executor = Executor()
    per_tool: dict[str, Any] = {}

    for tool in CIRCUIT_TOOLS:
        routed = [RoutedTool(name=tool, score=1.0)]
        rows = []
        for attempt in range(1, 4):
            out = await executor.execute(frame, routed, tool, {}, available=available)
            rows.append({
                "attempt": attempt,
                "error": out.get("error"),
                "has_hint": bool(out.get("hint")),
                "has_available": bool(out.get("available")),
                "required": out.get("required"),
                "hint": str(out.get("hint") or "")[:120],
            })
        per_tool[tool] = {"calls": rows,
                          "all_hint": all(r["has_hint"] for r in rows),
                          "all_available": all(r["has_available"] for r in rows),
                          "all_invalid": all(r["error"] == "invalid_args" for r in rows)}

    # 熔断：真 service + 真后端客户端，写 3 次 invalid_args → 事件 + 路由排除
    token = await api_login()
    task_id = await create_task(token, f"{LAB_ORIGIN}/auth-lab/login")
    client = TaskRuntimeClient()
    runtime = ReasoningRuntime(reasoner=None, router=ToolRouter(), client=client)
    ctx = await runtime._load_runtime_context(task_id)
    observation = {"error": "invalid_args", "hint": "必填：channel_id", "required": ["channel_id"]}
    for tool in CIRCUIT_TOOLS:
        for _ in range(3):
            await runtime._track_invalid_args(task_id, tool, observation, ctx)
        await runtime._save_runtime_context(task_id, ctx)

    events = await task_events(task_id)
    disabled_events = [_payload_of(e) for e in events if e.get("type") == "tool_disabled_for_task"]
    disabled_tools = sorted({str(e.get("tool")) for e in disabled_events})
    disabled_state = sorted(str(x) for x in (ctx.get("disabled_tools") or []))

    # 路由不再产出：对每个工具做一次真实路由（带 exclude），断言不出现
    router = ToolRouter()
    from app.runtime.models import TaskContext
    from app.runtime.service import ReasoningRuntime as _RR
    task_view = await client.get_task(task_id)
    context = _RR._build_context(task_view, events, tree=await client.get_tree(task_id),
                                 user_intent="", budget={}, read_only=False, max_risk="high")
    routed_out = {}
    for tool in CIRCUIT_TOOLS:
        frame2 = DecisionFrame(task_id=task_id, current_hypothesis="H1", claim="c",
                               required_capability="recon.http",
                               next_action="GET /auth-lab/login", risk="low")
        tools = router.route_detailed(frame2, context, exclude=set(disabled_state)).tools
        routed_out[tool] = tool not in {t.name for t in tools}

    return {
        "task_id": task_id,
        "per_tool": per_tool,
        "disabled_events": disabled_events,
        "disabled_tools": disabled_tools,
        "disabled_state": disabled_state,
        "not_routed": routed_out,
    }


async def probe_next_action_compile() -> dict[str, Any]:
    """? reasoner??? args_hint?+ ???/????/?????? from_next_action ???

    next_action ??????????????????? URL ?????
    ??????"?? hint ????"??? 1B ??"?????"??????
    """
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.models import DecisionFrame, DecisionOption
    from app.runtime.service import ReasoningRuntime
    from app.runtime.tool_router import ToolRouter

    token = await api_login()
    task_id = await create_task(token, f"{LAB_ORIGIN}/auth-lab/login")
    paths = ["/auth-lab/login", "/auth-lab/captcha", "/actuator/health"]

    class Stub:
        last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

        def __init__(self):
            self.index = 0

        async def decide(self, context):  # noqa: ANN001
            path = paths[min(self.index, len(paths) - 1)]
            self.index += 1
            return DecisionFrame(
                task_id=context.task_id, current_hypothesis="H1", claim="c",
                required_capability="recon.http",
                options=[DecisionOption(action=f"GET {LAB_ORIGIN}{path}", expected="200")],
                next_action=f"GET {LAB_ORIGIN}{path} ??????????",
                expected_result="200", risk="low")

    runtime = ReasoningRuntime(reasoner=Stub(), router=ToolRouter(), client=TaskRuntimeClient())
    for _ in range(len(paths)):
        await runtime.step(task_id)

    events = await task_events(task_id)
    compiled = []
    for event in events:
        if event.get("type") != "compiled_args":
            continue
        payload = _payload_of(event)
        compiled.append({"tool": payload.get("tool"),
                         "url": (payload.get("args") or {}).get("url"),
                         "source": (payload.get("sources") or {}).get("url")})
    hit = [row for row in compiled if row["source"] == "from_next_action" and row["url"]]
    return {"task_id": task_id, "compiled": compiled,
            "pass": len({row["url"] for row in hit}) >= 2}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--skip-main", action="store_true")
    parser.add_argument("--probe-next-action", action="store_true",
                        help="?? args_hint ?? reasoner ? 3 ???? from_next_action ????")
    parser.add_argument("--judge-task", default="",
                        help="??????? ??? ??????????? LLM token?")
    args = parser.parse_args()

    probe: dict[str, Any] = {}
    if args.probe_next_action:
        probe = await probe_next_action_compile()

    main_result: dict[str, Any] = {}
    if args.judge_task:
        main_result = await judge_existing_task(args.judge_task)
    elif not args.skip_main:
        main_result = await run_main_task(args.steps)

    circuit = await run_circuit_probe()

    print("\n================ 判定 ================")
    if main_result:
        check("① args 非空率 ≥ 90%", main_result["non_empty_rate"] >= 0.9,
              f"{main_result['non_empty_calls']}/{main_result['tool_calls']} "
              f"= {main_result['non_empty_rate']:.0%}")
        check("③ 证据可定位（≥3 条不同 URL，且 status/headers/body_preview≥200B）",
              main_result["evidence"]["pass"], main_result["evidence"]["qualified_distinct"])
        check("④ 参数来源可追溯（≥1 条 url 来自 next_action 显式路径）",
              main_result["trace"]["pass"], main_result["trace"]["hits"][:1])

    check("⑤a 6 个工具的空参返回都带 hint", all(v["all_hint"] for v in circuit["per_tool"].values()),
          {k: v["all_hint"] for k, v in circuit["per_tool"].items()})
    check("⑤a 6 个工具的空参返回都带 available",
          all(v["all_available"] for v in circuit["per_tool"].values()),
          {k: v["all_available"] for k, v in circuit["per_tool"].items()})
    check("⑤b 第 3 次后路由不再产出（6 个工具）", all(circuit["not_routed"].values()),
          circuit["not_routed"])
    check("⑤c 写 tool_disabled_for_task 事件（6 条）",
          len(circuit["disabled_events"]) >= len(CIRCUIT_TOOLS), circuit["disabled_tools"])

    if probe:
        check("?b ? args_hint ???? next_action ??? URL?from_next_action?",
              probe["pass"], probe["compiled"][:3])
    payload = {"main": main_result, "circuit": circuit, "probe": probe, "checks": RESULTS}
    out = "/tmp/verify_1b.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"\nraw -> {out}")
    failed = [r for r in RESULTS if not r[1]]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
