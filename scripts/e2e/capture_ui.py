"""AIAS P2-07 / P4 界面证据截图（本地真实栈，headless Edge）。

前置：
  - Docker Compose 栈已启动（frontend http://localhost，backend 127.0.0.1:18082）
  - 存在 E2E 测试用户（scripts/e2e/verify_stack.py 会自动使用/创建 e2e_runner）

产出：
  docs/evidence/screenshots/*.png

说明：
  - 登录验证码由脚本从 Redis 读取（本地验收夹具，模拟人眼看图；产品不识别验证码）。
  - 所有任务使用 AIAS-TEST- 前缀并在结束后按 task_id 清理。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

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
SHOTS = ROOT / "docs" / "evidence" / "screenshots"
BACKEND = "http://127.0.0.1:18082"
FRONTEND = "http://localhost"


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return default


def redis_get(key: str) -> str:
    out = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
         env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning", "GET", key],
        capture_output=True, text=True, timeout=20,
    )
    return (out.stdout or "").strip()


def mysql(sql: str) -> None:
    subprocess.run(
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123", "-D", "aias", "-e", sql],
        capture_output=True, text=True, timeout=30,
    )


class Backend:
    def __init__(self) -> None:
        # trust_env=False：避免系统代理接管 127.0.0.1 请求
        self.client = httpx.Client(base_url=BACKEND, timeout=30, trust_env=False)
        self.token = ""
        self.internal = {"X-Internal-Token": env_value("INTERNAL_API_TOKEN")}

    def login(self, username: str, password: str) -> None:
        captcha = self.client.get("/api/captcha").json()
        code = redis_get(f"captcha:{captcha['captchaId']}")
        body = self.client.post("/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha["captchaId"], "captchaCode": code,
        }).json()
        if body.get("code") != 200:
            raise RuntimeError(f"login failed: {body}")
        self.token = body["data"]["accessToken"]

    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_task(self, target: str, mode: str = "recon") -> str:
        body = self.client.post("/api/v1/tasks", headers=self.h(), json={
            "target": target, "mode": mode, "scope": {"e2e": "AIAS-TEST"},
        }).json()
        return body["data"]["taskId"]

    def seed_tree(self, task_id: str) -> tuple[str, str]:
        tree = self.client.get(f"/api/internal/v1/tasks/{task_id}/tree",
                               headers=self.internal).json()["data"]
        root_id = str((tree.get("hypotheses") or [{}])[0].get("id") or "")
        hyp = self.client.post(f"/api/internal/v1/tasks/{task_id}/tree/hypothesis",
                               headers=self.internal, json={
                                   "dimension": "authz",
                                   "claim": "普通用户可通过 id 参数读取他人订单",
                                   "parent_id": root_id,
                                   "confidence": 0.72, "impact": 0.85, "cost": 0.2,
                                   "precondition": "已登录任意账号",
                                   "effect": "越权读取他人数据",
                               }).json()["data"]
        self.client.post(f"/api/internal/v1/tasks/{task_id}/tree/hypothesis",
                         headers=self.internal, json={
                             "dimension": "business",
                             "claim": "下单接口缺少幂等，重复提交可重复抵扣",
                             "parent_id": root_id,
                             "confidence": 0.5, "impact": 0.7, "cost": 0.4,
                             "precondition": "存在可用优惠券",
                             "effect": "重复使用优惠",
                         })
        evidence = self.client.post(f"/api/internal/v1/tasks/{task_id}/tree/evidence",
                                    headers=self.internal, json={
                                        "type": "http_exchange",
                                        "source": "GET /api/orders/1002",
                                        "summary": "用户 A 的会话读取到用户 B 的订单 JSON",
                                        "payload": {"status": 200,
                                                    "request": "GET /api/orders/1002",
                                                    "response": {"orderId": 1002, "owner": "user-b"}},
                                    }).json()["data"]
        evidence_id = evidence.get("id")
        self.client.post(f"/api/internal/v1/tasks/{task_id}/tree/verify",
                         headers=self.internal, json={
                             "hypothesis_id": hyp["id"], "evidence_ids": [evidence_id],
                             "title": "越权读取他人订单（IDOR）", "severity": "high",
                         })
        self.client.post(f"/api/internal/v1/tasks/{task_id}/tree/attempt",
                         headers=self.internal, json={
                             "hypothesis_id": hyp["id"], "tool": "http_request",
                             "fingerprint": uuid.uuid4().hex,
                             "status": "success", "evidence_ids": [evidence_id],
                         })
        return hyp["id"], evidence_id


def capture() -> int:
    from playwright.sync_api import sync_playwright

    SHOTS.mkdir(parents=True, exist_ok=True)
    backend = Backend()
    username = env_value("E2E_USERNAME", "e2e_runner")
    password = env_value("E2E_PASSWORD", "E2e!Passw0rd2026")
    backend.login(username, password)

    task_id = backend.create_task(f"{BACKEND}/actuator/health?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:6]}")
    backend.seed_tree(task_id)

    auth_task = backend.create_task(f"{BACKEND}/auth-lab/login?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:6]}",
                                    "login")
    backend.client.post(f"/api/v1/tasks/{auth_task}/auth/challenge",
                        headers=backend.h(), json={"adapter_id": "lab-login"})

    blocked_task = backend.create_task(f"{BACKEND}/auth-lab/login?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:6]}",
                                       "login")
    # 先把任务放进 waiting_login（challenge 会记录 adapter），再模拟“目标站点要求刷脸”
    backend.client.post(f"/api/v1/tasks/{blocked_task}/auth/challenge",
                        headers=backend.h(), json={"adapter_id": "lab-login"})
    backend.client.post(f"/api/internal/v1/tasks/{blocked_task}/transition",
                        headers=backend.internal,
                        json={"to": "blocked_biometric", "actor": "e2e", "reason": "face check"})

    captured: dict[str, str] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 960},
                                      device_scale_factor=2, locale="zh-CN",
                                      ignore_https_errors=True)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        def on_response(response):
            if response.url.endswith("/api/captcha") and response.ok:
                try:
                    captured["captcha_id"] = response.json().get("captchaId", "")
                except Exception:
                    pass

        page.on("response", on_response)
        page.goto(f"{FRONTEND}/login", wait_until="domcontentloaded")
        page.wait_for_selector('img[alt="验证码"]', timeout=15000)
        captcha_id = captured.get("captcha_id", "")
        if not captcha_id:
            raise RuntimeError("captchaId 未捕获")
        code = redis_get(f"captcha:{captcha_id}")
        page.fill('input[placeholder="用户名"]', username)
        page.fill('input[placeholder="密码"]', password)
        page.fill('input[placeholder="验证码"]', code)
        page.screenshot(path=str(SHOTS / "01-login.png"), full_page=True)
        page.click('button:has-text("登录")')
        page.wait_for_url(lambda url: "/login" not in url, timeout=20000)
        page.wait_for_load_state("networkidle")

        page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded")
        page.wait_for_timeout(600)
        page.screenshot(path=str(SHOTS / "02-tasks.png"), full_page=True)

        page.goto(f"{FRONTEND}/tasks/{task_id}", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        page.screenshot(path=str(SHOTS / "03-task-overview.png"), full_page=True)

        for tab, name in (("决策", "04-decision-board"), ("攻击链", "05-attack-chain"),
                          ("时间线", "06-timeline"), ("证据", "07-evidence")):
            try:
                page.get_by_role("tab", name=tab).click()
            except Exception:
                page.click(f'text={tab}')
            page.wait_for_timeout(500)
            page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)

        # 证据抽屉：优先点“已确认”节点（它带证据与关联 edge）
        page.get_by_role("tab", name="决策").click()
        page.wait_for_timeout(400)
        node = page.locator('[data-test="column-confirmed"] [data-test="board-node"]').first
        if node.count() == 0:
            node = page.locator('[data-test="board-node"]').first
        try:
            node.click()
            page.wait_for_timeout(800)
            page.screenshot(path=str(SHOTS / "08-evidence-drawer.png"), full_page=True)
            page.locator(".evidence-drawer, [data-test='evidence-drawer'], .el-drawer").first.wait_for(
                state="visible", timeout=3000)
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOTS / "08b-evidence-drawer-detail.png"), full_page=True)
        except Exception as exc:
            errors.append(f"drawer: {exc}")

        page.goto(f"{FRONTEND}/tasks/{auth_task}", wait_until="domcontentloaded")
        page.wait_for_selector(".auth-panel", timeout=20000)
        page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "09-auth-panel-step1.png"), full_page=True)

        # ---- 真实人工流程（脚本只代替“看图/收码”两个动作）----
        auth_state: dict[str, object] = {}

        def on_auth_response(response):
            url = response.url
            if "/auth/" not in url:
                return
            try:
                payload = response.json()
                data = payload.get("data") or {}
            except Exception:
                return
            if not response.ok:
                if url.endswith("/auth/send-code"):
                    auth_state["cooldown"] = payload.get("cooldown_seconds") or 30
                return
            if url.endswith("/auth/submit"):
                next_step = data.get("next_step") or {}
                if isinstance(next_step, dict) and next_step.get("id"):
                    auth_state["step"] = next_step.get("id")
                if isinstance(data.get("captcha"), dict):
                    auth_state["captcha_id"] = data["captcha"].get("id")
            if url.endswith("/auth/send-code"):
                body = data.get("body") if isinstance(data.get("body"), dict) else {}
                auth_state["debug_code"] = data.get("debug_code") or body.get("debug_code")
                auth_state["cooldown"] = data.get("cooldown_seconds") or 0
            if url.endswith("/auth/captcha/refresh"):
                captcha = data.get("captcha") or data
                if isinstance(captcha, dict) and captcha.get("id"):
                    auth_state["captcha_id"] = captcha.get("id")

        page.on("response", on_auth_response)

        page.fill("#auth-email", "lab@aias.local")
        page.fill("#auth-password", "Lab@12345")
        page.click('[data-test="auth-submit"]')
        page.wait_for_selector("#auth-email_code", timeout=20000)
        page.wait_for_timeout(1200)
        page.screenshot(path=str(SHOTS / "10-auth-panel-step2.png"), full_page=True)

        page.click('[data-test="send-code"]')
        page.wait_for_timeout(1500)
        if not auth_state.get("debug_code"):
            # 上一轮验收可能刚发过码（30s 冷却）；等冷却结束再手动点一次发送
            wait_seconds = int(auth_state.get("cooldown") or 30) + 2
            page.wait_for_timeout(wait_seconds * 1000)
            page.click('[data-test="send-code"]')
            page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "11-auth-send-code-cooldown.png"), full_page=True)

        # 错误邮箱验证码：保持等待态并显示可重试错误
        def fill_verify(email_code: str) -> None:
            """填写第二步：邮箱码 + 图形码 + 安全问题 + 邀请码。"""
            page.fill("#auth-email_code", email_code)
            captcha_id = str(auth_state.get("captcha_id") or "")
            page.fill("#auth-captchaCode", redis_get(f"captcha:{captcha_id}") if captcha_id else "XXXX")
            question = page.locator("#auth-question")
            if question.count():
                question.click(force=True)
                page.wait_for_timeout(300)
                option = page.get_by_role("option", name="母亲的名字")
                if option.count():
                    option.first.click(force=True)
            invite = page.locator("#auth-invite")
            if invite.count():
                invite.fill("LAB-INVITE")
            page.click('[data-test="auth-submit"]')

        # 错误邮箱验证码：服务端拒绝，任务仍停在等待态，界面可重试
        fill_verify("000000")
        page.wait_for_timeout(1800)
        page.screenshot(path=str(SHOTS / "12-auth-error-retry.png"), full_page=True)

        # 刷新图形码 + 正确邮箱码 → 完成登录
        page.click('[data-test="captcha-refresh"]')
        page.wait_for_timeout(1200)
        fill_verify(str(auth_state.get("debug_code") or ""))
        page.wait_for_timeout(2500)
        page.screenshot(path=str(SHOTS / "13-auth-completed.png"), full_page=True)
        page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "14-auth-completed-full.png"), full_page=True)

        page.goto(f"{FRONTEND}/tasks/{blocked_task}", wait_until="domcontentloaded")
        page.wait_for_selector(".auth-panel, [data-test='biometric-banner']", timeout=20000)
        page.wait_for_timeout(1200)
        page.screenshot(path=str(SHOTS / "15-blocked-biometric.png"), full_page=True)

        page.goto(f"{FRONTEND}/auth-lab", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        page.screenshot(path=str(SHOTS / "16-auth-lab.png"), full_page=True)

        browser.close()

    ids = ",".join(f"'{item}'" for item in (task_id, auth_task, blocked_task))
    for table in ("task_report", "task_tree", "task_attempt", "task_evidence",
                  "task_finding", "task_event", "task_transition", "task_scope"):
        mysql(f"DELETE FROM {table} WHERE task_id IN ({ids});")
    mysql(f"DELETE FROM task WHERE id IN ({ids});")

    print(json.dumps({"screenshots": sorted(p.name for p in SHOTS.glob('*.png')),
                      "page_errors": errors[:10]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(capture())

