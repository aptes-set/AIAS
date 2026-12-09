"""把 `docs/acceptance/_fragments/<STAGE>.json` 合并进 `docs/acceptance/matrix.json`。

为什么要有这个脚本（而不是手改 matrix.json）：
  matrix.json 是唯一的机器口径，手改 JSON 很容易漏逗号/重复 id/忘删 planned 占位；
  合并逻辑必须可重复执行（同一 fragment 合并两次结果一致）。

用法：
    python scripts/merge-matrix-fragment.py docs/acceptance/_fragments/P12B.json
    python scripts/merge-matrix-fragment.py --all
    python scripts/merge-matrix-fragment.py --all --dry-run

规则：
  * fragment 里的 stage 已存在 → 用 items 覆盖该 stage.items，删掉 status=planned；
  * stage 不存在 → 追加到 stages 末尾（GLOBAL 之前，保持可读顺序）；
  * 合并后按 id 去重自检；任何重复直接报错退出（不写文件）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

MATRIX = pathlib.Path("docs/acceptance/matrix.json")
FRAGMENTS = pathlib.Path("docs/acceptance/_fragments")


def load(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def merge(data: dict, fragment: dict) -> tuple[dict, str]:
    stage_name = fragment.get("stage") or ""
    items = fragment.get("items") or []
    if not stage_name or not items:
        raise SystemExit(f"fragment 缺 stage/items: {fragment}")
    stages = data.setdefault("stages", [])
    target = next((s for s in stages if s.get("name") == stage_name), None)
    if target is None:
        new_stage = {"name": stage_name, "title": fragment.get("title", stage_name),
                     "min_level": fragment.get("min_level", "L3"), "items": items}
        index = next((i for i, s in enumerate(stages) if s.get("name") == "GLOBAL"),
                     len(stages))
        stages.insert(index, new_stage)
        return data, f"新增阶段 {stage_name}（{len(items)} 条）"
    target["items"] = items
    if fragment.get("title"):
        target["title"] = fragment["title"]
    if fragment.get("min_level"):
        target["min_level"] = fragment["min_level"]
    target.pop("status", None)
    return data, f"更新阶段 {stage_name}（{len(items)} 条，去掉 planned）"


def self_check(data: dict) -> None:
    seen: dict[str, str] = {}
    problems = []
    for stage in data.get("stages", []):
        for item in stage.get("items") or []:
            item_id = str(item.get("id"))
            if item_id in seen:
                problems.append(f"重复 id {item_id}: {seen[item_id]} / {stage.get('name')}")
            seen[item_id] = str(stage.get("name"))
            if item.get("kind") == "cmd" and not item.get("expect"):
                problems.append(f"{item_id} 缺 expect")
    if problems:
        raise SystemExit("矩阵自检失败：\n  " + "\n  ".join(problems))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("fragments", nargs="*")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    paths = [pathlib.Path(p) for p in args.fragments]
    if args.all:
        paths = sorted(FRAGMENTS.glob("*.json"))
    if not paths:
        raise SystemExit("没有 fragment 可合并（用 --all 或显式给路径）")

    data = load(MATRIX)
    for path in paths:
        if not path.is_file():
            raise SystemExit(f"缺少 fragment: {path}")
        data, note = merge(data, load(path))
        print(f"[merge] {path.name}: {note}")
    self_check(data)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.dry_run:
        print("[dry-run] 未写文件")
        return 0
    MATRIX.write_text(text, encoding="utf-8")
    print(f"[ok] 写入 {MATRIX}（{len(data['stages'])} 个阶段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
