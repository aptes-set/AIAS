"""ROE-01..ROE-04（N-29）验收：两条执行路径都要过授权闸门。

路径 ①（backend PoC replay）：真后端 + 真 MySQL。
路径 ②（工具层直连）：真 ``invoke_tool`` + ``RoeToolGate``。

    --case 1  工具层：无交战调 construct 工具（http_request）→ 秒拒，
              且**目标端口一次连接都没有**（不是"发了再报错"）。
    --case 2  工具层：有合法交战（checker 说在范围内）→ 放行，真连上目标。
    --case 3  后端 replay：交战没把该 host 写进 targets（白名单内有、授权范围外）
              → 409 ROE_DENIED + task_event(roe_denied, layer=poe_replay)；
              再把交战改成**过期窗口** → 同样拒（out_of_window）。
    --case 4  后端 replay：active + 窗口内 + 目标在范围内 → 真发请求且 200。

用法（宿主）：
    python scripts/e2e/verify_roe.py --all

依赖：后端 127.0.0.1:18082 可达、aias-mysql/aias-redis 容器在跑（登录用验证码）。
清理：脚本自己删掉创建的 task / engagement（不碰别人的任务）。
退出码 0 = 通过。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from typing import Any

import httpx
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ai-platform"))

ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
BACKEND = os.getenv("BACKEND_BASE", "http://127.0.0.1:18082")
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "roe"
# 后端容器自己能访问到自己（真栈里 "127.0.0.1" 是容器自己，不是宿主）
PROBE_URL = "http://aias-backend:8080/actuator/health"
PROBE_HOST = AIAS_BACKEND_CONTAINER

CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #
def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps({"case": case, "ok": ok, "expect": expect, "got": got,
                    "extra": extra or {}},
                   ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def mysql(sql: str) -> list[list[str]]:
    pwd = env_value("MYSQL_ROOT_PASSWORD", "local_root_123")
    db = env_value("MYSQL_DATABASE", "aias")
    try:
        out = subprocess.run(
            ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", f"-p{pwd}",
             "-N", "-B", "-e", sql, db],
            capture_output=True, text=True, timeout=40,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.split("\t") for line in (out.stdout or "").splitlines() if line.strip()]


class ProbeListener:
    """本地监听：证明"闸门拒绝时一个字节都没发出去"。"""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.accepted = 0
        self.sock.settimeout(0.3)

    def poll(self) -> int:
        while True:
            try:
                conn, _ = self.sock.accept()
            except (socket.timeout, OSError):
                return self.accepted
            self.accepted += 1
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BACKEND, timeout=25, trust_env=False)
        self.token = ""

    def login(self) -> None:
        # 首次登录（新卷）→ must_change_password：共享 bootstrap 自动改密再登录
        from _lab_auth import login_with_bootstrap  # noqa: PLC0415

        token, _password = login_with_bootstrap(self.client)
        self.token = token

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_engagement(self, *, status: str = "active",
                          start: datetime | None = None,
                          end: datetime | None = None,
                          targets: list[str] | None = None) -> dict:
        now = datetime.now()
        start = start or (now - timedelta(hours=1))
        end = end or (now + timedelta(hours=2))
        payload = {
            "name": f"ROE e2e {now.strftime('%H%M%S')}",
            "authorizationRef": f"E2E-ROE-{now.strftime('%H%M%S')}",
            "status": status,
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 10},
            "targets": [{"type": "host", "value": item, "in_scope": True}
                        for item in (targets or [])],
            "windowStart": start.strftime("%Y-%m-%dT%H:%M:%S"),
            "windowEnd": end.strftime("%Y-%m-%dT%H:%M:%S"),
            "riskProfile": "standard",
        }
        resp = self.client.post("/api/engagements", headers=self.headers(), json=payload)
        data = ((resp.json() or {}).get("data") or {})
        if data.get("id"):
            CREATED_ENGAGEMENTS.append(int(data["id"]))
        return data

    def update_engagement(self, engagement_id: int, **overrides: Any) -> dict:
        payload = {
            "id": engagement_id,
            "name": overrides.get("name", f"ROE e2e upd {int(time.time())}"),
            "authorizationRef": overrides.get("authorizationRef", f"E2E-ROE-{int(time.time())}"),
            "status": overrides.get("status", "active"),
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 10},
            "targets": overrides.get("targets", []),
            "windowStart": overrides["windowStart"].strftime("%Y-%m-%dT%H:%M:%S"),
            "windowEnd": overrides["windowEnd"].strftime("%Y-%m-%dT%H:%M:%S"),
            "riskProfile": "standard",
        }
        # 契约：PUT /api/engagements（id 在 body 里，没有 /{id} 子路径）
        resp = self.client.put("/api/engagements",
                               headers=self.headers(), json=payload)
        return ((resp.json() or {}).get("data") or {})

    def create_task(self, target: str, engagement_id: int | None,
                    allow_hosts: list[str]) -> tuple[int, str]:
        body: dict[str, Any] = {
            "target": target, "mode": "pentest",
            "scope": {"allow_hosts": allow_hosts},
            "authorizationRef": f"E2E-ROE-{int(time.time())}",
        }
        if engagement_id:
            body["engagementId"] = engagement_id
        resp = self.client.post("/api/v1/tasks", headers=self.headers(), json=body)
        payload = resp.json() or {}
        task_id = ((payload.get("data") or {}).get("taskId") or "")
        if task_id:
            CREATED_TASKS.append(task_id)
        return resp.status_code, task_id

    def add_poc(self, task_id: str, url: str, expected: str = "UP") -> str:
        body = {
            "name": "ROE probe",
            "request_raw": json.dumps({"method": "GET", "url": url}),
            "expected_result": expected,
            "verified": 1,
        }
        resp = self.client.post(f"/api/v1/tasks/{task_id}/pocs",
                                headers=self.headers(), json=body)
        return str(((resp.json() or {}).get("data") or {}).get("id") or "")

    def replay(self, task_id: str, poc_id: str) -> tuple[int, dict]:
        resp = self.client.post(
            f"/api/v1/tasks/{task_id}/pocs/{poc_id}/replay", headers=self.headers()
        )
        return resp.status_code, (resp.json() or {})


def roe_events(task_id: str) -> list[dict]:
    rows = mysql(
        "SELECT payload FROM task_event WHERE task_id = '%s' AND type = 'roe_denied'" % task_id
    )
    out = []
    for row in rows:
        try:
            out.append(json.loads(row[0]))
        except (ValueError, IndexError):
            out.append({"raw": row})
    return out


def cleanup() -> None:
    for task_id in CREATED_TASKS:
        for table in ("auth_session", "task_evidence", "task_attempt", "task_tree",
                      "task_finding", "task_poc", "task_claim", "task_experiment",
                      "task_report", "task_context", "task_event", "task_transition",
                      "task_scope"):
            mysql(f"DELETE FROM {table} WHERE task_id = '{task_id}'")
        mysql(f"DELETE FROM task WHERE id = '{task_id}'")
    for engagement_id in CREATED_ENGAGEMENTS:
        mysql(f"DELETE FROM engagement WHERE id = {engagement_id}")
    print(f"[cleanup] tasks={len(CREATED_TASKS)} engagements={len(CREATED_ENGAGEMENTS)}")


# --------------------------------------------------------------------------- #
# case 1 / 2：工具层
# --------------------------------------------------------------------------- #
def _context(*, engagement_id: int | None = None):
    from app.kernel.types import InvocationContext

    extra: dict[str, Any] = {}
    if engagement_id is not None:
        extra["engagement_id"] = engagement_id
    return InvocationContext(user_id=1, task_id="roe-e2e", approved=set(),
                             phase="roe-e2e", extra=extra)


async def _call_http(listener: ProbeListener, *, gate, engagement_id: int | None):
    from app.kernel.invoke import invoke_tool

    url = f"http://127.0.0.1:{listener.port}/never"
    result = await invoke_tool(
        "http_request", {"method": "GET", "url": url}, _context(engagement_id=engagement_id),
        policies=[gate],
    )
    return result


def case1() -> bool:
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    from app.engagement.roe_gate import RULE_NO_ENGAGEMENT, RoeToolGate

    listener = ProbeListener()
    try:
        gate = RoeToolGate(enabled=True, engagement_resolver=lambda *_: None)
        result = asyncio.run(_call_http(listener, gate=gate, engagement_id=None))
        hits = listener.poll()
    finally:
        listener.close()
    ok = result.get("blocked") is True and result.get("rule") == RULE_NO_ENGAGEMENT and hits == 0
    return emit(
        "ROE-01",
        ok,
        "无交战 construct 工具被拒 且 目标 0 连接",
        f"blocked={result.get('blocked')},rule={result.get('rule')},connections={hits}",
        {"reason": str(result.get("reason"))[:140], "connections": hits},
    )


def case2() -> bool:
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    from app.engagement.roe_gate import RoeToolGate

    seen: list[str] = []

    async def checker(engagement_id, user_id, target):
        seen.append(f"{engagement_id}:{target}")
        return True

    listener = ProbeListener()
    try:
        gate = RoeToolGate(enabled=True, checker=checker, engagement_resolver=lambda *_: 42)
        result = asyncio.run(_call_http(listener, gate=gate, engagement_id=42))
        hits = listener.poll()
    finally:
        listener.close()
    ok = (
        result.get("blocked") is not True
        and hits >= 1
        and seen
        and seen[0].startswith("42:")
    )
    return emit(
        "ROE-02",
        ok,
        "合法交战：闸门放行 且 真连上目标",
        f"blocked={result.get('blocked')},connections={hits},checked={seen[:1]}",
        {"checked": seen[:1], "tool": result.get("tool")},
    )


# --------------------------------------------------------------------------- #
# case 3 / 4：后端 replay
# --------------------------------------------------------------------------- #
def case3(api: Api) -> bool:
    # 3a) 白名单内有、授权范围外
    out_scope_target = f"roe-scope-{int(time.time())}"
    engagement = api.create_engagement(targets=[out_scope_target])
    engagement_id = int(engagement.get("id") or 0)
    create_status, task_id = api.create_task(
        out_scope_target, engagement_id, allow_hosts=[PROBE_HOST]
    )
    poc_id = api.add_poc(task_id, PROBE_URL, expected="UP") if task_id else ""
    status_scope, body_scope = api.replay(task_id, poc_id) if poc_id else (0, {})
    events_scope = roe_events(task_id) if task_id else []

    # 3b) 交战窗口过期（先 draft 绑定任务，再激活成过期窗口）
    expired_target = f"roe-expired-{int(time.time())}"
    expired = api.create_engagement(
        status="draft", targets=[expired_target, PROBE_HOST],
        start=datetime.now() - timedelta(hours=8), end=datetime.now() - timedelta(hours=4),
    )
    expired_id = int(expired.get("id") or 0)
    _, expired_task = api.create_task(expired_target, expired_id, allow_hosts=[PROBE_HOST])
    api.update_engagement(
        expired_id, name=f"ROE expired {int(time.time())}",
        windowStart=datetime.now() - timedelta(hours=8),
        windowEnd=datetime.now() - timedelta(hours=4),
        targets=[{"type": "host", "value": expired_target, "in_scope": True},
                 {"type": "host", "value": PROBE_HOST, "in_scope": True},
                 {"type": "host", "value": "", "in_scope": True}][:2],
    )
    expired_poc = api.add_poc(expired_task, PROBE_URL, expected="UP") if expired_task else ""
    status_exp, body_exp = api.replay(expired_task, expired_poc) if expired_poc else (0, {})
    events_exp = roe_events(expired_task) if expired_task else []

    scope_code = str(((body_scope.get("data") or {}) if isinstance(body_scope, dict) else {})
                     .get("code") or body_scope.get("code") or "")
    exp_code = str(((body_exp.get("data") or {}) if isinstance(body_exp, dict) else {})
                   .get("code") or body_exp.get("code") or "")
    layers = [str(item.get("layer") or "") for item in events_scope]
    exp_codes = [str(item.get("code") or "") for item in events_exp]
    ok = (
        bool(task_id)
        and status_scope == 409
        and "ROE_DENIED" in json.dumps(body_scope, ensure_ascii=False)
        and layers
        and all(layer == "poe_replay" for layer in layers)
        and any("target_out_of_scope" in code for code in
                [str(item.get("code")) for item in events_scope])
        and status_exp == 409
        and any(code == "engagement_out_of_window" for code in exp_codes)
    )
    return emit(
        "ROE-03",
        ok,
        "范围外/过期的 replay 都 409 且事件 layer=poe_replay",
        f"out_of_scope_http={status_scope},expired_http={status_exp},"
        f"layer={layers[:1]},expired_code={exp_codes[:1]}",
        {
            "create_status": create_status,
            "scope_code": scope_code,
            "exp_code": exp_code,
            "out_of_scope_event": events_scope[:1],
            "expired_event": events_exp[:1],
        },
    )


def case4(api: Api) -> bool:
    target = f"roe-ok-{int(time.time())}"
    engagement = api.create_engagement(targets=[target, PROBE_HOST])
    engagement_id = int(engagement.get("id") or 0)
    _, task_id = api.create_task(target, engagement_id, allow_hosts=[PROBE_HOST])
    poc_id = api.add_poc(task_id, PROBE_URL, expected="UP") if task_id else ""
    status, body = api.replay(task_id, poc_id) if poc_id else (0, {})
    data = (body.get("data") or {}) if isinstance(body, dict) else {}
    ok = (
        bool(task_id)
        and status == 200
        and data.get("status") == 200
        and data.get("matchedExpected") is True
        and not roe_events(task_id)
    )
    return emit(
        "ROE-04",
        ok,
        "active+窗口内+范围内 → replay 真发且 200",
        f"http={status},upstream={data.get('status')},"
        f"matched={data.get('matchedExpected')},elapsed={data.get('elapsedMs')}",
        {"url": data.get("url"), "events": len(roe_events(task_id)) if task_id else 0},
    )


CASES = ("1", "2", "3", "4")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=CASES, default=None)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = [args.case] if args.case else list(CASES)

    failures = 0
    api: Api | None = None
    try:
        for key in selected:
            try:
                if key in ("3", "4"):
                    if api is None:
                        api = Api()
                        api.login()
                        if not api.token:
                            raise RuntimeError("后端登录失败（拿不到 accessToken）")
                    ok = case3(api) if key == "3" else case4(api)
                else:
                    ok = case1() if key == "1" else case2()
            except Exception as exc:  # noqa: BLE001
                print(f"[FAIL] ROE-0{key} crashed: {type(exc).__name__}: {exc}")
                ok = False
            failures += 0 if ok else 1
    finally:
        cleanup()
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
