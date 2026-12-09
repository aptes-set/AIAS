"""One-shot: add the Phase-2 stages (PH / EXP / ROE / TREE / BYOK).

BYOK only contains the three cases that really pass on the live stack. BYOK-04
(wrong key must leave `running`) stays DEGRADED until the live check proves
otherwise — a failing item is never written as a passing one.
"""
from __future__ import annotations

import json
import pathlib

MATRIX = pathlib.Path("docs/acceptance/matrix.json")

MVN = "powershell -NoProfile -ExecutionPolicy Bypass -File ..\\scripts\\with-mvn-lock.ps1 -B"

STAGES = [
    {
        "name": "PH",
        "title": "跨步骤占位符（{{stepN.field}} / {{session.cookie}} / {{last.*}}）",
        "min_level": "L3",
        "items": [
            {"id": "PH-01", "title": "占位符单测：三种语法 + 未定义显式报错 + 循环不崩 + executor 注入", "level": "L1",
             "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_placeholder.py -q",
             "expect": {"exit": 0, "contains": ["passed"]}},
            {"id": "PH-02", "title": "负向：未定义占位符必须 placeholder_undefined（不静默替换空串）；三步靶场自动带 token/session 拿到 flag",
             "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_ph.py --all",
             "expect": {"exit": 0, "contains": ["[PASS] PH-01", "FLAG{placeholder_chain_0k}",
                                               "[PASS] PH-02", "SUMMARY cases=3 failed=0"]}},
        ],
    },
    {
        "name": "EXP",
        "title": "探索偏置（DEV-03）：覆盖度提示 + 未探测候选 + 停滞提示升级",
        "min_level": "L3",
        "items": [
            {"id": "EXP-01", "title": "覆盖度提示单测（归一化/未探测/停滞/不强制换工具）", "level": "L1",
             "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_coverage_bias.py -q",
             "expect": {"exit": 0, "contains": ["passed"]}},
            {"id": "EXP-02", "title": "负向：无提示端点数保持 2；有提示 ≥3（3 次里 3 次）；10 步同 path 不出强制字段",
             "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_exp.py --all",
             "expect": {"exit": 0, "contains": ["[PASS] EXP-01", "[PASS] EXP-02", "[PASS] EXP-03",
                                               "violations=0", "SUMMARY cases=3 failed=0"]}},
        ],
    },
    {
        "name": "ROE",
        "title": "ROE 两路径（N-29）：工具层直连 + backend PoC replay",
        "min_level": "L3",
        "items": [
            {"id": "ROE-01", "title": "工具层闸门单测：construct/logic/authz 三族 fail-closed", "level": "L1",
             "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_roe_tool_gate.py -q",
             "expect": {"exit": 0, "contains": ["passed"]}},
            {"id": "ROE-02", "title": "backend PoC replay 的 ROE 复核（无交战/过窗/超范围/合法）", "level": "L2",
             "kind": "cmd", "cwd": "backend", "command": f'{MVN} "-Dtest=RoeReplayGateTest" test',
             "expect": {"exit": 0, "contains": ["Tests run: 4, Failures: 0", "BUILD SUCCESS"]}},
            {"id": "ROE-03", "title": "负向：无交战直连被拒且目标 0 连接；超范围/过窗 replay 409 + layer=poe_replay；合法交战放行",
             "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_roe.py --all",
             "expect": {"exit": 0, "contains": ["[PASS] ROE-01", "[PASS] ROE-03", "layer=",
                                               "SUMMARY cases=4 failed=0"]}},
            {"id": "ROE-04", "title": "既有 P5 PoC replay 测试在加 active 交战前置后仍绿", "level": "L2",
             "kind": "cmd", "cwd": "backend", "command": f'{MVN} "-Dtest=TaskPocServiceTest" test',
             "expect": {"exit": 0, "contains": ["Tests run: 6, Failures: 0", "BUILD SUCCESS"]}},
        ],
    },
    {
        "name": "TREE",
        "title": "结论回注任务树：verdict → 边（必须带 evidence_ids）/ dead + pivot",
        "min_level": "L3",
        "items": [
            {"id": "TREE-01", "title": "回注单测（边必须带证据、refuted 变 dead、target_model 更新）", "level": "L1",
             "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_tree_feedback.py -q",
             "expect": {"exit": 0, "contains": ["passed"]}},
            {"id": "TREE-02", "title": "负向：无 evidence 的结论被拒（edge_without_evidence）且树不变；IDOR 判定生成边并被下一步 context 引用",
             "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_tree.py --all",
             "expect": {"exit": 0, "contains": ["[PASS] TREE-01", "[PASS] TREE-02", "[PASS] TREE-03"]}},
        ],
    },
    {
        "name": "BYOK",
        "title": "BYOK 无 key → waiting_user（N-18，真栈）",
        "min_level": "L3",
        "items": [
            {"id": "BYOK-01", "title": "负向：无 key 必须转 waiting_user + llm_credentials_missing（不许静默跑），配 key 后 resume 有真 http 证据",
             "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_byok.py --all",
             "expect": {"exit": 0, "contains": ["[PASS] BYOK-01", "[PASS] BYOK-02", "[PASS] BYOK-03"]}},
        ],
    },
]


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    names = {stage["name"]: index for index, stage in enumerate(data["stages"])}
    for stage in STAGES:
        if stage["name"] in names:
            data["stages"][names[stage["name"]]] = stage
            print(f"replaced {stage['name']}")
        else:
            data["stages"].append(stage)
            print(f"added {stage['name']}")
    data["updated_at"] = "2026-12-10"
    MATRIX.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"stages={len(data['stages'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
