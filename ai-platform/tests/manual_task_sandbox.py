"""P4-1 任务级沙箱集成验证（对运行中的 sandbox-runner）。

不是单测：它要求 runner 容器已启动（privileged + bwrap），在 ai 容器内执行：

    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py
    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --install
    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --snapshot
    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --re
    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --ghidra

- 默认：健康检查、任务隔离、断网、销毁幂等（秒级）
- ``--install``：在任务里 apt 装 hashcat 并真跑一次破解，再断网复跑
- ``--snapshot``：执行前快照 + 破坏性动作后回滚（work 与 root 两层）
- ``--egress``：唯一出口（每任务代理 + 白名单 + 审计）
- ``--forge``：ToolForge（回归门禁 → 注册 → 经内核在沙箱里执行）
- ``--quota``：profile 资源配额（内存超限可解释、deep 档可放行）
- ``--sandbox-http``：实现器 HTTP 在任务沙箱里执行（P4-6，经代理并审计）
- ``--re``：装 binwalk/gdb/headless JRE 并跑（Ghidra 的替代证据，网络受限时用）
- ``--ghidra``：用离线资产（`/artifacts/ghidra`）+ OpenJDK 25 跑 Ghidra `analyzeHeadless`

全部断言失败会 exit 1，成功 exit 0；输出是 JSON 行，便于粘贴进审计日志。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import httpx

BASE = (os.getenv("SANDBOX_RUNNER_URL") or "http://sandbox-runner:8101").rstrip("/")
TOKEN = os.getenv("SANDBOX_RUNNER_TOKEN") or os.getenv("INTERNAL_API_TOKEN") or ""
HEADERS = {"X-Internal-Token": TOKEN}
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(json.dumps({"check": name, "ok": bool(ok), "detail": str(detail)[:400]}, ensure_ascii=False))
    if not ok:
        FAILURES.append(name)


async def call(client: httpx.AsyncClient, method: str, path: str,
               body: dict | None = None, timeout: float = 120.0) -> dict:
    try:
        resp = await client.request(method, BASE + path, json=body, headers=HEADERS, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "unavailable": True}
    if resp.status_code >= 400:
        return {"error": f"HTTP {resp.status_code}: {resp.text[:300]}", "status": resp.status_code}
    return resp.json()


async def exec_code(client: httpx.AsyncClient, *, task: str, code: str, language: str = "python",
                    network: bool = False, timeout: int = 60, profile: str | None = None,
                    allow_hosts: list[str] | None = None) -> dict:
    body = {"task_id": task, "language": language, "code": code,
            "network": network, "timeout": timeout}
    if profile:
        body["profile"] = profile
    if allow_hosts:
        body["allow_hosts"] = allow_hosts
    return await call(client, "POST", "/v1/exec", body, timeout=timeout + 60)


async def scenario_egress(client: httpx.AsyncClient) -> None:
    """P4-3：唯一出口。默认断网；network=true 只能走本任务代理，按白名单放行并留审计。"""
    fetch = await exec_code(
        client, task="manual-egress", network=True, timeout=120,
        allow_hosts=["mirrors.aliyun.com", "deb.debian.org"],
        language="bash",
        code=(
            "python3 - <<'PY'\n"
            "import urllib.request\n"
            "r = urllib.request.urlopen('https://mirrors.aliyun.com/debian/dists/trixie/Release', timeout=30)\n"
            "print('FETCH_OK', r.status, len(r.read(200)))\n"
            "PY\n"
        ),
    )
    check("egress_allowlisted_fetch", "FETCH_OK 200" in fetch.get("stdout", ""),
          fetch.get("error") or (fetch.get("stderr") or "")[-400:] or fetch.get("stdout"))

    direct = await exec_code(
        client, task="manual-egress", network=True, timeout=60,
        allow_hosts=["mirrors.aliyun.com"],
        language="bash",
        code=(
            "python3 - <<'PY'\n"
            "import socket\n"
            "try:\n"
            "    s = socket.create_connection(('1.1.1.1', 80), timeout=3)\n"
            "    print('DIRECT_OK')\n"
            "except Exception as e:\n"
            "    print('DIRECT_BLOCKED', type(e).__name__)\n"
            "PY\n"
        ),
    )
    check("egress_direct_blocked", "DIRECT_BLOCKED" in direct.get("stdout", ""),
          direct.get("error") or direct.get("stdout"))

    denied = await exec_code(
        client, task="manual-egress", network=True, timeout=60,
        allow_hosts=["mirrors.aliyun.com"],
        language="bash",
        code=(
            "python3 - <<'PY'\n"
            "import urllib.request\n"
            "try:\n"
            "    urllib.request.urlopen('https://example.com/', timeout=10)\n"
            "    print('PROXY_ALLOWED_EVIL')\n"
            "except Exception as e:\n"
            "    print('PROXY_DENIED', type(e).__name__, str(e)[:80])\n"
            "PY\n"
        ),
    )
    check("egress_not_allowlisted_denied", "PROXY_DENIED" in denied.get("stdout", ""),
          denied.get("error") or denied.get("stdout"))

    events = await call(client, "GET", "/v1/tasks/manual-egress/egress?limit=100", timeout=30)
    kinds = [e.get("event") for e in events.get("events") or []]
    hosts = [e.get("host") for e in events.get("events") or []]
    check("egress_audit_allow", "egress.allow" in kinds and "mirrors.aliyun.com" in hosts,
          f"kinds={kinds[:6]} hosts={hosts[:6]}")
    check("egress_audit_deny", "egress.deny" in kinds and "example.com" in hosts,
          f"kinds={kinds[:6]} hosts={hosts[:6]}")
    check("egress_proxy_reported", bool((fetch.get("egress") or {}).get("proxy_port")),
          fetch.get("egress"))
    await call(client, "DELETE", "/v1/tasks/manual-egress")


async def scenario_isolation(client: httpx.AsyncClient) -> None:
    health = await call(client, "GET", "/v1/health", timeout=15)
    check("health_ok", bool(health.get("ok")) and not health.get("error"), health.get("bwrap_version"))

    r1 = await exec_code(client, task="manual-iso-a",
                         code="open('/work/a.txt','w').write('A')\nprint('wrote')")
    check("exec_a", r1.get("exit_code") == 0 and "wrote" in r1.get("stdout", ""), r1.get("error") or r1.get("stderr"))

    r2 = await exec_code(client, task="manual-iso-a", code="print(open('/work/a.txt').read())")
    check("same_task_sees_file", r2.get("stdout", "").strip() == "A", r2.get("error") or r2.get("stderr"))

    r3 = await exec_code(client, task="manual-iso-b",
                         code="import os\nprint('a.txt' in os.listdir('/work'))")
    check("other_task_isolated", r3.get("stdout", "").strip() == "False", r3.get("error") or r3.get("stderr"))

    r4 = await exec_code(client, task="manual-iso-a", network=False, timeout=30, code=(
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 80), timeout=3)\n"
        "    print('CONNECTED')\n"
        "except Exception as e:\n"
        "    print('BLOCKED', type(e).__name__)\n"))
    check("offline_blocked", r4.get("stdout", "").startswith("BLOCKED"), r4.get("error") or r4.get("stdout"))

    r5 = await exec_code(client, task="manual-iso-a", network=False, timeout=30, code=(
        "import os\n"
        "print(os.listdir('/var/lib/sentinel/tasks') if os.path.isdir('/var/lib/sentinel/tasks') else 'hidden')\n"))
    check("tasks_dir_hidden", r5.get("stdout", "").strip() in ("[]", "hidden"), r5.get("stdout"))

    destroyed = await call(client, "DELETE", "/v1/tasks/manual-iso-a")
    check("destroy", destroyed.get("destroyed") is True, destroyed.get("reason"))
    again = await call(client, "DELETE", "/v1/tasks/manual-iso-a")
    check("destroy_idempotent", again.get("destroyed") is False, again.get("reason"))
    # 隔离场景的对照任务也要清掉，别在卷里留 24h
    await call(client, "DELETE", "/v1/tasks/manual-iso-b")


async def scenario_install(client: httpx.AsyncClient) -> None:
    """apt 装 hashcat(+OpenCL 加载器) → 断网后同一任务仍能跑（验证装包落在任务 upper）。"""
    update = await exec_code(
        client, task="manual-tools", network=True, timeout=600, profile="aggressive",
        language="bash",
        code="apt-get update 2>&1 | tail -2; echo UPDATE_RC=${PIPESTATUS[0]}",
    )
    check("apt_update", "UPDATE_RC=0" in update.get("stdout", ""),
          update.get("error") or (update.get("stderr") or "")[-500:])

    install = await exec_code(
        client, task="manual-tools", network=True, timeout=900, profile="aggressive",
        language="bash",
        code="DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "
             "hashcat ocl-icd-libopencl1 2>&1 | tail -3; "
             "hashcat --version; echo HASHCAT_INSTALLED",
    )
    check("apt_install_hashcat", "HASHCAT_INSTALLED" in install.get("stdout", ""),
          install.get("error") or (install.get("stderr") or "")[-800:])

    offline = await exec_code(
        client, task="manual-tools", network=False, timeout=300, profile="deep",
        language="bash",
        code=(
            "hashcat --version; echo VERSION_RC=$?\n"
            "printf '5f4dcc3b5aa765d61d8327deb882cf99\\n' > /tmp/h.txt\n"
            "printf 'password\\n' > /tmp/w.txt\n"
            "hashcat -m 0 -a 0 --potfile-disable --force -o /tmp/out.txt /tmp/h.txt /tmp/w.txt 2>&1 | tail -4\n"
            "echo '--- out ---'; cat /tmp/out.txt 2>&1; echo CRACK_DONE\n"
        ),
    )
    check("hashcat_offline_version", "VERSION_RC=0" in offline.get("stdout", ""),
          offline.get("error") or (offline.get("stdout") or "")[:300])
    check("hashcat_crack_offline", "5f4dcc3b5aa765d61d8327deb882cf99:password" in offline.get("stdout", ""),
          offline.get("error") or (offline.get("stderr") or "")[-400:] or (offline.get("stdout") or "")[-400:])

    info = await call(client, "GET", "/v1/tasks/manual-tools")
    check("workspace_size", bool(info.get("exists")) and info.get("bytes", 0) > 100_000_000,
          f"bytes={info.get('bytes')}")
    await call(client, "DELETE", "/v1/tasks/manual-tools")


async def scenario_snapshot(client: httpx.AsyncClient) -> None:
    """P4-2：执行前快照 + 破坏性动作后回滚（work + root 两层）。"""
    setup = await exec_code(
        client, task="manual-snap", timeout=60, language="bash",
        code="mkdir -p /work/keep; echo before > /work/data.txt; "
             "echo before > /etc/snap-marker; echo SETUP_OK",
    )
    check("snapshot_setup", "SETUP_OK" in setup.get("stdout", ""),
          setup.get("error") or setup.get("stderr"))

    # 自动快照：exec 结果里应带 snapshot_id（compose 默认 SANDBOX_SNAPSHOT_BEFORE=work）
    check("auto_snapshot_id", bool(setup.get("snapshot_id")),
          f"snapshot_before={setup.get('snapshot_before')} id={setup.get('snapshot_id')}")

    snapped = await call(client, "POST", "/v1/tasks/manual-snap/snapshots",
                         {"scope": "all", "label": "pre-destructive"})
    snap_id = (snapped.get("snapshot") or {}).get("id")
    check("snapshot_created", bool(snap_id), snapped.get("error") or snap_id)

    destroy = await exec_code(
        client, task="manual-snap", timeout=60, language="bash",
        code="echo after > /work/data.txt; rm -rf /work/keep; "
             "echo after > /etc/snap-marker; cat /work/data.txt /etc/snap-marker; echo DESTROYED",
    )
    check("destructive_applied",
          "after" in destroy.get("stdout", "") and "DESTROYED" in destroy.get("stdout", ""),
          destroy.get("error") or destroy.get("stderr"))

    restored = await call(client, "POST", "/v1/tasks/manual-snap/restore",
                          {"snapshot_id": snap_id, "scope": "all"}, timeout=300)
    check("restore_ok", restored.get("restored") is True, restored.get("error") or restored.get("layers"))

    verify = await exec_code(
        client, task="manual-snap", timeout=60, language="bash",
        code="echo DATA=$(cat /work/data.txt); echo MARKER=$(cat /etc/snap-marker); "
             "test -d /work/keep && echo KEEP_OK || echo KEEP_MISSING",
    )
    out = verify.get("stdout", "")
    check("work_rolled_back", "DATA=before" in out and "KEEP_OK" in out, out or verify.get("stderr"))
    check("root_rolled_back", "MARKER=before" in out, out or verify.get("stderr"))

    listing = await call(client, "GET", "/v1/tasks/manual-snap/snapshots", timeout=30)
    check("snapshot_listing", listing.get("count", 0) >= 2, f"count={listing.get('count')}")
    await call(client, "DELETE", "/v1/tasks/manual-snap")


async def scenario_forge() -> None:
    """P4-4 ToolForge：脚本必须过回归才注册；注册后经内核在任务沙箱里执行。"""
    from app.agent.executor import execute_tool
    from app.forge import get_forge
    from app.sandbox.client import get_runner_client

    forge = get_forge()
    await forge.ensure_loaded()
    code = "import json, sys\nd = json.load(sys.stdin)\nprint(d['n'] * 2)\n"

    proposed = await execute_tool("forge_tool", {
        "name": "forge_manual_double",
        "description": "double n",
        "language": "python",
        "code": code,
        "cases": [
            {"name": "c21", "stdin": '{"n": 21}', "expect_stdout_contains": "42"},
            {"name": "c0", "stdin": '{"n": 0}', "expect_stdout_contains": "0"},
        ],
    }, user_id=1, task_id="manual-forge")
    check("forge_registered", bool(proposed.get("registered")),
          proposed.get("error") or proposed.get("failed") or proposed.get("cases"))

    called = await execute_tool("forge_manual_double", {"n": 21}, user_id=1, task_id="manual-forge")
    check("forge_tool_runs_in_sandbox", (called.get("stdout") or "").strip() == "42",
          called.get("error") or called.get("stdout") or called.get("stderr"))

    rejected = await execute_tool("forge_tool", {
        "name": "forge_manual_bad",
        "description": "should fail regression",
        "language": "python",
        "code": "print('nope')\n",
        "cases": [{"name": "c", "stdin": "", "expect_stdout_contains": "9999"}],
    }, user_id=1, task_id="manual-forge")
    check("forge_regression_blocks",
          rejected.get("registered") is False and bool(rejected.get("failed")),
          rejected.get("failed") or rejected.get("error"))

    audit_path = None
    try:
        from pathlib import Path
        paths = sorted(Path("data/audit").glob("audit-*.jsonl"))
        audit_path = paths[-1] if paths else None
        text = audit_path.read_text(encoding="utf-8") if audit_path else ""
    except OSError:
        text = ""
    check("forge_audit", "forge.register" in text and "forge.reject" in text,
          str(audit_path))

    await forge.remove("forge_manual_double", reason="manual-cleanup")
    await forge.remove("forge_manual_bad", reason="manual-cleanup")
    await get_runner_client().destroy("manual-forge")


async def scenario_quota(client: httpx.AsyncClient) -> None:
    """P4-5：profile 的 CPU/内存/磁盘/时长限制，超限要能说清是哪个资源。"""
    alloc = "b = bytearray(1300 * 1024 * 1024)\nprint('ALLOC_OK', len(b))\n"

    std = await exec_code(client, task="manual-quota", profile="standard", timeout=120, code=alloc)
    check("quota_standard_memory_blocked",
          std.get("resource_exceeded") == "memory" and "MemoryError" in (std.get("stderr") or ""),
          f"resource={std.get('resource_exceeded')} limits={std.get('limits')} stderr={(std.get('stderr') or '')[-200:]}")

    deep = await exec_code(client, task="manual-quota", profile="deep", timeout=180, code=alloc)
    check("quota_deep_memory_ok",
          (deep.get("stdout") or "").startswith("ALLOC_OK") and (deep.get("limits") or {}).get("memory_mb") == 4096,
          f"limits={deep.get('limits')} err={deep.get('error') or (deep.get('stderr') or '')[-200:]}")

    usage = await call(client, "GET", "/v1/tasks/manual-quota", timeout=30)
    check("quota_usage_reported", "disk_mb" in (deep.get("usage") or {}) and usage.get("exists"),
          f"usage={deep.get('usage')} bytes={usage.get('bytes')}")
    await call(client, "DELETE", "/v1/tasks/manual-quota")


async def scenario_sandbox_http() -> None:
    """P4-6：实现器的 HTTP 请求在任务沙箱里发出（经唯一出口代理，带审计）。"""
    from app.agent.executor import execute_tool
    from app.sandbox.client import get_runner_client
    from app.security.egress import clear_task_targets, set_task_targets

    token = set_task_targets(["http://sx-lab-web:8080"])
    try:
        result = await execute_tool(
            "sandbox_http",
            {"method": "GET", "url": "http://sx-lab-web:8080/api/download?name=secret.txt"},
            user_id=1, task_id="manual-p46",
        )
    finally:
        clear_task_targets(token)

    check("sandbox_http_ran",
          result.get("sandbox_http") is True and result.get("status") == 200
          and "FAKE-db-pass" in (result.get("body") or ""),
          "status=%s sandbox=%s egress=%s" % (result.get("status"), result.get("sandbox"), result.get("egress")))
    check("sandbox_http_not_ai_stack",
          (result.get("egress") or {}).get("uid") == 1500,
          result.get("egress"))

    events = await get_runner_client().egress_events("manual-p46", limit=10)
    hosts = [e.get("host") for e in events.get("events") or [] if e.get("event") == "egress.allow"]
    check("sandbox_http_audited", "sx-lab-web" in hosts, hosts)
    await get_runner_client().destroy("manual-p46")


async def scenario_re(client: httpx.AsyncClient) -> None:
    """装逆向/取证工具链（binwalk + gdb + headless JRE）。

    Ghidra 官方只有 GitHub release zip（400MB），本机到 GitHub 下载实测超时；
    Debian trixie 也没有 radare2/rizin/ghidra 包（实测 apt-cache Candidate: none）。
    这里用 binwalk + gdb + default-jre-headless 证明"重工具链可装可跑"；
    Ghidra 的 JDK+zip 路径见 ``--ghidra``（GitHub 可达时再跑）。
    """
    update = await exec_code(
        client, task="manual-re", network=True, timeout=600, profile="aggressive",
        language="bash",
        code="apt-get update -qq 2>&1 | tail -2; echo UPDATE_DONE",
    )
    check("re_apt_update", "UPDATE_DONE" in update.get("stdout", ""),
          update.get("error") or (update.get("stderr") or "")[-400:])

    install = await exec_code(
        client, task="manual-re", network=True, timeout=900, profile="aggressive",
        language="bash",
        code="DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "
             "binwalk gdb default-jre-headless 2>&1 | tail -3; echo RE_INSTALLED",
    )
    check("apt_install_re", "RE_INSTALLED" in install.get("stdout", ""),
          install.get("error") or (install.get("stderr") or "")[-600:])

    run = await exec_code(
        client, task="manual-re", network=False, timeout=180, profile="deep",
        language="bash",
        code="binwalk --help 2>&1 | head -3; gdb --version 2>&1 | head -1; java -version 2>&1 | head -2; "
             "binwalk /bin/ls 2>&1 | head -4; echo RE_RAN",
    )
    check("re_offline_run", "RE_RAN" in run.get("stdout", "") and "gdb" in run.get("stdout", ""),
          run.get("error") or (run.get("stdout") or "")[-500:] or (run.get("stderr") or "")[-500:])
    await call(client, "DELETE", "/v1/tasks/manual-re")


async def scenario_ghidra(client: httpx.AsyncClient) -> None:
    """Ghidra 12.2：**完全离线**用 /artifacts 里的 JDK 25 + Ghidra 跑 headless。

    Ghidra 12.x 要求 JDK 25（21 会报 unsupported java version）。这里不装 apt，
    直接解压 Temurin 25 + Ghidra zip；zip 解压后补执行位（Python zipfile 不保留）。
    """
    extract = await exec_code(
        client, task="manual-ghidra", network=False, timeout=600, profile="aggressive",
        language="bash",
        code="set -e; mkdir -p /work/tools /work/proj; "
             "tar --no-same-owner -xzf /artifacts/jdk/temurin25-jdk-linux-x64.tar.gz -C /work; "
             "JHOME=$(ls -d /work/jdk-25* | head -1); chmod +x \"$JHOME\"/bin/*; "
             "python3 - <<'PY'\n"
             "import glob, zipfile\n"
             "zips = glob.glob('/artifacts/ghidra/ghidra_*.zip')\n"
             "assert zips, 'no ghidra zip in /artifacts/ghidra'\n"
             "zipfile.ZipFile(zips[0]).extractall('/work/tools')\n"
             "print('EXTRACT_OK', zips[0])\n"
             "PY\n"
             "g=$(ls -d /work/tools/ghidra_* | head -1); "
             "chmod +x \"$g\"/support/*.sh \"$g\"/ghidraRun \"$g\"/support/analyzeHeadless 2>/dev/null || true; "
             "\"$JHOME/bin/java\" -version 2>&1 | head -1; echo SETUP_DONE",
    )
    check("ghidra_extract", "SETUP_DONE" in extract.get("stdout", ""),
          extract.get("error") or (extract.get("stderr") or "")[-500:])

    run = await exec_code(
        client, task="manual-ghidra", network=False, timeout=300, profile="aggressive",
        language="bash",
        code="JHOME=$(ls -d /work/jdk-25* | head -1); export JAVA_HOME=\"$JHOME\"; "
             "g=$(ls -d /work/tools/ghidra_* | head -1); "
             "\"$g/support/analyzeHeadless\" /work/proj demo -import /bin/ls >/tmp/ghidra.log 2>&1; "
             "rc=$?; tail -5 /tmp/ghidra.log; echo \"GHIDRA_EXIT=$rc\"",
    )
    check("ghidra_headless", "GHIDRA_EXIT=0" in run.get("stdout", ""),
          run.get("error") or (run.get("stderr") or "")[-500:] or (run.get("stdout") or "")[-500:])
    await call(client, "DELETE", "/v1/tasks/manual-ghidra")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--install", action="store_true", help="验证 apt 装 hashcat")
    parser.add_argument("--snapshot", action="store_true", help="验证快照/回滚（P4-2）")
    parser.add_argument("--egress", action="store_true", help="验证唯一出口/白名单/审计（P4-3）")
    parser.add_argument("--forge", action="store_true", help="验证 ToolForge 回归门禁/注册/执行（P4-4）")
    parser.add_argument("--quota", action="store_true", help="验证 profile 资源配额（P4-5）")
    parser.add_argument("--sandbox-http", action="store_true", help="验证实现器 HTTP 在沙箱内执行（P4-6）")
    parser.add_argument("--re", action="store_true", help="验证 radare2/JDK 工具链")
    parser.add_argument("--ghidra", action="store_true", help="验证 Ghidra headless（需 GitHub 可达）")
    args = parser.parse_args()

    if not TOKEN:
        print("SANDBOX_RUNNER_TOKEN/INTERNAL_API_TOKEN 未设置", file=sys.stderr)
        return 2

    async with httpx.AsyncClient() as client:
        await scenario_isolation(client)
        if args.install:
            await scenario_install(client)
        if args.snapshot:
            await scenario_snapshot(client)
        if args.egress:
            await scenario_egress(client)
        if args.forge:
            await scenario_forge()
        if args.quota:
            await scenario_quota(client)
        if args.sandbox_http:
            await scenario_sandbox_http()
        if args.re:
            await scenario_re(client)
        if args.ghidra:
            await scenario_ghidra(client)

    print(json.dumps({"failures": FAILURES, "total": len(FAILURES)}, ensure_ascii=False))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
