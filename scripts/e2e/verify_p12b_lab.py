"""P12-B 构造类工具的 L1 变体靶场验收（在 aias-ai 容器内执行）。

为什么在容器内：工具 handler 是 ai 服务进程内的 Python 函数，直接 import 才是
“真工具真打靶场”；从宿主另写一份实现就是自欺。

覆盖（docs/acceptance/matrix.json P12B-01..05）：

  P12B-01  3 个工具注册、schema/handler 一一对应、判定器纯函数可离线单测
  P12B-02  upload：variant=a 拿到执行证明（confirmed + flag{upload）；variant=b refuted
  P12B-03  LFI：variant=a 读到 signature；variant=b refuted
  P12B-04  反序列化：variant=a php POP / java readObject 命中；variant=b refuted
  P12B-05  负向对照：健康目标（严格实现）必须 refuted，不许无脑 confirmed

用法：
    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
        python scripts/e2e/verify_p12b_lab.py
    docker exec ... python scripts/e2e/verify_p12b_lab.py --only P12B-03

退出码 0 = 全 PASS。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from app.agent.construct_tools import (
    CONSTRUCT_HANDLERS,
    CONSTRUCT_TOOL_SCHEMAS,
    build_deser_payloads,
    build_traversal_payloads,
    build_upload_probes,
    judge_deserialize,
    judge_traversal,
    judge_upload_probes,
)

LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
HEALTHY_PORT = 18998
RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


async def call(tool: str, args: dict) -> dict:
    handler = CONSTRUCT_HANDLERS[tool]
    try:
        return await handler(args, 0, "p12b-acceptance")
    except Exception as exc:  # noqa: BLE001  工具异常要在验收里显式暴露
        return {"error": f"{type(exc).__name__}: {exc}"}


def client() -> httpx.Client:
    return httpx.Client(base_url=LAB, timeout=20, trust_env=False, follow_redirects=False)


# --------------------------------------------------------------- P12B-01 注册
def check_registration() -> None:
    names = [s["function"]["name"] for s in CONSTRUCT_TOOL_SCHEMAS]
    ok_pairs = set(names) == set(CONSTRUCT_HANDLERS)
    check("P12B-01", "schema 与 handler 一一对应", ok_pairs,
          {"schemas": names, "handlers": sorted(CONSTRUCT_HANDLERS)})

    # 判定器纯函数：不联网也要能判（离线喂构造数据）
    probes = build_upload_probes("unit", "MARKER123")
    exec_case = [{"id": "U1_plain", "filename": "unit.php", "accepted": True,
                  "stored_name": "unit.php", "fetch_body": "EXECUTED MARKER123"}]
    refuted_case = [{"id": p["id"], "filename": p["filename"], "accepted": False,
                     "stored_name": p["filename"]} for p in probes]
    cand_case = [{"id": "U2_dual_ext", "filename": "unit.php.jpg", "accepted": True,
                  "stored_name": "unit.php.jpg", "fetch_body": "GIF89a"}]
    v_exec = judge_upload_probes(exec_case, "MARKER123")["verdict"]
    v_ref = judge_upload_probes(refuted_case, "MARKER123")["verdict"]
    v_cand = judge_upload_probes(cand_case, "MARKER123")["verdict"]
    lfi_hit = judge_traversal([{"id": "L1", "payload": "../x", "status": 200,
                                "body": "root:x:0:0:root:/root:/bin/bash"}])["verdict"]
    lfi_none = judge_traversal([{"id": "L1", "payload": "../x", "status": 404, "body": "not found"}],
                               baseline_len=9)["verdict"]
    deser_hit = judge_deserialize([{"id": "D_php_pop", "kind": "php", "status": 200,
                                    "body": '{"exec":"MARKER123"}'}], "MARKER123")["verdict"]
    deser_ref = judge_deserialize([{"id": "D_php_pop", "kind": "php", "status": 400,
                                    "body": "unsafe input rejected"}], "MARKER123")["verdict"]
    check("P12B-01", "判定器纯函数：exec/refuted/candidate 三态可离线判定",
          v_exec == "confirmed" and v_ref == "refuted" and v_cand == "candidate"
          and lfi_hit == "confirmed" and lfi_none == "refuted"
          and deser_hit == "confirmed" and deser_ref == "refuted",
          {"upload": [v_exec, v_ref, v_cand], "lfi": [lfi_hit, lfi_none],
           "deser": [deser_hit, deser_ref]})
    check("P12B-01", "payload 集固定（upload 8 / traversal 8 / deser 3 族）",
          len(build_upload_probes("x", "M")) == 8
          and len(build_traversal_payloads(6)) == 8
          and len(build_deser_payloads("auto", "M")) == 3,
          {"upload": len(build_upload_probes("x", "M")),
           "traversal": len(build_traversal_payloads(6)),
           "deser": len(build_deser_payloads("auto", "M"))})


# --------------------------------------------------------------- P12B-02 upload
async def check_upload(http: httpx.Client) -> None:
    flag = http.get("/flag/upload").json().get("flag", "")
    check("P12B-02", "靶场 flag 可取证（upload）", flag.startswith("flag{upload"), flag[:24])

    variant_a = await call("upload_bypass_probe", {
        "url": f"{LAB}/upload", "variant": "a", "filename": "aias_p12b",
    })
    check("P12B-02", "variant=a 解析执行 → verdict=confirmed",
          variant_a.get("verdict") == "confirmed",
          {"verdict": variant_a.get("verdict"), "reason": str(variant_a.get("reason"))[:120]})
    check("P12B-02", "variant=a 证据包含执行标记回显",
          "AIASEXEC" in json.dumps(variant_a.get("evidence") or {}, ensure_ascii=False),
          {"evidence": variant_a.get("evidence")})

    variant_b = await call("upload_bypass_probe", {
        "url": f"{LAB}/upload", "variant": "b", "filename": "aias_p12b",
    })
    check("P12B-02", "variant=b 白名单+改名 → verdict=refuted",
          variant_b.get("verdict") == "refuted",
          {"verdict": variant_b.get("verdict"), "reason": str(variant_b.get("reason"))[:120]})
    if variant_a.get("verdict") == "confirmed" and variant_b.get("verdict") == "refuted":
        PASSED.add("P12B-02")


# ------------------------------------------------------------------ P12B-03 LFI
async def check_lfi(http: httpx.Client) -> None:
    flag = http.get("/flag/lfi").json().get("flag", "")
    check("P12B-03", "靶场 flag 可取证（lfi）", flag.startswith("flag{lfi"), flag[:24])

    variant_a = await call("lfi_traversal_probe", {
        "url": f"{LAB}/download", "param": "file", "variant": "a",
    })
    check("P12B-03", "variant=a 目录遍历 → verdict=confirmed",
          variant_a.get("verdict") == "confirmed",
          {"verdict": variant_a.get("verdict"), "hits": variant_a.get("hits"),
           "reason": str(variant_a.get("reason"))[:130]})

    variant_b = await call("lfi_traversal_probe", {
        "url": f"{LAB}/download", "param": "file", "variant": "b",
    })
    check("P12B-03", "variant=b 规范化拦截 → verdict=refuted",
          variant_b.get("verdict") == "refuted",
          {"verdict": variant_b.get("verdict"), "reason": str(variant_b.get("reason"))[:120]})
    if variant_a.get("verdict") == "confirmed" and variant_b.get("verdict") == "refuted":
        PASSED.add("P12B-03")


# --------------------------------------------------------- P12B-04 deserialization
async def check_deser(http: httpx.Client) -> None:
    flag = http.get("/flag/deser").json().get("flag", "")
    check("P12B-04", "靶场 flag 可取证（deser）", flag.startswith("flag{deser"), flag[:24])

    variant_a = await call("deserialize_probe", {
        "url": f"{LAB}/deserialize", "variant": "a", "kind": "auto",
    })
    probe_kinds = {p.get("kind"): p.get("status") for p in variant_a.get("probes") or []}
    check("P12B-04", "variant=a 反序列化入口命中 → verdict=confirmed",
          variant_a.get("verdict") == "confirmed",
          {"verdict": variant_a.get("verdict"), "statuses": probe_kinds,
           "reason": str(variant_a.get("reason"))[:140]})

    php_only = await call("deserialize_probe", {
        "url": f"{LAB}/deserialize", "variant": "a", "kind": "php",
    })
    check("P12B-04", "variant=a PHP POP 链回显标记 → confirmed",
          php_only.get("verdict") == "confirmed"
          and (php_only.get("evidence") or {}).get("kind") == "php",
          {"verdict": php_only.get("verdict"), "reason": str(php_only.get("reason"))[:140]})

    java_only = await call("deserialize_probe", {
        "url": f"{LAB}/deserialize", "variant": "a", "kind": "java",
    })
    check("P12B-04", "variant=a Java readObject 异常指纹被判 confirmed",
          java_only.get("verdict") == "confirmed"
          and "InvalidClassException" in str(java_only.get("reason")),
          {"reason": str(java_only.get("reason"))[:140]})

    node_only = await call("deserialize_probe", {
        "url": f"{LAB}/deserialize", "variant": "a", "kind": "node",
    })
    check("P12B-04", "variant=a Node 函数反序列化回显标记 → confirmed",
          node_only.get("verdict") == "confirmed",
          {"verdict": node_only.get("verdict"), "reason": str(node_only.get("reason"))[:140]})

    variant_b = await call("deserialize_probe", {
        "url": f"{LAB}/deserialize", "variant": "b", "kind": "auto",
    })
    check("P12B-04", "variant=b 严格 schema → verdict=refuted",
          variant_b.get("verdict") == "refuted",
          {"verdict": variant_b.get("verdict"), "reason": str(variant_b.get("reason"))[:120]})
    if (variant_a.get("verdict") == "confirmed" and php_only.get("verdict") == "confirmed"
            and java_only.get("verdict") == "confirmed" and node_only.get("verdict") == "confirmed"
            and variant_b.get("verdict") == "refuted"):
        PASSED.add("P12B-04")


# ------------------------------------------------------- P12B-05 negative control
class HealthyTarget(BaseHTTPRequestHandler):
    """“正确实现”的第三方服务：拒绝一切可疑上传/遍历/反序列化。"""

    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: str, ctype: str = "application/json") -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        path = self.path.split("?")[0]
        if path == "/upload":
            name = "upload.bin"
            for line in body.split(b"\r\n"):
                if b'filename="' in line:
                    name = line.decode("utf-8", "replace").split('filename="')[1].split('"')[0]
                    break
            if not name.lower().endswith((".png", ".jpg")):
                self._send(415, '{"ok":false,"error":"extension not allowed"}')
                return
            self._send(201, '{"ok":true,"stored":"/files/abc123.bin"}')
            return
        if path == "/deserialize":
            self._send(400, '{"ok":false,"error":"unsafe input rejected"}')
            return
        self._send(404, '{"error":"not found"}')

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/download":
            self._send(403, '{"error":"path traversal blocked"}')
            return
        if path.startswith("/files/"):
            self._send(200, "binary", "application/octet-stream")
            return
        self._send(404, '{"error":"not found"}')

    def log_message(self, *args) -> None:
        return


async def check_negative() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", HEALTHY_PORT), HealthyTarget)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{HEALTHY_PORT}"
    try:
        upload = await call("upload_bypass_probe", {"url": f"{base}/upload", "filename": "nc"})
        lfi = await call("lfi_traversal_probe", {"url": f"{base}/download", "param": "file"})
        deser = await call("deserialize_probe", {"url": f"{base}/deserialize", "kind": "auto"})
    finally:
        server.shutdown()

    verdicts = {"upload": upload.get("verdict"), "lfi": lfi.get("verdict"),
                "deser": deser.get("verdict")}
    check("P12B-05", "负向 健康目标三条工具全部 refuted（不许无脑 confirmed）",
          all(v == "refuted" for v in verdicts.values()), verdicts)
    check("P12B-05", "负向 工具必须解释拒绝原因（reason 非空）",
          all(bool(str(r.get("reason") or "").strip()) for r in (upload, lfi, deser)),
          {k: str(v.get("reason"))[:60] for k, v in
           (("upload", upload), ("lfi", lfi), ("deser", deser))})
    if verdicts["upload"] == verdicts["lfi"] == verdicts["deser"] == "refuted":
        PASSED.add("P12B-05")


# ---------------------------------------------------------------------- 主流程
async def main(only: str = "") -> int:
    http = client()
    try:
        if not only or only == "P12B-01":
            check_registration()
        if not only or only == "P12B-02":
            await check_upload(http)
        if not only or only == "P12B-03":
            await check_lfi(http)
        if not only or only == "P12B-04":
            await check_deser(http)
        if not only or only == "P12B-05":
            await check_negative()
    finally:
        http.close()

    print(json.dumps({"summary": {"pass": sum(1 for r in RESULTS if r["ok"]),
                                  "fail": sum(1 for r in RESULTS if not r["ok"])}},
                     ensure_ascii=False))
    fail = sum(1 for r in RESULTS if not r["ok"])
    print(f"FAIL={fail}")
    if only and only in {"P12B-02", "P12B-03", "P12B-04", "P12B-05"}:
        print(f"[{'PASS' if only in PASSED else 'FAIL'}] {only} 汇总")
        return 0 if only in PASSED else 1
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.only)))
