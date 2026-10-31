"""P5 Binary 真实本地文件 lab：实际 ELF（/bin/ls）+ file_type/hash/strings/elf_info。"""
from __future__ import annotations

import shutil
import tempfile
import os

from app.bench.runner import BenchmarkCase, run_suite


async def run_binary_real_lab():
    from app.agent.binary_tools import elf_info_tool, file_type, hash_file, strings_extract

    root = tempfile.mkdtemp(prefix="sx-bin-lab-")
    elf = os.path.join(root, "ls.elf")
    text = os.path.join(root, "note.txt")
    shutil.copy("/bin/ls", elf)
    with open(text, "w", encoding="utf-8") as fh:
        fh.write("hello binary lab\n")

    def case(id_, desc, fn, check):
        async def _run(fn=fn):
            return {"value": await fn()}

        def _score(result, check=check):
            return 1.0 if check(result["value"]) else 0.0

        return BenchmarkCase(id_, desc, _run, _score)

    cases = [
        case("binr-01", "ELF 类型", lambda: file_type({"path": elf}),
             lambda v: v.get("type") in ("elf", "dyn", "exec")),
        case("binr-02", "SHA256 长度", lambda: hash_file({"path": elf, "algorithm": "sha256"}),
             lambda v: len(v.get("hex", "")) == 64),
        case("binr-03", "strings 含 GLIBC", lambda: strings_extract({"path": elf, "minLength": 4}),
             lambda v: any("GLIBC" in s for s in (v.get("strings") or []))),
        case("binr-04", "ELF 头", lambda: elf_info_tool({"path": elf}),
             lambda v: str(v.get("class")) in ("64", "32") and
                       v.get("type") in ("dyn", "exec", "ET_DYN", "ET_EXEC")),
        case("binr-05", "文本类型", lambda: file_type({"path": text}),
             lambda v: v.get("type") in ("text", "ascii", "unknown")),
    ]
    try:
        return await run_suite("P5-Binary-Real", cases, timeout_s=15)
    finally:
        for path in (elf, text):
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.rmdir(root)
        except OSError:
            pass
