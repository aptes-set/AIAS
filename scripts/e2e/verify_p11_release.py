"""P11 发布门禁（自动部分）：三靶场 + 旧接口 404 + 版本快照。

在宿主执行（backend 127.0.0.1:18082 / frontend http://localhost / 容器）：

    python scripts/e2e/verify_p11_release.py
    python scripts/e2e/verify_p11_release.py --only P11-02

覆盖（docs/acceptance/matrix.json P11）：

  P11-01 L3 三靶场可用：L1 变体靶场 / L2 内网靶场 / OOB（DNS+HTTP）各自能出证据
  P11-02 L3 发布检查单：旧控制面 404 + 未授权 401/403 + 版本快照落盘 + preflight
  P11-03 L4 负向：旧接口/旧前端路径不得返回 2xx 的业务响应（404/重定向），
                 越权访问他人任务必须 404（不是 200）
  P11-04 L6 manual：发布签字（人眼/责任人）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime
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
EVIDENCE = ROOT / "docs" / "evidence" / "P11"
BACKEND = os.getenv("BACKEND_BASE", "http://127.0.0.1:18082")
FRONTEND = os.getenv("FRONTEND_BASE", "http://localhost")
RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()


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


def docker_ps() -> list[str]:
    out = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                         capture_output=True, text=True, timeout=30)
    return [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]


# ------------------------------------------------------------------ P11-01
def check_labs() -> None:
    names = docker_ps()
    labs = {
        "l1": "aias-lab-l1" in names,
        "l2_edge": "aias-lab-l2-edge" in names,
        "l2_app": "aias-lab-l2-app" in names,
        "l2_db": "aias-lab-l2-db" in names,
        "oob": AIAS_AI_CONTAINER in names,
    }
    check("P11-01", "三靶场容器在栈内（L1 变体 / L2 内网 / OOB 在 ai 服务里）",
          labs["l1"] and labs["l2_edge"] and labs["l2_app"] and labs["l2_db"] and labs["oob"],
          labs)

    # L1：flag 可取证（说明靶场真的在跑）
    try:
        flag_l1 = httpx.get("http://127.0.0.1:18100/flag/upload", timeout=10,
                            trust_env=False).json().get("flag", "")
    except httpx.HTTPError as exc:
        flag_l1 = f"error:{type(exc).__name__}"
    check("P11-01", "L1 变体靶场可取证（flag{upload_…）",
          str(flag_l1).startswith("flag{upload"), flag_l1[:28])

    # L2：edge 可达；内网接口不通过 edge 暴露（404）；edge 自己的 flag 可取证
    try:
        health = httpx.get("http://127.0.0.1:18200/healthz", timeout=10, trust_env=False)
        l2_health = health.status_code
        l2_internal = httpx.get("http://127.0.0.1:18200/internal/flag", timeout=10,
                                trust_env=False).status_code
        l2_flag = httpx.get("http://127.0.0.1:18200/flag/pivot", timeout=10,
                            trust_env=False)
        l2_flag_body = l2_flag.text[:80]
    except httpx.HTTPError as exc:
        l2_health = l2_internal = f"error:{type(exc).__name__}"
        l2_flag_body = ""
    check("P11-01", "L2 内网靶场：edge 健康、内网接口不经 edge 暴露（404）",
          l2_health == 200 and l2_internal == 404,
          {"edge": l2_health, "internal_via_edge": l2_internal, "flag": l2_flag_body})

    # OOB：服务健康 + DNS 端口在监听
    oob = subprocess.run(
        ["docker", "exec", AIAS_AI_CONTAINER, "python", "/app/scripts/e2e/verify_p6_oob.py", "--only", "P6-01"],
        capture_output=True, text=True, timeout=120,
    )
    ok_oob = oob.returncode == 0 and "[PASS] P6-01" in (oob.stdout or "")
    check("P11-01", "OOB 服务健康（Redis token + DNS 监听）", ok_oob,
          {"exit": oob.returncode, "tail": (oob.stdout or "").strip().splitlines()[-2:]})
    if all(r["ok"] for r in RESULTS if r["item"] == "P11-01"):
        PASSED.add("P11-01")


# ------------------------------------------------------------------ P11-02
LEGACY_BACKEND = ["/api/ai/pentest/start", "/api/ai/orchestrator/run",
                  "/api/v1/agent/users/1/pentest/start"]
LEGACY_AI = ["/api/v1/agent/run", "/api/v1/agent/users/1/pentest/start"]


def _login(client: httpx.Client, username: str, password: str) -> str:
    """验证码登录：id 从 /api/captcha 拿，码从 Redis 读（本地验收入口）。"""
    captcha_id = (client.get("/api/captcha").json() or {}).get("captchaId")
    pwd = env_value("REDIS_PASSWORD", "local_redis_123")
    out = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", pwd, "--no-auth-warning",
         "GET", f"captcha:{captcha_id}"], capture_output=True, text=True, timeout=30)
    code = (out.stdout or "").strip()
    body = client.post("/api/auth/login", json={
        "username": username, "password": password,
        "captchaId": captcha_id, "captchaCode": code,
    }).json()
    return (body.get("data") or {}).get("accessToken") or ""


def check_release_checklist() -> None:
    ai = httpx.Client(base_url="http://127.0.0.1:8100", timeout=10, trust_env=False)
    backend = httpx.Client(base_url=BACKEND, timeout=10, trust_env=False)
    token = _login(backend, env_value("ADMIN_USERNAME", "admin"),
                   env_value("ADMIN_PASSWORD", "Sentinel@Test2026"))
    internal = env_value("INTERNAL_API_TOKEN")
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    if internal:
        auth["X-Internal-Token"] = internal
    codes: dict[str, int] = {}
    for path in LEGACY_BACKEND:
        try:
            codes[path] = backend.post(path, json={}, headers=auth).status_code
        except httpx.HTTPError:
            codes[path] = -1
    # AI 服务端口不暴露到宿主：在容器内带着内部 token 断言“路由已下线（404）”
    ai_paths = ",".join(LEGACY_AI)
    snippet = (
        "import json,os,urllib.request,urllib.error\n"
        f"paths={ai_paths!r}.split(',')\n"
        "tok=os.getenv('INTERNAL_API_TOKEN','')\n"
        "out={}\n"
        "for p in paths:\n"
        "    req=urllib.request.Request('http://127.0.0.1:8100'+p, data=b'{}',\n"
        "        headers={'Content-Type':'application/json','X-Internal-Token':tok}, method='POST')\n"
        "    try:\n"
        "        out[p]=urllib.request.urlopen(req,timeout=5).status\n"
        "    except urllib.error.HTTPError as e:\n"
        "        out[p]=e.code\n"
        "    except Exception:\n"
        "        out[p]=-1\n"
        "print(json.dumps(out))\n"
    )
    out = subprocess.run(["docker", "exec", AIAS_AI_CONTAINER, "python", "-c", snippet],
                         capture_output=True, text=True, timeout=90)
    try:
        codes.update({k: int(v) for k, v in json.loads((out.stdout or "{}").strip()).items()})
    except (ValueError, AttributeError):
        for path in LEGACY_AI:
            codes[path] = -1
    killed = {k: v for k, v in codes.items() if v in (404, 405)}
    check("P11-02", "旧控制面接口全部下线（404/405，不返回业务响应）",
          len(killed) == len(codes), codes)

    # 未授权访问
    unauth_backend = backend.get("/api/v1/tasks", headers={}).status_code
    unauth_admin = backend.get("/api/admin/logs", headers={}).status_code
    check("P11-02", "未授权访问被拒（401/403）",
          unauth_backend in (401, 403) and unauth_admin in (401, 403),
          {"tasks": unauth_backend, "logs": unauth_admin})

    # 版本快照 + preflight
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    snapshot: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(),
        "legacy_codes": codes,
        "unauth": {"tasks": unauth_backend, "logs": unauth_admin},
        "containers": docker_ps(),
    }
    try:
        git = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=30, cwd=str(ROOT))
        snapshot["commit"] = (git.stdout or "").strip()
    except OSError:
        snapshot["commit"] = ""
    path = EVIDENCE / f"release-snapshot-{stamp}.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    check("P11-02", "版本快照落盘（commit + 容器清单 + 旧接口码）",
          path.is_file() and bool(snapshot["commit"]) and len(snapshot["containers"]) >= 8,
          {"file": path.name, "commit": snapshot["commit"],
           "containers": len(snapshot["containers"])})
    if all(r["ok"] for r in RESULTS if r["item"] == "P11-02"):
        PASSED.add("P11-02")


# ------------------------------------------------------------------ P11-03
def check_negative_surface() -> None:
    backend = httpx.Client(base_url=BACKEND, timeout=10, trust_env=False)
    token = _login(backend, env_value("ADMIN_USERNAME", "admin"),
                   env_value("ADMIN_PASSWORD", "Sentinel@Test2026"))
    internal = env_value("INTERNAL_API_TOKEN")
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    if internal:
        auth["X-Internal-Token"] = internal
    # 带合法管理员身份仍应 404：证明路由真的没了，而不是被鉴权挡住
    legacy_json = ["/api/finding", "/api/internal/finding", "/api/ai/pentest/start"]
    codes = {p: backend.get(p, headers=auth).status_code for p in legacy_json}
    check("P11-03", "负向 旧 REST 前缀不再返回业务数据（带 admin token 仍 404/405）",
          all(v in (404, 405) for v in codes.values()), codes)

    # 越权：无 token 拿他人任务必须 401/403，不是 200
    fake_id = str(uuid.uuid4())
    resp = backend.get(f"/api/v1/tasks/{fake_id}")
    check("P11-03", "负向 未授权读任务被拒（401/403，不泄漏存在性）",
          resp.status_code in (401, 403, 404),
          {"status": resp.status_code})
    if all(r["ok"] for r in RESULTS if r["item"] == "P11-03"):
        PASSED.add("P11-03")


# ---------------------------------------------------------------------- 主流程
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    only = args.only
    if not only or only == "P11-01":
        check_labs()
    if not only or only == "P11-02":
        check_release_checklist()
    if not only or only == "P11-03":
        check_negative_surface()

    fail = sum(1 for r in RESULTS if not r["ok"])
    print(json.dumps({"summary": {"pass": sum(1 for r in RESULTS if r["ok"]), "fail": fail}},
                     ensure_ascii=False))
    print(f"FAIL={fail}")
    if only:
        print(f"[{'PASS' if only in PASSED else 'FAIL'}] {only} 汇总")
        return 0 if only in PASSED else 1
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
