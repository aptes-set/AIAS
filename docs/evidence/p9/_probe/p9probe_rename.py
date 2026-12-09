"""一次性探针：确认真后端在 task 表缺失时对 /api/v1/tasks 返回什么（状态码 + 报文）。只读+可逆。"""
import json
import ssl
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(r"D:\projects\AIAS")
ENV = ROOT.parent / "AIAS-docker" / ".env"
FRONTEND = "https://localhost"
UA = "AIAS-P9-Acceptance/1.0 (headless Edge; local fixture)"


def env_value(key: str) -> str:
    for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"User-Agent": UA, "Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30, context=CTX) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def mysql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "aias-mysql", "mysql", "-uroot", f"-p{env_value('MYSQL_ROOT_PASSWORD')}",
         "-N", "-e", sql],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if out.returncode != 0:
        raise RuntimeError(f"mysql failed: {out.stderr[:300]}")
    return (out.stdout or "").strip()


def redis_get(key: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "aias-redis", "redis-cli", "-a", env_value("REDIS_PASSWORD"),
         "--no-auth-warning", "GET", key],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    return (out.stdout or "").strip()


def login():
    status, body = http("GET", f"{FRONTEND}/api/captcha")
    print("captcha:", status, body[:120])
    captcha_id = json.loads(body).get("captchaId", "")
    code = redis_get(f"captcha:{captcha_id}")
    print("captcha code:", code)
    status, body = http("POST", f"{FRONTEND}/api/auth/login", {
        "username": env_value("ADMIN_USERNAME") or "admin",
        "password": env_value("ADMIN_PASSWORD"),
        "captchaId": captcha_id,
        "captchaCode": code,
    })
    print("login:", status, body[:160])
    payload = json.loads(body)
    return (payload.get("data") or {}).get("accessToken", "")


def main():
    token = login()
    if not token:
        print("NO TOKEN")
        return 2
    print("baseline:", http("GET", f"{FRONTEND}/api/v1/tasks?page=1&size=20",
                            headers={"Authorization": f"Bearer {token}"})[0])
    print("task rows before:", mysql("SELECT COUNT(*) FROM aias.task;"))
    renamed = False
    try:
        mysql("RENAME TABLE aias.task TO aias.task_p9probe;")
        renamed = True
        print("renamed ok")
        status, body = http("GET", f"{FRONTEND}/api/v1/tasks?page=1&size=20",
                            headers={"Authorization": f"Bearer {token}"})
        print("FAULT status:", status)
        print("FAULT body:", body[:400])
    finally:
        if renamed:
            mysql("RENAME TABLE aias.task_p9probe TO aias.task;")
            print("restored")
    print("tables like task:", mysql("SHOW TABLES FROM aias LIKE 'task';").split("\n")[-1])
    print("task rows after:", mysql("SELECT COUNT(*) FROM aias.task;"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
