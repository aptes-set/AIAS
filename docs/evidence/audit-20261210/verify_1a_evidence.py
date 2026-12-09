"""1A 验证：NEW-02（证据带 URL）+ NEW-03（验证码暂停语义化）。

调用真实 `http_request` 打 auth-lab 登录页（页面带图形验证码），检查：
  1) observation.data.url / status / body_preview 都有值（NEW-02）
  2) observation.error == captcha_required，且不是 ok=true（NEW-03）
  3) 原响应仍在（status=200、body_preview 非空），暂停不等于无证据
  4) runtime.service 的 pause 语义（pause.apply）把 ok 打成 False

运行：
    docker cp docs/evidence/audit-20261210/verify_1a_evidence.py aias-ai:/tmp/v.py
    docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/v.py
"""
from __future__ import annotations

import asyncio
import json
import sys

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (("  " + detail) if detail else ""))


async def main() -> int:
    from app.agent.executor import _dispatch_http_request
    from app.agent.observation import normalize
    from app.runtime import pause as pause_module
    from app.security.egress import task_targets

    url = "http://aias-backend:8080/auth-lab/login"
    with task_targets([url]):
        raw = await _dispatch_http_request({"url": url, "method": "GET", "timeout": 10},
                                          user_id=1, task_id="verify-1a")
    obs = normalize("http_request", raw)
    data = obs.get("data") or {}
    print("raw keys        :", sorted(raw.keys()))
    print("observation data:", json.dumps({k: data.get(k) for k in ("url", "status")}, ensure_ascii=False))
    print("body_preview len:", len(str(data.get("body_preview") or "")))
    print("pause present   :", bool(obs.get("pause")))

    check("NEW-02 observation.data.url 非空", bool(data.get("url")), str(data.get("url")))
    check("NEW-02 observation.data.status 非空", data.get("status") is not None, str(data.get("status")))
    check("NEW-02 body_preview 非空", bool(str(data.get("body_preview") or "")),
          f"{len(str(data.get('body_preview') or ''))} bytes")
    check("NEW-03 识别到验证码暂停", pause_module.pause_of(obs) is not None,
          json.dumps(obs.get("pause") or {}, ensure_ascii=False)[:160])

    paused = pause_module.apply(obs)
    check("NEW-03 apply 返回 True", paused is True)
    check("NEW-03 ok 不再是 True", obs.get("ok") is False, str(obs.get("ok")))
    check("NEW-03 error == captcha_required", obs.get("error") == "captcha_required", str(obs.get("error")))
    check("NEW-03 暂停仍保留响应", bool((obs.get("data") or {}).get("url")), "响应随暂停一起保留")
    print("summary         :", obs.get("summary"))

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} PASS")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
