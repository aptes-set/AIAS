"""kube-bench 集成（CP-7.4）：CIS Kubernetes Benchmark 结果归一化。

三种运行形态，全部显式标注来源，绝不把“没跑起来”当“跑完没失败”：

* ``node-live``：在 Kubernetes 节点内实跑 ``kube-bench --json``（有 /etc/kubernetes）；
* ``node-report``：engine-tools 不在节点内时，回放**真节点采集**的报告
  （``KUBE_BENCH_NODE_REPORT`` 指向的 JSON + 同目录 PROVENANCE.json）；
* 什么都没有时返回 ``error``，由上层归一化成 degraded。
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import time
from typing import Any

BENCH_VERSION = "0.16.0"
NODE_REPORT_ENV = "KUBE_BENCH_NODE_REPORT"
PROVENANCE_NAME = "PROVENANCE.json"
NODE_MANIFEST_DIR = "/etc/kubernetes/manifests"


def _binary() -> str | None:
    return shutil.which("kube-bench")


def _looks_like_node() -> bool:
    """控制面/工作节点特征：有静态 Pod 清单目录。"""
    return pathlib.Path(NODE_MANIFEST_DIR).is_dir()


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


def _report_path() -> pathlib.Path | None:
    raw = os.getenv(NODE_REPORT_ENV, "").strip()
    return pathlib.Path(raw) if raw else None


def _load_node_report(path: pathlib.Path | None) -> dict[str, Any] | None:
    """回放真节点采集的报告；文件缺失/非法一律返回 None（不猜）。"""
    if path is None:
        return None
    try:
        if not path.is_file():
            return None
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(report, dict) or not report.get("Controls"):
        return None
    provenance: dict[str, Any] = {}
    try:
        prov_file = path.parent / PROVENANCE_NAME
        if prov_file.is_file():
            loaded = json.loads(prov_file.read_text(encoding="utf-8"))
            provenance = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        provenance = {}
    data = normalize_report(report)
    return {
        "tool": "kube-bench",
        "exit_code": 0,
        "source": "node-report",
        "report_path": str(path),
        "node": provenance.get("node") or "",
        "collected_at": provenance.get("collected_at") or "",
        "benchmark": provenance.get("benchmark") or "",
        "kube_bench_version": provenance.get("kube_bench_version") or "",
        "report_sha256": provenance.get("sha256") or "",
        **data,
    }


def run(*, cache_dir: str | None = None, timeout: int = 300,
        args_extra: list[str] | None = None) -> dict[str, Any]:
    binary = _binary()
    live_args = [binary, "--json", *([] if not cache_dir else ["--config-dir", cache_dir]),
                 *(args_extra or [])]

    # 0) 非节点容器里跑 kube-bench 不会报错，只会把“文件不存在”刷成一堆 WARN/FAIL。
    #    这种假结果比降级更危险，所以没有 /etc/kubernetes 就不允许“实跑”。
    if not _looks_like_node():
        if not binary:
            return {"tool": "kube-bench", "error": "kube-bench not installed"}
        replayed = _load_node_report(_report_path())
        if replayed is not None:
            return replayed
        return {
            "tool": "kube-bench",
            "error": ("kube-bench 必须在 Kubernetes 节点内运行：当前容器没有 /etc/kubernetes，"
                      f"且未配置可回放的真节点报告（{NODE_REPORT_ENV}）"),
        }

    # 1) 真节点内实跑（最可信）
    if not binary:
        return {"tool": "kube-bench", "error": "kube-bench not installed"}
    out = _run(live_args, timeout)
    if out.get("error"):
        return {"tool": "kube-bench", **out}
    try:
        report = json.loads(out["stdout"] or "{}")
    except ValueError as exc:
        return {"tool": "kube-bench", "error": f"invalid json: {exc}",
                "exit_code": out["exit_code"]}
    if not isinstance(report, dict) or not report.get("Controls"):
        return {"tool": "kube-bench", "error": "empty kube-bench report",
                "exit_code": out["exit_code"]}
    return {"tool": "kube-bench", "exit_code": out["exit_code"],
            "source": "node-live", **normalize_report(report)}
