"""本地复跑 `.github/workflows/skills.yml` 的每一步（没有 GitHub runner 时的等价证据）。

**为什么需要它**：B17 的 workflow 只能证明"文件写对了"，证明不了"每一步真能跑通"。
GitHub Actions 的 runner 拿不到时，最接近的证据是：把 YAML 里每个 `run:` **原样**交给
bash 跑一遍，并在同一个工作目录语义下（`defaults.run.working-directory`）检查退出码。

**它不替代 CI**：`uses:` 步骤（checkout / setup-python / upload-artifact）无法本地复现，
脚本会明确标 `SKIPPED (uses:)` 而不是假装跑过——否则最坏的结果是"本地全绿、CI 第一步就红"。

用法::

    python scripts/ci_local_skills.py            # 跑全部 run 步骤
    python scripts/ci_local_skills.py --dry-run  # 只打印将要执行的命令

依赖：C:\\Program Files\\Git\\bin\\bash.exe（Git for Windows）或 PATH 里的 bash。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "skills.yml"


def _load_workflow() -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 依赖缺失时要给出人话
        raise SystemExit(
            "需要 PyYAML 才能解析 workflow（pip install pyyaml）：" + str(exc)
        ) from exc
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _bash() -> str:
    # 优先 Git Bash：它继承 Windows 的 PATH（`python`/`git` 都能直接用）。
    # `C:\Windows\system32\bash.exe` 是 WSL，环境是另一套，`python` 常常找不到——
    # 那会让本地复跑在第一步就 exit=127，看起来像 workflow 坏了，其实是壳选错了。
    candidates = [
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files (x86)\Git\bin\bash.exe",
        shutil.which("bash"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise SystemExit("找不到 bash：本脚本用来复跑 workflow 里的 bash 步骤")


def _jobs(workflow: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return list((workflow.get("jobs") or {}).items())


def _steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return list(job.get("steps") or [])


def _workdir(job: dict[str, Any], step: dict[str, Any]) -> Path:
    """`defaults.run.working-directory` 的语义：step 自己没写就继承 job 默认。"""
    override = step.get("working-directory")
    if override:
        return (REPO / override).resolve()
    default = ((job.get("defaults") or {}).get("run") or {}).get("working-directory")
    return (REPO / default).resolve() if default else REPO


def run_step(bash: str, command: str, cwd: Path, *, dry_run: bool) -> int:
    print(f"    $ (cwd={cwd.relative_to(REPO) if cwd != REPO else '.'})")
    for line in command.strip().splitlines():
        print(f"      {line}")
    if dry_run:
        return 0
    # `-l` 让 Git Bash 加载登录环境；命令体里的 `set -euo pipefail` 由 workflow 自己写
    proc = subprocess.run([bash, "-lc", command], cwd=str(cwd), text=True,
                          capture_output=True, encoding="utf-8", errors="replace")
    tail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
    for line in tail[-8:]:
        print(f"      | {line}")
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只打印，不执行")
    parser.add_argument("--workflow", default=str(WORKFLOW), help="workflow 路径")
    parser.add_argument("--skip", action="append", default=[],
                        help="跳过某些步骤（步骤名子串，可重复）。被跳过的会记成 skipped 并进汇总，"
                             "**不算通过** —— 只是把「本机跑不了的那一步」如实标出来。")
    args = parser.parse_args(argv)
    skip_needles = [x for x in args.skip if x]

    path = Path(args.workflow)
    if not path.exists():
        raise SystemExit(f"workflow 不存在：{path}")

    workflow = _load_workflow()
    bash = _bash()
    results: list[dict[str, Any]] = []
    failed = 0
    skipped = 0

    print(f"workflow: {path.name}  (name={workflow.get('name')!r})")
    for job_id, job in _jobs(workflow):
        print(f"job: {job_id}  runs-on={job.get('runs-on')}")
        for step in _steps(job):
            name = step.get("name") or step.get("uses") or "<unnamed>"
            if any(needle in name for needle in skip_needles):
                skipped += 1
                print(f"  [SKIPPED] {name}   (--skip 命中：本机前提不满足，见返回说明)")
                results.append({"step": name, "status": "skipped", "reason": "--skip"})
                continue
            if "uses" in step:
                skipped += 1
                print(f"  [SKIPPED] {name}   (uses: {step['uses']} — 本地无法复现)")
                results.append({"step": name, "status": "skipped", "reason": "uses"})
                continue
            command = step.get("run")
            if not command:
                skipped += 1
                print(f"  [SKIPPED] {name}   (无 run 块)")
                results.append({"step": name, "status": "skipped", "reason": "no-run"})
                continue
            print(f"  [RUN] {name}")
            code = run_step(bash, command, _workdir(job, step), dry_run=args.dry_run)
            status = "ok" if code == 0 else f"exit={code}"
            results.append({"step": name, "status": status})
            print(f"    -> {status}")
            if code != 0:
                failed += 1
                print("\n第一步失败即停（与 workflow 的 fail-fast 一致）")
                print(json.dumps(results, ensure_ascii=False, indent=1))
                return code

    ran = len([r for r in results if r["status"].startswith(("ok", "exit"))])
    skipped_list = [r["step"] for r in results if r["status"] == "skipped"]
    print("\n汇总：" + json.dumps(
        {"ran": ran, "skipped": len(skipped_list), "failed": failed,
         "skipped_steps": skipped_list}, ensure_ascii=False))
    if skipped_list:
        print("注意：有步骤未执行（见上）；它们**没有**被验证过，别把本次输出当成全绿。")
    if args.dry_run:
        print("（dry-run：未真正执行）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
