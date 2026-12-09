"""P12-D kube-bench 采集脚本：在 kind 节点内实跑 CIS 报告并落盘。

用法（宿主机）：

    python scripts/e2e/capture_kube_bench.py
    python scripts/e2e/capture_kube_bench.py --node sx-lab-control-plane --benchmark cis-1.24

流程：
1. 把 engine/bin/kube-bench 与 engine/bin/cfg 塞进节点（已有则跳过）；
2. 节点内跑 ``kube-bench run --targets master --benchmark <b> --json``；
3. 报告写 /root（kind 节点的 /tmp 是 tmpfs，docker cp 读不到），拷回宿主；
4. 落 engine/data/kube-bench/node-report.json + PROVENANCE.json + docs/evidence 证据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
REPORT_DIR = ROOT / "engine" / "data" / "kube-bench"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "acceptance"


def sh(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr[-2000:]}")
    return proc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--node", default="sx-lab-control-plane")
    parser.add_argument("--benchmark", default="cis-1.24")
    parser.add_argument("--targets", default="master")
    parser.add_argument("--no-install", action="store_true", help="跳过把二进制/配置塞进节点")
    args = parser.parse_args()
    node = args.node

    if not args.no_install:
        probe = sh(["docker", "exec", node, "sh", "-c", "command -v /root/kube-bench || true"],
                   check=False).stdout.strip()
        if not probe:
            sh(["docker", "exec", node, "sh", "-c", "mkdir -p /root"])
            sh(["docker", "cp", str(ROOT / "engine" / "bin" / "kube-bench"), f"{node}:/root/kube-bench"])
            sh(["docker", "exec", node, "sh", "-c", "chmod +x /root/kube-bench"])
        sh(["docker", "exec", node, "sh", "-c",
            f"mkdir -p /etc/kube-bench && cp -r /etc/kube-bench/cfg /etc/kube-bench/cfg.bak 2>/dev/null || true"])
        if sh(["docker", "exec", node, "sh", "-c", "ls /etc/kube-bench/cfg >/dev/null 2>&1 || echo missing"],
              check=False).stdout.strip():
            sh(["docker", "exec", node, "sh", "-c", "mkdir -p /etc/kube-bench"])
            sh(["docker", "cp", str(ROOT / "engine" / "bin" / "cfg"), f"{node}:/etc/kube-bench/cfg"])

    version = sh(["docker", "exec", node, "/root/kube-bench", "version"]).stdout.strip()
    inner = (f"/root/kube-bench run --targets {args.targets} --benchmark {args.benchmark} "
             f"--config-dir /etc/kube-bench/cfg --json --outputfile /root/kb-master.json")
    sh(["docker", "exec", node, "sh", "-c", inner + " >/root/kb-master.log 2>&1"])
    raw = sh(["docker", "exec", node, "cat", "/root/kb-master.json"]).stdout
    report = json.loads(raw)
    totals = report.get("Totals") or {}
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "node-report.json").write_text(raw, encoding="utf-8")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    provenance = {
        "node": node,
        "node_kind": "kind control-plane",
        "kube_bench_version": version.splitlines()[0] if version else "",
        "benchmark": args.benchmark,
        "targets": args.targets,
        "config_dir": "/etc/kube-bench/cfg",
        "command": inner,
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "sha256": digest,
        "bytes": len(raw.encode("utf-8")),
        "totals": totals,
    }
    (REPORT_DIR / "PROVENANCE.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    evidence = EVIDENCE_DIR / f"kube-bench-{node}-{stamp}.json"
    evidence.write_text(raw, encoding="utf-8")
    print(json.dumps({"report": str(REPORT_DIR / "node-report.json"), "evidence": str(evidence),
                      "sha256": digest, "totals": totals}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
