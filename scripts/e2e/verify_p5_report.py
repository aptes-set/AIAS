"""P5 报告 / PoC / PDF / 负向 验收（宿主机执行，打真实 backend + 真实 AI 渲染）。

覆盖 docs/acceptance/matrix.json 的 P5-02..P5-09：
  P5-02  stop → 基于当前内容出报告（incomplete，九段齐全）
  P5-03  手动出报告 POST /api/v1/tasks/{id}/report（任何状态可用）
  P5-04  final/incomplete 报告九段结构 + five_lens + thinking 不进正文
  P5-05  负向：confirmed finding 无 verified PoC → 409 POC_REQUIRED；补 PoC 后放行
  P5-06  重复 finalize 幂等（同一 report_id）
  P5-07  PoC 可回放（真发请求，匹配 expected_result）；越界 replay → 409 SCOPE_DENIED
  P5-08  PDF 中文与章节可抽取（pypdf）
  P5-09  PDF 负向：无 token 401 / 他人任务 404

用法：
    python scripts/e2e/verify_p5_report.py            # 全跑
    python scripts/e2e/verify_p5_report.py --only P5-03
退出码 0 = 全 PASS。任务结束后按 id 精确清理（含子表），保证主库 task=0。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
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

RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []
LAYERS = [
    "task_evidence", "task_attempt", "task_tree", "task_finding", "task_poc",
    "task_claim", "task_experiment", "task_report", "task_event",
    "task_transition", "task_scope", "task_context", "task",
]

NINE = ["一、执行摘要", "二、范围与授权", "三、运行策略与预算", "四、攻击面与目标模型",
        "五、发现详情", "六、攻击链", "七、证据链附录", "八、风险与修复建议",
        "九、结论与后续动作"]


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def mysql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123",
         "-D", "aias", "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60,
    )
    return (out.stdout or "").strip()


def redis_get(key: str) -> str:
    password = env_value("REDIS_PASSWORD", "local_redis_123")
    out = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", password, "--no-auth-warning",
         "GET", key],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30,
    )
    return (out.stdout or "").strip()


class Api:
    def __init__(self, base: str = BASE):
        self.base = base.rstrip("/")
        self.client = httpx.Client(base_url=self.base, timeout=120, trust_env=False)
        self.token = ""

    def login(self, username: str, password: str) -> None:
        # 2026-12-10：同 verify_stack —— admin 走 bootstrap，其它账号缺失自动注册
        from _lab_auth import login_any  # noqa: PLC0415

        token = login_any(self.client, username, password)
        if not token:
            raise RuntimeError(f"login failed: user={username}")
        self.token = token

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path: str, **kwargs) -> tuple[int, Any]:
        response = self.client.get(path, headers=self.headers(), **kwargs)
        try:
            return response.status_code, response.json()
        except Exception:  # noqa: BLE001 非 JSON（PDF 等）
            return response.status_code, response.content

    def post(self, path: str, payload: dict | None = None) -> tuple[int, Any]:
        response = self.client.post(path, headers=self.headers(), json=payload or {})
        try:
            return response.status_code, response.json()
        except Exception:  # noqa: BLE001
            return response.status_code, response.content

    def internal(self, path: str, payload: dict | None = None) -> tuple[int, Any]:
        headers = {"X-Internal-Token": env_value("INTERNAL_API_TOKEN")}
        response = self.client.post(path, headers=headers, json=payload or {})
        try:
            return response.status_code, response.json()
        except Exception:  # noqa: BLE001
            return response.status_code, response.content

    def data(self, result: tuple[int, Any]) -> Any:
        status, body = result
        if isinstance(body, dict):
            return body.get("data")
        return None


def create_engagement(api: Api, targets: list[str]) -> int:
    """建一条 active 的交战记录。

    2026-12-10：Phase 2 的 ROE 闸门补上了 backend PoC replay 路径（N-29），
    没有 engagement 的任务 replay 会 409 ROE_DENIED（P5-07 正向断言就是这么红的）。
    所以 P5 的任务必须绑一条合法交战，负向的"越界 replay 409"另有用例覆盖。
    """
    from datetime import datetime, timedelta

    now = datetime.now()
    status, body = api.post("/api/engagements", {
        "name": f"P5 report e2e {int(time.time())}",
        "authorizationRef": f"E2E-P5-{uuid.uuid4().hex[:6]}",
        "status": "active",
        "targets": [{"type": "host", "value": item, "in_scope": True} for item in targets],
        "windowStart": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
        "windowEnd": (now + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%S"),
        "riskProfile": "standard",
    })
    data = api.data((status, body)) or {}
    engagement_id = int(data.get("id") or 0)
    if engagement_id:
        CREATED_ENGAGEMENTS.append(engagement_id)
    return engagement_id


def create_task(api: Api, target: str, engagement_id: int | None = None) -> str:
    payload = {
        "target": target,
        "mode": "recon",
        "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "AIAS-P5"},
    }
    if engagement_id:
        payload["engagementId"] = engagement_id
    status, body = api.post("/api/v1/tasks", payload)
    if status >= 300 or not isinstance(body, dict) or body.get("code") != 200:
        raise RuntimeError(f"create task failed: {status} {body}")
    task_id = body["data"]["taskId"]
    CREATED_TASKS.append(task_id)
    return task_id


def pick(data: dict, *keys: str):
    """POST /report 返回 snake_case（report_id/five_lens），GET 返回 camelCase（reportId/fiveLens）。"""
    for key in keys:
        if isinstance(data, dict) and data.get(key) not in (None, "", [], {}):
            return data.get(key)
    return None


def report_markdown(api: Api, task_id: str) -> str:
    data = api.data(api.get(f"/api/v1/tasks/{task_id}/report")) or {}
    return pick(data, "markdown", "content") or ""


def ensure_report(api: Api, task_id: str) -> str:
    """单项验收（--only）时也要先有一份报告：GET 拿不到就手动定稿一次。"""
    markdown = report_markdown(api, task_id)
    if markdown:
        return markdown
    api.post(f"/api/v1/tasks/{task_id}/report", {"reason": "acceptance preflight"})
    return report_markdown(api, task_id)


def sections_present(markdown: str) -> dict[str, bool]:
    return {title: title in markdown for title in NINE}


def add_evidence(api: Api, task_id: str) -> str:
    status, body = api.internal(f"/api/internal/v1/tasks/{task_id}/tree/evidence", {
        "type": "http_exchange",
        "source": "http://lab-l1:18100/healthz",
        "summary": "GET /healthz -> 200 {\"status\":\"ok\"}",
        "payload": {"status": 200, "body_preview": "{\"status\":\"ok\"}"},
    })
    if status >= 300 or not isinstance(body, dict):
        raise RuntimeError(f"evidence failed: {status} {body}")
    return str((body.get("data") or {}).get("id") or "")


def run(api: Api, only: str) -> None:
    # 2026-12-10：replay 现在受 ROE 闸门约束（N-29 补的 backend 路径），任务必须绑合法交战
    engagement_id = create_engagement(api, ["lab-l1", "lab-l1:18100"])
    task_id = create_task(api, "http://lab-l1:18100/healthz", engagement_id=engagement_id)

    # ---------------------------------------------------------------- P5-03 手动出报告
    if only in ("ALL", "P5-03"):
        status, body = api.post(f"/api/v1/tasks/{task_id}/report",
                                {"reason": "manual acceptance"})
        data = api.data((status, body)) or {}
        markdown = data.get("markdown") or ""
        check("P5-03", "运行中任务可手动出报告（HTTP 200）", status == 200, status)
        check("P5-03", "手动报告带 report_id/markdown", bool(pick(data, "report_id", "reportId")) and bool(markdown),
              {"report_id": pick(data, "report_id", "reportId"), "chars": len(markdown)})

    # ---------------------------------------------------------------- P5-04 九段 + five_lens
    if only in ("ALL", "P5-04"):
        markdown = ensure_report(api, task_id)
        present = sections_present(markdown)
        check("P5-04", "报告九段齐全（固定中文标题）", all(present.values()),
              {k: v for k, v in present.items() if not v} or "9/9")
        data = api.data(api.get(f"/api/v1/tasks/{task_id}/report")) or {}
        five = pick(data, "fiveLens", "five_lens") or {}
        expected = {"attack_surface", "dataflow", "code_audit", "business", "evidence_chain"}
        check("P5-04", "five_lens 五视角齐全", expected <= set(five or {}), sorted(five or {}))
        blob = json.dumps(data, ensure_ascii=False).lower()
        check("P5-04", "thinking/推理草稿不进报告正文",
              "thinking" not in markdown.lower() and "<thinking>" not in blob,
              {"markdown_chars": len(markdown)})

    # ---------------------------------------------------------------- P5-06 幂等
    if only in ("ALL", "P5-06"):
        ensure_report(api, task_id)
        first = api.data(api.get(f"/api/v1/tasks/{task_id}/report")) or {}
        status, body = api.post(f"/api/v1/tasks/{task_id}/report", {"reason": "repeat"})
        again = api.data((status, body)) or {}
        check("P5-06", "重复 finalize 返回同一 report_id",
              bool(pick(first, "report_id", "reportId"))
              and pick(first, "report_id", "reportId") == pick(again, "report_id", "reportId"),
              {"first": pick(first, "report_id", "reportId"),
                                                "again": pick(again, "report_id", "reportId")})
        status2, body2 = api.post(f"/api/v1/tasks/{task_id}/report",
                                  {"reason": "regen", "regenerate": True})
        regen = api.data((status2, body2)) or {}
        check("P5-06", "regenerate 仍是同一 report_id（内容重写）",
              pick(regen, "report_id", "reportId") == pick(first, "report_id", "reportId"),
              pick(regen, "report_id", "reportId"))
        count = mysql(f"SELECT COUNT(*) FROM task_report WHERE task_id='{task_id}';")
        check("P5-06", "库中只有一份报告", count == "1", count)

    # ---------------------------------------------------------------- P5-05 PoC 门禁
    poc_id = ""
    if only in ("ALL", "P5-05"):
        evidence_id = add_evidence(api, task_id)
        status_no_poc, body_no_poc = api.internal(
            f"/api/internal/v1/tasks/{task_id}/tree/finding",
            {"title": "confirmed without poc", "severity": "high", "status": "confirmed",
             "evidence_ids": [evidence_id]})
        code = ""
        if isinstance(body_no_poc, dict):
            code = str(body_no_poc.get("code") or "")
        check("P5-05", "confirmed 无 PoC 被拒绝（409 POC_REQUIRED）",
              status_no_poc == 409 and code == "POC_REQUIRED",
              {"status": status_no_poc, "code": code})

        status_poc, body_poc = api.post(f"/api/v1/tasks/{task_id}/pocs", {
            "name": "healthz 越权读取复现",
            "request_raw": json.dumps({
                "method": "GET",
                "url": "http://lab-l1:18100/healthz",
                "headers": {},
            }),
            "response_raw": '{"status":"ok","variants":["a","b"]}',
            "reproduce_steps": "1) GET http://lab-l1:18100/healthz",
            "expected_result": "200",
            "evidence_ids": [evidence_id],
            "confidence": "high",
            "verified": True,
        })
        poc = api.data((status_poc, body_poc)) or {}
        poc_id = str(poc.get("id") or "")
        check("P5-05", "verified PoC 创建成功", status_poc == 200 and bool(poc_id), poc_id)

        status_ok, body_ok = api.internal(
            f"/api/internal/v1/tasks/{task_id}/tree/finding",
            {"title": "confirmed with poc", "severity": "high", "status": "confirmed",
             "evidence_ids": [evidence_id], "poc_id": poc_id})
        check("P5-05", "带 verified PoC 的 confirmed finding 放行", status_ok == 200,
              {"status": status_ok, "body": str(body_ok)[:160]})

    # ---------------------------------------------------------------- P5-07 回放 + 越界
    if only in ("ALL", "P5-07"):
        if not poc_id:
            listed = api.data(api.get(f"/api/v1/tasks/{task_id}/pocs")) or []
            poc_id = str((listed[0] if listed else {}).get("id") or "")
        if not poc_id:
            created = api.data(api.post(f"/api/v1/tasks/{task_id}/pocs", {
                "name": "replay preflight",
                "request_raw": json.dumps({"method": "GET",
                                           "url": "http://lab-l1:18100/healthz",
                                           "headers": {}}),
                "expected_result": "200",
                "confidence": "high",
            })) or {}
            poc_id = str(created.get("id") or "")
        replay = api.data(api.post(f"/api/v1/tasks/{task_id}/pocs/{poc_id}/replay")) or {}
        check("P5-07", "按 PoC 真发请求并匹配 expected_result",
              replay.get("status") == 200 and replay.get("matchedExpected") is True,
              {k: replay.get(k) for k in ("status", "matchedExpected", "url", "elapsedMs")})

        status_oob, body_oob = api.post(f"/api/v1/tasks/{task_id}/pocs", {
            "name": "out of scope",
            "request_raw": json.dumps({"method": "GET", "url": "http://example.com/", "headers": {}}),
            "expected_result": "200",
        })
        out_poc = api.data((status_oob, body_oob)) or {}
        out_id = str(out_poc.get("id") or "")
        status_deny, body_deny = api.post(
            f"/api/v1/tasks/{task_id}/pocs/{out_id}/replay") if out_id else (0, {})
        deny_code = str((body_deny or {}).get("code") or "") if isinstance(body_deny, dict) else ""
        check("P5-07", "越界目标 replay 被拒（409 SCOPE_DENIED）",
              status_deny == 409 and deny_code == "SCOPE_DENIED",
              {"status": status_deny, "code": deny_code})

    # ---------------------------------------------------------------- P5-02 stop → 报告
    if only in ("ALL", "P5-02"):
        stop = api.data(api.post(f"/api/v1/tasks/{task_id}/stop", {"reason": "p5 acceptance stop"})) or {}
        deadline = time.time() + 10
        kind = ""
        markdown = ""
        while time.time() < deadline:
            data = api.data(api.get(f"/api/v1/tasks/{task_id}/report")) or {}
            kind = str(pick(data, "kind") or "")
            markdown = data.get("markdown") or ""
            if kind == "incomplete" and markdown:
                break
            time.sleep(0.5)
        elapsed = 10 - max(0, deadline - time.time())
        present = sections_present(markdown)
        check("P5-02", "stop 后 ≤10s 生成报告（kind=incomplete）", kind == "incomplete",
              {"kind": kind, "state": stop.get("state"), "wait_s": round(elapsed, 1)})
        check("P5-02", "stop 报告仍为九段", all(present.values()),
              {k: v for k, v in present.items() if not v} or "9/9")

    # ---------------------------------------------------------------- P5-08 PDF 抽取
    if only in ("ALL", "P5-08"):
        ensure_report(api, task_id)
        status, body = api.get(f"/api/v1/tasks/{task_id}/report/pdf")
        blob = body if isinstance(body, (bytes, bytearray)) else b""
        pdf_path = EVIDENCE_DIR / f"p5-report-{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        if blob:
            EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(blob)
        check("P5-08", "PDF 端点返回真 PDF（%PDF + >5KB）",
              status == 200 and blob[:4] == b"%PDF" and len(blob) > 5120,
              {"status": status, "bytes": len(blob), "path": str(pdf_path)})
        text = ""
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(pdf_path))
            text = "".join((page.extract_text() or "") for page in reader.pages)
            check("P5-08", "pypdf 抽取到中文段落标题「执行摘要/发现详情/结论与后续动作」",
                  all(title in text for title in ("执行摘要", "发现详情", "结论与后续动作")),
                  {"pages": len(reader.pages), "chars": len(text)})
        except Exception as exc:  # noqa: BLE001
            check("P5-08", "pypdf 抽取中文段落标题", False, f"{type(exc).__name__}: {exc}")

    # ---------------------------------------------------------------- P5-09 PDF 负向
    if only in ("ALL", "P5-09"):
        raw = httpx.get(f"{BASE}/api/v1/tasks/{task_id}/report/pdf", timeout=30, trust_env=False)
        check("P5-09", "无 token 取 PDF → 401", raw.status_code == 401, raw.status_code)

        other = Api()
        other.login(env_value("E2E_USERNAME", "e2e_runner"),
                    env_value("E2E_PASSWORD", "E2e!Passw0rd2026"))
        foreign = other.client.get(f"/api/v1/tasks/{task_id}/report/pdf",
                                   headers=other.headers())
        check("P5-09", "他人任务取 PDF → 404", foreign.status_code == 404, foreign.status_code)


def cleanup() -> None:
    if not CREATED_TASKS:
        return
    ids = ",".join(f"'{t}'" for t in CREATED_TASKS)
    for table in LAYERS:
        mysql(f"DELETE FROM {table} WHERE {'id' if table == 'task' else 'task_id'} IN ({ids});")
    remaining = mysql(f"SELECT COUNT(*) FROM task WHERE id IN ({ids});")
    print(f"[cleanup] tasks={len(CREATED_TASKS)} remaining={remaining}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="all",
                        choices=["all", "P5-02", "P5-03", "P5-04", "P5-05",
                                 "P5-06", "P5-07", "P5-08", "P5-09"])
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    api = Api()
    api.login(env_value("ADMIN_USERNAME", "admin"),
              env_value("ADMIN_PASSWORD", "Sentinel@Test2026"))
    only = args.only.upper() if args.only != "all" else "ALL"
    try:
        run(api, only)
    finally:
        if not args.keep:
            cleanup()

    summary = {
        "stage": "P5",
        "only": args.only,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base": BASE,
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"p5-report-{args.only}-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
