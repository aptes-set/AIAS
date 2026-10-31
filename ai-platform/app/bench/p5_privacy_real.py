"""P5 Privacy 真实本地文件 lab：实际 PII/密钥文件 + privacy_file_scan。"""
from __future__ import annotations

import os
import tempfile

from app.bench.runner import BenchmarkCase, run_suite

TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghij"

SAMPLES = {
    "email": "contact a@corp.test\n",
    "aws": "AKIAABCDEFGHIJKLMNOP\n",
    "jwt": TOKEN + "\n",
    "phone": "phone 13800138000\n",
    "clean": "nothing sensitive\n",
}


def cases(paths):
    def case(id_, key, rule):
        async def _run():
            from app.agent.privacy_tools import privacy_file_scan

            return {"value": await privacy_file_scan({"paths": [paths[key]]})}

        def _score(result, rule=rule):
            files = result["value"].get("files") or []
            return 1.0 if files and any(f["rule"] == rule for f in files[0].get("findings", [])) else 0.0

        return BenchmarkCase(id_, key, _run, _score)

    async def clean():
        from app.agent.privacy_tools import privacy_file_scan

        return {"value": await privacy_file_scan({"paths": [paths["clean"]]})}

    return [
        case("prvr-01", "email", "pii.email"),
        case("prvr-02", "aws", "secret.aws_access_key"),
        case("prvr-03", "jwt", "secret.jwt"),
        case("prvr-04", "phone", "pii.phone_cn"),
        BenchmarkCase("prvr-05", "clean", clean,
                      lambda result: 1.0 if (result["value"]["files"] or [{}])[0].get("count") == 0 else 0.0),
    ]


async def run_privacy_real_lab():
    root = tempfile.mkdtemp(prefix="sx-privacy-lab-")
    paths = {}
    for name, content in SAMPLES.items():
        path = os.path.join(root, name + ".txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        paths[name] = path
    try:
        return await run_suite("P5-Privacy-Real", cases(paths), timeout_s=10)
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
