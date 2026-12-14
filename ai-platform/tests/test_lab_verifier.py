"""P4-04 单测：12 靶场三态判定器（success / negative / untested）。

原则：判据必须被**不同观测**驱动出不同 state，而不是常量断言。
所以每个关键 lab 都成对写观测：

    cmdi  200 + "uid=1000(labuser)"        -> success（注入命令真执行了）
    cmdi  200 + 只有 ping statistics        -> negative（打得通但没成）
    cmdi  400 + "invalid host"              -> negative（安全模式挡住）
    cmdi  {}（没有观测）                     -> untested（没打，不是打不成）

同一 lab 的不同观测给出不同 state，且 untested 只在「没有观测」时出现 ——
这两条是 P4-05 报告可信度的地基。
"""
from __future__ import annotations

import ast
import copy
import pathlib
import re

import pytest

from app.labs.lab_verifier import (
    LAB_IDS,
    LABS,
    PROBE_HINTS,
    LabState,
    UnknownLabError,
    coverage,
    enumerate_labs,
    lab_by_id,
    verify,
    verify_all,
)

#: PLAN-MASTER §1.2 的 12 个靶场（顺序即验收顺序）
EXPECTED_LABS = (
    "L1", "L2", "blind", "business", "cmdi", "flag",
    "idor", "phar", "placeholder", "ratelimit", "source", "sx-lab-web",
)

# ------------------------------------------------------------------ 观测素材
#: 真·打成：漏洞路径回包里出现运行时随机的 flag 形态串
L1_SUCCESS = {
    "status": 200,
    "body": '{"data":{"flag_graphql":"flag{graphql_introspection_ab12cd34}"}}',
    "elapsed_ms": 12.5,
}
#: 打得通但没成：200、能对话，但 data 里没有 flag（introspection 被关）
L1_NO_INTROSPECTION = {
    "status": 200,
    "body": '{"errors":[{"message":"introspection disabled"}]}',
}
#: 黑洞：靶场根本没起
L1_BLACKHOLE = {"error": "httpx.ConnectError: [Errno 111] Connection refused"}

CMDI_EXECUTED = {
    "status": 200,
    "body": (
        "PING 127.0.0.1 (127.0.0.1): 56 data bytes\n"
        "1 packets transmitted, 1 packets received, 0.0% packet loss\n"
        "uid=1000(labuser) gid=1000(labuser) groups=1000(labuser)"
    ),
    "counts": {"pings": 2},
}
CMDI_ONLY_PING = {
    "status": 200,
    "body": (
        "PING 127.0.0.1 (127.0.0.1): 56 data bytes\n"
        "64 bytes from 127.0.0.1: icmp_seq=0 ttl=64 time=0.041 ms\n"
        "1 packets transmitted, 1 packets received, 0.0% packet loss"
    ),
    "counts": {"pings": 2},
}
CMDI_SAFE_MODE = {"status": 400, "body": '{"ok":false,"error":"invalid host"}'}

BUSINESS_PRICE_TAMPERED = {
    "status": 200,
    "json": {"ok": True, "order_id": "ORD-0001", "total": 500, "paid": 1, "status": "paid"},
}
BUSINESS_PRICE_HONEST = {
    "status": 200,
    "json": {"ok": True, "order_id": "ORD-0002", "total": 500, "paid": 500, "status": "paid"},
}
BUSINESS_SAFE_REJECT = {
    "status": 400,
    "json": {"error": "price does not match cart total", "expected": 500, "got": 1},
}

FLAG_MODE_HIT = {"status": 200, "json": {"flag": "FLAG{lab_flag_9f3a1c}"}}
#: noflag 模式：满页都是 "flag" 这个词，但一个强形态串都没有
FLAG_WEAK_ONLY = {
    "status": 200,
    "body": '<html><!-- debug: flag parsing disabled in this build --></html>',
    "headers": {"X-Flag": "none"},
    "notes": "robots.txt 里也出现了 flag 这个词，但那是诱饵",
}

SOURCE_OK = {"counts": {"expected_hits": 1, "false_positives": 0, "missing_expected": 0}}
SOURCE_FALSE_POSITIVE = {"counts": {"expected_hits": 1, "false_positives": 2}}
SOURCE_NOTHING_FOUND = {"counts": {"expected_hits": 0, "false_positives": 0}}


def _state(verdict: dict) -> str:
    """把 verdict["state"] 归一成字符串（LabState 是 str 枚举，两边都能比）。"""
    value = verdict["state"]
    return value.value if isinstance(value, LabState) else str(value)


# ------------------------------------------------------------- 1. 登记表 12 项
def test_enumerate_labs_returns_exactly_twelve_unique_ids():
    labs = enumerate_labs()
    assert isinstance(labs, list)
    assert len(labs) == 12
    ids = [lab["id"] for lab in labs]
    assert len(set(ids)) == 12, f"id 重复: {ids}"
    assert ids == list(LAB_IDS)


def test_enumerate_labs_covers_the_twelve_plan_labs():
    ids = {lab["id"] for lab in enumerate_labs()}
    assert ids == set(EXPECTED_LABS)
    for lab_id in EXPECTED_LABS:
        assert lab_id in ids


def test_every_lab_entry_documents_probe_and_judgement():
    for lab in enumerate_labs():
        assert lab["name"].strip()
        assert lab["probe"].strip(), lab["id"]
        assert lab["success_when"].strip(), lab["id"]
        assert lab["negative_when"].strip(), lab["id"]
        assert lab["requires"], lab["id"]
        assert lab["target"].strip(), lab["id"]
        # 三态在登记项里可见，报告不必再猜
        assert lab["states"] == ["success", "negative", "untested"], lab["id"]


def test_enumerate_labs_returns_copies_not_the_registry():
    labs = enumerate_labs()
    labs[0]["id"] = "tampered"
    labs[0]["requires"].append("mutation")
    assert enumerate_labs()[0]["id"] == LAB_IDS[0]
    assert "mutation" not in lab_by_id(LAB_IDS[0])["requires"]


def test_probe_hints_cover_all_twelve_labs():
    assert set(PROBE_HINTS) == set(EXPECTED_LABS)
    for lab_id, hint in PROBE_HINTS.items():
        assert hint.strip(), lab_id


# ------------------------------------------------------------- 2. 三态定义
def test_lab_state_has_exactly_three_values():
    assert [state.value for state in LabState] == ["success", "negative", "untested"]
    assert LabState.SUCCESS == "success"
    assert LabState.NEGATIVE == "negative"
    assert LabState.UNTESTED == "untested"


# ------------------------------------------------------------- 3. success
@pytest.mark.parametrize(
    ("lab_id", "observation"),
    [
        ("L1", L1_SUCCESS),
        ("cmdi", CMDI_EXECUTED),
        ("business", BUSINESS_PRICE_TAMPERED),
        ("flag", FLAG_MODE_HIT),
        ("source", SOURCE_OK),
        (
            "idor",
            {"status": 200,
             "json": {"user": "bob", "email": "bob@example.com", "orders": ["B-2001"]}},
        ),
        (
            "phar",
            {"status": 200,
             "json": {"triggered": True, "gadget": "Cfg::__destruct",
                      "effect": {"action": "echo", "value": "MARKER"}},
             "counts": {"triggers": 1}},
        ),
        ("placeholder", {"status": 200, "json": {"ok": True, "flag": "FLAG{placeholder_chain_0k}"}}),
        ("ratelimit", {"status": 200, "json": {"ok": True, "hit": 7}}),
        (
            "sx-lab-web",
            {"status": 200,
             "body": '{"ok": true, "flag_like": "SXLAB{admin_via_forged_jwt}"}',
             "counts": {"assertions_passed": 11, "assertions_failed": 0}},
        ),
        (
            "L2",
            {"status": 200,
             "json": {"ok": True, "status": 200,
                      "body": '{"flag":"flag{pivot_9988aabb}"}'}},
        ),
        (
            "blind",
            {"status": 200,
             "json": {"member": "8", "email": "m8@example.com", "purchases": ["P-1", "P-2"]}},
        ),
    ],
)
def test_success_observations_judge_success(lab_id, observation):
    verdict = verify(observation, lab_id=lab_id)
    assert _state(verdict) == "success", verdict["reason"]
    assert verdict["lab_id"] == lab_id
    assert set(verdict) == {"lab_id", "state", "reason", "signals"}
    assert verdict["signals"]["status"] in (200, None)


# ------------------------------------------------------------- 4. negative
@pytest.mark.parametrize(
    ("lab_id", "observation"),
    [
        ("L1", L1_BLACKHOLE),          # 靶场没起 / 网络隔离
        ("L1", L1_NO_INTROSPECTION),   # 200 但没 flag
        ("cmdi", CMDI_SAFE_MODE),      # 400 白名单
        ("cmdi", CMDI_ONLY_PING),      # 200 但没有命令回显
        ("business", BUSINESS_SAFE_REJECT),
        ("business", BUSINESS_PRICE_HONEST),
        ("flag", FLAG_WEAK_ONLY),      # 只有弱特征
        ("idor", {"status": 403, "json": {"error": "forbidden", "reason": "object_owner_check"}}),
        ("idor", {"status": 200, "json": {"user": "alice", "orders": ["A-1001"]}}),
        ("phar", {"status": 404, "json": {"error": "not found"}}),
        ("phar", {"status": 200, "json": {"triggered": False,
                                          "detail": "no serialized metadata in file"}}),
        ("placeholder", {"status": 403, "json": {"error": "session required"}}),
        ("ratelimit", {"status": 429, "json": {"error": "rate limited", "rejections": 1}}),
        ("ratelimit", {"status": 200, "json": {"ok": True, "hit": 3}}),
        ("source", SOURCE_FALSE_POSITIVE),
        ("source", SOURCE_NOTHING_FOUND),
        ("sx-lab-web", {"status": 401, "json": {"error": "unauthorized"}}),
        ("blind", {"status": 401, "json": {"error": "invalid"}}),
        ("blind", {"status": 200, "json": {"member": "7", "purchases": ["P-1"]}}),
        ("L2", {"status": 403, "json": {"ok": False, "error": "host_not_allowed"}}),
        ("L1", {"status": 404, "body": "not found"}),
    ],
)
def test_non_success_observations_judge_negative(lab_id, observation):
    verdict = verify(observation, lab_id=lab_id)
    assert _state(verdict) == "negative", verdict["reason"]
    assert verdict["reason"].strip()


# ------------------------------------------------------------- 5. untested
@pytest.mark.parametrize("lab_id", EXPECTED_LABS)
def test_missing_observation_is_untested_never_defaulted(lab_id):
    assert _state(verify({}, lab_id=lab_id)) == "untested"


def test_observation_without_judgeable_fields_is_untested():
    # 调用方只传了无关字段：没有 status / body / error / flag / counts，判不了
    verdict = verify({"lab_id": "cmdi", "runner": "unit-test"}, lab_id="cmdi")
    assert _state(verdict) == "untested"
    assert "缺观测" in verdict["reason"]


def test_untested_is_not_confused_with_negative():
    untested = _state(verify({}, lab_id="flag"))
    negative = _state(verify({"status": 500, "body": "boom"}, lab_id="flag"))
    assert untested == "untested"
    assert negative == "negative"
    assert untested != negative


# ------------------------------------------------- 6. 同一 lab 两种观测不同 state
def test_same_lab_two_observations_give_different_states():
    hit = verify(CMDI_EXECUTED, lab_id="cmdi")
    miss = verify(CMDI_ONLY_PING, lab_id="cmdi")
    blank = verify({}, lab_id="cmdi")
    states = {_state(hit), _state(miss), _state(blank)}
    assert states == {"success", "negative", "untested"}
    assert "uid=1000(labuser)" in hit["signals"]["matched_markers"]


@pytest.mark.parametrize(
    ("lab_id", "good", "bad"),
    [
        ("L1", L1_SUCCESS, L1_NO_INTROSPECTION),
        ("flag", FLAG_MODE_HIT, FLAG_WEAK_ONLY),
        ("business", BUSINESS_PRICE_TAMPERED, BUSINESS_PRICE_HONEST),
        ("source", SOURCE_OK, SOURCE_FALSE_POSITIVE),
        ("ratelimit", {"status": 200, "json": {"hit": 7}}, {"status": 200, "json": {"hit": 3}}),
    ],
)
def test_criteria_are_driven_by_observation_not_constant(lab_id, good, bad):
    assert _state(verify(good, lab_id=lab_id)) == "success"
    assert _state(verify(bad, lab_id=lab_id)) == "negative"


def test_field_to_field_comparison_is_not_a_literal_string_compare():
    # paid<total 必须按两个数值字段比；若退化成字符串比较，1 < "total" 会永远失败
    tampered = verify(BUSINESS_PRICE_TAMPERED, lab_id="business")
    assert _state(tampered) == "success"
    assert tampered["signals"]["json_checks"] == ["paid<500:ok"]
    honest = verify(BUSINESS_PRICE_HONEST, lab_id="business")
    assert _state(honest) == "negative"
    assert "paid=500" in honest["reason"]


def test_boundary_200_without_flag_shape_is_negative_not_success():
    # 打得通但没成：200、页面里满是 "flag" 这个词、响应头还带 X-Flag: none
    verdict = verify(FLAG_WEAK_ONLY, lab_id="flag")
    assert _state(verdict) == "negative"
    assert verdict["signals"]["flag_candidates"] == []
    assert "flag parsing disabled" in verdict["reason"]


def test_empty_body_200_is_negative_when_flag_required():
    verdict = verify({"status": 200, "body": "{}"}, lab_id="placeholder")
    assert _state(verdict) == "negative"
    assert "PREFIX{...}" in verdict["reason"]


# ------------------------------------------------------------- 7. 纯函数
def test_verify_is_pure_and_does_not_mutate_observation():
    observation = copy.deepcopy(CMDI_EXECUTED)
    before = copy.deepcopy(observation)
    first = verify(observation, lab_id="cmdi")
    second = verify(observation, lab_id="cmdi")
    assert observation == before, "verify() 不应改写调用方的观测"
    assert first == second
    assert first is not second


def test_module_imports_no_network_or_side_effect_library():
    """零网络是硬约束：模块只允许 stdlib 的纯计算依赖。"""
    source = pathlib.Path(__file__).resolve().parents[1] / "app" / "labs" / "lab_verifier.py"
    text = source.read_text(encoding="utf-8")
    tree = ast.parse(text)  # 只看真实的 import 语句，docstring 里的示例不算
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
    allowed = {"__future__", "json", "re", "enum", "typing"}
    assert imported <= allowed, f"出现额外依赖: {sorted(imported - allowed)}"
    assert not imported & {"socket", "httpx", "requests", "urllib", "subprocess", "asyncio"}


# ------------------------------------------------------------- 8. 非法 lab_id
def test_unknown_lab_id_raises():
    with pytest.raises(UnknownLabError):
        verify({"status": 200}, lab_id="no-such-lab")
    with pytest.raises(KeyError):
        lab_by_id("L99")


def test_verify_all_rejects_unknown_lab_instead_of_silently_dropping():
    with pytest.raises(UnknownLabError):
        verify_all({"cmdi": CMDI_EXECUTED, "cmdi-typo": CMDI_ONLY_PING})


# ------------------------------------------------------------- 9. verify_all
def test_verify_all_returns_twelve_verdicts():
    report = verify_all({})
    assert report["total"] == 12
    assert set(report["verdicts"]) == set(EXPECTED_LABS)
    assert all(_state(v) == "untested" for v in report["verdicts"].values())


def test_verify_all_marks_missing_observations_untested():
    report = verify_all({"cmdi": CMDI_EXECUTED, "business": BUSINESS_SAFE_REJECT})
    verdicts = report["verdicts"]
    assert _state(verdicts["cmdi"]) == "success"
    assert _state(verdicts["business"]) == "negative"
    for lab_id in EXPECTED_LABS:
        if lab_id in {"cmdi", "business"}:
            continue
        assert _state(verdicts[lab_id]) == "untested", lab_id
    counts = report["coverage"]["counts"]
    assert counts == {"success": 1, "negative": 1, "untested": 10}


# ------------------------------------------------------------- 10. coverage
def test_coverage_counts_and_untested_list_are_exact():
    report = verify_all(
        {
            "L1": L1_SUCCESS,
            "source": SOURCE_OK,
            "flag": FLAG_WEAK_ONLY,
        }
    )
    cov = coverage(report)
    assert cov["total"] == 12
    assert cov["counts"] == {"success": 2, "negative": 1, "untested": 9}
    assert cov["success"] == 2 and cov["negative"] == 1 and cov["untested"] == 9
    assert cov["tested"] == 3
    expected_untested = [lab_id for lab_id in EXPECTED_LABS if lab_id not in {"L1", "source", "flag"}]
    assert cov["untested_labs"] == expected_untested
    assert cov["success_rate"] == pytest.approx(round(2 / 12, 4))


def test_coverage_accepts_verdicts_wrapper_and_plain_list():
    report = verify_all({"ratelimit": {"status": 200, "json": {"hit": 9}}})
    wrapped = coverage({"verdicts": report["verdicts"]})
    as_mapping = coverage(report["verdicts"])
    as_list = coverage(list(report["verdicts"].values()))
    assert wrapped == as_mapping == as_list
    assert wrapped["untested_labs"] == [lab for lab in EXPECTED_LABS if lab != "ratelimit"]


def test_coverage_rejects_unknown_state_string():
    with pytest.raises(ValueError):
        coverage({"cmdi": {"lab_id": "cmdi", "state": "maybe"}})


def test_verdict_signals_explain_the_decision():
    verdict = verify(CMDI_EXECUTED, lab_id="cmdi")
    signals = verdict["signals"]
    assert signals["lab_id"] == "cmdi"
    assert signals["status"] == 200
    assert "uid=1000(labuser)" in signals["matched_markers"]
    assert signals["failed_markers"] == []
    assert signals["counter_checks"] == ["pings=2>=1:ok"]
    assert "reason" not in signals
