"""
Agent 路由（Phase 5：后台任务化）。

新增 6 个接口（用户隔离，user_id 在 URL 里）：
- POST   /api/v1/agent/users/{user_id}/start                创建任务（立即返回 task_id）
- GET    /api/v1/agent/users/{user_id}/tasks                列任务
- GET    /api/v1/agent/users/{user_id}/tasks/{task_id}      任务详情
- GET    /api/v1/agent/users/{user_id}/tasks/{task_id}/events  拉事件（重连补齐）
- GET    /api/v1/agent/users/{user_id}/tasks/{task_id}/stream  SSE 订阅
- DELETE /api/v1/agent/users/{user_id}/tasks/{task_id}      删任务

保留旧接口（兼容）：
- POST   /api/v1/agent/run                        （SSE 直连，切路由会断）
- POST   /api/v1/agent/{agent_id}/intervene        （旧干预）

BYOK：请求头 X-User-Provider / X-User-Api-Key / X-User-Model / X-User-Base-Url
由 backend 转发时注入；未提供时回落到服务端 env 全局凭据。
"""
import asyncio
import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.planner import run_agent, run_agent_in_background, push_intervention
from app.agent.task_registry import get_registry
from app.agents import runner as pentest_runner
from app.agents import planning as branch_planner
from app.agents.attack_chain import build_chain
from app.agents.authz import jwt_toolkit
from app.agents.business import planner as business_planner
from app.agents.dag_view import build_graph, empty_graph
from app.agents.persister import DagPersister
from app.agents.reflection import deterministic_reflection
from app.providers.context import UserCredentials, use as use_user_creds

logger = logging.getLogger(__name__)

router = APIRouter()


# =====================================================
# 请求模型
# =====================================================

class AgentRunRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048, description="目标 URL")
    hint: str = Field(default="", max_length=2000, description="用户意图/重点关注")
    mode: str = Field(
        default="auto",
        description="recon(30) | auto(150) | guided(200) | deep(300) | continuous(无上限,2h)",
    )


class InterveneRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000, description="用户干预指令")


class ResumeRequest(BaseModel):
    resumeType: str = Field(default="captcha", description="captcha | high_risk | extra_account")
    payload: dict = Field(default_factory=dict, description="恢复数据（如 captchaCode）")


# =====================================================
# 工具
# =====================================================

def _extract_user_creds(request: Request) -> UserCredentials:
    return UserCredentials(
        provider=request.headers.get("X-User-Provider") or None,
        api_key=request.headers.get("X-User-Api-Key") or None,
        base_url=request.headers.get("X-User-Base-Url") or None,
        model=request.headers.get("X-User-Model") or None,
    )


def _sse_pack(event: dict) -> str:
    """SSE 帧：data: <json>\\n\\n"""
    return "data: " + json.dumps(event, ensure_ascii=False, default=str) + "\n\n"


def _sse_headers() -> dict:
    return {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }


# =====================================================
# Phase 5 新接口
# =====================================================

@router.post("/api/v1/agent/users/{user_id}/start")
async def start_task(user_id: int, req: AgentRunRequest, request: Request):
    """
    创建任务，立即返回 task_id。
    任务在后台 asyncio.Task 里跑，不依赖 HTTP 连接。
    """
    creds = _extract_user_creds(request)
    registry = get_registry()

    # 校验用户 key 是否提供（严格 BYOK）
    if not creds.api_key:
        return {
            "code": 400,
            "message": "未配置 API Key，请到「AI 设置」添加你的 Key（BYOK）",
            "data": None,
        }

    # 创建任务
    task = registry.create_task(
        user_id=user_id,
        url=req.url,
        hint=req.hint,
        mode=req.mode,
    )

    # 后台启动
    bg = asyncio.create_task(run_agent_in_background(registry, task, creds))
    task.asyncio_task = bg

    logger.info("Agent 任务已创建 task_id=%s user_id=%s", task.task_id, user_id)

    return {
        "code": 200,
        "message": "ok",
        "data": {
            "task_id": task.task_id,
            "state": task.state,
            "created_at": task.created_at,
        },
    }


@router.get("/api/v1/agent/users/{user_id}/tasks")
async def list_tasks(user_id: int):
    """列当前用户所有任务"""
    registry = get_registry()
    tasks = registry.list_by_user(user_id)
    # 按创建时间倒序
    tasks.sort(key=lambda t: t.created_at, reverse=True)
    return {
        "code": 200,
        "message": "ok",
        "data": [
            {
                "task_id": t.task_id,
                "url": t.url,
                "hint": t.hint,
                "mode": t.mode,
                "state": t.state,
                "created_at": t.created_at,
                "updated_at": t.updated_at,
                "events_count": len(t.events),
                "has_report": bool(t.report),
            }
            for t in tasks
        ],
    }


@router.get("/api/v1/agent/users/{user_id}/tasks/{task_id}")
async def get_task(user_id: int, task_id: str):
    """任务详情（不含 events，避免响应过大）"""
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    return {
        "code": 200,
        "message": "ok",
        "data": {
            "task_id": task.task_id,
            "url": task.url,
            "hint": task.hint,
            "mode": task.mode,
            "state": task.state,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
            "events_count": len(task.events),
            "report": task.report,
            "report_kind": task.report_kind,
            "report_id": task.report_id,
            "error": task.error,
            "hypotheses": task.hypotheses,
            "playbook": task.playbook,
            "resume_mode": task.resume_mode,
            "playbook_cursor": task.playbook_cursor,
        },
    }


@router.get("/api/v1/agent/users/{user_id}/tasks/{task_id}/events")
async def get_events(user_id: int, task_id: str, since: int = 0):
    """拉历史事件（since=N 表示从第 N 条开始）"""
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    events = task.events[since:]
    return {
        "code": 200,
        "message": "ok",
        "data": {
            "events": events,
            "next_since": since + len(events),
            "state": task.state,
            "total": len(task.events),
        },
    }


@router.get("/api/v1/agent/users/{user_id}/tasks/{task_id}/stream")
async def stream_task(user_id: int, task_id: str, since: int = 0):
    """
    SSE 订阅任务事件流。
    - 断线重连时带 since=N 补齐历史
    - 任务已结束时补完历史立即结束
    - 任务运行中则轮询 registry 推送新事件
    """
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        async def err_gen():
            yield _sse_pack({"type": "error", "content": "task not found"})
            yield _sse_pack({"type": "done"})
        return StreamingResponse(err_gen(), media_type="text/event-stream", headers=_sse_headers())

    async def event_stream():
        try:
            # 1. 补历史
            sent = 0
            snapshot = list(task.events)
            for ev in snapshot[since:]:
                yield _sse_pack(ev)
            sent = len(snapshot)

            # 2. 已完成 → 直接结束
            if task.state != "running":
                yield _sse_pack({"type": "done", "state": task.state})
                return

            # 3. 运行中 → 轮询推送
            while task.state == "running":
                await asyncio.sleep(0.5)
                current = list(task.events)
                if len(current) > sent:
                    for ev in current[sent:]:
                        yield _sse_pack(ev)
                    sent = len(current)

            # 4. 推最后残留
            current = list(task.events)
            if len(current) > sent:
                for ev in current[sent:]:
                    yield _sse_pack(ev)

            yield _sse_pack({"type": "done", "state": task.state})
        except Exception as e:
            logger.exception("stream_task 异常 task_id=%s", task_id)
            yield _sse_pack({"type": "error", "content": f"{type(e).__name__}: {e}"})
            yield _sse_pack({"type": "done"})

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=_sse_headers())


@router.delete("/api/v1/agent/users/{user_id}/tasks/{task_id}")
async def delete_task(user_id: int, task_id: str):
    """删除任务（内存 + JSON）"""
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    ok = registry.delete(task_id)
    return {"code": 200 if ok else 500, "message": "ok" if ok else "delete failed", "data": None}


@router.post("/api/v1/agent/users/{user_id}/tasks/{task_id}/resume")
async def resume_task(user_id: int, task_id: str, req: ResumeRequest):
    """恢复暂停的任务：captcha/high_risk/extra_account。"""
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    if task.paused_at is None:
        return {"code": 400, "message": "task is not paused", "data": {"state": task.state}}
    ok = registry.mark_resumed(task_id, {
        "resumeType": req.resumeType,
        "payload": req.payload or {},
    })
    return {
        "code": 200 if ok else 500,
        "message": "ok" if ok else "resume failed",
        "data": {"taskId": task_id, "resumed": bool(ok)},
    }


@router.get("/api/v1/agent/users/{user_id}/tasks/{task_id}/tree")
async def get_tree(user_id: int, task_id: str):
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    return {"code": 200, "message": "ok",
            "data": {"task_id": task_id, "tree": registry.get_tree(task_id)}}


@router.get("/api/v1/agent/users/{user_id}/tasks/{task_id}/pause-info")
async def get_pause_info(user_id: int, task_id: str):
    """查询任务暂停详情（前端渲染暂停卡片）。"""
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    info = registry.pause_info(task_id)
    if info is None:
        return {"code": 200, "message": "not paused", "data": None}
    return {"code": 200, "message": "ok", "data": info}


@router.post("/api/v1/agent/users/{user_id}/tasks/{task_id}/restart")
async def restart_task(user_id: int, task_id: str, request: Request):
    """M9.7: 从断点恢复任务（仅 playbook 非空且任务已结束）。"""
    creds = _extract_user_creds(request)
    if not creds.api_key:
        return {"code": 400, "message": "未配置 API Key（BYOK）", "data": None}
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    if task.state == "running":
        return {"code": 400, "message": "task is still running, stop it first", "data": {"state": task.state}}
    if not task.playbook:
        return {"code": 400, "message": "no playbook to resume", "data": None}
    ok = registry.restart_task(task_id)
    if not ok:
        return {"code": 500, "message": "restart failed", "data": None}
    bg = asyncio.create_task(run_agent_in_background(registry, task, creds))
    task.asyncio_task = bg
    return {
        "code": 200, "message": "ok",
        "data": {
            "task_id": task_id,
            "state": task.state,
            "cursor": task.playbook_cursor,
            "completedCount": sum(1 for s in task.playbook if s.get("stepStatus") == "completed"),
        },
    }


@router.post("/api/v1/agent/users/{user_id}/tasks/{task_id}/stop")
async def stop_task(user_id: int, task_id: str):
    """主动停止任务（调 asyncio.Task.cancel）"""
    registry = get_registry()
    task = registry.get(task_id)
    if task is None or task.user_id != user_id:
        return {"code": 404, "message": "task not found", "data": None}
    if task.state not in ("running", "paused", "planning", "finalizing"):
        return {"code": 200, "message": "task already ended", "data": {"state": task.state}}
    registry.set_stop_requested(task_id, "用户主动停止")
    ok = registry.cancel_task(task_id)
    if not ok:
        return {"code": 500, "message": "cancel failed", "data": None}
    # cancel 是异步的：状态会在 run_agent_in_background 的 except CancelledError 里更新
    # 这里乐观标记（如果任务已经响应 cancel，状态会变成 stopped）
    registry.mark_stopped(task_id, "用户主动停止")
    return {"code": 200, "message": "ok", "data": {"state": "stopped"}}


# =====================================================
# 旧接口（兼容，保留）
# =====================================================

@router.post("/api/v1/agent/run")
async def agent_run(req: AgentRunRequest, request: Request):
    """AI 一键渗透测试（SSE 直连）—— 兼容旧前端，切路由会断。"""
    creds = _extract_user_creds(request)

    async def event_stream():
        try:
            with use_user_creds(creds):
                async for event in run_agent(req.url, req.hint, req.mode):
                    yield _sse_pack(event)
        except Exception as e:
            logger.exception("Agent stream error")
            yield _sse_pack({"type": "error", "content": f"{type(e).__name__}: {e}"})
            yield _sse_pack({"type": "done"})

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=_sse_headers())


@router.post("/api/v1/agent/{agent_id}/intervene")
async def agent_intervene(agent_id: str, req: InterveneRequest):
    """旧干预接口（agent_id 未统一时使用）"""
    ok = push_intervention(agent_id, req.message)
    if not ok:
        return {"code": 404, "message": f"agent {agent_id} not found or finished", "data": None}
    return {"code": 200, "message": "ok", "data": {"agent_id": agent_id}}


# =====================================================
# 6.0 四 Agent 闭环（CP-1 折扣补齐：Orchestrator 生产入口）
# =====================================================

class PentestStartRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048, description="目标 URL")
    hint: str = Field(default="", max_length=4000, description="用户自然语言测试要求")
    maxExploits: int = Field(default=0, ge=0, le=1000, description="最多执行 intent 数；0=不限，由全工具 Agent 持续到用户停止")
    taskName: str | None = Field(default=None, max_length=128)
    assetType: str = Field(default="sandbox", pattern="^(sandbox|real)$")
    authorizationRef: str | None = Field(default=None, max_length=255)
    maxBranches: int = Field(default=3, ge=1, le=6, description="每个 intent 最多验证分支数")
    reflection: bool = Field(default=False, description="失败后是否跑 ReflectionAgent 复盘（默认关，省 LLM 调用）")


@router.post("/api/v1/agent/users/{user_id}/pentest/start")
async def start_pentest(user_id: int, req: PentestStartRequest, request: Request):
    """创建 backend 任务 + 启动四 Agent 闭环（异步，立即返回 task_id）。"""
    if req.assetType == "real" and not (req.authorizationRef or "").strip():
        # 平台无法核验授权凭证，只记录提示，不拦截
        logger.warning("real asset without authorizationRef: user=%s url=%s", user_id, req.url)
    creds = _extract_user_creds(request)
    if not creds.api_key:
        return {"code": 400, "message": "未配置 API Key（BYOK）", "data": None}

    try:
        run = await pentest_runner.start_pentest(
            url=req.url,
            user_id=user_id,
            creds=creds,
            max_exploits=req.maxExploits,
            task_name=req.taskName,
            asset_type=req.assetType,
            authorization_ref=req.authorizationRef,
            hint=req.hint,
            max_branches=req.maxBranches,
            reflection=req.reflection,
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("启动四 Agent 任务失败")
        return {"code": 500, "message": f"{type(e).__name__}: {e}", "data": None}

    logger.info("四 Agent 任务 task_id=%s user_id=%s", run.task_id, user_id)
    return {"code": 200, "message": "ok", "data": {k: v for k, v in run.snapshot().items() if k != "events"}}


@router.get("/api/v1/agent/users/{user_id}/pentest")
async def list_pentest(user_id: int):
    """当前用户的四 Agent 任务列表（队列/历史）。"""
    runs = sorted(pentest_runner.list_runs(user_id), key=lambda r: r.started_at, reverse=True)
    return {
        "code": 200,
        "message": "ok",
        "data": [{k: v for k, v in r.snapshot().items() if k != "events"} for r in runs],
    }


def _owned_run(user_id: int, task_id: int):
    run = pentest_runner.get_run(task_id)
    if run is None or run.user_id != user_id:
        return None
    return run


@router.get("/api/v1/agent/users/{user_id}/pentest/strategy")
async def pentest_strategy(user_id: int):
    """CP-9.3：专家策略元数据（规则层/信号层/分支权重），只读。"""
    from app.agents.strategy import build_strategy
    return {"code": 200, "message": "ok", "data": build_strategy()}


@router.get("/api/v1/agent/users/{user_id}/pentest/{task_id}")
async def get_pentest(user_id: int, task_id: int, since: int = 0):
    run = _owned_run(user_id, task_id)
    if run is None:
        return {"code": 404, "message": "pentest task not found", "data": None}
    return {"code": 200, "message": "ok", "data": run.snapshot(since)}


@router.get("/api/v1/agent/users/{user_id}/pentest/{task_id}/stream")
async def stream_pentest(user_id: int, task_id: int, since: int = 0):
    """SSE 订阅四 Agent 事件（finding_created / done 等）。"""
    run = _owned_run(user_id, task_id)
    if run is None:
        async def err_gen():
            yield _sse_pack({"type": "error", "content": "pentest task not found"})
            yield _sse_pack({"type": "done"})
        return StreamingResponse(err_gen(), media_type="text/event-stream", headers=_sse_headers())

    async def event_stream():
        sent = since
        while True:
            snapshot = list(run.events)
            while sent < len(snapshot):
                yield _sse_pack(snapshot[sent])
                sent += 1
            if run.state != "running" and sent >= len(run.events):
                yield _sse_pack({"type": "done", "state": run.state})
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=_sse_headers())


@router.post("/api/v1/agent/users/{user_id}/pentest/{task_id}/stop")
async def stop_pentest(user_id: int, task_id: int):
    run = _owned_run(user_id, task_id)
    if run is None:
        return {"code": 404, "message": "pentest task not found", "data": None}
    ok = await pentest_runner.stop_pentest(task_id)
    return {
        "code": 200 if ok else 400,
        "message": "ok" if ok else "task already ended",
        "data": {"task_id": task_id, "state": run.state},
    }


# =====================================================
# CP-4：认证授权验证（IDOR / JWT / OAuth / GraphQL）
# 这些是**纯本地规划/解析**接口：不访问目标、不需要 BYOK，
# 用于前端预览验证分支、离线验收与回归。
# =====================================================

class BranchPlanRequest(BaseModel):
    signal: str = Field(..., min_length=1, max_length=8000,
                        description="观测信号（URL / 响应片段 / 请求头）")
    family: str | None = Field(default=None,
                               description="idor|jwt|oauth|graphql|upload|lfi|deser（留空自动识别）")
    maxBranches: int = Field(default=3, ge=1, le=6)
    url: str | None = Field(default=None, max_length=2048)
    victimMarker: str | None = Field(default=None, max_length=200)
    evilHost: str | None = Field(default=None, max_length=253)
    endpoint: str | None = Field(default=None, max_length=2048)
    sessions: dict | None = Field(default=None, description='{"attacker":"sid-a","own":"sid-b"}')
    # CP-5 web 参数
    param: str | None = Field(default=None, max_length=200)
    os: str | None = Field(default=None, max_length=20)
    php: bool | None = None
    uploadUrl: str | None = Field(default=None, max_length=2048)
    fieldName: str | None = Field(default=None, max_length=200)
    marker: str | None = Field(default=None, max_length=200)
    landingTemplate: str | None = Field(default=None, max_length=2048)
    uploadMode: str = Field(default="stored", pattern="^(stored|exec)$")
    deserFormat: str | None = Field(default=None, max_length=20)
    method: str = Field(default="GET", pattern="^(GET|POST)$")
    inject: str | None = Field(default=None, pattern="^(query|form|header|cookie|path)$")
    # CP-6 业务状态空间
    entity: str | None = Field(default=None, max_length=40)
    model: dict | None = Field(default=None, description="自定义业务模型（states/transitions/rules）")
    publicKey: str | None = Field(default=None, max_length=8000,
                                  description="JWT 公钥（PEM），用于 RS→HS 混淆验证")
    jkuUrl: str | None = Field(default=None, max_length=2048,
                               description="外部 JWKS URL，用于 jku 注入验证")
    oauthLogin: dict | None = Field(default=None, description="OAuth 前置登录 {url, fields}")
    oauthConsent: dict | None = Field(default=None, description="OAuth 同意页 {url, fields}")
    fingerprints: list[dict] | None = Field(
        default=None, max_length=20,
        description="CP-7 指纹 [{vendor,product,version}]，命中则附加 CVE 上下文")


class AttackChainRequest(BaseModel):
    target: str = Field(default="", max_length=2048)
    findings: list[dict] = Field(default_factory=list)


class JwtAnalyzeRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=8192)
    weakKeys: list[str] | None = Field(default=None, max_length=200)


class ReflectionRequest(BaseModel):
    verdict: str = Field(default="rejected")
    intent: str = Field(default="", max_length=4000)
    rationale: list[str] = Field(default_factory=list)
    branches: list[dict] = Field(default_factory=list)


@router.post("/api/v1/agent/users/{user_id}/pentest/plan")
async def plan_pentest_branches(user_id: int, req: BranchPlanRequest):
    """CP-4/CP-5：把一条观测信号规划成可执行验证分支（确定性，无 LLM、无网络）。"""
    try:
        planned = branch_planner.plan(
            req.signal,
            family=req.family,
            max_branches=req.maxBranches,
            url=req.url,
            sessions=req.sessions,
            victim_marker=req.victimMarker,
            evil_host=req.evilHost or "evil.example",
            endpoint=req.endpoint,
            param=req.param,
            os_name=req.os or "auto",
            php=req.php,
            upload_url=req.uploadUrl,
            field_name=req.fieldName,
            marker=req.marker,
            landing_template=req.landingTemplate,
            mode=req.uploadMode,
            deser_format=req.deserFormat,
            method=req.method,
            entity=req.entity,
            business_model=req.model,
            public_key=req.publicKey,
            jku_url=req.jkuUrl,
            oauth_login=req.oauthLogin,
            oauth_consent=req.oauthConsent,
            fingerprints=req.fingerprints,
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("分支规划失败")
        return {"code": 500, "message": f"{type(e).__name__}: {e}", "data": None}
    summary = branch_planner.plan_summary(planned)
    if planned.get("cve"):
        summary["cve"] = planned["cve"]
    return {"code": 200, "message": "ok", "data": summary}


@router.post("/api/v1/agent/users/{user_id}/pentest/attack-chain")
async def build_pentest_attack_chain(user_id: int, req: AttackChainRequest):
    """CP-5 · 5.4：把 confirmed finding 摘要串成 ATT&CK 攻击链（纯本地）。"""
    try:
        chain = build_chain(req.findings, target=req.target)
    except Exception as e:  # noqa: BLE001
        logger.exception("攻击链构建失败")
        return {"code": 500, "message": f"{type(e).__name__}: {e}", "data": None}
    return {"code": 200, "message": "ok", "data": chain.to_dict()}


class BusinessAnalyzeRequest(BaseModel):
    signal: str = Field(..., min_length=1, max_length=12000)
    entity: str | None = Field(default=None, max_length=40)
    model: dict | None = Field(default=None, description="自定义业务模型")


@router.post("/api/v1/agent/users/{user_id}/pentest/business/analyze")
async def analyze_business_model(user_id: int, req: BusinessAnalyzeRequest):
    """CP-6：业务模型分析（状态空间 / TDG / 规则违反假设，纯本地）。"""
    try:
        data = business_planner.analyze(req.signal, entity=req.entity, model=req.model)
    except Exception as e:  # noqa: BLE001
        logger.exception("业务模型分析失败")
        return {"code": 500, "message": f"{type(e).__name__}: {e}", "data": None}
    return {"code": 200, "message": "ok", "data": data}


@router.post("/api/v1/agent/users/{user_id}/pentest/jwt/analyze")
async def analyze_jwt(user_id: int, req: JwtAnalyzeRequest):
    """CP-4：JWT 静态分析（弱点识别 + 弱密钥碰撞 + 伪造样本）。"""
    result = jwt_toolkit.analyze(req.token, weak_keys=req.weakKeys)
    return {"code": 200 if result.get("valid") else 400,
            "message": "ok" if result.get("valid") else str(result.get("error")),
            "data": result}


@router.post("/api/v1/agent/users/{user_id}/pentest/reflection")
async def reflect_pentest_result(user_id: int, req: ReflectionRequest):
    """CP-4：确定性复盘（不调用 LLM，供前端"下一步建议"与回归测试）。"""
    reflection = deterministic_reflection(
        {"content": req.intent},
        req.branches,
        verdict=req.verdict,
        rationale=req.rationale,
    )
    return {"code": 200, "message": "ok", "data": reflection}


@router.get("/api/v1/agent/users/{user_id}/pentest/{task_id}/dag")
async def get_pentest_dag(user_id: int, task_id: int):
    """CP-9 · 9.2：返回任务 DAG（节点/边/分支树/统计），供前端分支可视化。"""
    run = _owned_run(user_id, task_id)
    if run is None:
        return {"code": 404, "message": "pentest task not found", "data": None}

    try:
        async with DagPersister(task_id=task_id, user_id=user_id) as persister:
            rows = await persister.list()
    except Exception as e:  # noqa: BLE001
        logger.warning("读取 attack_state 失败 task_id=%s: %s", task_id, e)
        graph = empty_graph(task_id=task_id, source="unavailable",
                            reason=f"{type(e).__name__}: {e}")
        return {"code": 200, "message": "ok", "data": graph}

    graph = build_graph(rows, task_id=task_id, source="persisted")
    return {"code": 200, "message": "ok", "data": graph}
