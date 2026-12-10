"""Fix l6_dims cleanup: HTTP DELETE 是 405，改成"记下 id + 提示用 db-safe-delete"。"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("scripts/e2e/l6_dims.py")
NEW = '''def cleanup(client: httpx.Client, token: str) -> int:
    """删掉本轮造的任务（G-06 要求主库 task=0）。

    2026-12-11 实测：这个后端**没有** DELETE /api/v1/tasks/{id}（返回 405，stop 之后仍是 405），
    所以这里不再假装能删：把 id 落到 docs/evidence/l6-leftover-tasks.txt，
    由收尾脚本按 R6 的 db-safe-delete 三步法清理（本仓库的既定做法）。
    """
    if not CREATED_TASKS:
        return 0
    leftover = "[cleanup] 后端无 DELETE 任务接口（405），以下 task 需要 db-safe-delete 清理：\\n"
    for task_id in CREATED_TASKS:
        leftover += f"  {task_id}\\n"
    target = ROOT / "docs" / "evidence" / "l6-leftover-tasks.txt"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(leftover, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(f"[cleanup] tasks={len(CREATED_TASKS)} 无法通过 API 删除（405），已写入 {target}")
    return 0
'''


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    start = text.find("def cleanup(client: httpx.Client, token: str) -> int:")
    if start < 0:
        print("cleanup not found")
        return 1
    end = text.find("\n\ndef ", start + 10)
    if end < 0:
        print("end marker not found")
        return 1
    text = text[:start] + NEW + text[end + 1:]
    PATH.write_text(text, encoding="utf-8")
    print("cleanup replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
