"""Rewrite FINAL §四 (L5/L6 matrix) from the signoff files that actually exist.

Reads docs/evidence/signoff/*-l5-*.json, keeps the **latest** signoff per stage, and
emits a matrix whose L5 column is derived from `level == "L5"` — no hand-maintained list.
"""
from __future__ import annotations

import glob
import json
import os
import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
SIGNOFF = "docs/evidence/signoff"

PRODUCT = ["P4.5", "P5", "P6", "P7", "P8", "P9", "P10", "P11",
           "P12A", "P12B", "P12C", "P12D", "P13", "TENANT", "GLOBAL"]
CAPABILITY = ["AUTHZ", "LAB-IDOR", "LAB-PH", "LAB-RL", "PH", "EXP", "TREE", "P3B",
              "MCP", "PIVOT", "PROTO", "BYOK", "ROE", "TRIVY"]


def latest_levels() -> dict[str, tuple[str, str]]:
    """stage -> (level, filename) from the most recent signoff per stage."""
    best: dict[str, tuple[float, str, str]] = {}
    for path in glob.glob(os.path.join(SIGNOFF, "*-l5-*.json")):
        try:
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        stage = str(data.get("stage") or "")
        level = str(data.get("level") or "")
        if not stage:
            continue
        mtime = os.path.getmtime(path)
        if stage not in best or mtime > best[stage][0]:
            best[stage] = (mtime, level, os.path.basename(path))
    return {stage: (level, name) for stage, (_mtime, level, name) in best.items()}


def main() -> int:
    levels = latest_levels()
    lines = ["## 四、L5/L6 矩阵（按 signoff 文件自动生成）", "",
             "L5 一栏直接取自 `docs/evidence/signoff/*-l5-*.json` 里**每个阶段最新**的一份，",
             "`level == L5` 才算 L5；没有 signoff 的阶段一律按未跑记。", "",
             "### 4.1 产品阶段（任务书 §6.1 的 15 个）", "",
             "| 阶段 | L5 | L6 | signoff / 缺项 |", "|---|---|---|---|"]
    product_l5 = 0
    for stage in PRODUCT:
        level, name = levels.get(stage, ("未跑", ""))
        if stage == "GLOBAL":
            lines.append("| GLOBAL | 闸门（9/9） | — | `GLOBAL-20261210_211218.json`；闸门不参与阶段计数 |")
            continue
        if level == "L5":
            product_l5 += 1
            lines.append(f"| {stage} | ✅ | ❌（⑨ 未过，见 4.3） | `{name}` |")
        else:
            lines.append(f"| {stage} | ❌（{level}） | ❌ | `{name}` |" if name else f"| {stage} | ❌（未跑） | ❌ | — |")

    lines += ["", f"**产品阶段 L5 = {product_l5}/14**（第 15 个 GLOBAL 是闸门本身，9/9）。", "",
              "### 4.2 本轮新增能力 stage", "",
              "| 阶段 | L5 | L6 | signoff |", "|---|---|---|---|"]
    cap_l5 = 0
    for stage in CAPABILITY:
        level, name = levels.get(stage, ("未跑", ""))
        if level == "L5":
            cap_l5 += 1
            lines.append(f"| {stage} | ✅ | — | `{name}` |")
        else:
            lines.append(f"| {stage} | ❌（{level}） | — | `{name}` |" if name else f"| {stage} | ❌（未跑） | — | — |")
    lines += ["", f"**新增能力 stage L5 = {cap_l5}/{len(CAPABILITY)}**。", "",
              "### 4.3 L6 五维现状", "",
              "```text",
              "⑤ 盲测         PASS  3/3（容器内无预期答案、无 stage 名）",
              "⑥ 破坏性       PASS  3/3（docker kill / 断网 30s / 整栈 restart 后继续，无重复证据）",
              "⑦ 稳定性       PASS  有效步占比 0.9667 ≥ 0.90（三次均值）",
              "⑧ 成本         PASS  candidate 3118.3 ≤ baseline 3070 × 1.2 = 3684",
              "⑨ 跨环境       FAIL  B1：GLOBAL 9/9 + TRIVY/MCP/PIVOT/PROTO 四个阶段在 B1 上跑绿；",
              "                      B2：BLOCKED（registry 不可达 + build 阶段无代理，Dockerfile 已参数化）",
              "```",
              "",
              "L6 阶段数 = 0：五维必须全过，⑨ 未过。",
              ""]
    block = "\n".join(lines)

    text = FINAL.read_text(encoding="utf-8")
    start = text.find("## 四、L5/L6 矩阵")
    end = text.find("## 四之补 · L5 口径更正")
    if start < 0 or end < 0:
        print("anchors missing")
        return 1
    text = text[:start] + block + "\n" + text[end:]
    FINAL.write_text(text, encoding="utf-8")
    print(f"product_l5={product_l5} capability_l5={cap_l5}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
