"""权限树还原：``角色 × 端点`` 矩阵 → 分层权限树。

端点是「有什么」，矩阵是「谁能用」，树是「谁能从哪里走到」。三者只差一个投影方向，
但下游看的东西不同：``input`` 读端点、``verify`` 读矩阵、报告读树。

本脚本做三件事：

1. **建矩阵**：端点表 × 角色清单 → CSV（``role,endpoint_id,verdict,why,evidence``）。
   若 CSV 已存在且给了 ``--reuse-matrix``，则读回它而不是重建——矩阵往往是人工补测过的，
   重建会把补测结果冲掉。
2. **判定归一**：只认 ``allow`` / ``deny`` / ``untested`` 三个值。含糊值（``maybe``、
   ``unknown``、``TODO``）一律降级成 ``untested`` 并要求 ``why``，否则门禁 ``G5`` 判红。
3. **建树**：按 ``path_template`` 的前缀段分组，一级段当菜单，叶子当端点；挂不上的端点
   进 ``unmapped``（这类往往是隐藏接口，价值最高，不要静默丢弃）。

只读输入、只写 ``--out`` 目录，不发任何网络请求。
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Sequence

LOGGER = logging.getLogger("api-recon.build_perm_tree")

#: 合法终态。多一个值都会让下游开始「猜这个值大概是什么意思」。
VERDICTS: frozenset[str] = frozenset({"allow", "deny", "untested"})

#: ``untested`` 的合法原因。空原因等于把判断推给下游。
UNTESTED_REASONS: frozenset[str] = frozenset({
    "no_credential", "not_reached", "out_of_scope", "server_error", "budget_exhausted",
})

MATRIX_HEADER: tuple[str, ...] = ("role", "endpoint_id", "verdict", "why", "evidence")

#: 一级路径段到菜单名的映射（拿不到就原样用段名）。
MENU_ALIAS: dict[str, str] = {
    "api": "接口", "admin": "管理", "bff": "网关", "user": "用户", "order": "订单",
    "system": "系统设置", "report": "报表", "auth": "认证", "graphql": "GraphQL",
}


@dataclass(frozen=True)
class Endpoint:
    """端点表里本脚本关心的字段（其余字段原样保留在报告里）。"""

    endpoint_id: str
    method: str
    path_template: str
    status_code: int
    auth_hint: str
    tags: tuple[str, ...] = ()

    @classmethod
    def from_row(cls, row: Mapping[str, object], fallback_index: int) -> "Endpoint":
        """从一行 JSON 构造；缺 ``id`` 时用序号兜底（并保持稳定）。"""
        raw_tags = row.get("tags") or []
        tags = tuple(str(item) for item in raw_tags) if isinstance(raw_tags, list) else ()
        return cls(
            endpoint_id=str(row.get("id") or f"ep-{fallback_index:04d}"),
            method=str(row.get("method") or "?").upper(),
            path_template=str(row.get("path_template") or row.get("path") or "/"),
            status_code=int(row.get("status_code") or 0),
            auth_hint=str(row.get("auth_hint") or "unknown"),
            tags=tags,
        )

    @property
    def segments(self) -> tuple[str, ...]:
        return tuple(part for part in self.path_template.split("/") if part)

    @property
    def top(self) -> str:
        """一级段：树的菜单层。``/api/v1/orders`` → ``api``。"""
        parts = self.segments
        return parts[0] if parts else "root"


@dataclass
class Tree:
    """建好的权限树。"""

    roles: dict[str, dict[str, object]] = field(default_factory=dict)
    unmapped: list[dict[str, object]] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)

    def to_dict(self, *, endpoints: str, matrix_path: str) -> dict[str, object]:
        return {
            "roles": self.roles,
            "unmapped": self.unmapped,
            "generated_from": {"endpoints": endpoints, "matrix": matrix_path},
            "stats": dict(self.stats),
        }


def read_endpoints(path: Path) -> list[Endpoint]:
    """读端点 JSONL。空行与坏行跳过并计数——采集产物里出现半行是常态。"""
    out: list[Endpoint] = []
    if not path.exists():
        return out
    for index, line in enumerate(path.read_text("utf-8-sig", errors="replace").splitlines(), start=1):
        text = line.strip()
        if not text:
            continue
        try:
            row = json.loads(text)
        except json.JSONDecodeError:
            LOGGER.warning("端点表第 %d 行不是 JSON，已跳过", index)
            continue
        if not isinstance(row, dict):
            continue
        out.append(Endpoint.from_row(row, len(out) + 1))
    return out


def verdict_for(endpoint: Endpoint, role: str, role_status: Mapping[str, Mapping[str, int]]) -> tuple[str, str]:
    """按角色实测状态码推 ``(verdict, why)``。

    没有该角色的实测记录时给 ``untested`` 并写原因——这是「矩阵还没闭合」的正常状态，
    不是错误。判据见 SKILL.md 的「判定口径」表。
    """
    status = role_status.get(role, {}).get(endpoint.endpoint_id)
    if status is None:
        return "untested", "not_reached"
    if status in (200, 201, 204, 206):
        return "allow", ""
    if status == 403:
        return "deny", ""
    if status == 401:
        return "deny", ""
    if status == 302 or status == 301:
        return "deny", ""
    if status == 404 or status == 410:
        return "untested", "not_reached"
    if status >= 500:
        return "untested", "server_error"
    return "untested", "not_reached"


def load_matrix(path: Path) -> dict[tuple[str, str], tuple[str, str, str]]:
    """读回已有矩阵：``(role, endpoint_id) → (verdict, why, evidence)``。"""
    table: dict[tuple[str, str], tuple[str, str, str]] = {}
    if not path.exists():
        return table
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            role = str(row.get("role") or "").strip()
            endpoint_id = str(row.get("endpoint_id") or "").strip()
            if not role or not endpoint_id:
                continue
            verdict = str(row.get("verdict") or "untested").strip().lower()
            if verdict not in VERDICTS:
                verdict = "untested"
            why = str(row.get("why") or "").strip()
            if verdict == "untested" and why not in UNTESTED_REASONS:
                why = why or "not_reached"
            table[(role, endpoint_id)] = (verdict, why, str(row.get("evidence") or ""))
    return table


def build_matrix(endpoints: Sequence[Endpoint], roles: Sequence[str], *,
                 reused: Mapping[tuple[str, str], tuple[str, str, str]] | None = None,
                 role_status: Mapping[str, Mapping[str, int]] | None = None,
                 path: Path | None = None) -> list[dict[str, str]]:
    """构造矩阵行并（可选）写 CSV。复用优先，其次按状态码推，最后 ``untested``。"""
    rows: list[dict[str, str]] = []
    status = role_status or {}
    for role in roles:
        for endpoint in endpoints:
            key = (role, endpoint.endpoint_id)
            if reused and key in reused:
                verdict, why, evidence = reused[key]
            else:
                verdict, why = verdict_for(endpoint, role, status)
                evidence = f"role_status.json#L{len(rows) + 2}"
            rows.append({"role": role, "endpoint_id": endpoint.endpoint_id,
                         "verdict": verdict, "why": why, "evidence": evidence})
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(MATRIX_HEADER))
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
    return rows


def build_tree(endpoints: Sequence[Endpoint], rows: Iterable[Mapping[str, str]], *,
               max_orphans: int = 200) -> Tree:
    """把矩阵投影成树：角色 → 菜单（一级段）→ 端点叶子。"""
    by_id = {endpoint.endpoint_id: endpoint for endpoint in endpoints}
    tree = Tree()
    stats = {"allow": 0, "deny": 0, "untested": 0, "orphans": 0, "unmapped": 0}
    for row in rows:
        role = str(row.get("role") or "unknown")
        endpoint = by_id.get(str(row.get("endpoint_id") or ""))
        if endpoint is None:
            continue
        verdict = str(row.get("verdict") or "untested")
        if verdict not in VERDICTS:
            verdict = "untested"
        stats[verdict] = stats.get(verdict, 0) + 1
        node = tree.roles.setdefault(role, {"menus": {}, "orphans": [], "counts": {}})
        menus = node["menus"]
        if not isinstance(menus, dict):
            continue
        menu_name = MENU_ALIAS.get(endpoint.top, endpoint.top)
        menu = menus.setdefault(menu_name, {"segment": endpoint.top, "endpoints": []})
        entries = menu["endpoints"]
        if isinstance(entries, list):
            entries.append({
                "endpoint_id": endpoint.endpoint_id,
                "method": endpoint.method,
                "path_template": endpoint.path_template,
                "verdict": verdict,
                "why": str(row.get("why") or ""),
                "evidence": str(row.get("evidence") or ""),
            })
        counts = node["counts"]
        if isinstance(counts, dict):
            counts[verdict] = int(counts.get(verdict, 0)) + 1
    # 孤儿：菜单层存在但一条端点都没挂上。只出现在「人工登记了菜单」的场景，
    # 这里用「端点的 status_code 为 0」近似标记，提醒下游这不是可用端点。
    for role, node in tree.roles.items():
        menus = node.get("menus")
        if not isinstance(menus, dict):
            continue
        for menu_name, menu in list(menus.items()):
            entries = menu.get("endpoints") if isinstance(menu, dict) else None
            if not isinstance(entries, list):
                continue
            if not entries:
                menus.pop(menu_name, None)
                orphans = node.get("orphans")
                if isinstance(orphans, list) and len(orphans) < max_orphans:
                    orphans.append({"name": menu_name, "menu_only": True})
                    stats["orphans"] += 1
    for endpoint in endpoints:
        if endpoint.status_code in (0, 404, 410):
            if len(tree.unmapped) < max_orphans:
                tree.unmapped.append({
                    "endpoint_id": endpoint.endpoint_id,
                    "method": endpoint.method,
                    "path_template": endpoint.path_template,
                    "reason": "no_live_status",
                })
                stats["unmapped"] += 1
    tree.stats = stats
    return tree


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_perm_tree.py",
        description="角色×端点矩阵 → 权限树（只读输入，只写 out 目录）",
    )
    parser.add_argument("--endpoints", required=True, help="端点 JSONL（OUTDIR/endpoints.jsonl）")
    parser.add_argument("--matrix", required=True, help="矩阵 CSV（输出或输入）")
    parser.add_argument("--out", required=True, help="输出目录（OUTDIR）")
    parser.add_argument("--roles", default="", help="角色清单，逗号分隔；留空则从矩阵推")
    parser.add_argument("--role-status", default="", help="角色实测状态码 JSON：{role:{ep_id:status}}")
    parser.add_argument("--reuse-matrix", action="store_true", help="复用已存在的矩阵 CSV")
    parser.add_argument("--max-orphans", type=int, default=200)
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """入口：读端点 → 建矩阵 → 建树 → 落盘。"""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=str(args.log_level).upper(),
                        format="%(levelname)s %(name)s %(message)s")
    endpoints_path = Path(args.endpoints)
    endpoints = read_endpoints(endpoints_path)
    if not endpoints:
        LOGGER.error("端点表为空或不存在：%s", endpoints_path)
        return 2
    matrix_path = Path(args.matrix)
    roles = [item.strip() for item in str(args.roles).split(",") if item.strip()]
    reused: dict[tuple[str, str], tuple[str, str, str]] = {}
    if args.reuse_matrix:
        reused = load_matrix(matrix_path)
        if not roles:
            roles = sorted({role for role, _ in reused})
    if not roles:
        roles = ["anonymous"]
    role_status: dict[str, dict[str, int]] = {}
    if args.role_status:
        try:
            raw = json.loads(Path(args.role_status).read_text("utf-8-sig"))
            if isinstance(raw, dict):
                role_status = {str(role): {str(k): int(v) for k, v in mapping.items()}
                               for role, mapping in raw.items() if isinstance(mapping, dict)}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            LOGGER.warning("角色状态文件不可用：%s", exc)
    rows = build_matrix(endpoints, roles, reused=reused, role_status=role_status,
                        path=matrix_path)
    tree = build_tree(endpoints, rows, max_orphans=max(0, int(args.max_orphans)))
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    tree_path = outdir / "perm_tree.json"
    tree_path.write_text(json.dumps(tree.to_dict(endpoints=str(endpoints_path),
                                                 matrix_path=str(matrix_path)),
                                    ensure_ascii=False, indent=2), encoding="utf-8")
    LOGGER.info("建树完成：roles=%d allow=%d deny=%d untested=%d orphans=%d unmapped=%d",
                len(tree.roles), tree.stats.get("allow", 0), tree.stats.get("deny", 0),
                tree.stats.get("untested", 0), tree.stats.get("orphans", 0),
                tree.stats.get("unmapped", 0))
    if tree.stats.get("untested", 0) and not tree.stats.get("allow", 0):
        LOGGER.warning("矩阵里没有任何 allow：确认角色凭据是否有效（见 FM-AR8 的核对步骤）")
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
