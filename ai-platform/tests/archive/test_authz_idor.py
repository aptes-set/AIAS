# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.idor。
# 对应能力现由 **能力缺口**：会话越权（IDOR）比对未随 P12 迁入 authz_tools，需新写 idor 判定才能恢复覆盖；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 · 4.1 IDOR 双会话对照单测（离线）。"""
from app.agents.authz import idor


def test_find_object_refs_numeric_and_uuid():
    refs = idor.find_object_refs("http://t/api/orders/1001/items and /u/550e8400-e29b-41d4-a716-446655440000")
    kinds = {(r.kind, r.value) for r in refs}
    assert ("numeric", "1001") in kinds
    assert ("uuid", "550e8400-e29b-41d4-a716-446655440000") in kinds


def test_find_object_refs_query_param():
    refs = idor.find_object_refs("http://t/api/user?userId=42&x=1")
    assert any(r.kind == "param" and r.value == "42" and r.param == "userId" for r in refs)


def test_candidate_variants():
    assert "1002" in idor.candidate_variants("1001")
    assert "1000" in idor.candidate_variants("1001")
    assert idor.candidate_variants("abc") == []


def test_replace_object_ref_path_and_query():
    assert idor.replace_object_ref("http://t/api/orders/1001", "1001", "1002") == \
        "http://t/api/orders/1002"
    assert idor.replace_object_ref("http://t/u?id=1001&x=1", "1001", "1002") == \
        "http://t/u?id=1002&x=1"


def test_judge_success_with_marker():
    attack = {"status": 200, "body": '{"owner":"victim1","order":9}', "exchange_id": "ex-1"}
    control = {"status": 403, "body": "forbidden"}
    verdict, conf, note = idor.judge(attack, control, victim_marker="victim1")
    assert verdict == "success" and conf >= 0.9


def test_judge_success_when_control_lacks_marker():
    attack = {"status": 200, "body": '{"owner":"victim1"}'}
    control = {"status": 200, "body": '{"owner":"attacker"}'}
    verdict, conf, _ = idor.judge(attack, control, victim_marker="victim1")
    assert verdict == "success" and conf >= 0.85


def test_judge_fail_when_denied():
    for status in (401, 403):
        verdict, _, _ = idor.judge({"status": status}, {"status": 200}, victim_marker="v")
        assert verdict == "fail"
    verdict, _, _ = idor.judge(
        {"status": 302, "headers": {"Location": "https://t/login"}}, {"status": 200}
    )
    assert verdict == "fail"


def test_judge_fail_when_404_or_identical():
    assert idor.judge({"status": 404}, {"status": 200})[0] == "fail"
    same = {"status": 200, "body": "same"}
    assert idor.judge(same, dict(same))[0] == "fail"


def test_judge_uncertain_without_marker():
    attack = {"status": 200, "body": "A"}
    control = {"status": 403, "body": "no"}
    verdict, conf, _ = idor.judge(attack, control)
    assert verdict == "uncertain"
    assert conf < 0.6


def test_judge_marker_present_in_both_is_uncertain():
    attack = {"status": 200, "body": "shared"}
    control = {"status": 200, "body": "shared"}
    assert idor.judge(attack, control, victim_marker="shared")[0] == "uncertain"


def test_build_steps_has_two_hops():
    steps = idor.build_steps(
        victim_url="http://t/o/2", attacker_session="s-a",
        own_url="http://t/o/1", own_session="s-a",
    )
    assert len(steps) == 2
    assert steps[0]["args"]["url"].endswith("/2")
    assert steps[0]["args"]["sessionId"] == "s-a"
    assert steps[1]["args"]["label"] == "idor:control"


def test_plan_from_signal():
    out = idor.plan(
        "GET http://t/api/orders/1001 -> 200 order detail",
        attacker_session="s-a", own_session="s-b", victim_marker="victim",
    )
    assert out["ok"] is True
    assert out["ref"]["value"] == "1001"
    assert out["victim_url"].endswith("/1002")
    assert len(out["steps"]) == 2
    assert out["judge"]["kind"] == "idor"


def test_plan_without_sessions_still_has_control_step():
    """没有显式双账号时，对照请求用当前会话发出（否则无法判定）。"""
    out = idor.plan("GET http://t/api/orders/1001 越权", victim_marker="victim")
    assert out["ok"] is True
    assert len(out["steps"]) == 2
    assert out["steps"][1]["args"]["label"] == "idor:control"


def test_plan_requires_url_and_ref():
    assert idor.plan("no url")["ok"] is False
    assert idor.plan("http://t/api/static/page")["ok"] is False
