"""复现 helper /captcha/grab 的 img-fetch 分支（第 681 行 b64 未定义）。

用法（先起 serve_png.py 与 helper）：
    python docs/evidence/audit-20261210/repro_grab.py http://host.docker.internal:18899/page.html 18800
输出：
    probe:  ok/session/tier
    grab :  HTTP <code> + body
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

HELPER = "http://127.0.0.1:18800"


def post(path: str, payload: dict) -> tuple[int, str]:
    req = urllib.request.Request(
        HELPER + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def main() -> int:
    page = sys.argv[1] if len(sys.argv) > 1 else "http://host.docker.internal:18899/page.html"
    task_id = "audit-grab"
    code, body = post("/probe", {"url": page, "task_id": task_id, "settle_ms": 1200})
    print("probe:", code, body[:300])
    if code >= 300:
        return 1
    session = json.loads(body).get("session_id") or ""
    code, body = post("/captcha/grab", {"session_id": session, "task_id": task_id,
                                        "selector": "#cap"})
    print("grab :", code, body[:400])
    return 0 if code == 200 else 2


if __name__ == "__main__":
    raise SystemExit(main())
