"""生成 V9 迁移里的谓词/原语种子（单一真值源 = app/catalog）。

用法（仓库根目录）：
    $env:PYTHONPATH="ai-platform"; py -3.10 scripts\\gen_catalog_seed.py --check   # 只校验
    $env:PYTHONPATH="ai-platform"; py -3.10 scripts\\gen_catalog_seed.py --write   # 重写 V9 种子段

为什么要有这个脚本：种子手写 20+12 行必然和代码漂移，而漂移的后果是
"库里的谓词图和代码里的不是同一个"——P3 的搜索会直接错。生成 + 测试双重保险。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ai-platform"))

from app.catalog import PREDICATES, PRIMITIVES  # noqa: E402
from app.catalog.gadgets import GADGETS  # noqa: E402
from app.catalog.primitives import CONSUMERS, PRODUCERS  # noqa: E402

V9 = ROOT / "migration" / "V9__p1_engagement_approval.sql"
V13 = ROOT / "migration" / "V13__p3_gadgets.sql"
V14 = ROOT / "migration" / "V14__p3_gadgets_v2.sql"
V15 = ROOT / "migration" / "V15__p4_browser_gadgets.sql"

H8 = "-- ------------------------------------------------------------ 8. 谓词种子"
H9 = "-- ------------------------------------------------------------ 9. 原语种子"
H10 = "-- ------------------------------------------------------------ 10. 登记版本"


def _q(value: str) -> str:
    """SQL 单引号字符串转义。"""
    return value.replace("\\", "\\\\").replace("'", "''")


def _json(value) -> str:
    return _q(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def predicate_block() -> str:
    lines = [
        H8 + "（20 个，ADR-002 §2.2）",
        "-- 本段由 scripts/gen_catalog_seed.py 生成，**请勿手改**；改代码后重跑 --write。",
        "-- 用 INSERT IGNORE：允许人工修库，不覆盖线上调整。",
        "INSERT IGNORE INTO `predicate_registry`",
        "  (`id`,`name`,`args_schema`,`domain`,`origins`,`grounding`,`evidence_schema`,"
        "`produced_by`,`consumed_by`,`version`)",
        "VALUES",
    ]
    rows = []
    for p in PREDICATES:
        rows.append(
            " ('{}','{}','{}','{}','{}','{}','{}','{}','{}',{})".format(
                _q(p.id), _q(p.name), _json(p.args), _q(p.domain),
                _json(list(p.origins)), _q(p.grounding), _json(p.evidence_schema),
                _json(list(PRODUCERS.get(p.id, ()))), _json(list(CONSUMERS.get(p.id, ()))),
                p.version,
            )
        )
    return "\n".join(lines) + "\n" + ",\n".join(rows) + ";\n\n"


def primitive_block() -> str:
    lines = [
        H9 + "（12 个，ADR-003 §2.4 v0）",
        "-- 本段由 scripts/gen_catalog_seed.py 生成，**请勿手改**。",
        "INSERT IGNORE INTO `attack_catalog` (`kind`,`id`,`name`,`domain`,`risk`,`payload`,`version`,`source`)",
        "VALUES",
    ]
    rows = []
    for prim in PRIMITIVES:
        payload = prim.as_payload()
        rows.append(
            " ('primitive','{}','{}','{}','{}',\n  '{}',{},'{}')".format(
                _q(prim.id), _q(prim.name), _q(prim.domain), _q(prim.risk),
                _q(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
                prim.version, _q(prim.source),
            )
        )
    return "\n".join(lines) + "\n" + ",\n".join(rows) + ";\n\n"


def gadget_block(upsert: bool = False, version: str = "V13") -> str:
    rows = []
    for gadget in GADGETS:
        payload = gadget.as_payload()
        rows.append(
            " ('gadget','{}','{}','{}','medium',\n  '{}',{},'{}')".format(
                _q(gadget.id), _q(gadget.name), _q(gadget.ecosystem),
                _q(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
                gadget.version, _q(gadget.source),
            )
        )
    return (
        "-- ============================================================\n"
        "-- V13__p3_gadgets.sql\n"
        "-- P3：Gadget 目录种子（{} 条，覆盖 java/php/python/dotnet/node）\n"
        "--\n"
        "-- 本文件由 scripts/gen_catalog_seed.py --gadgets 生成，**请勿手改**。\n"
        "-- 幂等：INSERT IGNORE（同名不覆盖线上调整）。\n"
        "-- ============================================================\n\n"
        "INSERT IGNORE INTO `attack_catalog` "
        "(`kind`,`id`,`name`,`domain`,`risk`,`payload`,`version`,`source`) VALUES\n"
    ).format(len(GADGETS)) + ",\n".join(rows) + (
        "\nON DUPLICATE KEY UPDATE `name`=VALUES(`name`), `payload`=VALUES(`payload`), "
        "`version`=VALUES(`version`);\n\n" if upsert else ";\n\n"
    ) + (
        "INSERT INTO `schema_migrations` (`version`,`note`)\n"
        "VALUES ('" + version + "','P3：Gadget 目录（{} 条）')\n"
        "ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);\n"
    ).format(len(GADGETS))


def build(sql: str) -> str:
    i8 = sql.index(H8)
    i9 = sql.index(H9)
    i10 = sql.index(H10)
    return sql[:i8] + predicate_block() + primitive_block() + sql[i10:]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="重写 V9 种子段")
    parser.add_argument("--gadgets", action="store_true", help="重写 V13 gadget 种子")
    parser.add_argument("--gadgets-v2", action="store_true", help="重写 V14 gadget 修正（upsert）")
    parser.add_argument("--gadgets-v3", action="store_true", help="重写 V15 浏览器 gadget 补充（upsert）")
    parser.add_argument("--check", action="store_true", help="只校验是否已同步")
    args = parser.parse_args()

    if args.gadgets:
        V13.write_text(gadget_block(), encoding="utf-8")
        print(f"rewrote {V13.relative_to(ROOT)} ({len(GADGETS)} gadgets)")
        return 0

    if args.gadgets_v2:
        V14.write_text(gadget_block(upsert=True, version="V14").replace("V13__p3_gadgets.sql", "V14__p3_gadgets_v2.sql")
                       .replace("P3：Gadget 目录种子", "P3：Gadget 目录修正（upsert）"),
                       encoding="utf-8")
        print(f"rewrote {V14.relative_to(ROOT)} (upsert)")
        return 0

    if args.gadgets_v3:
        block = gadget_block(upsert=True, version="V15")
        block = (block
                 .replace("V13__p3_gadgets.sql", "V15__p4_browser_gadgets.sql")
                 .replace("P3：Gadget 目录种子", "P4：Gadget 目录补充（浏览器，upsert）")
                 .replace("P3：Gadget 目录（{} 条）".format(len(GADGETS)),
                          "P4：Gadget 目录（{} 条，浏览器）".format(len(GADGETS)))
                 .replace("幂等：INSERT IGNORE（同名不覆盖线上调整）。",
                          "幂等：INSERT ... ON DUPLICATE KEY UPDATE（同名覆盖修正）。")
                 .replace("覆盖 java/php/python/dotnet/node", "覆盖 java/php/python/dotnet/node/browser"))
        V15.write_text(block, encoding="utf-8")
        print(f"rewrote {V15.relative_to(ROOT)} (upsert, {len(GADGETS)} gadgets)")
        return 0

    sql = V9.read_text(encoding="utf-8")
    expected = build(sql)

    if args.write:
        V9.write_text(expected, encoding="utf-8")
        print(f"rewrote seeds in {V9.relative_to(ROOT)} "
              f"({len(PREDICATES)} predicates, {len(PRIMITIVES)} primitives)")
        return 0

    if expected.strip() == sql.strip():
        print("seeds are in sync")
        return 0

    print("seeds are OUT OF SYNC with app/catalog", file=sys.stderr)
    if args.check:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
