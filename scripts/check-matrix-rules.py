"""矩阵规则校验（G-08）：防"证据等级虚高"和"阶段没有负向对照"。

背景：2026-12-09 夜跑出过两类问题，都是**矩阵本身写错**而不是能力不够：
  1. L3/L4 条目实际只做了 `docker exec java -version` 这种"看镜像"的检查；
  2. 某些阶段没有任何负向用例（只验"能过"，不验"该拒的会拒"）。

规则：
  R1 L3/L4 的 cmd 必须是"产品路径"（跑验收脚本 / 容器内脚本 / 真部署脚本），且不能是
     `--version` / `printenv` / `ls` / `cat` 这类存在性检查。
  R2 每个 L3+ 阶段（GLOBAL 除外）至少一条负向用例。
  R3 每个 cmd 条目必须声明 expect。
  R4 GLOBAL 必须包含 G-07 代码自检与 G-08 矩阵规则自身。
  R5 标了 status=planned 的阶段（本夜不做）不参与 R1/R2。
  R6 expect.contains 必须是 ASCII 子串（B9：中文片段会被控制台编码毁掉，
     结果要么永远匹配不上、要么匹配的是乱码，等于没验）。
  R7 一条 cmd 里不许出现命令串联（; && || |）。acceptance.ps1 用
     `powershell -Command <cmd>` 执行，$LASTEXITCODE 只反映**最后一条**命令，
     "npm test; npm run build" 会让测试红也判绿（2026-12-10 审计 NEW-05）。

用法：python scripts/check-matrix-rules.py
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

MATRIX = pathlib.Path("docs/acceptance/matrix.json")
RESULTS: list[dict] = []

PRODUCT_PATH = re.compile(
    r"(scripts[\\/]e2e[\\/][\w_]+\.(py|ps1))"      # 仓库内验收脚本（宿主或容器内）
    r"|(docker exec .*/app/scripts/)"              # 容器内 /app/scripts/*
    r"|(docker exec .*python scripts/e2e/)"        # 容器内 scripts/e2e/*
    r"|(check-matrix-rules\.py)"
    r"|(verify-fresh-deploy\.ps1)"
    r"|(check-no-legacy\.ps1)",
    re.IGNORECASE,
)
WEAK = re.compile(
    r"(--version)"
    r"|(printenv)"
    r"|(sh -c ['\"]?java)"
    r"|(^\s*ls )"
    r"|(^\s*cat )",
    re.IGNORECASE,
)
LEVEL_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5, "L6": 6}
# R7：命令串联会让验收脚本只看最后一条的退出码（NEW-05 的根因）
CHAIN = re.compile(r";|&&|\|\|")


def record(name: str, ok: bool, detail=None) -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    stages = data.get("stages") or []
    record("R0 矩阵可解析且含阶段", bool(stages), len(stages))

    weak_level, no_negative, bad_expect = [], [], []
    non_ascii_needles = []
    chained = []
    in_scope = []

    for stage in stages:
        name = stage.get("name", "?")
        if stage.get("status") == "planned":
            continue
        min_level = stage.get("min_level", "L3")
        items = stage.get("items") or []
        cmd_items = [i for i in items if i.get("kind") in ("cmd", "knownred")]

        for item in items:
            level = item.get("level", "L1")
            command = item.get("command") or ""
            if level in ("L3", "L4") and item.get("kind") in ("cmd", "knownred"):
                if not PRODUCT_PATH.search(command):
                    weak_level.append(f"{item.get('id')}: 非产品路径命令")
                elif WEAK.search(command):
                    weak_level.append(f"{item.get('id')}: 命令形态过弱（只看存在性）")
            if item.get("kind") == "cmd" and not item.get("expect"):
                bad_expect.append(str(item.get("id")))
            if CHAIN.search(command):
                chained.append(f"{item.get('id')}: {command[:80]}")
            needles = (item.get("expect") or {}).get("contains") or []
            if isinstance(needles, str):
                needles = [needles]
            for needle in needles:
                try:
                    str(needle).encode("ascii")
                except UnicodeEncodeError:
                    non_ascii_needles.append(f"{item.get('id')}: {needle}")

        if LEVEL_ORDER.get(min_level, 3) >= 3 and name != "GLOBAL":
            in_scope.append(name)
            has_negative = any(
                ("负向" in (i.get("title") or ""))
                or ("negative" in (i.get("title") or "").lower())
                or ("audit_negative_controls" in (i.get("command") or ""))
                for i in items
            )
            if not has_negative:
                no_negative.append(name)
            if not [i for i in cmd_items if LEVEL_ORDER.get(i.get("level"), 0) >= 3]:
                weak_level.append(f"{name}: 阶段内没有任何 L3+ 的 cmd 条目")

    record("R1 L3/L4 条目必须是产品路径（不是看镜像/看文件）", not weak_level, weak_level[:8])
    record("R2 每个 L3+ 阶段至少一条负向用例", not no_negative, no_negative)
    record("R3 cmd 条目必须声明 expect", not bad_expect, bad_expect[:8])
    record("R6 expect.contains 必须是 ASCII 子串", not non_ascii_needles, non_ascii_needles[:8])
    record("R7 cmd 不允许命令串联（退出码只看最后一条）", not chained, chained[:8])

    globals_stage = next((s for s in stages if s.get("name") == "GLOBAL"), None)
    gids = {i.get("id") for i in (globals_stage or {}).get("items", [])}
    record("R4 GLOBAL 含代码自检 G-07 与矩阵规则 G-08",
           {"G-07", "G-08"} <= gids, sorted(gids))

    summary = {"pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"]),
               "stages_in_scope": in_scope}
    print(json.dumps({"summary": {"pass": summary["pass"], "fail": summary["fail"]}},
                     ensure_ascii=False))
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
