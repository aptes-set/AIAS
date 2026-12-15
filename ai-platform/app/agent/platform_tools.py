"""P12-D 平台类工具：机制库检索 / 容器与集群扫描 / MCP 外部工具接线。

设计约定：

* 判定与归一化是纯函数（``normalize_trivy`` / ``normalize_kube_bench`` /
  ``select_mcp_call``），可离线单测；
* 网络只在 handler 里：engine-tools 走 ``X-Internal-Token``，MCP 走 stdio JSON-RPC；
* **降级不是成功**：trivy / kube-bench 二进制缺失或没有集群时返回 ``degraded=true`` +
  ``ok=false`` + ``error="tool_degraded"`` + ``reason``；调用方只看 ``ok`` 也不会把
  “工具没跑起来”当成“扫完了没发现问题”。``findings=[] / count=0`` 只有在
  ``ok=true`` 且 ``degraded=false`` 时才表示“真扫了、确实没命中”。
* **两种输入形态都要吃**：engine-tools 的 ``/internal/tool/*`` 返回的是它自己归一化过的
  ``{"findings": [...], "count": N}``，不是 trivy/kube-bench 的原生 JSON；原生
  ``Results`` / ``Controls`` 也保留支持（离线单测与直接喂原始报告都走这条）。
* MCP 默认 fail-closed（配置文件里没有的 server 一律拒绝，危险工具名再拦一层）。
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
from typing import Any

import httpx

from app.mcp.client import McpError, StdioMcpClient
from app.mcp.policy import ToolPolicy

ENGINE_TOOLS_URL = os.getenv("ENGINE_TOOLS_URL", "http://engine-tools:8081").rstrip("/")
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
MCP_CONFIG = os.getenv("MCP_CONFIG", "config/mcp-servers.json")
TIMEOUT = 20.0
SCAN_TIMEOUT = 180.0
MAX_FINDINGS = 40


def _auth_headers() -> dict[str, str]:
    return {"X-Internal-Token": INTERNAL_TOKEN} if INTERNAL_TOKEN else {}


def _snippet(value: Any, limit: int = 200) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


# ---------------------------------------------------------------------------
# 归一化（纯函数）
# ---------------------------------------------------------------------------


def normalize_trivy(payload: dict[str, Any]) -> dict[str, Any]:
    """把 trivy 结果压成统一 findings；缺二进制/无 DB 时显式降级。

    吃两种形态：engine-tools ``trivy_scanner`` 已归一化的 ``findings/count``，
    以及 trivy 原生 JSON 的 ``Results[].Vulnerabilities/Misconfigurations``。
    """
    if not isinstance(payload, dict):
        return {"degraded": True, "reason": "empty trivy response", "findings": []}
    error = str(payload.get("error") or "")
    if error and "not installed" in error.lower():
        return {
            "degraded": True,
            "reason": f"trivy 二进制不可用（{error}）：工具链就绪，扫描能力取决于镜像是否安装 trivy",
            "findings": [],
            "tool": "trivy",
        }
    if error:
        return {"degraded": True, "reason": f"trivy 执行失败: {error}", "findings": []}

    findings: list[dict[str, Any]] = []
    raw_results = payload.get("Results") or []
    if raw_results:
        for result in raw_results:
            if not isinstance(result, dict):
                continue
            target = str(result.get("Target") or "")
            for item in result.get("Vulnerabilities") or []:
                findings.append({
                    "id": str(item.get("VulnerabilityID") or ""),
                    "title": str(item.get("Title") or item.get("VulnerabilityID") or ""),
                    "severity": str(item.get("Severity") or "unknown").lower(),
                    "target": target,
                    "package": str(item.get("PkgName") or ""),
                    "fixed": str(item.get("FixedVersion") or ""),
                    "source": "trivy",
                })
            for item in result.get("Misconfigurations") or []:
                findings.append({
                    "id": str(item.get("ID") or ""),
                    "title": str(item.get("Title") or item.get("ID") or ""),
                    "severity": str(item.get("Severity") or "unknown").lower(),
                    "target": f"{target}:{item.get('CauseMetadata', {}).get('StartLine', '')}",
                    "source": "trivy",
                    "resolution": str(item.get("Resolution") or "")[:200],
                })
    elif isinstance(payload.get("findings"), list):
        # engine-tools 形态：trivy_scanner.normalize_report() 的产物
        for item in payload["findings"]:
            if not isinstance(item, dict):
                continue
            findings.append({
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or item.get("id") or ""),
                "severity": str(item.get("severity") or "unknown").lower(),
                "target": str(item.get("target") or ""),
                "package": str(item.get("package") or ""),
                "fixed": str(item.get("fixed") or ""),
                "source": "trivy",
            })
    exit_code = payload.get("exit_code")
    if not findings and isinstance(exit_code, int) and exit_code != 0:
        # trivy 默认即使发现漏洞也返回 0；非零退出码 = 真失败（典型：镜像扫描缺离线漏洞库）
        return {
            "degraded": True,
            "reason": (
                f"trivy 以退出码 {exit_code} 结束且没有任何产出：镜像扫描需要离线漏洞库"
                "（本镜像未内置 trivy DB）；config/fs 扫描不需要 DB"
            ),
            "findings": [],
            "tool": "trivy",
        }
    return {
        "degraded": False,
        "findings": findings[:MAX_FINDINGS],
        "count": len(findings),
        "by_severity": _count_by_severity(findings),
        "tool": "trivy",
    }


def normalize_kube_bench(payload: dict[str, Any]) -> dict[str, Any]:
    """把 kube-bench 结果压成 checks；没有集群/节点时显式降级。

    吃两种形态：engine-tools ``kube_bench`` 的 ``findings + counts``（可能是节点内
    实跑，也可能是从真节点采集的报告回放），以及 kube-bench 原生 ``Controls``。
    """
    if not isinstance(payload, dict):
        return {"degraded": True, "reason": "empty kube-bench response", "checks": []}
    error = str(payload.get("error") or "")
    if error and "not installed" in error.lower():
        return {
            "degraded": True,
            "reason": f"kube-bench 二进制不可用（{error}）：接线就绪，需要镜像内安装 kube-bench",
            "checks": [],
            "tool": "kube-bench",
        }
    if error:
        return {
            "degraded": True,
            "reason": (
                f"kube-bench 无法完成检查（{error}）：kube-bench 需要在 Kubernetes 节点/集群内运行，"
                "当前环境没有可检查的节点"
            ),
            "checks": [],
            "tool": "kube-bench",
        }

    checks: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    total = 0
    if payload.get("Controls"):
        for control in payload.get("Controls") or []:
            if not isinstance(control, dict):
                continue
            for test in control.get("tests") or []:
                for result in (test or {}).get("results") or []:
                    if not isinstance(result, dict):
                        continue
                    status = str(result.get("status") or "").upper()
                    counts[status] = counts.get(status, 0) + 1
                    checks.append({
                        "id": str(result.get("test_number") or ""),
                        "title": str(result.get("test_desc") or ""),
                        "status": status,
                        "severity": "high" if status == "FAIL" else "low",
                        "remediation": str(result.get("remediation") or "")[:200],
                        "source": "kube-bench",
                    })
        total = len(checks)
    elif isinstance(payload.get("findings"), list):
        # engine-tools 形态：findings 只含 FAIL/WARN，总数看 counts
        for item in payload["findings"]:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "").upper()
            checks.append({
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or ""),
                "status": status,
                "severity": str(item.get("severity") or ("high" if status == "FAIL" else "low")).lower(),
                "remediation": str(item.get("remediation") or "")[:200],
                "section": str(item.get("section") or ""),
                "source": "kube-bench",
            })
        counts = {str(k).upper(): int(v or 0) for k, v in (payload.get("counts") or {}).items()}
        total = sum(counts.values()) if counts else int(payload.get("count") or len(checks))
    fails = counts.get("FAIL")
    if fails is None:
        fails = sum(1 for c in checks if c["status"] == "FAIL")
    return {
        "degraded": False,
        "checks": checks[:MAX_FINDINGS],
        "count": total,
        "fail_count": int(fails),
        "counts": counts,
        "source": str(payload.get("source") or "node-live"),
        "node": str(payload.get("node") or ""),
        "benchmark": str(payload.get("benchmark") or ""),
        "tool": "kube-bench",
    }


def _count_by_severity(findings: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in findings:
        key = item.get("severity") or "unknown"
        out[key] = out.get(key, 0) + 1
    return out


# ---------------------------------------------------------------------------
# MCP 配置与策略
# ---------------------------------------------------------------------------


def load_mcp_servers(config_path: str | pathlib.Path | None = None) -> dict[str, dict[str, Any]]:
    """读 MCP 配置；文件不存在/格式错一律返回空表（fail-closed）。"""
    file = pathlib.Path(config_path or MCP_CONFIG)
    if not file.is_file():
        return {}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    rows = data.get("servers") if isinstance(data, dict) else data
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        command = row.get("command")
        if not name or not isinstance(command, list) or not command:
            continue
        out[name] = {
            "name": name,
            "command": [str(c) for c in command],
            "allow": [str(a) for a in (row.get("allow") or [])],
            "timeout": float(row.get("timeout") or 10.0),
            "env": row.get("env") if isinstance(row.get("env"), dict) else None,
        }
    return out


def select_mcp_call(servers: dict[str, dict[str, Any]], server: str, tool: str,
                    allow_dangerous: bool = False) -> tuple[dict[str, Any] | None, str]:
    """返回 (server_conf, reason)；拒绝时 server_conf=None（fail-closed）。"""
    if not servers:
        return None, "没有配置任何 MCP server（fail-closed）：需要 MCP_CONFIG 里的 servers 列表"
    conf = servers.get(server)
    if conf is None:
        return None, f"MCP server 不在白名单: {server}（已配置: {sorted(servers)}）"
    policy = ToolPolicy(allow=set(conf.get("allow") or []), allow_dangerous=allow_dangerous)
    ok, reason = policy.check(tool, {})
    if not ok:
        return None, reason
    return conf, "ok"


# ---------------------------------------------------------------------------
# handlers
# ---------------------------------------------------------------------------


async def container_image_scan(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """trivy 扫描；降级时 ``ok=False`` + ``error="tool_degraded"``，不冒充成功。"""
    target = str(args.get("target") or "").strip()
    if not target:
        return {"ok": False, "error": "target required",
                "reason": "需要镜像名（nginx:1.25）或允许目录内的路径"}
    body = {
        "target_type": str(args.get("target_type") or "config").lower(),
        "target": target,
        "timeout": min(int(args.get("timeout") or SCAN_TIMEOUT), 600),
    }
    if body["target_type"] == "image":
        body["insecure"] = bool(args.get("insecure"))
    try:
        async with httpx.AsyncClient(timeout=SCAN_TIMEOUT, trust_env=False) as client:
            resp = await client.post(f"{ENGINE_TOOLS_URL}/internal/tool/trivy",
                                     json=body, headers=_auth_headers())
        payload = resp.json() if resp.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "reason": "engine-tools 不可达：容器扫描依赖 engine-tools 的 /internal/tool/trivy"}
    result = normalize_trivy(payload)
    degraded = bool(result["degraded"])
    count = int(result.get("count") or 0)
    out = {
        "ok": not degraded,
        "tool": "container_image_scan",
        "target": target,
        "target_type": body["target_type"],
        "status": resp.status_code,
        "degraded": degraded,
        "reason": result.get("reason") or (
            f"trivy 扫描完成：{count} 条发现（{result.get('by_severity') or {}}）"
            if count else "trivy 扫描完成：0 条发现（真扫描，无命中）"
        ),
        "findings": result.get("findings") or [],
        "count": count,
        "by_severity": result.get("by_severity") or {},
    }
    # N-20：把漏洞库自检结论贴到结果上（缺失 → degraded + 提示；过期 → db_age_days + warning）。
    # 不改既有 ok/degraded 语义，只补元数据；元数据出错也不能把真结果变成异常。
    try:
        from app.runtime.trivy_db import decorate

        out = decorate({**out, "target_type": body["target_type"]},
                       target_type=body["target_type"])
        degraded = bool(out.get("degraded", degraded))
    except Exception as exc:  # noqa: BLE001
        out["db_meta_warning"] = f"{type(exc).__name__}: {exc}"
    if degraded:
        out["error"] = "tool_degraded"
    return out


async def k8s_benchmark(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """kube-bench CIS 检查；降级时 ``ok=False`` + ``error="tool_degraded"``。"""
    body = {"timeout": min(int(args.get("timeout") or SCAN_TIMEOUT), 600)}
    extra = args.get("args")
    if isinstance(extra, list) and extra:
        body["args"] = [str(a) for a in extra][:8]
    try:
        async with httpx.AsyncClient(timeout=SCAN_TIMEOUT, trust_env=False) as client:
            resp = await client.post(f"{ENGINE_TOOLS_URL}/internal/tool/kube-bench",
                                     json=body, headers=_auth_headers())
        payload = resp.json() if resp.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "reason": "engine-tools 不可达：kube-bench 依赖 /internal/tool/kube-bench"}
    result = normalize_kube_bench(payload)
    degraded = bool(result["degraded"])
    out = {
        "ok": not degraded,
        "tool": "k8s_benchmark",
        "status": resp.status_code,
        "degraded": degraded,
        "reason": result.get("reason") or (
            f"kube-bench 完成：{result.get('count', 0)} 项检查，FAIL={result.get('fail_count', 0)}"
        ),
        "checks": result.get("checks") or [],
        "count": result.get("count", 0),
        "fail_count": result.get("fail_count", 0),
        "counts": result.get("counts") or {},
        "source": result.get("source") or "",
        "node": result.get("node") or "",
    }
    if degraded:
        out["error"] = "tool_degraded"
    return out


def _open_mcp(conf: dict[str, Any]) -> StdioMcpClient:
    return StdioMcpClient(conf["command"], env=conf.get("env"),
                          timeout=float(conf.get("timeout") or 10.0))


async def mcp_list_tools(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    servers = load_mcp_servers(args.get("config_path"))
    conf, reason = select_mcp_call(servers, str(args.get("server") or ""), "__list__")
    if conf is None:
        # 列工具不受 allowlist 限制，但仍要求 server 在白名单里
        conf = servers.get(str(args.get("server") or ""))
        if conf is None:
            return {"ok": False, "error": "server_not_allowed", "reason": reason,
                    "servers": sorted(servers)}
    client = _open_mcp(conf)
    try:
        client.start()
        init = client.initialize()
        tools = client.list_tools()
    except McpError as exc:
        return {"ok": False, "error": "mcp_error", "reason": str(exc)}
    finally:
        client.close()
    return {
        "ok": True,
        "tool": "mcp_list_tools",
        "server": conf["name"],
        "server_info": init.get("serverInfo") or {},
        "protocol": init.get("protocolVersion"),
        "tools": [{"name": t.get("name"), "description": (t.get("description") or "")[:160]}
                  for t in tools][:50],
        "count": len(tools),
        "allow": conf.get("allow") or [],
    }


async def mcp_call(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    servers = load_mcp_servers(args.get("config_path"))
    server = str(args.get("server") or "")
    tool = str(args.get("tool") or "")
    if not tool:
        return {"ok": False, "error": "tool required", "reason": "需要 MCP 工具名"}
    arguments = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
    # catalog 管理的已知 server 一律走 discovery/MCP gate 的统一执行器：
    # allow/deny、启用状态、只读/engagement 闸门、参数上限与审计在那边重查，
    # 旧 MCP_CONFIG 白名单不能成为绕过 catalog 的后门。
    try:
        from app.mcp import catalog as mcp_catalog

        known_catalog_server = mcp_catalog.entry(server) is not None
    except Exception:  # noqa: BLE001
        known_catalog_server = False
    if known_catalog_server:
        from app.runtime.tool_sources import run_mcp_tool

        result = await asyncio.to_thread(run_mcp_tool, server, tool, arguments)
        out = dict(result)
        out["tool"] = "mcp_call"
        out["server"] = server
        out["mcp_tool"] = tool
        out.setdefault("reason", str(out.get("error") or "ok"))
        return out
    conf, reason = select_mcp_call(servers, server, tool,
                                   allow_dangerous=bool(args.get("allow_dangerous")))
    if conf is None:
        return {"ok": False, "error": "policy_denied", "reason": reason,
                "servers": sorted(servers)}
    client = _open_mcp(conf)
    try:
        client.start()
        client.initialize()
        result = client.request("tools/call", {"name": tool, "arguments": arguments})
    except McpError as exc:
        return {"ok": False, "error": "mcp_error", "reason": str(exc), "tool": tool}
    finally:
        client.close()
    return {
        "ok": True,
        "tool": "mcp_call",
        "server": server,
        "mcp_tool": tool,
        "reason": f"通过 MCP server {server} 调用 {tool} 成功（策略已放行）",
        "result": result if isinstance(result, dict) else {"raw": _snippet(result, 800)},
    }


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

PLATFORM_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "container_image_scan",
        "description": (
            "Scan a container image / filesystem / IaC path with trivy through engine-tools. "
            "Returns normalized findings by severity. A degraded result is NOT success: it "
            "comes back as ok=false + error=tool_degraded + degraded=true + reason, so callers "
            "that only check ok cannot mistake a missing tool for a clean scan."
        ),
        "parameters": {"type": "object", "properties": {
            "target": {"type": "string", "description": "image ref or allowed path"},
            "target_type": {"type": "string", "enum": ["config", "fs", "image"]},
            "insecure": {"type": "boolean", "description": "Skip registry TLS verify"},
            "timeout": {"type": "number"},
        }, "required": ["target"]}}},
    {"type": "function", "function": {
        "name": "k8s_benchmark",
        "description": (
            "Run the CIS Kubernetes benchmark via kube-bench through engine-tools and "
            "normalize FAIL checks (source=node-live on a node, source=node-report when "
            "replaying a report captured on a real node). Without a node or a captured "
            "report it returns ok=false + error=tool_degraded + degraded=true + reason."
        ),
        "parameters": {"type": "object", "properties": {
            "args": {"type": "array", "items": {"type": "string"},
                     "description": "Extra kube-bench args, e.g. [--targets, master]"},
            "timeout": {"type": "number"},
        }, "required": []}}},
    {"type": "function", "function": {
        "name": "mcp_list_tools",
        "description": (
            "Start a configured MCP server over stdio, initialize the session and list its "
            "tools. Servers must exist in MCP_CONFIG (fail-closed)."
        ),
        "parameters": {"type": "object", "properties": {
            "server": {"type": "string"},
            "config_path": {"type": "string", "description": "Override MCP config file"},
        }, "required": ["server"]}}},
    {"type": "function", "function": {
        "name": "mcp_call",
        "description": (
            "Call a tool on a configured MCP server. The tool must be in that server's allow "
            "list and must not look dangerous (shell/exec/eval/write/delete), unless "
            "allow_dangerous is set explicitly. Fail-closed when not configured."
        ),
        "parameters": {"type": "object", "properties": {
            "server": {"type": "string"},
            "tool": {"type": "string"},
            "arguments": {"type": "object"},
            "allow_dangerous": {"type": "boolean"},
            "config_path": {"type": "string"},
        }, "required": ["server", "tool"]}}},
]

PLATFORM_HANDLERS = {
    "container_image_scan": container_image_scan,
    "k8s_benchmark": k8s_benchmark,
    "mcp_list_tools": mcp_list_tools,
    "mcp_call": mcp_call,
}
