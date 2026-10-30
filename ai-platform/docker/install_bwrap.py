"""安装 bubblewrap（P4-1，ADR-007）。

Docker Hub 直连不可用（实测 registry-1.docker.io 超时），但 deb.debian.org 可达。
这里不用 ``apt-get update``（要下 9MB+ 的 Packages，慢且易超时），而是直接取**固定版本**的
deb，校验 sha256 后 ``dpkg -i``：可复现、可审计、离线友好。

升级 bubblewrap 时必须同时改 URL 与 SHA256，并在 P4 审计日志里记一条。
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import urllib.request

BWRAP_DEB_URL = (
    "https://deb.debian.org/debian/pool/main/b/bubblewrap/bubblewrap_0.13.1-1_amd64.deb"
)
BWRAP_DEB_SHA256 = "e02257507a93bbf4efc682873378967de1692e8794c09a04be801f4001d9cb58"
DEST = "/tmp/bubblewrap.deb"


def main() -> int:
    if os.geteuid() != 0:
        print("install_bwrap: must run as root", file=sys.stderr)
        return 2
    print(f"bubblewrap: fetching {BWRAP_DEB_URL}")
    with urllib.request.urlopen(BWRAP_DEB_URL, timeout=180) as resp:
        data = resp.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != BWRAP_DEB_SHA256:
        print(
            f"install_bwrap: sha256 mismatch\n  expected {BWRAP_DEB_SHA256}\n  got      {digest}",
            file=sys.stderr,
        )
        return 3
    with open(DEST, "wb") as fh:
        fh.write(data)
    subprocess.check_call(["dpkg", "-i", DEST])
    version = subprocess.check_output(["bwrap", "--version"], text=True).strip()
    print(f"bubblewrap installed: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
