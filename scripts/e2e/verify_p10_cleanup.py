#!/usr/bin/env python
"""P10 清债验收（2026-12-09 复审补口）：旧栈真的没了 + 归档真的不收集 + 扫描器不是恒绿。

为什么补这个：本轮把 `app/agents/**` 删了 57 个文件、处置了 54 个旧测试模块，
但 matrix 里 P10 一直是 `status=planned` + 一条 `kind=todo`——
等于"事情做了，验收口径没跟上"，按 acceptance/README 的判定规则 P10 不算收口。

三项：
  P10-01 L2  旧栈 import = 0（AST 扫描整个 app/，排除 app/agents 本体）+ 目录不存在
  P10-02 L2  收集范围正确：tests/archive/** 一个都不进 pytest 收集；归档模块数 >= 46
  P10-03 L3 负向：扫描器不是恒绿——植入真 import 必须 FAIL，只在注释里出现必须 OK

用法（宿主）：
  python scripts/e2e/verify_p10_cleanup.py
  python scripts/e2e/verify_p10_cleanup.py --only P10-03
退出码：0 = 全 PASS。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile
from datetime import datetime
import os
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = pathlib.Path(__file__).resolve().parents[2]
AI = ROOT / "ai-platform"
SCANNER = ROOT / "scripts" / "e2e" / "scan_legacy_imports.py"
EVIDENCE = ROOT / "docs" / "evidence" / "acceptance"
RESULTS: list[dict] = []
PASSED: set[str] = set()


def check(item: str, name: str, ok: bool, detail=None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def run(cmd: list[str], cwd: pathlib.Path | None = None, timeout: int = 300):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              cwd=str(cwd) if cwd else None,
                              encoding="utf-8", errors="replace")
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"{type(exc).__name__}: {exc}"


def p10_01() -> None:
    code, out = run([sys.executable, str(SCANNER), "--root", str(AI / "app"),
                     "--exclude", "agents"], cwd=ROOT)
    ok = code == 0 and "FAIL=0" in out
    check("P10-01", "ai-platform/app（不含 app/agents）无 app.agents import（AST）", ok,
          {"exit": code, "tail": out.strip().splitlines()[-2:]})
    exists = (AI / "app" / "agents").exists()
    py_count = len(list((AI / "app" / "agents").rglob("*.py"))) if exists else 0
    check("P10-01", "旧栈目录 app/agents 已删除（0 个 .py）", py_count == 0,
          {"dir_exists": exists, "py_files": py_count})


def p10_02() -> None:
    archive = AI / "tests" / "archive"
    archived = sorted(p.name for p in archive.glob("test_*.py")) if archive.is_dir() else []
    check("P10-02", "归档目录存在且模块数 >= 46", len(archived) >= 46, {"count": len(archived)})

    code, out = run(["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app", AIAS_AI_CONTAINER,
                     "python", "-m", "pytest", "--collect-only", "-q"], timeout=420)
    archive_hits = len(re.findall(r"^tests/archive/", out, re.M))
    collected = re.search(r"(\d+) tests? collected", out)
    check("P10-02", "pytest 收集不含 tests/archive/**（collect_ignore 生效）",
          code == 0 and archive_hits == 0,
          {"exit": code, "archive_hits": archive_hits,
           "collected": collected.group(1) if collected else "?"})


def p10_03() -> None:
    """负向：扫描器必须能红，也必须不误伤注释。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        # (a) 真 import → 必须 FAIL
        (root / "bad.py").write_text("from app.agents.orchestrator import Orchestrator\n",
                                     encoding="utf-8")
        code_bad, out_bad = run([sys.executable, str(SCANNER), "--root", str(root)])
        check("P10-03", "负向 植入真 import → 扫描器必须 FAIL（不是恒绿）",
              code_bad == 1 and "FAIL=1" in out_bad,
              {"exit": code_bad, "tail": out_bad.strip().splitlines()[-2:]})
        (root / "bad.py").unlink()
        # (b) 只在注释/字符串里出现 → 必须 OK（B10 的回归）
        (root / "note_only.py").write_text(
            '"""不 import app.agents.*"""\n# from app.agents.x import y\nNOTE = "never import app.agents"\n',
            encoding="utf-8")
        code_note, out_note = run([sys.executable, str(SCANNER), "--root", str(root)])
        check("P10-03", "负向 只有注释/字符串提到 app.agents → 扫描器必须 OK（不误伤）",
              code_note == 0 and "FAIL=0" in out_note,
              {"exit": code_note, "tail": out_note.strip().splitlines()[-2:]})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)
    wanted = {part.strip().upper() for part in args.only.split(",") if part.strip()}

    def want(name: str) -> bool:
        return not wanted or name in wanted

    if want("P10-01"):
        p10_01()
    if want("P10-02"):
        p10_02()
    if want("P10-03"):
        p10_03()

    passed = sum(1 for r in RESULTS if r["ok"])
    failed = sum(1 for r in RESULTS if not r["ok"])
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE / f"P10-{stamp}.json"
    path.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                                "checks": RESULTS,
                                "summary": {"pass": passed, "fail": failed}},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={passed} FAIL={failed}")
    print(f"FAIL={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
