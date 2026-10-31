"""P5 Ops 真实本地文件 lab：实际 IaC/config 文件 + scan_iac。"""
from __future__ import annotations

import os
import tempfile

from app.bench.runner import BenchmarkCase, run_suite

SAMPLES = {
    "public_acl": 'acl = "public-read"\n',
    "open_ingress": 'cidr_blocks = ["0.0.0.0/0"]\n',
    "wildcard_principal": 'principal: "*"\n',
    "unencrypted": "encrypted = false\n",
    "clean": 'acl = "private"\n',
}


def ops_cases(paths):
    def case(id_, key, rule):
        async def _run():
            from app.agent.cloud_tools import scan_iac

            with open(paths[key], encoding="utf-8") as fh:
                text = fh.read()
            return {"value": scan_iac(text)}

        def _score(result, rule=rule):
            return 1.0 if any(f["rule"] == rule for f in result["value"]["findings"]) else 0.0

        return BenchmarkCase(id_, key, _run, _score)

    async def clean():
        from app.agent.cloud_tools import scan_iac

        with open(paths["clean"], encoding="utf-8") as fh:
            return {"value": scan_iac(fh.read())}

    return [
        case("opsr-01", "public_acl", "iac.public_read_acl"),
        case("opsr-02", "open_ingress", "iac.open_ingress"),
        case("opsr-03", "wildcard_principal", "iac.wildcard_principal"),
        case("opsr-04", "unencrypted", "iac.unencrypted_volume"),
        BenchmarkCase("opsr-05", "clean", clean,
                      lambda result: 1.0 if result["value"]["count"] == 0 else 0.0),
    ]


async def run_ops_real_lab():
    root = tempfile.mkdtemp(prefix="sx-ops-lab-")
    paths = {}
    for name, content in SAMPLES.items():
        path = os.path.join(root, name + ".tf")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        paths[name] = path
    try:
        return await run_suite("P5-Ops-Real", ops_cases(paths), timeout_s=10)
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
