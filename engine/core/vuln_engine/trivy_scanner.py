"""trivy 集成（CP-7.4 / N-37）：镜像/文件系统/配置扫描 + 结果归一化。

设计：
- 离线扫描：镜像扫描需要离线漏洞库（--skip-db-update）。库默认**不在镜像里**
  （N-37：engine/Dockerfile 的 WITH_TRIVY_DB=0），由 compose 把宿主 volume
  `${TRIVY_DB_HOST_DIR:-./volumes/trivy-cache}` 挂到 ``/app/.trivy-cache``。
- 缺库时**显式降级**：``ok=false`` + ``degraded=true`` + ``error=tool_degraded``，
  findings/count 强制清空 —— 绝不把"没有库"扫出来的空列表当成 "0 漏洞"（N-20）。
- 结果归一化成统一 finding：{id, severity, title, target, package, installed, fixed, url}
- 工具缺失/超时/非零退出都返回结构化错误，不抛异常（由 tool_server 统一封装）
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

DEFAULT_CACHE = "/app/.trivy-cache"
DB_FILENAME = "trivy.db"
SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]

DB_HINT = (
    "trivy 漏洞库缺失：镜像扫描需要离线 db（<cache-dir>/db/trivy.db）。"
    "修复方式二选一 —— (a) 在 engine-tools 里跑 `trivy image --download-db-only "
    "--cache-dir /app/.trivy-cache`；(b) 把宿主上已下好的目录挂到 "
    "`${TRIVY_DB_HOST_DIR:-./volumes/trivy-cache}:/app/.trivy-cache`。"
    "库未就绪前镜像扫描一律 tool_degraded，不计通过，也不会返回 `0 漏洞`（N-20）。"
)


def _binary() -> str | None:
    return shutil.which("trivy")


def _db_ready(cache_dir: str = DEFAULT_CACHE) -> bool:
    """库是否存在：只认真实文件 ``<cache-dir>/db/trivy.db`` 且大小 > 0。

    0 字节的 trivy.db（下到一半被杀 / 挂了空目录）等于没库 —— 和
    ai-platform 的 ``trivy_db.db_state`` 同一口径。
    """
    root = str(cache_dir or "").strip()
    if not root:
        return False
    try:
        return os.path.getsize(os.path.join(root, "db", DB_FILENAME)) > 0
    except OSError:
        return False


def _degraded(target: str, reason: str) -> dict[str, Any]:
    """缺库/无法确认时的统一结构：ok=false，绝不带 count 让调用方误读。"""
    return {
        "tool": "trivy",
        "target": target,
        "ok": False,
        "degraded": True,
        "error": "tool_degraded",
        "reason": reason,
        "findings": [],
        "count": 0,
        "by_severity": {},
    }


def _run(args: list[str], timeout: int = 300) -> dict[str, Any]:
    started = 0.0
    import time

    started = time.time()
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return {"error": f"tool not found: {args[0]}", "detail": str(exc), "exit_code": -1}
    except subprocess.TimeoutExpired:
        return {"error": f"timeout after {timeout}s", "exit_code": -1}
    return {
        "exit_code": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr[-4000:],
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def _scan_args(target_args: list[str], scanners: list[str], cache_dir: str, timeout: int,
               insecure: bool = False) -> list[str]:
    binary = _binary() or "trivy"
    args = [
        binary,
        *target_args,
        "--format", "json",
        "--scanners", ",".join(scanners),
        "--skip-db-update",
        "--skip-java-db-update",
        "--quiet",
        "--timeout", f"{max(1, timeout // 60)}m",
    ]
    if cache_dir:
        args += ["--cache-dir", cache_dir]
    if insecure:
        args += ["--insecure"]
    return args


def normalize_report(report: dict[str, Any]) -> dict[str, Any]:
    """把 trivy JSON 归一化为统一 finding 列表。"""
    findings: list[dict[str, Any]] = []
    for result in report.get("Results") or []:
        target = result.get("Target") or ""
        rtype = result.get("Type") or ""
        for v in result.get("Vulnerabilities") or []:
            findings.append({
                "id": v.get("VulnerabilityID") or "",
                "severity": (v.get("Severity") or "UNKNOWN").upper(),
                "title": v.get("Title") or "",
                "target": target,
                "type": rtype,
                "package": v.get("PkgName") or "",
                "installed": v.get("InstalledVersion") or "",
                "fixed": v.get("FixedVersion") or "",
                "url": v.get("PrimaryURL") or "",
            })
        for m in result.get("Misconfigurations") or []:
            findings.append({
                "id": m.get("ID") or m.get("AVDID") or "",
                "severity": (m.get("Severity") or "UNKNOWN").upper(),
                "title": m.get("Title") or m.get("Message") or "",
                "target": target,
                "type": "misconfig",
                "package": "",
                "installed": "",
                "fixed": "",
                "url": m.get("PrimaryURL") or "",
            })
    by_sev: dict[str, int] = {}
    for f in findings:
        by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1
    return {
        "findings": findings,
        "count": len(findings),
        "by_severity": by_sev,
    }


def scan_image(image_ref: str, *, cache_dir: str = DEFAULT_CACHE, timeout: int = 300,
               scanners: list[str] | None = None, insecure: bool = False) -> dict[str, Any]:
    """扫镜像。

    2026-12-10：engine-tools 容器里**没有 docker socket**，`trivy image <ref>` 会去 registry
    拉 manifest，本机无外网时直接 `connection refused`。所以支持三种输入形态：
      * 已存在的 tar 文件 → `trivy image --input <tar>`（离线可用，调用方先 docker save）
      * `.tar` 但文件不存在 → 明确报错（不静默退化成 registry 拉取）
      * 其他字符串 → 仍是镜像引用（有 registry 或已加载到 trivy 的 image store 时可用）

    2026-12-11 N-37：镜像默认不带库（WITH_TRIVY_DB=0），所以先做库自检。
    缺库 -> 显式 ``[DEGRADED]``（ok=false / error=tool_degraded / count=0），
    不发注定无意义的 trivy 调用，也不把空结果当结论。有这个判定点，
    "缺库"只能表现为 degraded，不会退化成"0 漏洞"。
    """
    if not _binary():
        return {"error": "trivy not installed", "tool": "trivy"}
    target = str(image_ref or "").strip()
    if not _db_ready(cache_dir):
        return _degraded(target, DB_HINT + f"（cache_dir={cache_dir or DEFAULT_CACHE}）")
    is_tar_ref = target.endswith((".tar", ".tar.gz", ".oci")) or target.startswith("docker-archive:")
    if is_tar_ref:
        path = target.split(":", 1)[1] if target.startswith("docker-archive:") else target
        if not os.path.exists(path):
            return {
                "tool": "trivy",
                "target": target,
                "error": ("image tar not found: " + path
                          + " (engine-tools has no docker socket; save the image on the host and pass "
                            "docker-archive:/path/to/image.tar)"),
                "exit_code": 1,
            }
        args = _scan_args(["image", "--input", path], scanners or ["vuln"], cache_dir, timeout, insecure)
    else:
        args = _scan_args(["image", target], scanners or ["vuln"], cache_dir, timeout, insecure)
    out = _run(args, timeout)
    if out.get("error"):
        return {"tool": "trivy", "target": image_ref, **out}
    try:
        report = json.loads(out["stdout"] or "{}")
    except ValueError as exc:
        # 有库却拿不到 JSON：按工具失败处理（不是"0 漏洞"）
        return {"tool": "trivy", "target": image_ref, "error": f"invalid json: {exc}"}
    data = normalize_report(report)
    return {"tool": "trivy", "target": image_ref, "exit_code": out["exit_code"], **data}


def scan_filesystem(path: str, *, cache_dir: str = DEFAULT_CACHE, timeout: int = 300,
                    scanners: list[str] | None = None) -> dict[str, Any]:
    if not _binary():
        return {"error": "trivy not installed", "tool": "trivy"}
    args = _scan_args(["fs", path], scanners or ["vuln"], cache_dir, timeout)
    out = _run(args, timeout)
    if out.get("error"):
        return {"tool": "trivy", "target": path, **out}
    try:
        report = json.loads(out["stdout"] or "{}")
    except ValueError as exc:
        return {"tool": "trivy", "target": path, "error": f"invalid json: {exc}"}
    data = normalize_report(report)
    return {"tool": "trivy", "target": path, "exit_code": out["exit_code"], **data}


def scan_config(path: str, *, cache_dir: str = DEFAULT_CACHE, timeout: int = 300) -> dict[str, Any]:
    return scan_filesystem(path, cache_dir=cache_dir, timeout=timeout, scanners=["misconfig"])
