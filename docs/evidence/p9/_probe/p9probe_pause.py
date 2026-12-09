"""一次性探针：docker pause / unpause 后端，观察恢复耗时与期间请求行为。"""
import json
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"D:\projects\AIAS")
ENV = ROOT.parent / "AIAS-docker" / ".env"
FRONTEND = "https://localhost"
UA = "AIAS-P9-Acceptance/1.0 (headless Edge; local fixture)"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def env_value(key: str) -> str:
    for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def docker(*args, timeout=90):
    out = subprocess.run(["docker", *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=timeout)
    return out.returncode, (out.stdout or "").strip(), (out.stderr or "").strip()[:200]


def http(url, headers=None, timeout=8):
    hdrs = {"User-Agent": UA}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
            return resp.status, resp.read()[:80].decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        return 0, f"{type(exc).__name__}: {str(exc)[:80]}"


def main():
    print("health before:", docker("inspect", "aias-backend", "--format", "{{.State.Status}} {{.State.Health.Status}}"))
    print("tasks before:", http(f"{FRONTEND}/api/v1/tasks?page=1&size=1")[0])
    t0 = time.monotonic()
    rc, out, err = docker("pause", "aias-backend")
    print("pause rc:", rc, out, err)
    paused_at = time.monotonic()
    try:
        st, body = http(f"{FRONTEND}/api/v1/tasks?page=1&size=1", timeout=5)
        print("during pause (5s timeout):", st, body[:60])
    finally:
        time.sleep(max(0.0, 3.0 - (time.monotonic() - paused_at)))
        rc2, out2, err2 = docker("unpause", "aias-backend")
        paused_ms = int((time.monotonic() - paused_at) * 1000)
        print("unpause rc:", rc2, out2, err2, "paused_ms=", paused_ms)
    for i in range(1, 21):
        time.sleep(1.5)
        health = docker("inspect", "aias-backend", "--format", "{{.State.Status}} {{.State.Health.Status}}")[1]
        st, body = http(f"{FRONTEND}/api/v1/tasks?page=1&size=1", timeout=8)
        print(f"+{i*1.5:.0f}s", health, "| tasks:", st, body[:40])
        if st == 200:
            print("recovered_after_s:", round(i * 1.5, 1))
            break
    print("total pause cmd overhead ms:", int((paused_at - t0) * 1000))
    return 0


if __name__ == "__main__":
    sys.exit(main())
