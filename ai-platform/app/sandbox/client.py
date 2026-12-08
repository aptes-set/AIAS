"""AI 侧的执行入口（P4-1，ADR-007）。

``execute_code`` 有两个后端：

- ``SANDBOX_BACKEND=process``（默认）：旧的 ``app.agent.sandbox.CodeSandbox``，
  单次 subprocess + rlimit + netns，行为与 P4 之前一致（1223 个测试不受影响）；
- ``SANDBOX_BACKEND=runner``：调 sandbox-runner 的 ``/v1/exec``（任务级 bwrap 命名空间 +
  overlay 可写根，能装包/编译/起服务）。

runner 不可达时**不降级**到 process（那会静默削弱隔离），直接返回 error 让上层可见。
"""
from __future__ import annotations

import logging
import os

import httpx

from app.sandbox.profiles import resolve_profile

logger = logging.getLogger(__name__)

DEFAULT_RUNNER_URL = "http://sandbox-runner:8101"
EXEC_TIMEOUT_MARGIN = 30.0


def backend() -> str:
    return (os.getenv("SANDBOX_BACKEND") or "process").strip().lower()


def runner_url() -> str:
    return (os.getenv("SANDBOX_RUNNER_URL") or DEFAULT_RUNNER_URL).rstrip("/")


def runner_token() -> str:
    return os.getenv("SANDBOX_RUNNER_TOKEN") or os.getenv("INTERNAL_API_TOKEN") or ""


class RunnerClient:
    """sandbox-runner 的最小客户端（只有执行/查询/销毁）。"""

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 http_timeout: float = 30.0) -> None:
        self.base_url = (base_url or runner_url()).rstrip("/")
        self.token = runner_token() if token is None else token
        self.http_timeout = float(http_timeout)

    def _headers(self) -> dict:
        return {"X-Internal-Token": self.token}

    async def _request(self, method: str, path: str, payload: dict | None = None,
                       timeout: float | None = None) -> dict:
        try:
            # 内网服务调用不走用户代理：本机 Clash 等代理会把 127.0.0.1 请求接管成 502/403，
            # 导致“runner 不可用”被误判成“runner 返回错误”。
            async with httpx.AsyncClient(timeout=timeout or self.http_timeout,
                                         trust_env=False) as client:
                resp = await client.request(
                    method, self.base_url + path, json=payload, headers=self._headers()
                )
        except Exception as exc:  # noqa: BLE001  连接失败必须变成可读结果
            return {
                "error": f"sandbox runner unavailable: {type(exc).__name__}: {exc}",
                "sandbox": "runner",
                "unavailable": True,
                "runner": self.base_url,
            }
        if resp.status_code == 401:
            return {
                "error": "sandbox runner unauthorized (check SANDBOX_RUNNER_TOKEN == INTERNAL_API_TOKEN)",
                "sandbox": "runner", "runner": self.base_url, "status": 401,
            }
        if resp.status_code >= 400:
            return {
                "error": f"sandbox runner HTTP {resp.status_code}: {resp.text[:300]}",
                "sandbox": "runner", "runner": self.base_url, "status": resp.status_code,
            }
        try:
            data = resp.json()
        except ValueError:
            return {"error": f"sandbox runner returned non-JSON: {resp.text[:200]}",
                    "sandbox": "runner", "runner": self.base_url}
        return data if isinstance(data, dict) else {"result": data}

    async def exec(
        self,
        *,
        task_id: str = "",
        language: str = "python",
        code: str = "",
        timeout: int = 60,
        stdin: str = "",
        network: bool = False,
        profile: str | None = None,
        snapshot_before: str | None = None,
        allow_hosts: list[str] | None = None,
    ) -> dict:
        prof = resolve_profile(profile)
        effective = max(1, int(timeout or prof.timeout_s))
        payload = {
            "task_id": task_id or "",
            "language": language,
            "code": code,
            "timeout": effective,
            "stdin": stdin or "",
            "network": bool(network),
            "profile": profile or prof.name,
        }
        if snapshot_before is not None:
            payload["snapshot_before"] = snapshot_before
        if allow_hosts:
            payload["allow_hosts"] = list(allow_hosts)
        # HTTP 超时必须比任务超时宽，否则客户端先断开、runner 还在跑
        return await self._request(
            "POST", "/v1/exec", payload, timeout=effective + EXEC_TIMEOUT_MARGIN
        )

    async def egress_events(self, task_id: str, limit: int = 200) -> dict:
        return await self._request("GET", f"/v1/tasks/{task_id}/egress?limit={int(limit)}")

    async def http_request(
        self,
        *,
        task_id: str,
        method: str = "GET",
        url: str = "",
        headers: dict | None = None,
        body: str = "",
        timeout: int = 30,
        allow_hosts: list[str] | None = None,
    ) -> dict:
        payload = {
            "task_id": task_id or "",
            "method": (method or "GET").upper(),
            "url": url,
            "headers": {str(k): str(v) for k, v in (headers or {}).items()},
            "body": body or "",
            "timeout": max(1, min(int(timeout or 30), 300)),
        }
        if allow_hosts:
            payload["allow_hosts"] = list(allow_hosts)
        return await self._request("POST", "/v1/http", payload, timeout=float(payload["timeout"]) + 30)

    async def snapshot(self, task_id: str, scope: str = "work", label: str = "") -> dict:
        return await self._request(
            "POST", f"/v1/tasks/{task_id}/snapshots",
            {"scope": scope, "label": label},
        )

    async def snapshots(self, task_id: str) -> dict:
        return await self._request("GET", f"/v1/tasks/{task_id}/snapshots")

    async def restore(self, task_id: str, snapshot_id: str = "latest",
                      scope: str | None = None) -> dict:
        return await self._request(
            "POST", f"/v1/tasks/{task_id}/restore",
            {"snapshot_id": snapshot_id, "scope": scope},
            timeout=EXEC_TIMEOUT_MARGIN + 300,
        )

    async def delete_snapshot(self, task_id: str, snapshot_id: str) -> dict:
        return await self._request("DELETE", f"/v1/tasks/{task_id}/snapshots/{snapshot_id}")

    async def health(self) -> dict:
        return await self._request("GET", "/v1/health", timeout=10)

    async def info(self, task_id: str) -> dict:
        return await self._request("GET", f"/v1/tasks/{task_id}")

    async def reset(self, task_id: str) -> dict:
        return await self._request("POST", f"/v1/tasks/{task_id}/reset")

    async def destroy(self, task_id: str) -> dict:
        return await self._request("DELETE", f"/v1/tasks/{task_id}")


_client: RunnerClient | None = None


def get_runner_client() -> RunnerClient:
    global _client
    if _client is None:
        _client = RunnerClient()
    return _client


def set_runner_client(client: RunnerClient | None) -> None:
    """测试用：替换/恢复单例。"""
    global _client
    _client = client


async def execute_code(
    *,
    task_id: str = "",
    language: str = "python",
    code: str = "",
    timeout: int = 60,
    stdin: str = "",
    network: bool = False,
    profile: str | None = None,
    snapshot_before: str | None = None,
    allow_hosts: list[str] | None = None,
) -> dict:
    """``execute_code`` 工具的入口：按配置选后端。"""
    if backend() == "runner":
        return await get_runner_client().exec(
            task_id=task_id,
            language=language,
            code=code,
            timeout=timeout,
            stdin=stdin,
            network=network,
            profile=profile,
            snapshot_before=snapshot_before,
            allow_hosts=allow_hosts,
        )

    if snapshot_before and snapshot_before != "none":
        return {
            "error": "snapshot_before 需要任务级沙箱（SANDBOX_BACKEND=runner）："
                     "process 后端没有快照/回滚能力",
            "sandbox": "process",
        }

    if network:
        return {
            "error": "network=true 需要任务级沙箱（SANDBOX_BACKEND=runner）："
                     "process 后端的网络被 netns 隔离，无法放行",
            "sandbox": "process",
        }

    from app.agent.sandbox import get_sandbox  # 延迟导入：runner 侧不需要

    return await get_sandbox().run(
        language=language, code=code, timeout=timeout, stdin=stdin
    )


async def http_in_sandbox(
    *,
    task_id: str,
    method: str = "GET",
    url: str = "",
    headers: dict | None = None,
    body: str = "",
    timeout: int = 30,
    allow_hosts: list[str] | None = None,
) -> dict:
    """在任务沙箱里发 HTTP（P4-6 实现器用）。process 后端没有沙箱网络，直接拒绝。"""
    if backend() != "runner":
        return {
            "error": "sandbox_http 需要任务级沙箱（SANDBOX_BACKEND=runner）",
            "sandbox": "process",
        }
    return await get_runner_client().http_request(
        task_id=task_id,
        method=method,
        url=url,
        headers=headers,
        body=body,
        timeout=timeout,
        allow_hosts=allow_hosts,
    )
