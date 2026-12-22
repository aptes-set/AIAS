"""修正 gen_signoff_l5 的"缺项"抽取：pending/other 在 runs[].other / runs[].summary.manual。"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("tools/gen_signoff_l5.py")

NEW_GAPS = '''def gaps(data: dict) -> str:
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
    if isinstance(gate, dict) and gate.get("clean_env") not in (None, "down_-v"):
        parts.append(f"clean_env={gate.get('clean_env')}")
    if data.get("negative") is None and isinstance(gate, dict) and gate.get("negative") is False:
        parts.append("负向未过")
    admin = data.get("admin_bootstrap") or {}
    if isinstance(admin, dict) and admin.get("ok") is False:
        parts.append("admin 自举失败")
    return "；".join(parts) or "—"
'''


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    start = text.find("def gaps(data: dict) -> str:")
    if start < 0:
        print("gaps not found")
        return 1
    end = text.find("\n\ndef main()", start)
    if end < 0:
        print("main marker not found")
        return 1
    text = text[:start] + NEW_GAPS + text[end + 1:]
    PATH.write_text(text, encoding="utf-8")
    print("gaps() replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
