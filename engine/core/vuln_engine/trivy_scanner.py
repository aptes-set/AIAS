"""trivy 集成（CP-7.4）：镜像/文件系统/配置扫描 + 结果归一化。

设计：
- 只做离线扫描（镜像内自带 DB，运行时强制 ``--skip-db-update``）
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
SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]


def _binary() -> str | None:
    return shutil.which("trivy")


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
    """
    if not _binary():
        return {"error": "trivy not installed", "tool": "trivy"}
    target = str(image_ref or "").strip()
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
