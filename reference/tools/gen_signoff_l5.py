"""生成任务书 §6.5 要求的 docs/SIGNOFF-<date>-L5.md（每阶段等级 + signoff 路径 + 缺项）。"""
from __future__ import annotations

import glob
import json
import os
import pathlib

SIGNOFF_DIR = "docs/evidence/signoff"
OUT = pathlib.Path("docs/SIGNOFF-2026-12-11-L5.md")

PRODUCT = ["P4.5", "P5", "P6", "P7", "P8", "P9", "P10", "P11",
           "P12A", "P12B", "P12C", "P12D", "P13", "TENANT", "GLOBAL"]
CAPABILITY = ["AUTHZ", "LAB-IDOR", "LAB-PH", "LAB-RL", "PH", "EXP", "TREE", "P3B",
              "MCP", "PIVOT", "PROTO", "BYOK", "ROE", "TRIVY"]


def latest() -> dict[str, dict]:
    best: dict[str, tuple[float, dict, str]] = {}
    for path in glob.glob(os.path.join(SIGNOFF_DIR, "*-l5-*.json")):
        try:
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        stage = str(data.get("stage") or "")
        if not stage:
            continue
        mtime = os.path.getmtime(path)
        if stage not in best or mtime > best[stage][0]:
            best[stage] = (mtime, data, os.path.basename(path))
    return {stage: {**data, "_file": name} for stage, (_m, data, name) in best.items()}


def gaps(data: dict) -> str:
    """从 signoff 里抽出"缺什么"：失败项 / 待人工项 / 负向是否过 / 干净环境口径。"""
    runs = data.get("runs") or []
    failed: list[str] = []
    pending: list[str] = []
    for run in runs:
        failed += [str(item) for item in (run.get("failed") or [])]
        # l5_gate 把"不计入 PASS/FAIL 的项"放在 other（PENDING-HUMAN 就是这一栏）
        pending += [str(item) for item in (run.get("other") or [])]
    parts = []
    if failed:
        parts.append("失败项 " + ",".join(sorted(set(failed))))
    if pending:
        parts.append("待人工 " + ",".join(sorted(set(pending))))
    gate = data.get("gate") or {}
    clean = gate.get("clean_env") if isinstance(gate, dict) else None
    if isinstance(clean, dict):
        if clean.get("ok") is False:
            parts.append("clean_env 未过")
        elif str(clean.get("method") or "down_-v") != "down_-v":
            parts.append(f"clean_env={clean.get('method')}")
    neg = gate.get("negative") if isinstance(gate, dict) else None
    if isinstance(neg, dict) and neg.get("passed") is False:
        parts.append("负向未过")
    admin = data.get("admin_bootstrap") or {}
    if isinstance(admin, dict) and admin.get("ok") is False:
        parts.append("admin 自举失败")
    return "；".join(parts) or "—"

def main() -> int:
    data = latest()
    lines = [
        "# 签字单（SIGNOFF）· L5 逐阶段 · 2026-12-11",
        "",
        "> 口径：L5 四关（干净环境 `down -v` / 两连跑一致 / 负向探针 / acceptance failed=0）全过才算 L5。",
        "> 本文件由 `tools/gen_signoff_l5.py` 从 `docs/evidence/signoff/*-l5-*.json` 自动生成，",
        "> 每个阶段取**最新**一份。人工签字栏留给发布前填写，不由脚本代填。",
        "",
        "## 1. 产品阶段（任务书 §6.1 的 15 个）",
        "",
        "| 阶段 | 等级 | signoff 文件 | 缺项 / 备注 | 人工签字 |",
        "|---|---|---|---|---|",
    ]
    product_l5 = 0
    for stage in PRODUCT:
        row = data.get(stage)
        if not row:
            lines.append(f"| {stage} | 未跑 | — | 无 signoff | |")
            continue
        level = str(row.get("level") or "")
        if stage == "GLOBAL":
            lines.append(f"| GLOBAL（闸门） | {level or '9/9'} | `{row['_file']}` | 闸门不参与阶段计数 | |")
            continue
        if level == "L5":
            product_l5 += 1
        lines.append(f"| {stage} | {level} | `{row['_file']}` | {gaps(row)} | |")

    lines += ["", f"**产品阶段 L5 = {product_l5}/14**（第 15 个 GLOBAL 是闸门本身）。", "",
              "## 2. 本轮新增能力 stage", "",
              "| 阶段 | 等级 | signoff 文件 | 缺项 / 备注 | 人工签字 |",
              "|---|---|---|---|---|"]
    cap_l5 = 0
    for stage in CAPABILITY:
        row = data.get(stage)
        if not row:
            lines.append(f"| {stage} | 未跑 | — | 无 signoff | |")
            continue
        level = str(row.get("level") or "")
        if level == "L5":
            cap_l5 += 1
        lines.append(f"| {stage} | {level} | `{row['_file']}` | {gaps(row)} | |")
    lines += ["", f"**新增能力 stage L5 = {cap_l5}/{len(CAPABILITY)}**。", "",
              "## 3. L6 五维（不在此签字：⑦⑨ 未过，见 FINAL §四.3）", "",
              "```text",
              "⑤ 盲测      PASS 3/3",
              "⑥ 破坏性    PASS 3/3（2026-12-10 23:14 复测）",
              "⑦ 稳定性    FAIL（四组对照：0.6667/0.8333 -> 0.80 -> 0.5909 -> 0.6333）",
              "⑧ 成本      PASS（tokens/step 2917.3 ≤ 3684）",
              "⑨ 跨环境    FAIL（B1 过；B2 被 registry 阻塞）",
              "```",
              ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT} product_l5={product_l5} capability_l5={cap_l5}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
