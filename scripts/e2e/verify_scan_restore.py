"""扫描/漏洞/报告恢复验收（DEL-01/02、S1、S2、S3）。

覆盖：
  DEL-01  /api/finding 路由已下线（404）
  DEL-02  报告改读 vulnerability：造漏洞 → 生成报告 → 正文含漏洞名
  S1-01   建扫描 → FINISHED → 详情有结果
  S2-01   漏洞 CRUD（建/改状态/查/删）
  S2-02   一键入库 imported>0，重复调用 imported=0（幂等）
  S3-01   报告内容/下载/PDF 非空

用法：python scripts/e2e/verify_scan_restore.py [--only DEL-01] [--keep]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "acceptance"
BASE = os.getenv("AIAS_BASE", "http://127.0.0.1:18082")
LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
RESULTS: list[dict[str, Any]] = []
CLEANUP: dict[str, list[str]] = {"scan_task": [], "vulnerability": [], "scan_report": []}


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def mysql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123", "-D", "aias",
         "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return (out.stdout or "").strip()


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BASE, timeout=120, trust_env=False)
        self.token = ""

    def login(self, username: str, password: str) -> None:
        captcha_id = self.client.get("/api/captcha").json()["captchaId"]
        code = subprocess.run(
            ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
             env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning",
             "GET", f"captcha:{captcha_id}"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30).stdout.strip()
        body = self.client.post("/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha_id, "captchaCode": code}).json()
        if body.get("code") != 200:
            raise RuntimeError(f"login failed: {body}")
        self.token = body["data"]["accessToken"]

    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path: str, **kw) -> tuple[int, Any]:
        r = self.client.get(path, headers=self.h(), **kw)
        try:
            return r.status_code, r.json()
        except Exception:  # noqa: BLE001
            return r.status_code, r.content

    def post(self, path: str, payload: Any = None) -> tuple[int, Any]:
        r = self.client.post(path, headers=self.h(), json=payload if payload is not None else {})
        try:
            return r.status_code, r.json()
        except Exception:  # noqa: BLE001
            return r.status_code, r.content

    def put(self, path: str, payload: Any = None) -> tuple[int, Any]:
        r = self.client.put(path, headers=self.h(), json=payload if payload is not None else {})
        try:
            return r.status_code, r.json()
        except Exception:  # noqa: BLE001
            return r.status_code, r.content

    def delete(self, path: str) -> tuple[int, Any]:
        r = self.client.delete(path, headers=self.h())
        try:
            return r.status_code, r.json()
        except Exception:  # noqa: BLE001
            return r.status_code, r.content


def data_of(pair: tuple[int, Any]) -> Any:
    return pair[1].get("data") if isinstance(pair[1], dict) else None


def create_scan(api: Api, scan_type: str = "http_header") -> int:
    status, body = api.post("/api/scan-tasks", {
        "taskName": f"AUDIT-{scan_type}-{int(time.time())}",
        "target": LAB, "scanType": scan_type, "autoReport": False})
    task_id = int(data_of((status, body)) or 0)
    if task_id:
        CLEANUP["scan_task"].append(str(task_id))
    return task_id


def wait_scan(api: Api, task_id: int, timeout: int = 90) -> tuple[str, dict]:
    deadline = time.time() + timeout
    detail: dict = {}
    status = ""
    while time.time() < deadline:
        detail = data_of(api.get(f"/api/scan-tasks/{task_id}")) or {}
        status = str(detail.get("status") or "")
        if status in ("FINISHED", "FAILED", "STOPPED"):
            return status, detail
        time.sleep(2)
    return status, detail


def run(api: Api, only: str) -> None:
    if only in ("ALL", "DEL-01"):
        st, body = api.get("/api/finding/1")
        code = str((body or {}).get("code") or "") if isinstance(body, dict) else ""
        check("DEL-01", "旧 /api/finding 路由已下线（404）", st == 404, {"status": st, "code": code})

    scan_id = 0
    if only in ("ALL", "DEL-02", "S1-01", "S1-02", "S2-02", "S3-01"):
        scan_id = create_scan(api)
        check("S1-01", "创建扫描任务（http_header）", scan_id > 0, scan_id)
        status, detail = wait_scan(api, scan_id) if scan_id else ("", {})
        check("S1-01", "扫描完成（FINISHED）", status == "FINISHED", status)
        result_json = str(detail.get("resultJson") or detail.get("result_json") or "")
        check("S1-01", "扫描详情含结果（findings/headers）",
              bool(result_json) and ("finding" in result_json.lower() or "header" in result_json.lower()),
              {"chars": len(result_json), "head": result_json[:120]})

    if only in ("ALL", "S2-01"):
        name = f"AUDIT-MANUAL-{int(time.time())}"
        st, body = api.post("/api/vulns", {
            "vulnName": name, "level": "low", "status": "open",
            "description": "验收脚本创建", "evidence": "n/a", "fixSuggestion": "n/a"})
        # 该接口返回的是提示语而不是 id，按名字回查（避免依赖 message 文案）
        st_list, body_list = api.get("/api/vulns", params={"pageNum": 1, "pageSize": 50})
        records = ((data_of((st_list, body_list)) or {}).get("records") or [])
        vuln_id = str(next((str(r.get("id")) for r in records if r.get("vulnName") == name), ""))
        if vuln_id:
            CLEANUP["vulnerability"].append(vuln_id)
        check("S2-01", "漏洞新建", st == 200 and bool(vuln_id), {"status": st, "id": vuln_id})
        if vuln_id:
            st2, _ = api.put("/api/vulns/status", {"id": int(vuln_id), "status": "confirmed"})
            check("S2-01", "漏洞状态流转", st2 == 200, st2)
            st3, body3 = api.get("/api/vulns", params={"pageNum": 1, "pageSize": 5})
            total = (data_of((st3, body3)) or {}).get("total")
            check("S2-01", "漏洞列表可查", st3 == 200 and total is not None, {"total": total})

    if only in ("ALL", "S2-02", "S1-02") and scan_id:
        st, body = api.post(f"/api/vulns/import-from-scan/{scan_id}")
        first = data_of((st, body)) or {}
        check("S2-02", "一键入库 imported>0", st == 200 and int(first.get("imported") or 0) > 0,
              {"status": st, "resp": first})
        st2, body2 = api.post(f"/api/vulns/import-from-scan/{scan_id}")
        second = data_of((st2, body2)) or {}
        check("S2-02", "重复入库幂等（imported=0）",
              st2 == 200 and int(second.get("imported") or 0) == 0, second)
        # S1-02：信息类结果必须进漏洞库且定级合理（http_header → low）
        st3, body3 = api.get("/api/vulns", params={"keyword": "缺少安全响应头", "pageNum": 1, "pageSize": 20})
        page = data_of((st3, body3)) or {}
        records = page.get("records") or []
        names = [str(r.get("vulnName") or "") for r in records]
        levels = {str(r.get("level") or "") for r in records}
        check("S1-02", "信息类扫描结果入库（http_header → low）",
              bool(records) and levels == {"low"} and all("缺少安全响应头" in n for n in names),
              {"count": len(records), "levels": sorted(levels), "sample": names[:3]})

    if only in ("ALL", "DEL-02", "S3-01") and scan_id:
        if only in ("ALL", "DEL-02"):
            # 报告要验证"读漏洞表"，先把扫描结果入库（幂等，重复调用返回 0 也不影响）
            api.post(f"/api/vulns/import-from-scan/{scan_id}")
        st, body = api.post(f"/api/reports/generate/{scan_id}")
        report_id = data_of((st, body))
        if report_id:
            CLEANUP["scan_report"].append(str(report_id))
        check("S3-01", "生成扫描报告", st == 200 and bool(report_id), {"status": st, "id": report_id})
        if report_id:
            st2, content = api.get(f"/api/reports/{report_id}/content")
            if isinstance(content, (bytes, bytearray)):
                text = content.decode("utf-8", "replace")
            elif isinstance(content, str):
                text = content
            else:
                text = json.dumps(content, ensure_ascii=False, default=str)
            check("S3-01", "报告正文非空", st2 == 200 and len(text) > 200, {"chars": len(text)})
            if only in ("ALL", "DEL-02"):
                check("DEL-02", "报告正文来自漏洞表（含入库的漏洞名）",
                      ("漏洞" in text) and (("缺少安全响应头" in text) or ("AUDIT" in text)),
                      {"head": text[:160]})
            st3, pdf = api.get(f"/api/reports/{report_id}/pdf")
            blob = pdf if isinstance(pdf, (bytes, bytearray)) else b""
            check("S3-01", "PDF 导出（%PDF）", st3 == 200 and blob[:4] == b"%PDF",
                  {"status": st3, "bytes": len(blob)})


def cleanup() -> None:
    for task_id in CLEANUP["scan_task"]:
        mysql(f"DELETE FROM vulnerability WHERE task_id={task_id};")
        mysql(f"DELETE FROM scan_report WHERE task_id={task_id};")
        mysql(f"DELETE FROM scan_task WHERE id={task_id};")
    if CLEANUP["vulnerability"]:
        ids = ",".join(CLEANUP["vulnerability"])
        mysql(f"DELETE FROM vulnerability WHERE id IN ({ids});")
    if CLEANUP["scan_report"]:
        ids = ",".join(CLEANUP["scan_report"])
        mysql(f"DELETE FROM scan_report WHERE id IN ({ids});")
    print(f"[cleanup] scan={len(CLEANUP['scan_task'])} vuln={len(CLEANUP['vulnerability'])} "
          f"report={len(CLEANUP['scan_report'])} 剩余 task={mysql('SELECT COUNT(*) FROM scan_task;')}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="all",
                        choices=["all", "DEL-01", "DEL-02", "S1-01", "S1-02",
                                 "S2-01", "S2-02", "S3-01"])
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    api = Api()
    api.login(env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD", ""))
    only = args.only.upper() if args.only != "all" else "ALL"
    try:
        run(api, only)
    finally:
        if not args.keep:
            cleanup()

    summary = {"stage": "SCAN-RESTORE", "only": args.only,
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"])}
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"scan-restore-{args.only}-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
