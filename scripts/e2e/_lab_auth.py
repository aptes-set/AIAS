"""First-login bootstrap for the lab acceptance scripts.

Why this exists (found 2026-12-10 in the L5 gates): the backend creates the admin
account with ``must_change_password=1``. On a *fresh* volume every write API then
answers ``403 {"code":40301,"message":"首次登录（或密码被重置），请先修改密码"}``.
That made MCP/PROTO/ROE/BYOK fail right after ``docker compose down -v`` — not a
capability gap, a bootstrap gap.

Contract:
* ``ensure_admin(client)`` logs in, and when it sees ``40301`` it calls
  ``PUT /api/user/password`` with a deterministic new password and logs in again.
* The working password is cached outside the repo (``$AIAS_E2E_STATE`` or
  ``/tmp/aias_admin_pw``) so the *next* script in the same stack reuses it instead
  of resetting again.
* Nothing here weakens an assertion: if the password cannot be changed, the
  caller sees the original error and its checks still fail.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
DEFAULT_PASSWORD = os.getenv("ADMIN_PASSWORD", "Sentinel@Test2026")
NEXT_PASSWORD = os.getenv("ADMIN_PASSWORD_ROTATED", "Sentinel@Test2026b")
MUST_CHANGE_CODE = 40301
STATE_PATH = pathlib.Path(os.getenv("AIAS_E2E_STATE", "/tmp/aias_admin_pw"))


def _redis_code(captcha_id: str) -> str:
    """Read the captcha plaintext from Redis (lab only; see LIMITS N-35).

    Two transports on purpose: inside the aias-ai container there is no docker
    CLI (and `redis` resolves by service name), while on the host the redis
    container has no published port. Try the direct client first, then fall back
    to `docker exec`.
    """
    if not captcha_id:
        return ""
    password = os.getenv("REDIS_PASSWORD", "local_redis_123")
    host = os.getenv("REDIS_HOST") or "redis"
    port = int(os.getenv("REDIS_PORT") or 6379)
    # 只在容器内直连（服务名 `redis` 只在 compose 网络里可解析）。宿主上 "redis"
    # 解析不出来，redis-py 的 connect 会卡很久（socket_timeout 管不住 DNS），
    # 所以宿主直接走 docker exec。
    in_container = pathlib.Path("/.dockerenv").exists() or bool(os.getenv("REDIS_HOST"))
    if in_container:
        try:
            import redis  # noqa: PLC0415

            for db in range(0, 4):
                client = redis.Redis(host=host, port=port, db=db, password=password or None,
                                     decode_responses=True, socket_timeout=3,
                                     socket_connect_timeout=3)
                try:
                    value = client.get(f"captcha:{captcha_id}")
                except Exception:  # noqa: BLE001
                    continue
                if value:
                    return str(value)
            return ""
        except Exception:  # noqa: BLE001
            pass
    last = ""
    for db in range(0, 4):
        try:
            proc = subprocess.run(
                ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", password,
                 "--no-auth-warning", "-n", str(db), "GET", f"captcha:{captcha_id}"],
                capture_output=True, text=True, timeout=30,
            )
        except FileNotFoundError:
            return ""
        value = (proc.stdout or "").strip()
        last = value
        if value and not value.startswith("ERR"):
            return value
    return "" if last.startswith("ERR") else last


def _post_login(client, password: str) -> dict:
    captcha_id = (client.get("/api/captcha").json() or {}).get("captchaId")
    return client.post(
        "/api/auth/login",
        json={
            "username": ADMIN_USERNAME,
            "password": password,
            "captchaId": captcha_id,
            "captchaCode": _redis_code(captcha_id),
        },
    ).json() or {}


def _read_state() -> str:
    try:
        return STATE_PATH.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001
        return ""


def _write_state(password: str) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(password, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _restore_default_password(client, token: str, current: str) -> str:
    """把管理员口令改回默认值（清 flag 之后）。

    为什么：`must_change_password` 只是要求"改一次"，改完就清了；但如果停在轮转后的口令上，
    其它脚本（几十个）里写死的 `Sentinel@Test2026` 全部会 20002 登录失败 —— 2026-12-10 实测
    P6-03 就是这么红的。所以登录成功后立刻把口令改回去，生态保持一致。
    """
    if current == DEFAULT_PASSWORD:
        return current
    try:
        client.put(
            "/api/user/password",
            headers={"Authorization": f"Bearer {token}"},
            json={"oldPassword": current, "newPassword": DEFAULT_PASSWORD},
        )
        body = _post_login(client, DEFAULT_PASSWORD)
        data = body.get("data") or {}
        if data.get("accessToken"):
            _write_state(DEFAULT_PASSWORD)
            return DEFAULT_PASSWORD
    except Exception:  # noqa: BLE001 - 恢复失败不影响本次调用
        pass
    return current


def login_with_bootstrap(client) -> tuple[str, str]:
    """Return ``(token, password_used)``; rotates the first-login password once.

    The flag is ``data.mustChangePassword = true`` on the login response (the
    business APIs then answer 40301). We rotate *before* touching any business
    endpoint, otherwise every write call fails with "请先修改密码".
    """
    # 密码可能已经被别的脚本轮转过一次（容器 /tmp 与宿主 /tmp 不共享），
    # 所以三个候选都试：缓存值 → 原始默认 → 轮转后的默认。
    seen: list[str] = []
    for candidate in (_read_state(), DEFAULT_PASSWORD, NEXT_PASSWORD):
        if candidate and candidate not in seen:
            seen.append(candidate)
    candidates = seen
    body: dict = {}
    for password in candidates:
        body = _post_login(client, password)
        data = body.get("data") or {}
        token = data.get("accessToken") or ""
        if token and not data.get("mustChangePassword"):
            _write_state(password)
            # 口令若停在轮转值上，改回默认，避免其它脚本 20002 登录失败
            password = _restore_default_password(client, token, password)
            if password == DEFAULT_PASSWORD:
                body = _post_login(client, DEFAULT_PASSWORD)
                token = ((body.get("data") or {}).get("accessToken")) or token
            return token, password
        if token and data.get("mustChangePassword"):
            # Correct password, but the account must rotate it before anything else.
            rotated = NEXT_PASSWORD if password != NEXT_PASSWORD else DEFAULT_PASSWORD
            client.put(
                "/api/user/password",
                headers={"Authorization": f"Bearer {token}"},
                json={"oldPassword": password, "newPassword": rotated},
            )
            body = _post_login(client, rotated)
            data = body.get("data") or {}
            token = data.get("accessToken") or ""
            if token and not data.get("mustChangePassword"):
                _write_state(rotated)
                password = _restore_default_password(client, token, rotated)
                if password == DEFAULT_PASSWORD:
                    body = _post_login(client, DEFAULT_PASSWORD)
                    token = ((body.get("data") or {}).get("accessToken")) or token
                return token, password
            continue
        # Wrong password (e.g. 20002) or any other failure: try the next candidate
        # instead of giving up — the other side (container/host) may have rotated it.
        continue
    return "", candidates[-1] if candidates else DEFAULT_PASSWORD


def describe_failure(body: dict) -> str:
    return json.dumps(
        {"code": body.get("code"), "message": (body.get("message") or "")[:120]},
        ensure_ascii=False,
    )

def login_any(client, username: str, password: str) -> str:
    """给"任意账号"的登录入口：admin 走 bootstrap，其它账号缺失则先自动注册。

    2026-12-10：verify_stack / verify_p5_report 这类脚本用 e2e_runner 登录，新库上没这个号
    -> 20001 用户名或密码错误；admin 则可能撞 must_change_password。两种都在这里兜住。
    返回 accessToken（失败返回空串，调用方仍按原样报错）。
    """
    if username == ADMIN_USERNAME:
        token, _password = login_with_bootstrap(client)
        return token
    body = _post_login_as(client, username, password)
    data = body.get("data") or {}
    if data.get("accessToken"):
        return str(data["accessToken"])
    if int(body.get("code") or 0) in (20001, 20002):
        # 账号不存在 / 密码不符：尝试注册（后端会做 BCrypt），再登录一次
        try:
            register_captcha = _captcha_id(client)
            client.post("/api/auth/register", json={
                "username": username, "password": password,
                "captchaId": register_captcha,
                "captchaCode": _redis_code(register_captcha),
            })
        except Exception:  # noqa: BLE001
            pass
        body = _post_login_as(client, username, password)
        data = body.get("data") or {}
    return str(data.get("accessToken") or "")


def _captcha_id(client) -> str:
    try:
        return str((client.get("/api/captcha").json() or {}).get("captchaId") or "")
    except Exception:  # noqa: BLE001
        return ""


def _post_login_as(client, username: str, password: str) -> dict:
    captcha_id = _captcha_id(client)
    return client.post("/api/auth/login", json={
        "username": username, "password": password,
        "captchaId": captcha_id, "captchaCode": _redis_code(captcha_id),
    }).json() or {}
