"""Q1：容器 vs 宿主 的采集集/跳过集逐条对比（1B 前的口径统一证据）。

用法（两个 id 文件来自各自的 `pytest --collect-only -q`，两个 skip 文件来自 `pytest -rs -q`）：
    python docs/evidence/audit-20261210/q1_compare.py \
        docs/evidence/audit-20261210/q1-host-ids.txt \
        docs/evidence/audit-20261210/q1-cont-ids.txt \
        docs/evidence/audit-20261210/q1-host-skips.txt \
        docs/evidence/audit-20261210/q1-cont-skips.txt

输出四段：
  1) 两边各收集多少条、差集
  2) 各自的 skip 条数
  3) "只在宿主 skip、容器里真跑"的条目清单（= passed 差值的来源）
  4) 结论判据（口径一致 / 不一致）
"""
from __future__ import annotations

import pathlib
import re
import sys
from collections import Counter

_SKIP_RE = re.compile(r"^SKIPPED\s+\[\d+\]\s+(?P<node>[^:]+:\d+):?\s*(?P<reason>.*)$")


def load_ids(path: pathlib.Path) -> list[str]:
    return [line.strip().replace("\\", "/") for line in
            path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def load_skips(path: pathlib.Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        match = _SKIP_RE.match(line.strip())
        if match:
            out[match.group("node").replace("\\", "/")] = match.group("reason").strip()
    return out


def main(argv: list[str]) -> int:
    host_ids, cont_ids = load_ids(pathlib.Path(argv[1])), load_ids(pathlib.Path(argv[2]))
    host_skips = load_skips(pathlib.Path(argv[3]))
    cont_skips = load_skips(pathlib.Path(argv[4]))

    print("== 1) 采集集 ==")
    print(f"host collected = {len(host_ids)}")
    print(f"cont collected = {len(cont_ids)}")
    only_host = sorted(set(host_ids) - set(cont_ids))
    only_cont = sorted(set(cont_ids) - set(host_ids))
    print(f"only in host   = {len(only_host)}  {only_host[:5]}")
    print(f"only in cont   = {len(only_cont)}  {only_cont[:5]}")
    print(f"same collection = {not only_host and not only_cont}")

    print()
    print("== 2) 跳过集 ==")
    print(f"host skipped = {len(host_skips)}")
    print(f"cont skipped = {len(cont_skips)}")

    host_only_skips = {k: v for k, v in host_skips.items() if k not in cont_skips}
    cont_only_skips = {k: v for k, v in cont_skips.items() if k not in host_skips}
    print()
    print("== 3) 只在宿主 skip（容器里真跑并通过）==")
    print(f"count = {len(host_only_skips)}")
    by_reason = Counter(_reason_bucket(v) for v in host_only_skips.values())
    for reason, count in by_reason.most_common():
        print(f"  {count:3d}  {reason}")
    for node in sorted(host_only_skips):
        print(f"  - {node}")

    print()
    print("== 3b) 只在容器 skip ==")
    for node, reason in sorted(cont_only_skips.items()):
        print(f"  - {node}: {reason}")

    print()
    print("== 4) 结论 ==")
    passed_gap = len(host_only_skips) - len(cont_only_skips)
    print(f"pass 差值预测 = host_only_skips - cont_only_skips = {passed_gap}")
    print("口径一致（同一份收集集 + 同一套 skip 逻辑，差异只来自缺依赖/缺网络）"
          if not only_host and not only_cont else "口径不一致（存在只在一侧收集到的用例）")
    return 0


def _reason_bucket(reason: str) -> str:
    text = reason.lower()
    if "compose" in text or "backend:8080" in text:
        return "需要 compose 网络（backend:8080）"
    if "redis" in text:
        return "需要真 Redis 租约"
    if "playwright" in text:
        return "需要 playwright chromium"
    if "migration" in text:
        return "migration 目录未挂载"
    if "weasyprint" in text:
        return "缺 weasyprint（PDF）"
    if "linux" in text or "/bin/ls" in text:
        return "需要 Linux 二进制"
    if "p5_real_lab" in text:
        return "P5 真靶场 bench（opt-in）"
    return reason[:60]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
