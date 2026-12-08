"""sandbox-runner 的 HTTP 接口（P4-1，ADR-007）。

只暴露 4 个动作：执行 / 查询 / 重置 / 销毁。**没有**任意文件读写、没有"起容器"、
没有 host 路径参数——任务目录由 runner 自己按 task_id 派生，调用方改不了。

鉴权与 ai↔backend 内部接口同一套：``X-Internal-Token`` == ``INTERNAL_API_TOKEN``。
runner 只加入 ``sx-sandbox-net``，不在 ``sentinel-net`` 上，因此 backend/engine 摸不到它。
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import os
import subprocess
import sys

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.sandbox.manager import DEFAULT_ROOT, MAX_CODE_BYTES, MAX_TIMEOUT, TaskSandboxManager

logger = logging.getLogger(__name__)

SWEEP_INTERVAL_SECONDS = 600


def _expected_token() -> str:
    return os.getenv("SANDBOX_RUNNER_TOKEN") or os.getenv("INTERNAL_API_TOKEN") or ""


def require_token(x_internal_token: str = Header(default="")) -> None:
    expected = _expected_token()
    if not expected:
        # fail-closed：没配置 token 就不对外提供服务
        raise HTTPException(status_code=503, detail="SANDBOX_RUNNER_TOKEN_NOT_CONFIGURED")
    if not hmac.compare_digest(x_internal_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="unauthorized")


class ExecRequest(BaseModel):
    task_id: str = ""
    language: str = "python"
    code: str = Field(..., max_length=MAX_CODE_BYTES)
    timeout: int = Field(default=60, ge=1, le=MAX_TIMEOUT)
    stdin: str = ""
    network: bool = False
    profile: str | None = None
    # P4-2：执行前快照范围（none/work/root/all）；None = 用 runner 的环境变量默认值
    snapshot_before: str | None = None
    # P4-3：network=true 时放行的主机（任务目标）；不传则只有全局默认镜像源可出网
    allow_hosts: list[str] | None = None


class SnapshotRequest(BaseModel):
    scope: str = "work"
    label: str = ""


class RestoreRequest(BaseModel):
    snapshot_id: str = "latest"
    scope: str | None = None


class HttpRequest(BaseModel):
    task_id: str = ""
    method: str = "GET"
    url: str
    headers: dict | None = None
    body: str = ""
    timeout: int = 30
    allow_hosts: list[str] | None = None


# P4.5：沙箱多语言自检。runner 镜像里 java/php/node 是否真的可用，
# 不能靠"镜像构建时装过"这种口头保证 —— 由调用方（ai 的 sandbox client）
# 和验收脚本直接查这个端点，拿到的是进程内实测版本号。
_LANG_PROBES: dict[str, list[str]] = {
    "python": [sys.executable, "--version"],
    "java": ["java", "-version"],
    "javac": ["javac", "-version"],
    "php": ["php", "-v"],
    "node": ["node", "-v"],
    "bwrap": ["/usr/bin/bwrap", "--version"],
}

_capabilities_cache: dict | None = None


def _probe_versions() -> dict:
    """实测各语言运行时版本（失败不抛异常，标记 available=false）。"""
    global _capabilities_cache
    if _capabilities_cache is not None:
        return _capabilities_cache
    out: dict = {}
    for key, cmd in _LANG_PROBES.items():
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            blob = (proc.stdout or "") + (proc.stderr or "")
            first = next((line.strip() for line in blob.splitlines() if line.strip()), "")
            out[key] = {
                "available": proc.returncode == 0 and bool(first),
                "version": first[:160],
            }
        except Exception as exc:  # noqa: BLE001 缺命令就是不可用，不是服务错误
            out[key] = {"available": False, "version": f"error:{type(exc).__name__}"}
    languages = [name for name in ("python", "java", "php", "node")
                 if out.get(name, {}).get("available")]
    out["languages"] = languages
    out["multi_language"] = all(
        out.get(name, {}).get("available") for name in ("java", "php", "node"))
    _capabilities_cache = out
    return out


def _manager_from_env() -> TaskSandboxManager:
    return TaskSandboxManager(
        root=os.getenv("SANDBOX_ROOT", DEFAULT_ROOT),
        max_tasks=int(os.getenv("SANDBOX_MAX_TASKS", "8")),
        ttl_seconds=int(os.getenv("SANDBOX_TTL_SECONDS", str(24 * 3600))),
        max_timeout=int(os.getenv("SANDBOX_MAX_TIMEOUT", str(MAX_TIMEOUT))),
        snapshot_keep=int(os.getenv("SANDBOX_SNAPSHOT_KEEP", "5")),
        snapshot_before=os.getenv("SANDBOX_SNAPSHOT_BEFORE", "none"),
        egress_enabled=os.getenv("SANDBOX_EGRESS_ENABLED", "1") not in ("0", "false", "False"),
        egress_uid=int(os.getenv("SANDBOX_EGRESS_UID", "1500")),
        egress_port_base=int(os.getenv("SANDBOX_EGRESS_PORT_BASE", "8900")),
        egress_allow=[h for h in os.getenv("SANDBOX_EGRESS_ALLOW", "").split(",") if h.strip()],
    )


def create_app(manager: TaskSandboxManager | None = None) -> FastAPI:
    mgr = manager or _manager_from_env()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            mgr.ensure_root()
            removed = await mgr.sweep()
            if removed:
                logger.info("sandbox runner startup sweep removed %d task(s)", removed)
            egress = await asyncio.to_thread(mgr.setup_egress)
            if egress.get("ok"):
                logger.info("egress firewall ready: %s", egress)
            else:
                logger.warning("egress firewall NOT ready: %s", egress.get("error"))
        except Exception:  # noqa: BLE001  启动失败不阻止服务（health 会报 ok=false）
            logger.exception("sandbox runner startup failed")

        async def _sweep_loop() -> None:
            while True:
                await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
                try:
                    removed = await mgr.sweep()
                    if removed:
                        logger.info("sandbox runner sweep removed %d task(s)", removed)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("sandbox sweep failed")

        sweeper = asyncio.create_task(_sweep_loop())
        try:
            yield
        finally:
            sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sweeper
            await mgr.shutdown()

    app = FastAPI(
        title="Sentinel-X Sandbox Runner",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.manager = mgr

    @app.get("/v1/health", dependencies=[Depends(require_token)])
    async def health() -> dict:
        return mgr.health()

    @app.get("/v1/capabilities", dependencies=[Depends(require_token)])
    async def capabilities() -> dict:
        # 子进程探测放线程池，避免阻塞事件循环
        return await asyncio.to_thread(_probe_versions)

    @app.post("/v1/exec", dependencies=[Depends(require_token)])
    async def exec_code(body: ExecRequest) -> dict:
        return await mgr.exec(
            task_id=body.task_id,
            language=body.language,
            code=body.code,
            timeout=body.timeout,
            stdin=body.stdin,
            network=body.network,
            profile=body.profile,
            snapshot_before=body.snapshot_before,
            allow_hosts=body.allow_hosts,
        )

    @app.get("/v1/tasks/{task_id}/egress", dependencies=[Depends(require_token)])
    async def egress_events(task_id: str, limit: int = 200) -> dict:
        return await mgr.egress_events(task_id, limit=limit)

    @app.post("/v1/http", dependencies=[Depends(require_token)])
    async def http_in_sandbox(body: HttpRequest) -> dict:
        return await mgr.http_request(
            task_id=body.task_id,
            method=body.method,
            url=body.url,
            headers=body.headers,
            body=body.body,
            timeout=body.timeout,
            allow_hosts=body.allow_hosts,
        )

    @app.post("/v1/tasks/{task_id}/snapshots", dependencies=[Depends(require_token)])
    async def create_snapshot(task_id: str, body: SnapshotRequest) -> dict:
        return await mgr.snapshot(task_id, scope=body.scope, label=body.label)

    @app.get("/v1/tasks/{task_id}/snapshots", dependencies=[Depends(require_token)])
    async def list_snapshots(task_id: str) -> dict:
        return await mgr.list_snapshots(task_id)

    @app.post("/v1/tasks/{task_id}/restore", dependencies=[Depends(require_token)])
    async def restore_task(task_id: str, body: RestoreRequest) -> dict:
        return await mgr.restore(task_id, snapshot_id=body.snapshot_id, scope=body.scope)

    @app.delete("/v1/tasks/{task_id}/snapshots/{snapshot_id}", dependencies=[Depends(require_token)])
    async def delete_snapshot(task_id: str, snapshot_id: str) -> dict:
        return await mgr.delete_snapshot(task_id, snapshot_id)

    @app.get("/v1/tasks", dependencies=[Depends(require_token)])
    async def list_tasks() -> dict:
        return {"tasks": await mgr.list_tasks(), "count": mgr.count}

    @app.get("/v1/tasks/{task_id}", dependencies=[Depends(require_token)])
    async def task_info(task_id: str) -> dict:
        return await mgr.info(task_id)

    @app.post("/v1/tasks/{task_id}/reset", dependencies=[Depends(require_token)])
    async def reset_task(task_id: str) -> dict:
        return await mgr.reset(task_id)

    @app.delete("/v1/tasks/{task_id}", dependencies=[Depends(require_token)])
    async def destroy_task(task_id: str) -> dict:
        return await mgr.destroy(task_id)

    return app


app = create_app()
