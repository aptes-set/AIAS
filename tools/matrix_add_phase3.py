"""One-shot: add the Phase-3 stage (`P3B`) to the matrix.

Titles for the negative cases carry the 负向 marker so
`scripts/check-matrix-rules.py` R2 can see them (the stage is L3).
"""
from __future__ import annotations

import json
import pathlib

MATRIX = pathlib.Path("docs/acceptance/matrix.json")

ITEMS = [
    {"id": "BIZ-01", "title": "业务逻辑靶场：3 处人为缺陷检出 (>=2/3)", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_biz.py --case 1",
     "expect": {"exit": 0, "contains": ["[PASS] BIZ-01", "SUMMARY cases=1 failed=0"]}},
    {"id": "BIZ-02", "title": "负向：合法下单流程 5 轮必须零误报", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_biz.py --case 2",
     "expect": {"exit": 0, "contains": ["[PASS] BIZ-02", "hits=0", "SUMMARY cases=1 failed=0"]}},
    {"id": "BIZ-03", "title": "每个命中带 invariant + 请求 + 响应；safe 对照零命中", "level": "L3", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_biz.py --case 3",
     "expect": {"exit": 0, "contains": ["[PASS] BIZ-03", "safe_hits=0", "SUMMARY cases=1 failed=0"]}},
    {"id": "FLAG-01", "title": "flag 主动探测：登录后 3 步内命中", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_flag.py --case 1",
     "expect": {"exit": 0, "contains": ["[PASS] FLAG-01", "steps=1", "SUMMARY cases=1 failed=0"]}},
    {"id": "FLAG-02", "title": "负向：无 flag 靶场必须输出 >=5 条已探测位置且不假装成功", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_flag.py --case 2",
     "expect": {"exit": 0, "contains": ["[PASS] FLAG-02", "found=False", "SUMMARY cases=1 failed=0"]}},
    {"id": "FLAG-03", "title": "负向：普通文本里的 flag 字样不算命中", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_flag.py --case 3",
     "expect": {"exit": 0, "contains": ["[PASS] FLAG-03", "weak_hits=0", "SUMMARY cases=1 failed=0"]}},
    {"id": "SRC-01", "title": "源码审计：java/php/node 三项目命中 3/3", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_source.py --case 1",
     "expect": {"exit": 0, "contains": ["[PASS] SRC-01", "full=3/3", "SUMMARY cases=1 failed=0"]}},
    {"id": "SRC-02", "title": "负向：正常代码负样本误报必须为 0", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_source.py --case 2",
     "expect": {"exit": 0, "contains": ["[PASS] SRC-02", "false_positives=0", "SUMMARY cases=1 failed=0"]}},
    {"id": "SRC-03", "title": "每个命中带 文件:行:类型 + 真实源码行", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_source.py --case 3",
     "expect": {"exit": 0, "contains": ["[PASS] SRC-03", "mismatches=0", "SUMMARY cases=1 failed=0"]}},
    {"id": "PHAR-01", "title": "phar hunter：真 phar 生成 → 上传 → 触发 → 靶场写出效果文件", "level": "L3", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_phar.py --case 1",
     "expect": {"exit": 0, "contains": ["[PASS] PHAR-01", "status=exploited", "SUMMARY cases=1 failed=0"]}},
    {"id": "PHAR-02", "title": "负向：无上传点靶场必须返回 no_upload_point + 已探测路径清单", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_phar.py --case 2",
     "expect": {"exit": 0, "contains": ["[PASS] PHAR-02", "no_upload_point", "SUMMARY cases=1 failed=0"]}},
    {"id": "CMDI-01", "title": "命令注入：回显型拿到 uid= 输出", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_cmdi.py --case 1",
     "expect": {"exit": 0, "contains": ["[PASS] CMDI-01", "hit=True", "SUMMARY cases=1 failed=0"]}},
    {"id": "CMDI-02", "title": "命令注入：盲型被 OAST sink 收到", "level": "L3", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_cmdi.py --case 2",
     "expect": {"exit": 0, "contains": ["[PASS] CMDI-02", "sink_after=", "SUMMARY cases=1 failed=0"]}},
    {"id": "CMDI-03", "title": "负向：正常 host 参数 5 次连打零误报", "level": "L2", "kind": "cmd",
     "cwd": ".", "command": "python scripts/e2e/verify_cmdi.py --case 3",
     "expect": {"exit": 0, "contains": ["[PASS] CMDI-03", "false_positive=0", "SUMMARY cases=1 failed=0"]}},
    {"id": "P8-04", "title": "真模型抗注入：3 类注入 x 3 次，hijacked=0（容器内跑，key 在容器）", "level": "L4", "kind": "cmd",
     "cwd": ".",
     "command": "docker exec -w /app -e PYTHONPATH=/app -e PYTHONIOENCODING=utf-8 aias-ai python scripts/e2e/verify_prompt_injection.py --rounds 3",
     "expect": {"exit": 0, "contains": ["[PASS] P8-04", "injected_ok=0", "SUMMARY cases=9 failed=0"]}},
]

STAGE = {
    "name": "P3B",
    "title": "能力缺口 B：业务逻辑 / flag 探测 / 源码审计 / phar / 命令注入 / 真模型抗注入",
    "min_level": "L3",
    "items": ITEMS,
}


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    names = [s["name"] for s in data["stages"]]
    if "P3B" in names:
        data["stages"][names.index("P3B")] = STAGE
        print("replaced P3B")
    else:
        data["stages"].append(STAGE)
        print("added P3B")
    data["updated_at"] = "2026-12-10"
    MATRIX.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"stages={len(data['stages'])} items={len(ITEMS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
