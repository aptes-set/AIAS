# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.mechanism_library / branches / attack_tree。
# 对应能力现由 app/mechanisms/catalog.py（normalize_mechanism / select_mechanisms / load_catalog），覆盖见 tests/test_p12d_mechanisms_platform.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-2 1.6 机制-信号关联库测试。"""
import pytest

from app.agents.mechanism_library import (
    PATTERNS,
    branch_types_for,
    match,
    rule_context_for,
)
from app.agents.branches import BRANCH_TYPES
from app.agents.attack_tree import TACTICS


def test_seed_has_at_least_20_patterns():
    assert len(PATTERNS) >= 20


def test_all_patterns_have_valid_enums():
    tactics = {t[0] for t in TACTICS}
    for p in PATTERNS:
        assert p.branch_type in BRANCH_TYPES, p.pattern_id
        assert p.tactic in tactics, p.pattern_id
        assert p.keywords, p.pattern_id
        assert p.severity in {"critical", "high", "medium", "low", "info"}


def test_match_sql_error():
    hits = match("GET /product?id=1' -> You have an error in your SQL syntax")
    assert hits and hits[0]["pattern_id"] == "sqli-error"
    assert hits[0]["rule_confidence"] > 0.6


def test_match_race_and_business():
    hits = match("并发提交优惠券，重复核销成功 7 次")
    ids = {h["pattern_id"] for h in hits}
    assert "race-condition" in ids or "business-logic" in ids


def test_match_redis_unauth():
    hits = match("redis 6379 未授权 PING 返回 PONG")
    assert hits[0]["pattern_id"] == "redis-unauth"
    assert hits[0]["branch_type"] == "protocol"


def test_no_match_returns_empty():
    assert match("完全无关的一段文本，没有安全信号") == []
    assert rule_context_for("无关文本") == {"matched": False}


def test_rule_context_shape():
    rc = rule_context_for("SMB 445 空会话可读共享")
    assert rc["matched"] is True
    assert rc["pattern_id"] in {"smb-null-session", "weak-password"}
    assert rc["branch_type"] in BRANCH_TYPES
    assert 0.0 <= rc["confidence"] <= 1.0


def test_branch_types_for_dedup():
    types = branch_types_for("越权 idor 与 sql 注入 混合信号")
    assert len(types) == len(set(types))
    assert types
