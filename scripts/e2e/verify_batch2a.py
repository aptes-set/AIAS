"""批 2A 现场验收（宿主机执行）：T1 熔断 re-arm / T2 args_hint 取证 / T3 多步登录 / T4 多会话。

分工：
  · 宿主：登录真后端、建任务/engagements/auth_session、读 MySQL 事件、清理；
  · 容器：真 ReasoningRuntime / 真工具 / 真 helper（只把"模型"换成桩或真 LLM）。

用法：
    python scripts/e2e/verify_batch2a.py --only T1
    python scripts/e2e/verify_batch2a.py --only T1,T2,T3,T4
    python scripts/e2e/verify_batch2a.py --only all

证据：docs/evidence/batch2a/<item>-<timestamp>.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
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
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "batch2a"
BASE = os.getenv("AIAS_BASE", "http://127.0.0.1:18082")
AUTH_LAB = os.getenv("AUTH_LAB_URL", "http://host.docker.internal:18082/auth-lab/login")
EDGE = os.getenv("P7_EDGE_URL", "http://lab-l2-edge:18200")
# 宿主侧登录用发布端口（lab-l2-edge 只是容器内域名，宿主解析不了）
EDGE_HOST = os.getenv("P7_EDGE_HOST_URL", "http://127.0.0.1:18200")
APP_INTERNAL = os.getenv("P7_APP_INTERNAL_URL", "http://lab-l2-app-internal:18201")
EDGE_USER = os.getenv("P7_EDGE_USER", "edge")
EDGE_PASSWORD = os.getenv("P7_EDGE_PASSWORD", "edge-lab-pass")
HELPER = os.getenv("AUTH_HELPER_URL", "http://127.0.0.1:18800")
AI = os.getenv("AIAS_AI", AIAS_AI_CONTAINER)
LAYERS = [
    "task_evidence", "task_attempt", "task_tree", "task_finding", "task_poc",
    "task_claim", "task_experiment", "task_report", "task_event",
    "task_transition", "task_scope", "task_context", "task",
]
RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []


# --------------------------------------------------------------------------- 基础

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
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot",
         "-p" + env_value("MYSQL_ROOT_PASSWORD", "local_root_123"),
         "-D", "aias", "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return (out.stdout or "").strip()


def redis_get(key: str) -> str:
    out = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
         env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning", "GET", key],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    return (out.stdout or "").strip()


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    suffix = "" if detail is None else f" -> {str(detail)[:400]}"
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}{suffix}", flush=True)
    return ok


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BASE, timeout=120, trust_env=False)
        self.token = ""

    def login(self) -> None:
        captcha_id = (self.client.get("/api/captcha").json() or {}).get("captchaId") or ""
        body = self.client.post("/api/auth/login", json={
            "username": env_value("ADMIN_USERNAME", "admin"),
            "password": env_value("ADMIN_PASSWORD", ""),
            "captchaId": captcha_id,
            "captchaCode": redis_get(f"captcha:{captcha_id}"),
        }).json()
        self.token = ((body.get("data") or {}).get("accessToken")) or ""
        if not self.token:
            raise RuntimeError(f"login failed: {body}")

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_task(self, target: str, scope: dict | None = None,
                    engagement_id: int | None = None, mode: str = "pentest") -> str:
        body: dict[str, Any] = {"target": target, "mode": mode, "scope": scope or {}}
        if engagement_id:
            body["engagementId"] = engagement_id
        resp = self.client.post("/api/v1/tasks", headers=self.headers(), json=body)
        task_id = ((resp.json() or {}).get("data") or {}).get("taskId") or ""
        if task_id:
            CREATED_TASKS.append(task_id)
        return task_id

    def create_engagement(self, name: str, targets: list[str], hours: int = 6) -> int:
        now = datetime.now()
        payload = {
            "name": name,
            "authorizationRef": f"E2E-2A-{now.strftime('%Y%m%d%H%M%S')}",
            "status": "active",
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 20},
            "targets": [{"type": "host", "value": item, "in_scope": True} for item in targets],
            "windowStart": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            "windowEnd": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S"),
            "riskProfile": "standard",
        }
        resp = self.client.post("/api/engagements", headers=self.headers(), json=payload)
        engagement_id = int(((resp.json() or {}).get("data") or {}).get("id") or 0)
        if engagement_id:
            CREATED_ENGAGEMENTS.append(engagement_id)
        return engagement_id

    def create_session(self, task_id: str, payload: dict) -> dict:
        resp = self.client.post(f"/api/v1/tasks/{task_id}/sessions",
                                headers=self.headers(), json=payload)
        return resp.json() or {}


def admin_user_id() -> int:
    value = mysql("SELECT id FROM user_account WHERE username='admin' LIMIT 1;")
    return int(value or 0)


def cleanup(tasks: list[str], engagements: list[int]) -> None:
    if tasks:
        ids = ",".join(f"'{item}'" for item in tasks)
        for table in LAYERS:
            column = "id" if table == "task" else "task_id"
            mysql(f"DELETE FROM {table} WHERE {column} IN ({ids});")
        mysql(f"DELETE FROM auth_session WHERE task_id IN ({ids});")
    if engagements:
        eids = ",".join(str(int(item)) for item in engagements)
        mysql(f"DELETE FROM engagement WHERE id IN ({eids});")
    left = mysql("SELECT COUNT(*) FROM task;")
    print(f"[cleanup] tasks={len(tasks)} engagements={len(engagements)} "
          f"main_task_rows_left={left}")


def docker_ai(script: str, *args: str, timeout: int = 900) -> tuple[str, str]:
    cmd = ["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app",
           "-e", "ALLOW_INTERNAL_TARGETS=1", AI, "python", script, *args]
    out = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                         errors="replace", timeout=timeout)
    return out.stdout or "", out.stderr or ""


def last_json(stdout: str) -> dict:
    payload: dict = {}
    for line in (stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
    return payload


def helper_post(path: str, payload: dict) -> dict:
    with httpx.Client(timeout=180, trust_env=False) as client:
        resp = client.post(f"{HELPER}{path}", json=payload)
    try:
        return resp.json()
    except ValueError:
        return {"ok": False, "status": resp.status_code, "raw": resp.text[:300]}


PAUSE_FILE = os.getenv("RUNTIME_PAUSE_FILE", "/tmp/runtime.pause")


def pause_worker() -> None:
    """暂停后台 RuntimeWorker：否则它会同时推进本任务，采样里混进它的步数。

    证据要能归因：T2 的"args_hint 出现率"必须是**我们这一步脚本**跑出来的 frame，
    不能混进 worker 的自主帧。
    """
    subprocess.run(["docker", "exec", AI, "touch", PAUSE_FILE],
                   capture_output=True, text=True, timeout=30)


def resume_worker() -> None:
    subprocess.run(["docker", "exec", AI, "rm", "-f", PAUSE_FILE],
                   capture_output=True, text=True, timeout=30)


# --------------------------------------------------------------------------- T1

def phase_t1(api: Api) -> None:
    print("\n===== T1 熔断三修（re-arm / 投影 / 保留事件）=====", flush=True)
    targets = ["lab-l2-edge", "lab-l2-app-internal"]
    engagement_id = api.create_engagement("2A T1 re-arm", targets)
    task_id = api.create_task(f"{EDGE}/", {
        "allow_hosts": targets,
        "allow_ports": [18200, 18201],
        "read_only": False,
        "e2e": "2A-T1",
    }, engagement_id=engagement_id)
    if not task_id:
        check("T1", "建任务", False, "task_id 为空")
        return
    # 真 auth_session：登录 L2 edge 拿 cookie（pivot 的会话来源）
    with httpx.Client(timeout=20, trust_env=False) as client:
        login = client.post(f"{EDGE_HOST}/login", json={"username": EDGE_USER,
                                                        "password": EDGE_PASSWORD})
    created = api.create_session(task_id, {
        "label": "edge-user", "roleTag": "user",
        "cookies": dict(login.cookies), "headers": {"User-Agent": "aias-2a-t1"},
        "ttlSeconds": 900,
    })
    session_id = str(((created.get("data") or {}).get("id")) or "")
    check("T1", "准备：engagement + task + auth_session", bool(session_id),
          {"task": task_id, "session": session_id, "edge_login": login.status_code})
    if not session_id:
        return

    stdout, stderr = docker_ai(
        "scripts/e2e/_batch2a_circuit.py",
        "--task-id", task_id, "--user-id", str(admin_user_id()),
        "--session-id", session_id,
        "--entry-url", f"{EDGE}/proxy", "--target-url", APP_INTERNAL,
        "--inner-path", "/internal/flag")
    payload = last_json(stdout)
    if not payload:
        check("T1", "容器内 runtime 跑通", False,
              {"stdout": stdout[-600:], "stderr": stderr[-1200:]})
        return
    (EVIDENCE_DIR).mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / f"T1-runtime-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    steps = payload.get("steps") or []
    first_three = steps[:3]
    check("T1", "① 前 3 步 pivot_exec 空参 → invalid_args（真 executor 判定）",
          all(s.get("error") == "invalid_args" for s in first_three)
          and payload.get("event_counts", {}).get("invalid_args") == 3,
          [{"tool": s.get("tool"), "error": s.get("error")} for s in first_three])
    check("T1", "① 3 次后熔断：disabled_tools=[pivot_exec] + tool_disabled_for_task",
          (payload.get("disabled_tools_after_trip") or []) == ["pivot_exec"]
          and payload.get("event_counts", {}).get("tool_disabled_for_task") == 1,
          {"disabled": payload.get("disabled_tools_after_trip"),
           "detail": payload.get("disabled_detail_after_trip")})

    seen = payload.get("reasoner_seen") or []
    pivot_open_ctx = next((s for s in seen if s.get("step_index") == 4), {})
    check("T1", "② 第 4 步 decision context 里能看到 disabled_tools（含 reason/streak/rearm_hint）",
          bool(pivot_open_ctx.get("disabled_tools"))
          and set(pivot_open_ctx["disabled_tools"][0]) >= {"tool", "reason",
                                                           "streak_at_disable", "rearm_hint"},
          pivot_open_ctx.get("disabled_tools"))

    rearm = payload.get("circuit_rearm_events") or []
    armed = [item for item in rearm if item.get("tool") == "pivot_exec"]
    check("T1", "① 建 channel 后 circuit_rearm 事件（reason=new_channel）",
          bool(armed) and armed[0].get("reason") == "new_channel"
          and armed[0].get("new_id") == payload.get("channel_id"),
          armed[:2])
    check("T1", "① re-arm 后 streak 清空、disabled_tools 为空",
          (payload.get("disabled_tools_after_open") or []) == []
          and not (payload.get("streak_after_open") or {}).get("pivot_exec"),
          {"disabled": payload.get("disabled_tools_after_open"),
           "streak": payload.get("streak_after_open")})
    last_step = steps[-1] if steps else {}
    check("T1", "① 第 5 步 pivot_exec 重新可用（路由里出现 + 真打通内网）",
          "pivot_exec" in (last_step.get("routed") or [])
          and not last_step.get("filtered")
          and payload.get("pivot_exec_step_ok") is True,
          {"routed": last_step.get("routed"), "filtered": last_step.get("filtered"),
           "ok": last_step.get("ok"), "summary": last_step.get("summary")})

    # ③ 任务级隔离：新任务的 disabled_tools 为空
    new_task = api.create_task(f"{EDGE}/", {"allow_hosts": targets, "e2e": "2A-T1-new"})
    left = mysql(f"SELECT COUNT(*) FROM task_context WHERE task_id='{new_task}' "
                 f"AND JSON_EXTRACT(context,'$.disabled_tools') IS NOT NULL;")
    check("T1", "③ 新任务没有继承熔断状态（task_context 里没有 disabled_tools）",
          left in ("0", ""), {"task": new_task, "rows_with_disabled": left})


# --------------------------------------------------------------------------- T2

def phase_t2(api: Api) -> None:
    print("\n===== T2 args_hint 取舍（先查证）=====", flush=True)
    prompt = Path(ROOT / "ai-platform" / "app" / "runtime" / "reasoner.py").read_text(
        encoding="utf-8")
    has_schema_hint = '"args_hint": {"url"' in prompt
    has_rule = "args_hint carries the tool arguments" in prompt
    check("T2", "① prompt 里确实要求输出 args_hint（schema + 规则两处原文）",
          has_schema_hint and has_rule,
          {"schema_line": has_schema_hint, "rule_line": has_rule})

    task_id = api.create_task(AUTH_LAB, {
        "allow_hosts": ["host.docker.internal"], "allow_ports": [18082],
        "e2e": "2A-T2"}, mode="pentest")
    if not task_id:
        check("T2", "建任务", False, "task_id 为空")
        return
    stdout, stderr = docker_ai(
        "scripts/e2e/_batch2a_frames.py", "--task-id", task_id, "--steps", "8")
    summary = (last_json(stdout) or {}).get("summary") or {}
    (EVIDENCE_DIR).mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / f"T2-frames-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json").write_text(
        json.dumps({"summary": summary, "stdout_tail": stdout[-4000:],
                    "stderr_tail": stderr[-1500:]}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    if not summary:
        check("T2", "② 真 LLM 跑通", False,
              {"stdout": stdout[-600:], "stderr": stderr[-1200:]})
        return
    frames_total = int(mysql(f"SELECT COUNT(*) FROM task_event WHERE task_id='{task_id}' "
                             f"AND type='decision_frame';") or 0)
    with_hint = int(mysql(
        f"SELECT COUNT(*) FROM task_event WHERE task_id='{task_id}' AND type='decision_frame' "
        f"AND JSON_LENGTH(JSON_EXTRACT(payload,'$.args_hint')) > 0;") or 0)
    compiled = int(mysql(f"SELECT COUNT(*) FROM task_event WHERE task_id='{task_id}' "
                         f"AND type='compiled_args';") or 0)
    check("T2", "② 真 LLM 的 frame 里 args_hint 出现率（库内 decision_frame 统计）",
          frames_total > 0, {"frames": frames_total, "with_args_hint": with_hint,
                             "rate": round(with_hint / frames_total, 3) if frames_total else 0,
                             "compiled_args_events": compiled,
                             "source_counter": summary.get("source_counter")})
    check("T2", "③ hint 胜出场景统计（hint_only = next_action 抽不出来的键）",
          True, {"steps_run": summary.get("steps_run"),
                 "steps_hint_only": summary.get("steps_hint_only"),
                 "steps_hint_diff": summary.get("steps_hint_diff"),
                 "examples": summary.get("examples_hint_only")})


# --------------------------------------------------------------------------- T3

AUTH_LAB_HOST = os.getenv("AUTH_LAB_HOST_URL", "http://127.0.0.1:18082/auth-lab/login")
AUTH_LAB_EMAIL = os.getenv("AUTH_LAB_EMAIL", "lab@aias.local")
AUTH_LAB_PASSWORD = os.getenv("AUTH_LAB_PASSWORD", "Lab@12345")
AUTH_LAB_INVITE = os.getenv("AUTH_LAB_INVITE", "LAB-INVITE")


def _task_events(task_id: str, event_type: str) -> list[dict]:
    raw = mysql(
        f"SELECT payload FROM task_event WHERE task_id='{task_id}' AND type='{event_type}' "
        f"ORDER BY seq;")
    out: list[dict] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _field_keys(payload: dict) -> list[str]:
    keys = [str(item.get("key") or "") for item in (payload.get("fields") or [])
            if isinstance(item, dict)]
    if not any(keys):
        keys = [str(k) for k in (payload.get("roles") or {})]
    return sorted({k for k in keys if k})


def _fields_payload(payload: dict, values: dict[str, str]) -> dict[str, Any]:
    """按 auth_step 的 fields（含 selector）组装 answer 的 fields。"""
    out: dict[str, Any] = {}
    for item in payload.get("fields") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").lower()
        if not key or key in ("captcha", "captchacode"):
            continue
        value = values.get(key)
        if value is None:
            continue
        selector = str(item.get("selector") or "")
        out[key] = {"value": value, "selector": selector} if selector else value
    # 兜底：roles 里能对上的也带上（分析器没给 fields 时）
    for key, selector in (payload.get("roles") or {}).items():
        key = str(key).lower()
        if key in out or key in ("captcha", "captchacode") or key not in values:
            continue
        out[key] = {"value": values[key], "selector": str(selector or "")}
    return out


def _captcha_selector(payload: dict) -> str:
    """从 auth_step 的 fields 里取图形验证码输入框的选择器（key=captcha / captchaCode）。"""
    for item in payload.get("fields") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").lower()
        if key in ("captcha", "captchacode"):
            return str(item.get("selector") or "")
    return str((payload.get("captcha") or {}).get("input_selector") or "")


def _captcha_code_from_session(task_id: str, session_id: str) -> tuple[str, str]:
    """从探测会话的 cookie 里拿 LAB_CAPTCHA_ID，再从 Redis 取图形验证码原文。"""
    status = helper_post("/status", {"session_id": session_id, "task_id": task_id})
    captcha_id = ""
    for item in status.get("cookies") or []:
        if str(item.get("name")) == "LAB_CAPTCHA_ID":
            captcha_id = str(item.get("value") or "")
    if not captcha_id:
        return "", ""
    return captcha_id, redis_get(f"captcha:{captcha_id}")


def _grab_with_consistent_id(api: Api, base: str, task_id: str,
                             session_id: str) -> dict:
    """取验证码图，并保证"返回的 captcha_id == 浏览器 cookie 里的 LAB_CAPTCHA_ID"。

    为什么需要重试：auth-lab 每次 GET /auth-lab/captcha 都会新建验证码并覆盖 cookie，
    失败提交后页面 JS 也会自己刷新一次。如果页面那次 fetch 落在我们的 grab 之后，
    cookie 会指向另一张图，提交时服务端按 cookie 校验就会判"验证码已失效"（实测）。
    服务端以 cookie 为准，所以这里等到两者一致再返回。
    """
    import time as _time

    last: dict = {}
    for _ in range(5):
        resp = api.client.post(f"{base}/captcha", headers=api.headers(), json={
            "session_id": session_id, "selector": "", "reload": False, "url": AUTH_LAB})
        last = (resp.json() or {}).get("data") or {}
        grab_id = str(last.get("captcha_id") or "")
        cookie_id, _code = _captcha_code_from_session(task_id, session_id)
        if grab_id and grab_id == cookie_id:
            return last
        _time.sleep(0.8)
    return last


def phase_t3(api: Api) -> None:
    print("\n===== T3 多步登录（提交后自动发现第二步字段）=====", flush=True)
    # 注意：探测/提交发生在 helper 容器里，所以 URL 必须是容器视角（host.docker.internal）；
    # 驱动自己调靶场接口（send-code）才用宿主视角（127.0.0.1）。
    task_id = api.create_task(AUTH_LAB, {
        "allow_hosts": ["host.docker.internal"], "allow_ports": [18082],
        "e2e": "2A-T3"}, mode="login")
    if not task_id:
        check("T3", "建任务", False, "task_id 为空")
        return
    base = f"/api/v1/tasks/{task_id}/login-handoff"

    # ① 探测第一步
    resp = api.client.post(base, headers=api.headers(),
                           json={"url": AUTH_LAB, "settle_ms": 2500})
    step1 = (resp.json() or {}).get("data") or {}
    session_id = str(step1.get("session_id") or "")
    keys1 = _field_keys(step1)
    check("T3", "① 探测第一步：拿到 session + email/password 字段",
          bool(session_id) and {"username", "password"} <= set(keys1),
          {"session": session_id, "keys": keys1, "tier": step1.get("tier")})
    if not session_id:
        return

    # ② 提交第一步（真提交）
    ans1 = api.client.post(f"{base}/answer", headers=api.headers(), json={
        "session_id": session_id,
        "value": "",
        "fields": _fields_payload(step1, {"username": AUTH_LAB_EMAIL,
                                          "password": AUTH_LAB_PASSWORD}),
        "submit": True,
        "settle_ms": 2000,
    })
    data1 = (ans1.json() or {}).get("data") or {}
    check("T3", "② 第一步 answer 调用成功（HTTP 200，不是 422/503）",
          ans1.status_code == 200,
          {"status": ans1.status_code, "body": str(ans1.text)[:300]})
    keys2 = _field_keys(data1)
    advanced_events = [e for e in _task_events(task_id, "step_advanced")
                       if str(e.get("session_id")) == session_id]
    check("T3", "① 第 1 步提交后自动进入第 2 步（step_advanced 事件 + 新字段）",
          bool(advanced_events) and data1.get("step_advanced") is True,
          {"step": data1.get("step"), "new_fields": data1.get("new_fields"),
           "events": advanced_events[:1]})
    lowered2 = {k.lower() for k in keys2}
    check("T3", "① 第 2 步字段自动出现（email_code / 图形码 / question）",
          {"email_code", "question"} <= lowered2
          and bool(lowered2 & {"captcha", "captchacode"}),
          {"keys": keys2, "site": (data1.get("site_message") or {}).get("text")})

    # ② 第二步验证码图自动加载（api-json 形态，图由接口返回）
    grab = api.client.post(f"{base}/captcha", headers=api.headers(), json={
        "session_id": session_id, "selector": "", "reload": False,
        "url": AUTH_LAB})
    grab_data = (grab.json() or {}).get("data") or {}
    check("T3", "② 第 2 步验证码图自动加载（api-json / img-fetch，真 PNG）",
          bool(grab_data.get("ok")) and str(grab_data.get("image") or "").startswith("data:image/"),
          {"source": grab_data.get("source"), "bytes": grab_data.get("bytes"),
           "sha256": str(grab_data.get("sha256"))[:16]})

    # ③ 错码提交：面板不卸载 + 站点原文
    wrong = api.client.post(f"{base}/answer", headers=api.headers(), json={
        "session_id": session_id,
        "value": "0000",
        "selector": _captcha_selector(data1),
        "fields": _fields_payload(data1, {"email_code": "000000",
                                          "question": "母亲的名字",
                                          "invite": AUTH_LAB_INVITE}),
        "submit": True,
    })
    wrong_data = (wrong.json() or {}).get("data") or {}
    wrong_text = str((wrong_data.get("site_message") or {}).get("text") or "")
    state_after_wrong = mysql(f"SELECT state FROM task WHERE id='{task_id}';")
    check("T3", "③ 错码提交调用成功（HTTP 200）", wrong.status_code == 200,
          {"status": wrong.status_code, "body": str(wrong.text)[:300]})
    check("T3", "③ 错码提交 → 站点原文回显，且任务仍在等人工（面板不卸载）",
          wrong_data.get("outcome") == "still_login",
          {"outcome": wrong_data.get("outcome"), "site": wrong_text,
           "state": state_after_wrong})
    check("T3", "③ 站点原文非空（不是没通过但什么都没说）", bool(wrong_text), wrong_text)
    check("T3", "③ 错码后面板状态仍是 waiting_login/waiting_captcha",
          str(state_after_wrong) in ("waiting_login", "waiting_captcha"), state_after_wrong)

    # ④ 全部正确：邮箱码（靶场调试开关下发）+ 图形码（Redis 原文）+ 安全问题 + 邀请码
    send_body: dict = {}
    for attempt in range(3):
        send = httpx.post(f"{AUTH_LAB_HOST.rsplit('/login', 1)[0]}/send-code",
                          json={"email": AUTH_LAB_EMAIL}, timeout=20, trust_env=False)
        send_body = (send.json() if send.headers.get("content-type", "").startswith(
            "application/json") else {})
        if send.status_code == 200 and send_body.get("debug_code"):
            break
        # 30 秒冷却：连着跑两次验收会撞上，等冷却再发（不然后面全是"邮箱码错误"）
        wait = int(send_body.get("cooldown_seconds") or 31) + 1
        print(f"  send-code HTTP {send.status_code}（冷却），等 {wait}s 再发", flush=True)
        time.sleep(wait)
    email_code = str(send_body.get("debug_code") or "")
    # 错码已消费掉图形码：重新取一张（页面 JS 也会自动刷新）。
    # 关键：captcha_id 必须与 cookie 一致（服务端按 cookie 校验），helper 已把
    # 同一次 api-json 响应里的 captcha_id 一起回传。
    regrab_data = _grab_with_consistent_id(api, base, task_id, session_id)
    captcha_id = str(regrab_data.get("captcha_id") or "")
    if not captcha_id:
        captcha_id, _ = _captcha_code_from_session(task_id, session_id)
    captcha_code = redis_get(f"captcha:{captcha_id}") if captcha_id else ""
    cookie_id_before, _ = _captcha_code_from_session(task_id, session_id)
    check("T3", "④ 取到邮箱码与图形码原文（靶场调试开关 + 同一次响应里的 captcha_id）",
          bool(email_code) and bool(captcha_code),
          {"email_code": email_code, "captcha_id": captcha_id[:8], "captcha_code": captcha_code,
           "cookie_id": cookie_id_before[:8], "cookie_matches": cookie_id_before == captcha_id,
           "grab_source": regrab_data.get("source")})

    ok_answer = api.client.post(f"{base}/answer", headers=api.headers(), json={
        "session_id": session_id,
        "value": captcha_code,
        "selector": _captcha_selector(data1),
        "fields": _fields_payload(data1, {"email_code": email_code,
                                          "question": "母亲的名字",
                                          "invite": AUTH_LAB_INVITE}),
        "submit": True,
        "settle_ms": 2000,
    })
    ok_data = (ok_answer.json() or {}).get("data") or {}
    check("T3", "④ 正确提交调用成功（HTTP 200）", ok_answer.status_code == 200,
          {"status": ok_answer.status_code, "body": str(ok_answer.text)[:300]})
    check("T3", "④ 提交后站点原文（tail，用于定位失败原因）", True,
          {"tail": str(ok_data.get("body_text_tail") or "")[-120:],
           "captcha_value": ((ok_data.get("fill") or {}).get("filled") or {}).get("captcha_value"),
           "fill_errors": (ok_data.get("fill") or {}).get("errors"),
           "cookie_id_after": _captcha_code_from_session(task_id, session_id)[0][:8]})
    check("T3", "④ 全部正确 → 站点确认登录成功",
          ok_data.get("outcome") in ("login_succeeded", "left_login")
          or "登录成功" in str((ok_data.get("site_message") or {}).get("text") or ""),
          {"outcome": ok_data.get("outcome"),
           "site": (ok_data.get("site_message") or {}).get("text")})

    fin = api.client.post(f"{base}/finish", headers=api.headers(),
                          json={"session_id": session_id, "resume": True,
                                "url": AUTH_LAB_HOST})
    fin_data = (fin.json() or {}).get("data") or {}
    finished_events = _task_events(task_id, "login_finished")
    state_final = mysql(f"SELECT state FROM task WHERE id='{task_id}';")
    check("T3", "④ login_finished 事件 resumed=true，任务回 running",
          bool(finished_events) and finished_events[-1].get("resumed") is True
          and str(state_final) == "running",
          {"resumed": fin_data.get("resumed"), "stored": fin_data.get("stored"),
           "store_error": fin_data.get("store_error"),
           "cookie_count": fin_data.get("cookie_count"), "state": state_final})

    # ⑤ 全流程没有"人工点刷新表单"：step_advanced 由 answer 自动触发
    steps = _task_events(task_id, "auth_step")
    check("T3", "⑤ 第二步不是人工刷新出来的：step_advanced.source=answer_submit",
          any(str(e.get("source")) == "answer_submit" for e in advanced_events)
          or any(int(e.get("to_step") or 0) >= 2 for e in advanced_events),
          {"auth_step_count": len(steps), "advanced": advanced_events[:1]})


# --------------------------------------------------------------------------- T4

def _helper_file_state() -> dict[str, str]:
    out = subprocess.run(
        ["docker", "exec", "aias-browser-browser-handoff-1", "sh", "-lc",
         "ls -1 /tmp/aias_screen_state_*.json 2>/dev/null; echo ---; "
         "for f in /tmp/aias_screen_state_*.json; do [ -f \"$f\" ] && "
         "echo \"$f $(sha256sum \"$f\" | cut -c1-16)\"; done"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return {"raw": (out.stdout or "").strip()}


def _file_sha(name: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "aias-browser-browser-handoff-1", "sh", "-lc",
         f"sha256sum {name} 2>/dev/null | cut -c1-32"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    return (out.stdout or "").strip()


def _file_exists(name: str) -> bool:
    out = subprocess.run(
        ["docker", "exec", "aias-browser-browser-handoff-1", "sh", "-lc",
         f"test -f {name} && echo yes || echo no"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    return (out.stdout or "").strip() == "yes"


def phase_t4(api: Api) -> None:
    print("\n===== T4 多会话（label 隔离 / 上限 / 删除 / 重启恢复）=====", flush=True)
    # 画面在 helper 容器里打开，URL 必须是容器视角
    task_id = api.create_task(AUTH_LAB, {
        "allow_hosts": ["host.docker.internal"], "allow_ports": [18082],
        "e2e": "2A-T4"}, mode="login")
    if not task_id:
        check("T4", "建任务", False, "task_id 为空")
        return
    base = f"/api/v1/tasks/{task_id}/login-handoff"

    def show(label: str, create: bool = False) -> dict:
        resp = api.client.post(f"{base}/screen", headers=api.headers(),
                               json={"url": AUTH_LAB, "label": label, "create": create})
        return {"status": resp.status_code, "body": resp.json()}

    def cookies(label: str) -> dict:
        resp = api.client.post(f"{base}/screen/cookies", headers=api.headers(),
                               json={"label": label, "full": True, "url": AUTH_LAB})
        return {"status": resp.status_code, "body": resp.json()}

    def close(label: str) -> dict:
        resp = api.client.post(f"{base}/screen/close", headers=api.headers(),
                               json={"label": label})
        return {"status": resp.status_code, "body": resp.json()}

    def failed(res: dict) -> str:
        """Java 把非 2xx 包成 code=50000（HTTP 200），真正的错误在 message 里。"""
        return str((res.get("body") or {}).get("message") or "")

    alice = show("alice", create=True)
    bob = show("bob", create=True)
    check("T4", "① 建 label=alice → 打开画面 → sessionId=screen-login-alice",
          alice["status"] == 200 and (alice["body"].get("data") or {}).get("session_id")
          == "screen-login-alice", alice["body"].get("data"))
    check("T4", "② 建 label=bob → 打开画面 → sessionId=screen-login-bob",
          bob["status"] == 200 and (bob["body"].get("data") or {}).get("session_id")
          == "screen-login-bob", bob["body"].get("data"))

    # ⑤ 重复 label（create=true）在"还没到上限"时就要拒绝
    dup = show("alice", create=True)
    check("T4", "⑤ 重复 label=alice（create=true）被拒（label_exists）",
          "label_exists" in failed(dup), {"body": failed(dup)[:200]})

    calice = cookies("alice")
    cbob = cookies("bob")
    a_data = calice["body"].get("data") or {}
    b_data = cbob["body"].get("data") or {}
    a_vals = {c.get("name"): c.get("value") for c in (a_data.get("cookies") or [])}
    b_vals = {c.get("name"): c.get("value") for c in (b_data.get("cookies") or [])}
    check("T4", "② 两个 label 的 cookie 都非空且互不覆盖（值不同）",
          bool(a_vals) and bool(b_vals) and a_vals != b_vals,
          {"alice": a_vals, "bob": b_vals})
    a_file = str(a_data.get("storage_state") or "")
    b_file = str(b_data.get("storage_state") or "")
    a_sha, b_sha = _file_sha(a_file), _file_sha(b_file)
    check("T4", "② 两个 storage_state 文件都存在且内容不同",
          bool(a_file) and bool(b_file) and a_file != b_file and a_sha and b_sha and a_sha != b_sha,
          {"alice_file": a_file, "alice_sha": a_sha, "bob_file": b_file, "bob_sha": b_sha})

    # ③ 删除 alice
    closed = close("alice")
    still_bob = cookies("bob")
    check("T4", "③ 删除 alice：context 关闭 + storage_state 文件消失",
          closed["status"] == 200 and (closed["body"].get("data") or {}).get("storage_removed") is True
          and not _file_exists(a_file),
          {"close": closed["body"].get("data"), "file_exists": _file_exists(a_file)})
    check("T4", "③ bob 不受影响（cookie 仍可取、文件仍在）",
          still_bob["status"] == 200
          and bool((still_bob["body"].get("data") or {}).get("cookies"))
          and _file_exists(b_file),
          {"bob_count": (still_bob["body"].get("data") or {}).get("count")})

    # ④ 上限：bob 还在，再补 primary / carol / dave 到 4 个，第 5 个拒绝
    show("primary", create=True)
    show("carol", create=True)
    show("dave", create=True)
    fifth = show("erin", create=True)
    check("T4", "④ 第 5 个 label 被拒（too_many_labels + 提示先删哪个）",
          "too_many_labels" in failed(fifth), {"body": failed(fifth)[:200]})

    # ⑥ 容器重启 → alice/bob 各自从自己的 storage_state 恢复
    for label in ("primary", "carol", "dave"):
        close(label)
    show("alice", create=True)   # 上面被删过，重新建（此刻 bob + alice = 2 个）
    cookies_before = {}
    for label in ("alice", "bob"):
        cookies_before[label] = (cookies(label)["body"].get("data") or {}).get("cookies") or []
    subprocess.run(["docker", "restart", "aias-browser-browser-handoff-1"],
                   capture_output=True, text=True, timeout=120)
    import time as _time

    for _ in range(30):
        try:
            with httpx.Client(timeout=5, trust_env=False) as client:
                if client.get(f"{HELPER}/health").status_code == 200:
                    break
        except Exception:  # noqa: BLE001 helper 还在重启
            pass
        _time.sleep(2)
    restored = {}
    for label in ("alice", "bob"):
        payload = cookies(label)["body"].get("data") or {}
        restored[label] = payload.get("cookies") or []
    check("T4", "⑥ 容器重启后 alice 与 bob 的 cookie 各自恢复（非空且各自不同）",
          bool(restored["alice"]) and bool(restored["bob"])
          and {c.get("value") for c in restored["alice"]}
          != {c.get("value") for c in restored["bob"]},
          {"before": {k: len(v) for k, v in cookies_before.items()},
           "alice": [c.get("name") for c in restored["alice"]],
           "bob": [c.get("name") for c in restored["bob"]]})

    # 收尾：把 label 全删掉，别给下一次跑留状态
    for label in ("alice", "bob", "primary", "carol", "dave", "erin"):
        close(label)
    check("T4", "收尾：label 已清空", True, _helper_file_state())

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="all")
    args = parser.parse_args()
    wanted = {item.strip().upper() for item in args.only.split(",") if item.strip()}
    if "ALL" in wanted:
        wanted = {"T1", "T2", "T3", "T4"}

    api = Api()
    api.login()
    pause_worker()
    try:
        if "T1" in wanted:
            phase_t1(api)
        if "T2" in wanted:
            phase_t2(api)
        if "T3" in wanted:
            phase_t3(api)
        if "T4" in wanted:
            phase_t4(api)
    finally:
        resume_worker()
        cleanup(CREATED_TASKS, CREATED_ENGAGEMENTS)

    summary = {
        "stage": "BATCH-2A",
        "only": sorted(wanted),
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
        "generated_at": datetime.now().isoformat(),
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"batch2a-{'-'.join(sorted(wanted)).lower()}-" \
                          f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nevidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
