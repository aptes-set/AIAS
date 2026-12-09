# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.business.judges。
# 对应能力现由 app/agent/logic_tools.py（judge_state_space / judge_race / judge_amount_tamper / judge_idempotency），覆盖见 tests/test_logic_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 业务判定：状态绕过 / 重复 / 不变量 / 金额 / 数量 / 越权赋值。"""
from app.agents.business.judges import judge_business, judge_invariant


def test_state_skip_judgement():
    assert judge_business("state_skip", [{"status": 200, "body": "ok"}])[0] == "success"
    assert judge_business("state_skip", [{"status": 409, "body": "invalid state"}])[0] == "fail"
    assert judge_business("state_skip", [{"status": 400, "body": "bad request"}])[0] == "uncertain"
    assert judge_business("state_skip", [{"status": 403}])[0] == "fail"


def test_duplicate_judgement():
    first = {"status": 200, "body": "ok"}
    assert judge_business("duplicate", [first, {"status": 200, "body": "ok"}])[0] == "success"
    assert judge_business("duplicate", [first, {"status": 409, "body": "already processed"}])[0] == "fail"
    assert judge_business("duplicate", [{"status": 500}, {"status": 200}])[0] == "uncertain"


def test_invariant_balance_increase():
    before = {"status": 200, "body": '{"balance": 100}'}
    action = {"status": 200, "body": '{"ok": true}'}
    after = {"status": 200, "body": '{"balance": 200}'}
    verdict, conf, _ = judge_invariant([before, action, after], {"field": "balance"})
    assert verdict == "success" and conf >= 0.8


def test_invariant_balance_negative():
    before = {"status": 200, "body": '{"balance": 100}'}
    action = {"status": 200, "body": "ok"}
    after = {"status": 200, "body": '{"balance": -20}'}
    assert judge_invariant([before, action, after], {"field": "balance"})[0] == "success"


def test_invariant_no_violation():
    before = {"status": 200, "body": '{"balance": 100}'}
    action = {"status": 200, "body": "ok"}
    after = {"status": 200, "body": '{"balance": 80}'}
    assert judge_invariant([before, action, after], {"field": "balance"})[0] == "fail"


def test_invariant_action_rejected_or_missing_field():
    assert judge_invariant([{"status": 403}], {"field": "balance"})[0] == "fail"
    assert judge_invariant([{"status": 200, "body": "ok"}], {"field": "balance"})[0] == "uncertain"


def test_negative_amount_single_response():
    assert judge_business("negative_amount", [{"status": 200, "body": '{"amount": -5}'}])[0] == "success"
    assert judge_business("negative_amount", [{"status": 200, "body": '{"amount": 5}'}])[0] == "fail"


def test_amount_mismatch():
    create = {"status": 200, "body": '{"amount": 100}'}
    pay = {"status": 200, "body": '{"paid": 0.01, "status": "succeeded"}'}
    verdict, conf, _ = judge_business("amount_mismatch", [create, pay])
    assert verdict == "success" and conf >= 0.8

    assert judge_business("amount_mismatch", [{"status": 400}])[0] == "fail"
    uncertain = judge_business("amount_mismatch",
                               [{"status": 200, "body": '{"amount": 100}'},
                                {"status": 200, "body": '{"status": "ok"}'}])
    assert uncertain[0] == "uncertain"


def test_quantity_judgement():
    assert judge_business("quantity", [{"status": 200, "body": '{"quantity": -1}'}])[0] == "success"
    assert judge_business("quantity", [{"status": 400, "body": "invalid quantity"}])[0] == "fail"


def test_role_bound():
    upd = {"status": 200, "body": "ok"}
    check_ok = {"status": 200, "body": '{"role": "admin"}'}
    check_no = {"status": 200, "body": '{"role": "user"}'}
    assert judge_business("role_bound", [upd, check_ok])[0] == "success"
    assert judge_business("role_bound", [upd, check_no])[0] == "fail"
    assert judge_business("role_bound", [{"status": 403}, check_ok])[0] == "fail"


def test_unknown_kind():
    assert judge_business("nope", [{"status": 200}])[0] == "uncertain"
