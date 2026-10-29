"""初始化 DVWA 并输出 sqlmap 可用的 Cookie。

用法（容器内）：
    docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/dvwa_setup.py
"""
from __future__ import annotations

import http.cookiejar
import re
import sys
import urllib.parse
import urllib.request

BASE = "http://cp2-dvwa"


def main() -> int:
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    setup_page = opener.open(BASE + "/setup.php", timeout=10).read().decode(
        "utf-8", errors="replace"
    )
    sm = re.search(r"name=['\"]user_token['\"]\s+value=['\"]([^'\"]+)['\"]", setup_page)
    setup_data = {"create_db": "Create / Reset Database"}
    if sm:
        setup_data["user_token"] = sm.group(1)
    opener.open(BASE + "/setup.php", data=urllib.parse.urlencode(setup_data).encode(), timeout=60).read()

    login_page = opener.open(BASE + "/login.php", timeout=10).read().decode(
        "utf-8", errors="replace"
    )
    m = re.search(r"name=['\"]user_token['\"]\s+value=['\"]([^'\"]+)['\"]", login_page)
    token = m.group(1) if m else ""

    data = urllib.parse.urlencode(
        {"username": "admin", "password": "password",
         "Login": "Login", "user_token": token}
    ).encode()
    login_body = opener.open(BASE + "/login.php", data=data, timeout=10).read().decode(
        "utf-8", errors="replace"
    )

    data = urllib.parse.urlencode({"security": "low", "seclev_submit": "Submit"}).encode()
    opener.open(BASE + "/security.php", data=data, timeout=10).read()

    resp = opener.open(BASE + "/vulnerabilities/sqli/?id=1&Submit=Submit", timeout=10)
    body = resp.read()
    text = body.decode("utf-8", errors="replace")
    cookie = "; ".join(f"{c.name}={c.value}" for c in cj)
    print(f"[INFO] login_page_len={len(login_body)} login_failed={'Login failed' in login_body}")
    print(f"[INFO] sqli_status={resp.status} sqli_ok={'Surname' in text}")
    print(f"[INFO] final_url={resp.url}")
    print(f"[INFO] title={re.findall(r'<title>(.*?)</title>', text)}")
    print(f"[INFO] has_login_form={'login.php' in text}")
    print(f"[INFO] snippet={text[:160]!r}")
    print(f"[COOKIE] {cookie}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
