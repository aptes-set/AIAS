"""P5 Endpoint 真实本地文件 lab：实际落盘文件 + endpoint_file_scan 只读扫描。"""
from __future__ import annotations

import os
import tempfile

from app.bench.runner import BenchmarkCase, run_suite

SAMPLES = {
    "cron": "@reboot /tmp/backdoor\n",
    "systemd": "/etc/systemd/system/backdoor.service\n",
    "authorized_keys": "ssh-rsa AAAA test@host\n",
    "rc_local": "/etc/rc.local\n/tmp/x\n",
    "clean": "hello world\n",
}


def endpoint_cases(paths: dict[str, str]):
    def case(id_, name, rule):
        async def _run(path=paths[name]):
            from app.agent.ad_endpoint_tools import endpoint_file_scan

            return {"value": await endpoint_file_scan({"paths": [path]})}

        def _score(result, rule=rule):
            files = result["value"].get("files") or []
            return 1.0 if files and any(f["rule"] == rule for f in files[0].get("findings", [])) else 0.0

        return BenchmarkCase(id_, name, _run, _score)

    async def clean_run():
        from app.agent.ad_endpoint_tools import endpoint_file_scan

        return {"value": await endpoint_file_scan({"paths": [paths["clean"]]})}

    return [
        case("epr-01", "cron", "persistence.cron"),
        case("epr-02", "systemd", "persistence.systemd"),
        case("epr-03", "authorized_keys", "persistence.authorized_keys"),
        case("epr-04", "rc_local", "persistence.rc_local"),
        BenchmarkCase("epr-05", "clean", clean_run,
                      lambda result: 1.0 if (result["value"].get("files") or [{}])[0].get("count") == 0 else 0.0),
    ]


async def run_endpoint_real_lab():
    root = tempfile.mkdtemp(prefix="sx-endpoint-lab-")
    paths = {}
    for name, content in SAMPLES.items():
        path = os.path.join(root, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        paths[name] = path
    try:
        return await run_suite("P5-Endpoint-Real", endpoint_cases(paths), timeout_s=15)
    finally:
        for path in paths.values():
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.rmdir(root)
        except OSError:
            pass
