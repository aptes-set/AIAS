"""P6 OOB 服务级验收（在 aias-ai 容器内执行）。

为什么在容器内跑：ai 服务按设计不对外发布端口（只有 backend 的 18082 对外），
所以 OOB 的真实验收必须在服务所在网络里打它，而不是假装从宿主机可达。

用法（宿主）：
    docker exec aias-ai python /app/scripts/e2e/verify_p6_oob.py
    docker exec aias-ai python /app/scripts/e2e/verify_p6_oob.py --skip-ttl

覆盖（对应 docs/acceptance/matrix.json P6-01/02/04）：
  P6-01  oob 服务健康（Redis 存储 + DNS 监听）
  P6-02  HTTP 与 DNS 两种 callback 都能落库（真实 UDP 查询 + 真实 HTTP 请求）
  P6-04  负向：跨任务读 callback = 403；未知/过期 token = 404
退出码 0 = 全 PASS。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import sys
import time
from datetime import datetime, timezone
from typing import Any

import httpx

BASE = os.getenv("OOB_SELF_URL", "http://127.0.0.1:8100").rstrip("/")
TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
DNS_HOST = os.getenv("OOB_DNS_HOST", "127.0.0.1")
DNS_PORT = int(os.getenv("OOB_DNS_PORT", "5353"))

RESULTS: list[dict[str, Any]] = []
CLIENT = httpx.Client(base_url=BASE, timeout=30, trust_env=False,
                      headers={"X-Internal-Token": TOKEN})


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def dns_query(qname: str, qtype: int = 1) -> bytes:
    header = struct.pack("!HHHHHH", 0x4242, 0x0100, 1, 0, 0, 0)
    body = b"".join(bytes([len(p)]) + p.encode() for p in qname.split(".")) + b"\x00"
    return header + body + struct.pack("!HH", qtype, 1)


def section_health() -> None:
    health = CLIENT.get("/api/internal/v1/oob/health")
    payload = health.json() if health.status_code == 200 else {}
    check("P6-01 oob 服务健康", health.status_code == 200 and payload.get("ok") is True,
          payload.get("store"))
    check("P6-01 DNS 监听已起", bool(payload.get("dns_listening")),
          {"dns_port": DNS_PORT, "domain": payload.get("domain")})


def section_callbacks(task_a: str) -> str:
    """返回分配的 token（后续负向用例复用它）。"""
    created = CLIENT.post("/api/internal/v1/oob/tokens",
                          json={"task_id": task_a, "kind": "both", "ttl": 600,
                                "note": "p6 acceptance"}).json()
    token = created.get("token", "")
    templates = created.get("templates") or {}
    check("P6-02 token 分配 + 模板生成",
          bool(token) and templates.get("http", "").endswith(f"/oob/http/{token}")
          and templates.get("dns") == f"{token}.oob.local",
          {"token_len": len(token), "http": templates.get("http")})

    hit = CLIENT.post(f"/oob/http/{token}/ssrf-probe?x=1",
                      content=b"OOB-HTTP-CALLBACK", headers={"X-Probe": "p6"})
    check("P6-02 HTTP callback 被接收", hit.status_code == 200 and hit.json().get("ok") is True,
          hit.status_code)

    listing = CLIENT.get("/api/internal/v1/oob/callbacks",
                         params={"task_id": task_a, "token": token}).json()
    first = (listing.get("callbacks") or [{}])[0]
    check("P6-02 HTTP callback 落库",
          listing.get("count", 0) >= 1 and first.get("protocol") == "http"
          and first.get("method") == "POST" and "OOB-HTTP-CALLBACK" in (first.get("body") or "")
          and first.get("query") == "x=1",
          {"count": listing.get("count"), "path": first.get("path")})

    dns_ok = False
    dns_detail: Any = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(3)
        sock.sendto(dns_query(f"{token}.oob.local"), (DNS_HOST, DNS_PORT))
        reply, _addr = sock.recvfrom(512)
        sock.close()
        dns_ok = reply[:2] == b"\x42\x42"
        dns_detail = {"reply_bytes": len(reply)}
    except Exception as exc:  # noqa: BLE001
        dns_detail = f"{type(exc).__name__}: {exc}"
    check("P6-02 DNS 查询得到应答", dns_ok, dns_detail)

    dns_listing = CLIENT.get("/api/internal/v1/oob/callbacks",
                             params={"task_id": task_a, "token": token}).json()
    protocols = [item.get("protocol") for item in dns_listing.get("callbacks") or []]
    check("P6-02 DNS callback 落库", "dns" in protocols, {"protocols": protocols})
    return token


def section_negative(task_a: str, task_b: str, token: str, *, skip_ttl: bool,
                     ttl_wait: int) -> None:
    if not token:
        token = CLIENT.post("/api/internal/v1/oob/tokens",
                            json={"task_id": task_a, "kind": "both", "ttl": 600}).json().get("token", "")

    crossed = CLIENT.get("/api/internal/v1/oob/callbacks",
                         params={"task_id": task_b, "token": token})
    check("P6-04 跨任务读 callback = 403", crossed.status_code == 403, crossed.status_code)

    unknown = CLIENT.get("/oob/http/" + "f" * 32)
    unknown_query = CLIENT.get("/api/internal/v1/oob/callbacks",
                               params={"task_id": task_a, "token": "f" * 32})
    check("P6-04 未知 token = 404（入口/查询）",
          unknown.status_code == 404 and unknown_query.status_code == 404,
          {"entry": unknown.status_code, "query": unknown_query.status_code})

    if skip_ttl:
        check("P6-04 TTL 过期查不到（skipped）", True, "skipped")
        return

    short = CLIENT.post("/api/internal/v1/oob/tokens",
                        json={"task_id": task_a, "kind": "http", "ttl": 30,
                              "note": "ttl expiry"}).json()
    short_token = short.get("token", "")
    time.sleep(max(31, ttl_wait))
    expired = CLIENT.get("/api/internal/v1/oob/callbacks",
                         params={"task_id": task_a, "token": short_token})
    expired_entry = CLIENT.get(f"/oob/http/{short_token}")
    check("P6-04 TTL 过期查不到",
          expired.status_code == 404 and expired_entry.status_code == 404,
          {"query": expired.status_code, "entry": expired_entry.status_code})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-ttl", action="store_true", help="跳过 31s 的 TTL 过期验证")
    parser.add_argument("--ttl-wait", type=int, default=31)
    parser.add_argument("--only", default="all",
                        choices=["all", "P6-01", "P6-02", "P6-04"],
                        help="只跑某一项（matrix 按项取证用）")
    args = parser.parse_args()

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    task_a = f"p6-accept-a-{run_id}"
    task_b = f"p6-accept-b-{run_id}"

    only = args.only.upper() if args.only != "all" else "ALL"
    token = ""
    if only in ("ALL", "P6-01"):
        section_health()
    if only in ("ALL", "P6-02"):
        token = section_callbacks(task_a)
    if only in ("ALL", "P6-04"):
        section_negative(task_a, task_b, token, skip_ttl=args.skip_ttl, ttl_wait=args.ttl_wait)

    summary = {
        "stage": "P6",
        "kind": "oob-service",
        "only": args.only,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base": BASE,
        "tasks": [task_a, task_b],
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    out_dir = os.getenv("OOB_EVIDENCE_DIR", "/tmp")
    try:
        path = os.path.join(out_dir, f"p6-oob-{args.only}-{run_id}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
        print(f"evidence: {path}")
    except Exception as exc:  # noqa: BLE001 写证据失败不影响判定，但要说出来
        print(f"[WARN] evidence write failed: {exc}")

    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
