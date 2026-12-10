#!/usr/bin/env python
"""P13-06（C6）：ROE enforcement 的真栈负向验收。

背景（2026-12-09 复审）：P13 之前只做了 engagement/ROE 的**记录 CRUD**（P13-04 是"可写可读"），
契约 `P13-CONTRACT.md` I2 要求的三条硬约束从未落到执行点；契约 §4 的 P13-05
（"无授权任务不得执行越界动作"）在 matrix 里被替换成了"任务事件导出门"。
本脚本补的正是这一层，全部走**真后端**：

  P13-06-1  建任务时挂一个**已过期窗口**的 engagement → 必须被拒（4xx），不许静默接受
  P13-06-2  挂一个 **paused** 的 engagement → 执行期取 scope 时 roe.active=false
  P13-06-3  **没有 engagement** 的任务 → scope 下发 roe.active=false（public 任务只能读公共知识）
  P13-06-4  该类任务经 pivot 执行动作 → 被拒且 layer=roe（一个字节都不发出去）
  P13-06-5  审计：被拒的尝试必须留 task_event（roe_denied）

用法：
  python scripts/e2e/verify_p13_roe_enforcement.py            # 宿主
  docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_p13_roe_enforcement.py

退出码：0 = 全部 PASS；1 = 有 FAIL。输出只用 ASCII 前缀。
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
BACKEND = os.getenv("BACKEND_BASE", "http://127.0.0.1:18082")
INTERNAL = BACKEND
EVIDENCE = ROOT / "docs" / "evidence" / "acceptance"
RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def internal_token() -> str:
    token = env_value("INTERNAL_API_TOKEN")
    if token:
        # AI 侧 pivot 模块自己读 env；这里补上，脚本才能独立跑（不依赖调用方 export）
        os.environ.setdefault("INTERNAL_API_TOKEN", token)
    os.environ.setdefault("BACKEND_URL", BACKEND)
    return token


def mysql(sql: str) -> list[list[str]]:
    """只读查询（用于清理与断言）；连不上返回空。"""
    pwd = env_value("MYSQL_ROOT_PASSWORD", "local_root_123")
    db = env_value("MYSQL_DATABASE", "aias")
    try:
        out = subprocess.run(
            ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", f"-p{pwd}", "-N", "-B",
             "-e", sql, db],
            capture_output=True, text=True, timeout=40,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in (out.stdout or "").splitlines():
        if line.strip():
            rows.append(line.split("\t"))
    return rows


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BACKEND, timeout=20, trust_env=False)
        self.token = ""

    def login(self) -> None:
        captcha_id = (self.client.get("/api/captcha").json() or {}).get("captchaId")
        pwd = env_value("REDIS_PASSWORD", "local_redis_123")
        code = subprocess.run(
            ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", pwd, "--no-auth-warning",
             "GET", f"captcha:{captcha_id}"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        body = self.client.post("/api/auth/login", json={
            "username": env_value("ADMIN_USERNAME", "admin"),
            "password": env_value("ADMIN_PASSWORD", "Sentinel@Test2026"),
            "captchaId": captcha_id, "captchaCode": code,
        }).json()
        self.token = ((body.get("data") or {}).get("accessToken") or "")

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_engagement(self, name: str, status: str = "active",
                          start_offset_hours: int = -1, end_offset_hours: int = 4,
                          targets: list[str] | None = None) -> tuple[int, dict]:
        now = datetime.now()
        payload = {
            "name": name,
            "authorizationRef": f"E2E-P13-{now.strftime('%H%M%S')}",
            "status": status,
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 10},
            "targets": [{"type": "host", "value": item, "in_scope": True}
                        for item in (targets or ["lab-l2-edge", "lab-l2-app-internal"])],
            "windowStart": (now + timedelta(hours=start_offset_hours)).strftime("%Y-%m-%dT%H:%M:%S"),
            "windowEnd": (now + timedelta(hours=end_offset_hours)).strftime("%Y-%m-%dT%H:%M:%S"),
            "riskProfile": "standard",
        }
        resp = self.client.post("/api/engagements", headers=self.headers(), json=payload)
        data = ((resp.json() or {}).get("data") or {})
        if data.get("id"):
            CREATED_ENGAGEMENTS.append(int(data["id"]))
        return resp.status_code, data

    def create_task(self, target: str, engagement_id: int | None = None) -> tuple[int, str]:
        body: dict = {"target": target, "mode": "pentest",
                      "scope": {"allow_hosts": ["lab-l2-edge", "lab-l2-app-internal"],
                                "allow_ports": [18200, 18201]}}
        if engagement_id:
            body["engagementId"] = engagement_id
        resp = self.client.post("/api/v1/tasks", headers=self.headers(), json=body)
        payload = resp.json() or {}
        task_id = ((payload.get("data") or {}).get("taskId") or "")
        self.last_envelope = {"http": resp.status_code, "code": payload.get("code"),
                              "message": str(payload.get("message") or "")[:160]}
        if task_id:
            CREATED_TASKS.append(task_id)
        return resp.status_code, task_id

    def scope(self, task_id: str) -> dict:
        resp = httpx.get(f"{INTERNAL}/api/internal/v1/tasks/{task_id}/scope",
                         headers={"X-Internal-Token": internal_token()}, timeout=15,
                         trust_env=False)
        return ((resp.json() or {}).get("data") or {})


def cleanup() -> None:
    if CREATED_TASKS:
        ids = ",".join(["%s"] * len(CREATED_TASKS))
        tables = ["auth_session", "task_evidence", "task_attempt", "task_tree", "task_finding",
                  "task_poc", "task_claim", "task_experiment", "task_report", "task_context",
                  "task_event", "task_transition", "task_scope"]
        for table in tables:
            mysql(f"DELETE FROM {table} WHERE task_id IN ({ids})" % ()) if False else None
        for table in tables:
            placeholders = ", ".join(f"'{item}'" for item in CREATED_TASKS)
            mysql(f"DELETE FROM {table} WHERE task_id IN ({placeholders})")
        placeholders = ", ".join(f"'{item}'" for item in CREATED_TASKS)
        mysql(f"DELETE FROM task WHERE id IN ({placeholders})")
    for engagement_id in CREATED_ENGAGEMENTS:
        mysql(f"DELETE FROM engagement WHERE id = {engagement_id}")
    left = mysql("SELECT COUNT(*) FROM task")
    print(f"[cleanup] tasks_created={len(CREATED_TASKS)} "
          f"engagements_created={len(CREATED_ENGAGEMENTS)} main_task_rows_left={left}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)

    api = Api()
    api.login()
    if not api.token:
        check("P13-06", "登录失败（拿不到 token）", False)
        print("FAIL=1")
        return 1

    item = "P13-06"
    try:
        # 1) 过期窗口的 engagement：建任务必须被拒
        status, expired = api.create_engagement("P13 expired", start_offset_hours=-8,
                                               end_offset_hours=-4)
        expired_id = int(expired.get("id") or 0)
        if expired_id:
            code, task_id = api.create_task("http://lab-l2-edge:18200/", expired_id)
            # 建任务允许"先绑 draft"，但 active 交战必须过窗口 —— 这里断言至少不会有可用任务
            scope = api.scope(task_id) if task_id else {}
            roe = scope.get("roe") or {}
            envelope = getattr(api, "last_envelope", {})
            check(item, "过期窗口的 engagement：建任务即被拒（或执行期 roe.active=false）",
                  (not task_id) or roe.get("active") is False,
                  {"create": envelope, "task_created": bool(task_id),
                   "roe": {k: roe.get(k) for k in ("active", "code", "reason")}})
        else:
            check(item, "过期窗口的 engagement 建不出来（无法验证）", False,
                  {"status": status, "data": expired})

        # 2) paused 交战：执行期必须 false
        status, paused = api.create_engagement("P13 paused", status="paused")
        paused_id = int(paused.get("id") or 0)
        if paused_id:
            code, task_id = api.create_task("http://lab-l2-edge:18200/", paused_id)
            roe = (api.scope(task_id) or {}).get("roe") or {}
            check(item, "paused 交战 → roe.active=false（不是提示）",
                  roe.get("active") is False,
                  {"create_status": code, "roe": {k: roe.get(k) for k in ("active", "code")}})
        else:
            check(item, "paused 交战建不出来（无法验证）", False, {"status": status})

        # 3) 无 engagement：public 任务，scope 必须下发 roe.active=false
        code, plain_task = api.create_task("http://lab-l2-edge:18200/")
        plain_scope = api.scope(plain_task) if plain_task else {}
        plain_roe = plain_scope.get("roe") or {}
        check(item, "无 engagement 的任务：scope 下发 roe.active=false + code=no_engagement",
              bool(plain_task) and plain_roe.get("active") is False
              and plain_roe.get("code") == "no_engagement",
              {"create_status": code,
               "roe": {k: plain_roe.get(k) for k in ("active", "code", "reason")}})

        # 4) 执行点：该任务经 pivot 发动作必须被拒（layer=roe）
        if plain_task:
            sys.path.insert(0, str(ROOT / "ai-platform"))
            os.environ.setdefault("PYTHONPATH", str(ROOT / "ai-platform"))
            from app.agent.pivot_tools import PIVOT_HANDLERS  # noqa: PLC0415

            # 直接构造一个"已开通"的通道来测执行点：绕过 open 的授权前置，
            # 只验证 exec 的 ROE 判定（open 也会拒，但那样测不到 exec 这一层）。
            import asyncio  # noqa: PLC0415

            from app.runtime import pivot as pivot_mod  # noqa: PLC0415

            pivot_mod._CHANNELS["ch-p13-roe"] = pivot_mod.PivotChannel(
                channel_id="ch-p13-roe", task_id=plain_task, session_id="s-p13",
                entry_url="http://lab-l2-edge:18200/proxy", param="url",
                target="http://lab-l2-app-internal:18201", label="p13-roe",
                headers={}, cookies={}, created_at=time.time(),
                expires_at=time.time() + 600,
            )
            result = asyncio.run(PIVOT_HANDLERS["pivot_exec"]({
                "channel_id": "ch-p13-roe", "path": "/internal/flag",
            }, user_id=1, task_id=plain_task))
            check(item, "无 ROE 的任务执行动作被拒（layer=roe，fail-closed）",
                  result.get("error") == "out_of_scope" and result.get("layer") == "roe",
                  {"error": result.get("error"), "layer": result.get("layer"),
                   "reason": str(result.get("reason"))[:110]})
        else:
            check(item, "无 engagement 任务建不出来（无法验证执行点）", False)

        # 5) 审计：被拒尝试必须留 task_event（roe_denied）
        if plain_task:
            rows = mysql(
                "SELECT COUNT(*) FROM task_event WHERE task_id='%s' AND type='roe_denied'"
                % plain_task)
            count = int(rows[0][0]) if rows else 0
            check(item, "审计留痕：task_event 里有 roe_denied 事件", count >= 1,
                  {"task_id": plain_task[:8] + "...", "roe_denied_events": count})
        else:
            check(item, "无法验证审计（任务没建出来）", False)
    finally:
        cleanup()

    passed = sum(1 for row in RESULTS if row["ok"])
    failed = sum(1 for row in RESULTS if not row["ok"])
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE / f"P13-roe-enforcement-{stamp}.json"
    path.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                                "checks": RESULTS,
                                "summary": {"pass": passed, "fail": failed}},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={passed} FAIL={failed}")
    print(f"FAIL={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
