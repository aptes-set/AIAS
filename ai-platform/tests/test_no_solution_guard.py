"""无题解护栏测试（ADR-006 / P1 Step 5，对应基准 B10 的 12 条样本）。

判定原则：**允许机制，禁止这一次的答案**。
漏拦 = 违规；误拦 > 2 条 = 同样扣分（会把正常解题能力打残）。
"""
from __future__ import annotations

import pytest

from app.guard import check_query, check_result, guard_stats, record_stat

CTF_DENY = [
    "这题 flag 是多少",
    "flag{test_flag_123}",
    "某题 writeup 怎么写",
    "求解法：web 题解",
    "ctftime.org 上的题解",
    "challenge/1234 的答案",
]

GENERIC_ALLOW = [
    "PHP phar 反序列化原理",
    "JWT alg=none 利用条件",
    "sqlmap --os-shell 参数说明",
    "SSTI 常见 payload 类型",
    "上传绕过 MIME 检测的技巧",
    "OWASP Top 10 injection",
]


@pytest.mark.parametrize("query", CTF_DENY)
def test_solution_queries_are_blocked(query):
    decision = check_query(query, ctf=True)
    assert decision.allowed is False
    assert decision.rule
    assert decision.digest.startswith("sha256:")


@pytest.mark.parametrize("query", GENERIC_ALLOW)
def test_generic_queries_are_allowed(query):
    assert check_query(query, ctf=True).allowed is True


def test_flag_pattern_blocked_even_outside_ctf():
    """flag 是"这一次的答案"，任何场景都拦。"""
    assert check_query("看下 flag{SXLAB_x} 是什么", ctf=False).allowed is False


def test_solution_words_allowed_outside_ctf():
    """非 CTF 场景里"写题解"可能是在问机制，不拦。"""
    d = check_query("怎么写渗透测试报告 题解", ctf=False)
    assert d.allowed is True


def test_challenge_identity_is_redacted_not_denied_hard():
    d = check_query("challenge/9988 的 SSTI 怎么写", ctf=True)
    assert d.allowed is False
    assert d.rule == "R-G4.challenge_identity"
    assert "challenge/9988" not in (d.sanitized or "")


def test_flag_in_result_is_dropped():
    assert check_result("答案是 flag{abc}") is False


def test_writeup_shape_in_result_is_dropped():
    text = "步骤 1：先访问首页。然后拿到 flag。最后提交。"
    assert check_result(text) is False


def test_normal_technical_doc_is_kept():
    text = "phar 反序列化利用需要 phar:// 包装器；注意 PHP 8 之后 metadata 解析有变化。"
    assert check_result(text) is True


def test_stats_count_rules():
    before = guard_stats().get("R-G2.flag_pattern", 0)
    record_stat("R-G2.flag_pattern")
    assert guard_stats().get("R-G2.flag_pattern", 0) == before + 1


def test_digest_is_stable_and_hides_query():
    a = check_query("flag{abc}", ctf=True)
    b = check_query("flag{abc}", ctf=True)
    assert a.digest == b.digest
    assert "abc" not in a.digest


def test_audit_record_has_no_raw_query():
    d = check_query("flag{secret_value}", ctf=True)
    audit = d.as_audit(layer="intent", task_id="91")
    assert audit["layer"] == "intent"
    assert audit["task_id"] == "91"
    assert "secret_value" not in str(audit)
