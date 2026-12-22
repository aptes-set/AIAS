"""One-shot: point the lab compose files at the renamed network (aias-net).

Root cause this fixes: Phase 5.1 renamed the real network to `aias-net` in the main
compose, but the lab compose files still declared `name: sentinel-net`. After that,
the AI container (on aias-net) could no longer resolve `lab-l1` -> P6-03 red with
`ConnectError: [Errno -5] No address associated with hostname`.
"""
from __future__ import annotations

import pathlib

FILES = [
    "labs/docker-compose.labs.yml",
    "labs/L1/docker-compose.lab-l1.yml",
    "labs/L2/docker-compose.lab-l2.yml",
]
OLD = "  sentinel-net:\n    external: true\n    name: sentinel-net"
NEW = ("  sentinel-net:\n"
       "    # Phase 5.1：真实网络名已改成 aias-net（键仍是 sentinel-net，服务引用不用改）\n"
       "    external: true\n"
       "    name: aias-net")


def main() -> int:
    for name in FILES:
        path = pathlib.Path(name)
        text = path.read_text(encoding="utf-8")
        if NEW in text:
            print(f"{name}: already aias-net")
            continue
        if OLD not in text:
            print(f"{name}: anchor not found (check manually)")
            continue
        path.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
        print(f"{name}: sentinel-net -> aias-net")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
