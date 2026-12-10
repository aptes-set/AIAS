"""AIAS P2/P3/P4 + AUTH 真实栈验收脚本（本地 Docker Compose 环境）。

用途：
  按 docs/00-PLAN.md 与 docs/archive/2026-12/P2-P3-P4-DEFINITION-OF-DONE.md 的验收点，对运行中的 AIAS 服务做
  真实 HTTP 验证（不是单元测试）。每一步输出 PASS/FAIL，并把 JSON 证据写入
  docs/evidence/ 目录。

说明：
  - 验证码通过 Redis 读取（仅本脚本的本地验收夹具；产品代码不读取验证码，
    也不识别/破解验证码）。这是为了在无人值守的本地验收中走完真实链路。
  - 任务 target 带 AIAS-TEST- 前缀，结束后按 task_id 精确清理。

用法：
  python scripts/e2e/verify_stack.py
  python scripts/e2e/verify_stack.py --base http://127.0.0.1:18082 --keep

依赖：httpx（项目已安装）。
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
EVIDENCE_DIR = ROOT / "docs" / "evidence"

RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def redis_get(key: str) -> str:
    password = env_value("REDIS_PASSWORD", "local_redis_123")
    out = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", password,
         "--no-auth-warning", "GET", key],
        capture_output=True, text=True, timeout=20,
    )
    return (out.stdout or "").strip()


def mysql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123",
         "-D", "aias", "-N", "-e", sql],
        capture_output=True, text=True, timeout=30,
    )
    return (out.stdout or "").strip()


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        # 本机验收：忽略系统代理，避免 127.0.0.1 被 Clash 等代理接管返回 502
        self.client = httpx.Client(base_url=self.base, timeout=30, trust_env=False)
        self.token = ""

    def captcha(self) -> tuple[str, str]:
        body = self.client.get("/api/captcha").json()
        captcha_id = body.get("captchaId")
        return captcha_id, redis_get(f"captcha:{captcha_id}")

    def login(self, username: str, password: str) -> dict[str, Any]:
        # 2026-12-10：新库上 admin 带 must_change_password、e2e_runner 可能不存在 ->
        # 统一走 _lab_auth.login_any（admin 改密再登录；其它账号缺失则自动注册）。
        from _lab_auth import login_any  # noqa: PLC0415

        token = login_any(self.client, username, password)
        if not token:
            body = self.client.post("/api/auth/login", json={
                "username": username, "password": password,
                "captchaId": "", "captchaCode": "",
            }).json()
            raise RuntimeError(f"login failed: {body}")
        self.token = token
        return {"accessToken": token}

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path: str, **kwargs) -> dict[str, Any]:
        response = self.client.get(path, headers=self.headers(), **kwargs)
        return response.json()

    def post(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self.client.post(path, headers=self.headers(), json=payload or {})
        return response.json()

    def internal(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"X-Internal-Token": env_value("INTERNAL_API_TOKEN")}
        response = self.client.post(path, headers=headers, json=payload or {})
        return response.json()


def create_task(api: Api, target: str, mode: str = "recon") -> str:
    body = api.post("/api/v1/tasks", {
        "target": target,
        "mode": mode,
        "scope": {"allowed_capabilities": ["recon.http", "auth.login"], "e2e": "AIAS-TEST"},
    })
    task_id = body["data"]["taskId"]
    CREATED_TASKS.append(task_id)
    return task_id


def test_task_lifecycle(api: Api) -> None:
    target = f"http://127.0.0.1:18082/actuator/health?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:8]}"
    task_id = create_task(api, target)

    view = api.get(f"/api/v1/tasks/{task_id}")["data"]
    check("P2-08 任务详情字段 scope", isinstance(view.get("scope"), dict), view.get("scope"))
    check("P2-08 任务详情字段 treeVersion 可空存在", "treeVersion" in view, view.get("treeVersion"))
    check("P2-08 任务详情字段 reportKind 存在", "reportKind" in view, view.get("reportKind"))
    check("P2-08 任务详情字段 findingCount 存在", "findingCount" in view, view.get("findingCount"))

    listing = api.get("/api/v1/tasks?page=1&size=5")["data"]
    if isinstance(listing, dict):
        check("P2-11 任务列表分页结构", {"items", "total", "page", "size"} <= set(listing), list(listing))
        check("P2-11 任务列表分页 total>=1", int(listing.get("total", 0)) >= 1, listing.get("total"))
    else:
        check("P2-11 任务列表分页结构", False, "list endpoint still returns array")

    # 事件 + SSE 断线重连
    api.internal(f"/api/internal/v1/tasks/{task_id}/events",
                 {"type": "e2e_probe", "payload": {"n": 1}})
    api.internal(f"/api/internal/v1/tasks/{task_id}/events",
                 {"type": "e2e_probe", "payload": {"n": 2}})
    page = api.get(f"/api/v1/tasks/{task_id}/events?since=0")["data"]
    events = page.get("events") or []
    check("P2-04 事件格式含 seq/type/payload/createdAt",
          bool(events) and {"seq", "type", "payload", "createdAt"} <= set(events[0]), len(events))

    # SSE: 带上 Last-Event-ID=1，期望第一条 id >= 2 且以 done 结束（先 stop 使其终态）
    stop = api.post(f"/api/v1/tasks/{task_id}/stop", {"reason": "e2e stop"})["data"]
    check("P2-03 stop 后停在 stopped", stop.get("state") == "stopped", stop.get("state"))
    report = api.get(f"/api/v1/tasks/{task_id}/report")["data"]
    check("P2-03 stop 生成 incomplete 报告", report.get("kind") == "incomplete", report.get("kind"))
    check("P2-03 报告含 markdown", bool(report.get("markdown")), len(report.get("markdown") or ""))

    report_id = report.get("reportId")
    again = api.post(f"/api/v1/tasks/{task_id}/stop", {"reason": "e2e stop again"})
    again_report = api.get(f"/api/v1/tasks/{task_id}/report")["data"]
    check("P2-03 重复 stop 返回同一份报告", again_report.get("reportId") == report_id,
          again_report.get("reportId"))

    # SSE 终态 stream 正常结束
    try:
        lines: list[str] = []
        with api.client.stream("GET", f"/api/v1/tasks/{task_id}/events/stream?since=0",
                               headers={**api.headers(), "Last-Event-ID": "1"}) as response:
            for line in response.iter_lines():
                if line:
                    lines.append(line)
                if line.startswith("data:") and '"done"' in line:
                    break
        ids = [int(item.split(":", 1)[1].strip()) for item in lines if item.startswith("id:")]
        done = any('"done"' in item and '"state"' in item for item in lines)
        check("P2-04 SSE 事件 id/event/data 格式", bool(ids), ids[:5])
        check("P2-04 SSE Last-Event-ID 从正确 cursor 开始", bool(ids) and min(ids) >= 2, ids[:5])
        check("P2-04 SSE 终态 done 带 state", done, lines[-1] if lines else "")
    except Exception as exc:  # noqa: BLE001
        check("P2-04 SSE 流验证", False, str(exc))


def test_waiting_and_intervention(api: Api) -> None:
    target = f"http://127.0.0.1:18082/actuator/health?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:8]}"
    task_id = create_task(api, target)

    api.internal(f"/api/internal/v1/tasks/{task_id}/transition",
                 {"to": "running", "actor": "e2e", "reason": "e2e start"})
    for state in ("waiting_user", "waiting_captcha", "waiting_credential", "waiting_approval", "waiting_login"):
        api.internal(f"/api/internal/v1/tasks/{task_id}/transition",
                     {"to": state, "actor": "e2e", "reason": f"e2e {state}"})
        current = api.get(f"/api/v1/tasks/{task_id}")["data"]["state"]
        check(f"P2-06 running → {state}", current == state, current)
        events = api.get(f"/api/v1/tasks/{task_id}/events?since=0")["data"].get("events") or []
        check(f"P2-06 {state} 有事件",
              any(e.get("type") == "state_changed" and state in str(e.get("payload")) for e in events))
        api.post(f"/api/v1/tasks/{task_id}/resume", {"type": "user"})
        resumed = api.get(f"/api/v1/tasks/{task_id}")["data"]["state"]
        check(f"P2-06 {state} resume → running", resumed == "running", resumed)

    note = api.post(f"/api/v1/tasks/{task_id}/interventions",
                    {"action": "note", "message": "e2e 干预备注"})
    check("P2-09 干预接口返回事件", note.get("code") == 200, note.get("data", {}).get("type"))
    timeline = api.get(f"/api/v1/tasks/{task_id}/timeline")["data"]
    kinds = {str(item.get("kind") or item.get("type")) for item in timeline}
    check("P2-10 时间线包含状态变更", "state_changed" in kinds, sorted(kinds)[:8])
    check("P2-10 时间线包含干预", any(k.startswith("intervention") for k in kinds), sorted(kinds)[:8])

    # 证据详情 + 时间线合并证据表
    evidence = api.internal(f"/api/internal/v1/tasks/{task_id}/tree/evidence", {
        "type": "tool_result", "source": "e2e", "summary": "e2e evidence",
        "payload": {"probe": True},
    })
    evidence_id = (evidence.get("data") or {}).get("id") or (evidence.get("data") or {}).get("evidenceId")
    detail = api.get(f"/api/v1/tasks/{task_id}/evidence/{evidence_id}")
    check("P4-12 证据详情可读", detail.get("code") == 200 and bool(detail.get("data")), evidence_id)
    timeline_after = api.get(f"/api/v1/tasks/{task_id}/timeline")["data"]
    check("P2-10 时间线合并证据表",
          any(str(item.get("refId")) == str(evidence_id) for item in timeline_after), evidence_id)

    api.post(f"/api/v1/tasks/{task_id}/stop", {"reason": "e2e cleanup"})


def test_auth_flow(api: Api) -> None:
    target = f"http://127.0.0.1:18082/auth-lab/login?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:8]}"
    task_id = create_task(api, target, mode="login")

    adapters = api.get(f"/api/v1/tasks/{task_id}/auth/adapters")
    ids = [item.get("id") for item in (adapters.get("data") or [])]
    check("P2-07 Adapter 列表（不写死字段）", "lab-login" in ids, ids)

    challenge = api.post(f"/api/v1/tasks/{task_id}/auth/challenge", {"adapter_id": "lab-login"})["data"]
    steps = challenge.get("steps") or []
    check("P2-07 多步骤 challenge", len(steps) >= 2, [s.get("id") for s in steps])
    fields = (challenge.get("step") or {}).get("fields") or challenge.get("fields") or []
    types = {field.get("type") for field in fields}
    check("P2-07 动态字段含多类型", {"email", "password"} <= types, sorted(types))
    check("P2-07 展示登录页 URL", bool(challenge.get("login_url")), challenge.get("login_url"))
    check("P2-07 字段含原始 label + 中文 label",
          all(field.get("label") and field.get("label_orig") for field in fields))
    token = challenge.get("session_token")
    check("P2-07 challenge 绑定会话 token", bool(token))

    state = api.get(f"/api/v1/tasks/{task_id}")["data"]["state"]
    check("P2-07 进入 waiting_login", state in ("waiting_login", "waiting_captcha"), state)

    # 只由用户显式触发发送验证码
    send = api.post(f"/api/v1/tasks/{task_id}/auth/send-code",
                    {"adapter_id": "lab-login", "session_token": token,
                     "values": {"email": "lab@aias.local"}})["data"]
    check("P2-07 发送验证码（人工触发）", bool(send.get("ok") or send.get("status") == 200), send.get("status"))
    debug_code = (send.get("body") or {}).get("debug_code") if isinstance(send.get("body"), dict) else None
    if not debug_code:
        debug_code = str(send.get("debug_code") or "")
    check("P2-07 验证码按钮冷却时间", int(send.get("cooldown_seconds") or 0) > 0,
          send.get("cooldown_seconds"))

    # 步骤 1：账号密码
    first = api.post(f"/api/v1/tasks/{task_id}/auth/submit", {
        "adapter_id": "lab-login", "session_token": token, "step": "credentials",
        "values": {"email": "lab@aias.local", "password": "Lab@12345"},
    })["data"]
    check("P2-07 第一步通过并返回下一步", bool(first.get("ok")) and bool(first.get("next_step")),
          {"ok": first.get("ok"), "next": first.get("next_step")})

    # 步骤 2：图形验证码（脚本从 Redis 读取，模拟人眼看图；产品不识别验证码）
    captcha = api.post(f"/api/v1/tasks/{task_id}/auth/captcha/refresh",
                       {"adapter_id": "lab-login", "session_token": token})["data"]
    captcha_id = (captcha.get("captcha") or {}).get("id")
    captcha_code = redis_get(f"captcha:{captcha_id}")
    if not debug_code:
        check("P2-07 邮箱验证码获取", False, "lab debug_code 未开启（AUTH_LAB_DEBUG=true 时可用）")
        return
    wrong = api.post(f"/api/v1/tasks/{task_id}/auth/submit", {
        "adapter_id": "lab-login", "session_token": token, "step": "verify",
        "values": {"email": "lab@aias.local", "email_code": "000000",
                   "captchaId": captcha_id, "captchaCode": captcha_code,
                   "question": "母亲的名字", "invite": "LAB-INVITE"},
    })["data"]
    check("P2-07 错误验证码保持可重试", not wrong.get("ok"), wrong.get("message"))
    state_after_wrong = api.get(f"/api/v1/tasks/{task_id}")["data"]["state"]
    check("P2-07 错误验证码仍在等待态", state_after_wrong.startswith("waiting"), state_after_wrong)

    captcha = api.post(f"/api/v1/tasks/{task_id}/auth/captcha/refresh",
                       {"adapter_id": "lab-login", "session_token": token})["data"]
    captcha_id = (captcha.get("captcha") or {}).get("id")
    captcha_code = redis_get(f"captcha:{captcha_id}")
    final = api.post(f"/api/v1/tasks/{task_id}/auth/submit", {
        "adapter_id": "lab-login", "session_token": token, "step": "verify",
        "values": {"email": "lab@aias.local", "email_code": debug_code,
                   "captchaId": captcha_id, "captchaCode": captcha_code,
                   "question": "母亲的名字", "invite": "LAB-INVITE"},
    })["data"]
    check("P2-07 正确验证码登录成功", bool(final.get("ok")), final.get("message"))

    events = api.get(f"/api/v1/tasks/{task_id}/events?since=0")["data"].get("events") or []
    types = [e.get("type") for e in events]
    check("P2-07 产生 auth_completed/local_login 事件",
          "auth_completed" in types or "local_login" in types, types[-6:])
    evidence = api.get(f"/api/v1/tasks/{task_id}/evidence")["data"]
    check("P2-07 写入 session 证据",
          any(item.get("type") == "session" for item in evidence), len(evidence))
    state = api.get(f"/api/v1/tasks/{task_id}")["data"]["state"]
    check("P2-07 成功后 running", state == "running", state)

    # 跨任务复用 session_token 必须被拒绝
    other = create_task(api, f"http://127.0.0.1:18082/login?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:8]}", "login")
    other_challenge = api.post(f"/api/v1/tasks/{other}/auth/challenge", {"adapter_id": "lab-login"})["data"]
    cross = api.post(f"/api/v1/tasks/{other}/auth/submit", {
        "adapter_id": "lab-login", "session_token": token, "step": "credentials",
        "values": {"email": "lab@aias.local", "password": "Lab@12345"},
    })
    cross_message = str(cross.get("message") or "")
    check("P2-07 会话仅当前任务可用（跨任务拒绝）",
          cross.get("code") != 200 and (
              cross.get("code") == 30001
              or "不属于" in cross_message
              or "403" in cross_message),
          {"code": cross.get("code"), "message": cross_message})
    check("P2-07 新任务拿到自己的 token",
          other_challenge.get("session_token") not in (None, token))

    api.post(f"/api/v1/tasks/{task_id}/stop", {"reason": "e2e auth done"})
    api.post(f"/api/v1/tasks/{other}/stop", {"reason": "e2e auth done"})


def cleanup() -> None:
    if not CREATED_TASKS:
        return
    ids = ",".join(f"'{task_id}'" for task_id in CREATED_TASKS)
    for table in ("task_report", "task_tree", "task_attempt", "task_evidence",
                  "task_finding", "task_event", "task_transition", "task_scope", "task"):
        mysql(f"DELETE FROM {table} WHERE task_id IN ({ids});" if table != "task"
              else f"DELETE FROM task WHERE id IN ({ids});")
    left = mysql(f"SELECT COUNT(*) FROM task WHERE id IN ({ids});")
    check("P2-02 测试任务精确清理", left.strip() in ("0", ""), left)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:18082")
    parser.add_argument("--keep", action="store_true", help="保留测试任务用于排查")
    args = parser.parse_args()

    api = Api(args.base)
    username = env_value("E2E_USERNAME", "e2e_runner")
    password = env_value("E2E_PASSWORD", "E2e!Passw0rd2026")
    api.login(username, password)
    check("E2E 测试用户登录", bool(api.token))

    started = time.time()
    test_task_lifecycle(api)
    test_waiting_and_intervention(api)
    test_auth_flow(api)

    if not args.keep:
        cleanup()

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = EVIDENCE_DIR / f"e2e-stack-{stamp}.json"
    passed = sum(1 for item in RESULTS if item["ok"])
    payload = {
        "generated_at": stamp,
        "base": args.base,
        "duration_seconds": round(time.time() - started, 2),
        "passed": passed,
        "total": len(RESULTS),
        "results": RESULTS,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{passed}/{len(RESULTS)} checks passed, evidence -> {out}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())

