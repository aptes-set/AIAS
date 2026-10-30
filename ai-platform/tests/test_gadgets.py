"""Gadget 目录测试（P3）：结构与代码↔种子一致性。

Gadget 是"有适用版本 + 可验证"的机制条目，不是 payload 库：
每条都必须能回答"适用什么库、要什么入口、产生什么效果、怎么验证、为什么失败"。
"""
from __future__ import annotations

import json
import pathlib
import re

import pytest

from app.catalog import GADGETS, GADGET_IDS, PREDICATE_ARGS, PREDICATE_IDS, get_gadget, gadgets_for
from app.planner import default_graph

MIGRATION_DIR = pathlib.Path("/app/migration")
V15 = MIGRATION_DIR / "V15__p4_browser_gadgets.sql"


def test_nine_gadgets_across_six_ecosystems():
    assert len(GADGETS) == len(GADGET_IDS) == 9
    assert {g.ecosystem for g in GADGETS} == {
        "java", "php", "python", "dotnet", "node", "browser",
    }
    browser = gadgets_for("browser")
    assert {g.id for g in browser} == {"browser.dom_xss", "browser.electron_node_integration"}


def test_each_gadget_declares_libraries_and_verification():
    for g in GADGETS:
        assert g.libraries, f"{g.id} 必须写适用库/版本"
        assert g.verification.get("signal"), f"{g.id} 缺少验证信号"
        assert g.verification.get("control_required") is True, f"{g.id} 必须要求对照组"
        assert g.failure_reasons, f"{g.id} 缺少失败原因（搜索要靠它剪枝）"


def test_gadget_predicates_are_known():
    for g in GADGETS:
        for clause in g.preconditions + g.effects:
            assert clause["predicate"] in PREDICATE_IDS, f"{g.id}: 未登记谓词 {clause['predicate']}"
            for arg in (clause.get("args") or {}):
                assert arg in PREDICATE_ARGS[clause["predicate"]], f"{g.id}: {clause['predicate']}.{arg}"


def test_gadget_effects_are_reachable_in_graph():
    """gadget 的效果谓词必须能被图搜索用上（至少有一个原语产出同类效果）。"""
    graph = default_graph()
    for g in GADGETS:
        for effect in g.effects:
            assert graph.producers(effect["predicate"]), (
                f"{g.id} 的效果 {effect['predicate']} 没有原语能产出，图谱会断链"
            )


def test_lookup_helpers():
    assert get_gadget("java.cc6").ecosystem == "java"
    assert get_gadget("nope") is None
    assert len(gadgets_for("php")) == 2


def test_payload_shape():
    payload = get_gadget("java.cc6").as_payload()
    assert json.loads(json.dumps(payload))["verification"]["channel"] == "dns"


@pytest.mark.skipif(not V15.exists(), reason="migration 目录未挂载（仅容器内跑）")
def test_seed_matches_code():
    sql = V15.read_text(encoding="utf-8")
    block = sql.split("INSERT IGNORE INTO `attack_catalog`")[1].split(";")[0]
    seeded = set(re.findall(r"\('gadget','([a-z][a-z0-9_.]*)'", block))
    assert seeded == set(GADGET_IDS), (
        f"仅在 SQL {sorted(seeded - GADGET_IDS)}，仅在代码 {sorted(GADGET_IDS - seeded)}"
    )
