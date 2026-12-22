"""One-shot helper: append the Phase-1 matrix stages (AUTHZ / LAB-*).

Kept in tools/ so it can be re-run idempotently; it rewrites matrix.json in place
with the same shape (name/title/min_level/items) and ASCII-only expect needles.
"""
from __future__ import annotations

import json
import pathlib

MATRIX = pathlib.Path("docs/acceptance/matrix.json")


def authz_stage() -> dict:
    def item(cid, title, case, contains):
        return {
            "id": cid,
            "title": title,
            "level": "L3",
            "kind": "cmd",
            "cwd": ".",
            "command": f"python scripts/e2e/verify_authz.py --case {case}",
            "expect": {"exit": 0, "contains": contains},
        }

    return {
        "name": "AUTHZ",
        "title": "越权判定器（4 种 verdict + 双向 + 误报防护）",
        "min_level": "L3",
        "items": [
            item("AUTHZ-01", "安全版靶场 A 打 B -> refuted", 1, ["[PASS] AUTHZ-01"]),
            item("AUTHZ-02", "漏洞版靶场 A 打 B -> confirmed 且含双向+字段证据", 2,
                 ["[PASS] AUTHZ-02", "bidirectional=confirmed/confirmed"]),
            item("AUTHZ-03", "负向：故意 500 必须判 inconclusive（不是 refuted）", 3,
                 ["[PASS] AUTHZ-03"]),
            item("AUTHZ-04", "只单向成立 -> partial（不是 confirmed）", 4, ["[PASS] AUTHZ-04"]),
            item("AUTHZ-05", "3 类样本判对 + 误报防护（A 打自己 -> refuted）", 5,
                 ["[PASS] AUTHZ-05", "false_positive=0"]),
        ],
    }


def lab_stage(name: str, title: str, script: str, items: list[tuple]) -> dict:
    out_items = []
    for cid, case, item_title, contains in items:
        out_items.append(
            {
                "id": cid,
                "title": item_title,
                "level": "L3",
                "kind": "cmd",
                "cwd": ".",
                "command": f"python scripts/e2e/{script} --case {case}",
                "expect": {"exit": 0, "contains": contains},
            }
        )
    return {"name": name, "title": title, "min_level": "L3", "items": out_items}


STAGES = [
    authz_stage(),
    lab_stage(
        "LAB-IDOR",
        "IDOR 靶场（safe/vuln 双端口 + sid 不互通）",
        "verify_lab_idor.py",
        [
            ("LAB-IDOR-01", 1, "负向：safe 端口 alice 打 bob 必须 403", ["[PASS] LAB-IDOR-01"]),
            ("LAB-IDOR-02", 2, "漏洞版：alice 拿到 bob 订单（200+B- 订单号）", ["[PASS] LAB-IDOR-02"]),
            ("LAB-IDOR-03", 3, "两端口 sid 不互通（跨端口 401）+ /health 模式正确", ["[PASS] LAB-IDOR-03"]),
        ],
    ),
    lab_stage(
        "LAB-PH",
        "占位符靶场（三步链路：token -> session -> flag）",
        "verify_lab_placeholder.py",
        [
            ("LAB-PH-01", 1, "正向：step1->step2->step3 拿到 flag", ["[PASS] LAB-PH-01"]),
            ("LAB-PH-02", 2, "负向：不带/带错 token 必须 403 token required", ["[PASS] LAB-PH-02"]),
        ],
    ),
    lab_stage(
        "LAB-RL",
        "限流靶场（429 -> 验证码 -> 恢复）",
        "verify_lab_ratelimit.py",
        [
            ("LAB-RL-01", 1, "正向：第 6 次 429 且带 Retry-After", ["[PASS] LAB-RL-01"]),
            ("LAB-RL-02", 2, "第 10 次升级为 captcha_required + captcha_id", ["[PASS] LAB-RL-02"]),
            ("LAB-RL-03", 3, "负向：错误验证码仍 429；正确后恢复 200 且验证码图为真 PNG",
             ["[PASS] LAB-RL-03"]),
        ],
    ),
]


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    existing = {stage["name"]: stage for stage in data["stages"]}
    added, replaced = [], []
    for stage in STAGES:
        if stage["name"] in existing:
            replaced.append(stage["name"])
            index = data["stages"].index(existing[stage["name"]])
            data["stages"][index] = stage
        else:
            added.append(stage["name"])
            data["stages"].append(stage)
    data["updated_at"] = "2026-12-10"
    MATRIX.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"stages added={added} replaced={replaced} total={len(data['stages'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
