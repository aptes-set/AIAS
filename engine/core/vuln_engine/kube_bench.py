"""kube-bench 集成（CP-7.4）：CIS Kubernetes Benchmark 结果归一化。

只在集群节点内运行才有意义；无集群时本模块保证：
- 工具缺失/超时/非法 JSON 都返回结构化错误
- 对 kube-bench 的 JSON 输出做稳定归一化（FAIL/WARN → finding）
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from typing import Any

BENCH_VERSION = "0.16.0"


def _binary() -> str | None:
    return shutil.which("kube-bench")


def _run(args: list[str], timeout: int = 300) -> dict[str, Any]:
    started = time.time()
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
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


def normalize_report(report: dict[str, Any]) -> dict[str, Any]:
    """把 kube-bench JSON（Controls -> tests -> results）压平成 findings。"""
    findings: list[dict[str, Any]] = []
    counts = {"PASS": 0, "FAIL": 0, "WARN": 0, "INFO": 0}
    for control in report.get("Controls") or []:
        control_id = str(control.get("id") or "")
        version = control.get("version") or ""
        node_type = control.get("node_type") or ""
        for test in control.get("tests") or []:
            section = str(test.get("section") or control_id)
            for item in test.get("results") or []:
                status = (item.get("status") or "").upper()
                counts[status] = counts.get(status, 0) + 1
                if status not in ("FAIL", "WARN"):
                    continue
                findings.append({
                    "id": str(item.get("test_number") or ""),
                    "severity": "HIGH" if status == "FAIL" else "MEDIUM",
                    "status": status,
                    "section": section,
                    "node_type": node_type,
                    "bench_version": version,
                    "title": item.get("test_desc") or "",
                    "remediation": item.get("remediation") or "",
                })
    return {
        "findings": findings,
        "count": len(findings),
        "counts": counts,
        "bench": BENCH_VERSION,
    }


def run(*, cache_dir: str | None = None, timeout: int = 300,
        args_extra: list[str] | None = None) -> dict[str, Any]:
    if not _binary():
        return {"tool": "kube-bench", "error": "kube-bench not installed"}
    args = [_binary(), "--json", *([] if not cache_dir else ["--config-dir", cache_dir]),
            *(args_extra or [])]
    out = _run(args, timeout)
    if out.get("error"):
        return {"tool": "kube-bench", **out}
    try:
        report = json.loads(out["stdout"] or "{}")
    except ValueError as exc:
        return {"tool": "kube-bench", "error": f"invalid json: {exc}", "exit_code": out["exit_code"]}
    data = normalize_report(report)
    return {"tool": "kube-bench", "exit_code": out["exit_code"], **data}
