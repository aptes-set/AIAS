"""攻击目录一致性测试（ADR-002 / ADR-003）。

守护的是"三处一致"：
  代码目录（app/catalog） ↔ 迁移种子（migration/V9__*.sql） ↔ 工具注册表（app/kernel）

模型约定（这几点是本文档最容易被改错的地方，所以用测试钉死）：
1. 谓词的 ``produced_by`` / ``consumed_by`` 由原语推导，**不手写**；
2. 原语的 **前置** 允许部分绑定（子集），**后果** 必须完整绑定（全等）；
3. 每个被消费的谓词，必须要么有原语能产出它，要么它的 origin 含 recon/grounding。
"""
from __future__ import annotations

import json
import pathlib
import re

import pytest

from app.catalog import (
    CONSUMERS,
    ORIGINS,
    PREDICATE_ARGS,
    PREDICATE_IDS,
    PREDICATES,
    PRIMITIVE_IDS,
    PRIMITIVES,
    PRODUCERS,
    consumers_of,
    get_primitive,
    producers_of,
)
from app.catalog.predicates import ARG_TYPES, GOAL_PRESETS
from app.kernel import registered_names

MIGRATION_DIR = pathlib.Path("/app/migration")
V9 = MIGRATION_DIR / "V9__p1_engagement_approval.sql"


# ---------------------------------------------------------------- 谓词

def test_exactly_twenty_predicates():
    assert len(PREDICATES) == len(PREDICATE_IDS) == 20


def test_predicate_ids_are_snake_case_and_unique():
    for pid in PREDICATE_IDS:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", pid), pid


def test_predicate_arg_types_are_known():
    for pid, args in PREDICATE_ARGS.items():
        assert args, f"{pid} 必须有参数"
        for name, kind in args.items():
            assert kind in ARG_TYPES, f"{pid}.{name}={kind}"
            assert re.fullmatch(r"[a-z][a-z0-9_]*", name), f"{pid}.{name}"


def test_predicate_origins_are_known():
    for p in PREDICATES:
        assert p.origins, f"{p.id} 必须至少一个 origin"
        assert set(p.origins) <= set(ORIGINS), p.id


def test_grounding_only_predicates_have_no_hard_producer():
    """纯 grounding 的谓词（如 has_secret）不该被声明为某个原语的硬效果。"""
    for p in PREDICATES:
        if set(p.origins) == {"grounding"}:
            assert PRODUCERS[p.id] == (), f"{p.id} 不应有原语产出者"


def test_goals_use_predicate_vocabulary():
    for name, goal in GOAL_PRESETS.items():
        assert goal["predicate"] in PREDICATE_IDS, name


# ---------------------------------------------------------------- 原语

def test_twelve_primitives():
    assert len(PRIMITIVES) == len(PRIMITIVE_IDS) == 12


def test_primitive_preconditions_may_be_partial_but_effects_must_be_complete():
    """前置是"模式"（可部分绑定），后果是"事实"（必须完整）。"""
    for prim in PRIMITIVES:
        for clause in prim.preconditions:
            pid = clause["predicate"]
            assert pid in PREDICATE_IDS, f"{prim.id} 引用未登记谓词 {pid}"
            assert set(clause["args"]) <= set(PREDICATE_ARGS[pid]), (
                f"{prim.id} 前置 {pid} 参数越界：{sorted(set(clause['args']) - set(PREDICATE_ARGS[pid]))}"
            )
        for clause in prim.effects:
            pid = clause["predicate"]
            assert pid in PREDICATE_IDS, f"{prim.id} 引用未登记谓词 {pid}"
            assert set(clause["args"]) == set(PREDICATE_ARGS[pid]), (
                f"{prim.id} 后果 {pid} 参数不全，"
                f"期望 {sorted(PREDICATE_ARGS[pid])} 实际 {sorted(clause['args'])}"
            )


def test_primitive_required_tools_are_registered():
    for prim in PRIMITIVES:
        for tool in prim.required_tools:
            assert tool in registered_names(), f"{prim.id} 依赖未注册工具 {tool}"


def test_every_primitive_has_verification_and_failure_modes():
    for prim in PRIMITIVES:
        assert prim.signal, f"{prim.id} 缺少 signal"
        assert prim.failure_modes, f"{prim.id} 缺少 failure_modes"
        assert prim.retry_space, f"{prim.id} 缺少 retry_space"


def test_primitive_payload_is_json_serializable():
    for prim in PRIMITIVES:
        payload = json.loads(json.dumps(prim.as_payload()))
        assert payload["verification"]["control_required"] is True


def test_producers_and_consumers_are_derived_from_primitives():
    """抽查：can_exec_cmd 由 cmd.exec/ssti.eval/deser.* 产出；has_secret 无原语产出。"""
    assert "cmd.exec" in PRODUCERS["can_exec_cmd"]
    assert set(PRODUCERS["can_exec_cmd"]) == {"cmd.exec", "ssti.eval", "deser.java", "deser.php"}
    assert PRODUCERS["has_secret"] == ()
    assert "auth.session_forge" in CONSUMERS["has_secret"]
    assert producers_of("can_read_file") == PRODUCERS["can_read_file"]
    assert consumers_of("can_exec_cmd") == CONSUMERS["can_exec_cmd"]


def test_every_consumed_predicate_is_reachable():
    """闭环：被消费的谓词必须有产出者，或本身就是侦察/grounding 得来。"""
    by_id = {p.id: p for p in PREDICATES}
    orphans = []
    for pid in PREDICATE_IDS:
        if not CONSUMERS[pid]:
            continue
        origins = set(by_id[pid].origins)
        if PRODUCERS[pid] or {"recon", "grounding"} & origins:
            continue
        orphans.append(pid)
    assert not orphans, f"这些前置谓词既没有原语产出、也不是 recon/grounding：{orphans}"


def test_get_primitive_lookup():
    assert get_primitive("http.read_file").domain == "web"
    assert get_primitive("nope") is None


# ---------------------------------------------------------------- 与迁移种子对齐

def _seed_block(sql: str, marker: str) -> str:
    return sql.split(marker)[1].split(";")[0]


def _primitive_rows(block: str) -> dict[str, dict]:
    """解析生成的攻击目录种子行 → {id: payload}。"""
    out: dict[str, dict] = {}
    for chunk in block.split("('primitive',")[1:]:
        pid = re.match(r"'([a-z][a-z0-9_.]*)'", chunk).group(1)
        payload = re.search(r"'\s*,\s*'(\{.*?\})',\d+,'", chunk, re.S)
        if payload:
            out[pid] = json.loads(payload.group(1))
    return out


@pytest.mark.skipif(not V9.exists(), reason="migration 目录未挂载（仅容器内跑）")
def test_predicate_seed_matches_code():
    sql = V9.read_text(encoding="utf-8")
    block = _seed_block(sql, "INSERT IGNORE INTO `predicate_registry`")
    seeded = set(re.findall(r"\('([a-z][a-z0-9_]*)','", block))
    assert seeded == set(PREDICATE_IDS), (
        f"SQL 与代码不一致：仅在 SQL {sorted(seeded - PREDICATE_IDS)}，"
        f"仅在代码 {sorted(PREDICATE_IDS - seeded)}"
    )


@pytest.mark.skipif(not V9.exists(), reason="migration 目录未挂载（仅容器内跑）")
def test_primitive_seed_matches_code():
    sql = V9.read_text(encoding="utf-8")
    rows = _primitive_rows(_seed_block(sql, "INSERT IGNORE INTO `attack_catalog`"))
    assert set(rows) == set(PRIMITIVE_IDS), (
        f"SQL 与代码不一致：仅在 SQL {sorted(set(rows) - PRIMITIVE_IDS)}，"
        f"仅在代码 {sorted(PRIMITIVE_IDS - set(rows))}"
    )


@pytest.mark.skipif(not V9.exists(), reason="migration 目录未挂载（仅容器内跑）")
def test_seed_payload_matches_code():
    """种子里的 verification/cost/effects 必须与代码逐项一致。"""
    sql = V9.read_text(encoding="utf-8")
    rows = _primitive_rows(_seed_block(sql, "INSERT IGNORE INTO `attack_catalog`"))
    for prim in PRIMITIVES:
        seeded = rows[prim.id]
        expected = prim.as_payload()
        assert seeded["verification"] == expected["verification"], prim.id
        assert seeded["cost"] == expected["cost"], prim.id
        assert seeded["effects"] == expected["effects"], prim.id
        assert seeded["failure_modes"] == expected["failure_modes"], prim.id
