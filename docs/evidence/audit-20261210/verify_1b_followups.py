"""1B 追问数据：③ 自主发现能力（A/B 各 3 次）+ ④ hint 来源分类 + ⑤ 熔断作用域。

不改产品代码，只跑数据。

用法（容器内）：
    # A：不喂 user_instruction，默认能力（只 recon.http + auth.login）
    python /tmp/fu.py --mode auto --runs 3 --caps http,login
    # B：不喂 user_instruction，但允许 browser/crawl/链接提取类能力
    python /tmp/fu.py --mode auto --runs 3 --caps http,browser,js,login
    # ④：对已有 12 步任务做 hint 来源分类（需要知道当时的 user_intent 文本）
    python /tmp/fu.py --mode hint-sources --task <TASK_ID> --intent-text "..."
    # ⑤：任务 A 触发熔断 → 新任务 B 里该工具是否可用
    python /tmp/fu.py --mode circuit-scope
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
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

CAP_MAP = {
    "http": "recon.http", "browser": "recon.browser", "js": "recon.js",
    "login": "auth.login", "idor": "authz.idor",
}


def check(name: str, ok: bool, detail: Any = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (("  " + str(detail)[:300]) if detail else ""))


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


async def create_task(token: str, caps: list[str], target: str | None = None) -> str:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        body = (await client.post(
            f"{BACKEND}/api/v1/tasks",
            headers={"Authorization": f"Bearer {token}"},
            json={"target": target or f"{LAB_ORIGIN}/auth-lab/login", "mode": "recon",
                  "scope": {"allowed_capabilities": caps, "e2e": "AIAS-1B-FU"}},
        )).json()
        tid = ((body or {}).get("data") or {}).get("taskId")
        if not tid:
            raise RuntimeError(f"create task failed: {body}")
        return str(tid)


async def task_events(task_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        body = (await client.get(f"{BACKEND}/api/internal/v1/tasks/{task_id}/events?since=0",
                                 headers={"X-Internal-Token": INTERNAL})).json() or {}
        return list((body.get("data") or body).get("events") or [])


def payload_of(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except ValueError:
            return {}
    return payload if isinstance(payload, dict) else {}


def endpoint_of(url: str) -> str:
    return re.sub(r"^https?://[^/]+", "", str(url or "")).split("?")[0] or "/"


def collect(events: list[dict[str, Any]]) -> dict[str, Any]:
    """从事件里统计：端点集合（path 归一化）/ 合格证据 / 工具分布 / compiled 的 sources。"""
    rows = []
    for event in events:
        if event.get("type") != "observation":
            continue
        payload = payload_of(event)
        observation = payload.get("observation") or {}
        data = observation.get("data") or {}
        url = str(data.get("url") or "")
        if not url.startswith("http") or "aias_probe=" in url:
            continue
        rows.append({
            "tool": payload.get("tool") or observation.get("tool"),
            "url": url,
            "endpoint": endpoint_of(url),
            "status": data.get("status"),
            "headers": len(data.get("headers") or {}),
            "body_preview": len(str(data.get("body_preview") or "")),
        })
    qualified = [r for r in rows
                 if r["status"] is not None and r["headers"] > 0 and r["body_preview"] >= 200]
    calls = [payload_of(e) for e in events if e.get("type") == "tool_call"]
    compiled = [payload_of(e) for e in events if e.get("type") == "compiled_args"]
    return {
        "endpoints": sorted({r["endpoint"] for r in rows}),
        "endpoint_count": len({r["endpoint"] for r in rows}),
        "qualified_endpoints": sorted({r["endpoint"] for r in qualified}),
        "qualified_count": len({r["endpoint"] for r in qualified}),
        "tools": sorted({str(c.get("tool")) for c in calls if c.get("tool")}),
        "tool_calls": len(calls),
        "rows": rows[:30],
        "compiled_sources": [c.get("sources") or {} for c in compiled],
    }


async def run_auto(token: str, caps: list[str], steps: int, tag: str,
                   intent: str = "") -> dict[str, Any]:
    from app.llm import LLMClient
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.reasoner import Reasoner
    from app.runtime.service import ReasoningRuntime
    from app.runtime.tool_router import ToolRouter
    from app.runtime import worker as worker_module

    task_id = await create_task(token, caps)
    pause = worker_module.pause_file()
    if pause:
        open(pause, "w").close()
    runtime = ReasoningRuntime(reasoner=Reasoner(LLMClient()), router=ToolRouter(),
                               client=TaskRuntimeClient())
    tools_by_step = []
    for index in range(1, steps + 1):
        try:
            result = await runtime.step(task_id, user_intent=intent,
                                        budget={"max_steps": 400})
            tools_by_step.append(result.get("tool"))
        except Exception as exc:  # noqa: BLE001
            tools_by_step.append(f"ERROR:{type(exc).__name__}")
    if pause:
        try:
            os.remove(pause)
        except OSError:
            pass
    events = await task_events(task_id)
    stats = collect(events)
    stats.update({"tag": tag, "task_id": task_id, "caps": caps, "intent": intent[:400],
                  "tools_by_step": tools_by_step})
    print(f"[{tag}] task={task_id} caps={caps}")
    print(f"  endpoints({stats['endpoint_count']}): {stats['endpoints']}")
    print(f"  qualified({stats['qualified_count']}): {stats['qualified_endpoints']}")
    print(f"  tools: {stats['tools']}  calls={stats['tool_calls']}")
    print(f"  tools_by_step: {tools_by_step}")
    return stats


def classify_hint_sources(compiled: list[dict[str, Any]], intent_text: str,
                          observation_urls: set[str]) -> dict[str, Any]:
    """把 from_hint 的每个值分到 three buckets。

    from_user_instruction：该值（或其 path）逐字出现在 user_instruction 里
    from_decision_frame：模型自己产出、且不在 user_instruction 里
    from_other：能追到上一步 observation（模型复述了观察到的 URL），既不是"纯原创"也不是"外部注入"
    """
    buckets = {"from_decision_frame": 0, "from_user_instruction": 0, "from_other": 0}
    detail = []
    for sources in compiled:
        for key, source in (sources or {}).items():
            if source != "from_hint":
                continue
            # 值本身不在 sources 里，只能看这一步整体：用 args 匹配（见调用方）
    return {"buckets": buckets, "note": "use classify_values"}


def classify_values(args_and_sources: list[dict[str, Any]], intent_text: str,
                    observation_urls: set[str]) -> dict[str, Any]:
    buckets = {"from_decision_frame": [], "from_user_instruction": [], "from_other": []}
    for item in args_and_sources:
        args = item.get("args") or {}
        sources = item.get("sources") or {}
        url = str(args.get("url") or "")
        if sources.get("url") != "from_hint":
            continue
        path = endpoint_of(url)
        if intent_text and (url in intent_text or (path and path in intent_text)):
            buckets["from_user_instruction"].append(url)
        elif url in observation_urls:
            buckets["from_other"].append(url)
        else:
            buckets["from_decision_frame"].append(url)
    return {k: {"count": len(v), "urls": sorted(set(v))} for k, v in buckets.items()}


async def hint_sources(task_id: str, intent_text: str) -> dict[str, Any]:
    events = await task_events(task_id)
    compiled = [payload_of(e) for e in events if e.get("type") == "compiled_args"]
    obs_urls = set()
    for event in events:
        if event.get("type") != "observation":
            continue
        data = (payload_of(event).get("observation") or {}).get("data") or {}
        if data.get("url"):
            obs_urls.add(str(data["url"]))
    result = classify_values(compiled, intent_text, obs_urls)
    print("④ hint 来源分类（只看 sources.url == from_hint 的条目）：")
    for bucket, info in result.items():
        print(f"  {bucket:24s} {info['count']:3d}  {info['urls'][:6]}")
    total = sum(info["count"] for info in result.values())
    print(f"  合计 {total} 条；扣除 from_user_instruction 后 = "
          f"{total - result['from_user_instruction']['count']}")
    return {"task_id": task_id, "buckets": result, "total": total,
            "excluding_user_instruction": total - result["from_user_instruction"]["count"]}


async def circuit_scope() -> dict[str, Any]:
    """任务 A 触发熔断 → 新任务 B 里该工具是否可用（验证作用域）。"""
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.models import DecisionFrame, RoutedTool
    from app.runtime.service import ReasoningRuntime
    from app.runtime.tool_router import ToolRouter

    token = await api_login()
    tool = "pivot_exec"

    task_a = await create_task(token, ["network.pivot"])
    client = TaskRuntimeClient()
    runtime = ReasoningRuntime(router=ToolRouter(), client=client)
    ctx_a = await runtime._load_runtime_context(task_a)
    observation = {"error": "invalid_args", "hint": "必填：channel_id", "required": ["channel_id"]}
    for _ in range(3):
        await runtime._track_invalid_args(task_a, tool, observation, ctx_a)
    await runtime._save_runtime_context(task_a, ctx_a)

    ctx_a_after = await runtime._load_runtime_context(task_a)
    events_a = await task_events(task_a)
    disabled_events = [payload_of(e) for e in events_a if e.get("type") == "tool_disabled_for_task"]

    task_b = await create_task(token, ["network.pivot"])
    ctx_b = await runtime._load_runtime_context(task_b)

    # B 里独立记账：同一个工具应可用（context 初始为空）
    streak_b = (ctx_b.get("invalid_args_streak") or {})
    disabled_b = [str(x) for x in (ctx_b.get("disabled_tools") or [])]

    frame = DecisionFrame(task_id=task_b, current_hypothesis="H1", claim="c",
                          required_capability="network.pivot",
                          next_action="GET /auth-lab/login", risk="low")
    router = ToolRouter()
    task_view = await client.get_task(task_b)
    context = runtime._build_context(task_view, await task_events(task_b),
                                     tree=await client.get_tree(task_b),
                                     user_intent="", budget={}, read_only=False, max_risk="high")
    routed_b = [t.name for t in router.route_detailed(frame, context, exclude=set(disabled_b)).tools]
    routed_a = [t.name for t in router.route_detailed(frame, context,
                                                      exclude=set(ctx_a_after.get("disabled_tools") or [])).tools]

    print("⑤ 熔断作用域：")
    print(f"  A disabled_tools = {ctx_a_after.get('disabled_tools')}  events={len(disabled_events)}")
    print(f"  B disabled_tools = {disabled_b}  streak={streak_b}")
    print(f"  {tool} 在 A 的路由表: {tool in routed_a} / 在 B 的路由表: {tool in routed_b}")
    check("① 熔断是本任务级（A 禁用）", tool not in routed_a)
    check("② 新任务 B 自动恢复（B 可用）", tool in routed_b)
    check("③ B 里没有遗产 disabled_tools", disabled_b == [])

    # 在 A 里真跑一步（桩 reasoner，不烧 token），看 tool_route 是否写明了排除原因
    class _Stub:
        last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

        async def decide(self, context):  # noqa: ANN001
            return DecisionFrame(task_id=context.task_id, current_hypothesis="H1", claim="c",
                                 required_capability="network.pivot",
                                 next_action="GET /auth-lab/login 观察入口代理", risk="low")

    step_runtime = ReasoningRuntime(reasoner=_Stub(), router=ToolRouter(), client=client)
    try:
        await step_runtime.step(task_a)
    except Exception as exc:  # noqa: BLE001 路由为空也可能，事件照样写
        print(f"  (step in A raised {type(exc).__name__}: {exc})")
    events_a2 = await task_events(task_a)
    reasons, excluded = [], []
    for event in events_a2:
        if event.get("type") == "tool_route":
            payload = payload_of(event)
            excluded = payload.get("excluded_by_circuit") or excluded
            reasons += [str(r) for r in (payload.get("filtered_reasons") or [])
                        if "disabled" in str(r)]
    print(f"  A 的 tool_route.excluded_by_circuit = {excluded}")
    print(f"  A 的 tool_route 排除原因样例 = {reasons[:3]}")

    # 模型能不能"看见"原因：检查 reasoner 的 prompt payload 里有没有这条信息
    from app.runtime.reasoner import build_prompt_payload

    prompt_blob = json.dumps(build_prompt_payload(context), ensure_ascii=False)
    visible = "disabled" in prompt_blob
    print(f"  模型 prompt 里能看到 disabled 原因: {visible}")
    return {"task_a": task_a, "task_b": task_b,
            "a_disabled": ctx_a_after.get("disabled_tools") or [],
            "b_disabled": disabled_b, "in_a": tool in routed_a, "in_b": tool in routed_b}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["auto", "hint-sources", "circuit-scope"], default="auto")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--caps", default="http,login")
    parser.add_argument("--task", default="")
    parser.add_argument("--intent-text", default="")
    parser.add_argument("--intent-file", default="", help="???? user_instruction???????????")
    args = parser.parse_args()

    if args.intent_file:
        args.intent_text = pathlib.Path(args.intent_file).read_text(encoding="utf-8").strip()
    out: dict[str, Any] = {"mode": args.mode, "intent": args.intent_text[:400]}
    if args.mode == "auto":
        caps = [CAP_MAP[x.strip()] for x in args.caps.split(",") if x.strip()]
        token = await api_login()
        runs = []
        for index in range(1, args.runs + 1):
            runs.append(await run_auto(token, caps, args.steps, f"run{index}",
                                       intent=args.intent_text))
        out["runs"] = runs
        counts = [r["endpoint_count"] for r in runs]
        quals = [r["qualified_count"] for r in runs]
        print(f"\n端点数量分布 {counts}（min={min(counts)} max={max(counts)}）")
        print(f"合格条数分布 {quals}（min={min(quals)} max={max(quals)}）")
        out["distribution"] = {"endpoints": counts, "qualified": quals}
    elif args.mode == "hint-sources":
        out["hint"] = await hint_sources(args.task, args.intent_text)
    else:
        out["circuit"] = await circuit_scope()

    path = f"/tmp/fu-{args.mode}.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    print(f"\nraw -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
