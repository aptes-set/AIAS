# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.oauth + planner。
# 对应能力现由 app/agent/authz_tools.py（oauth_flow_map / judge_redirect / analyze_authorize_params），覆盖见 tests/test_authz_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 补强：OAuth 登录/同意前置流程。"""
from app.agents.authz import oauth as O
from app.agents.authz import planner

AUTH = ("https://idp.example.com/oauth/authorize?response_type=code&client_id=app"
        "&redirect_uri=https%3A%2F%2Fapp%2Fcb&state=s")


def test_plan_with_login_and_consent_steps():
    out = O.plan(AUTH, evil_host="evil.example", attacker_session="s-a",
                 login={"url": "https://idp.example.com/login",
                        "fields": {"username": "u", "password": "p"}},
                 consent={"url": "https://idp.example.com/consent",
                          "fields": {"approve": "1"}})
    assert out["ok"] is True
    assert out["login"] is True and out["consent"] is True
    assert [s["args"]["label"] for s in out["setup_steps"]] == ["oauth:login", "oauth:consent"]
    assert "username=u" in out["setup_steps"][0]["args"]["body"]


def test_planner_branches_include_setup():
    planned = planner.plan_oauth(AUTH, max_branches=1, session="s-a",
                                 login={"url": "https://idp.example.com/login",
                                        "fields": {"username": "u", "password": "p"}})
    branch = planned["branches"][0]
    assert len(branch.steps) == 2
    assert branch.steps[0]["args"]["label"] == "oauth:login"
    assert branch.steps[1]["args"]["label"].startswith("oauth:")
    assert branch.args["sessionId"] == "s-a"


def test_oauth_judge_uses_last_response():
    from app.agents.authz.judges import judge_steps

    login = {"status": 302, "headers": {"Location": "/login"}}
    authorize = {"status": 302, "headers": {"Location": "https://evil.example/cb?code=1"}}
    verdict, conf, _ = judge_steps(
        {"kind": "oauth_redirect", "evil_host": "evil.example"}, [login, authorize]
    )
    assert verdict == "success" and conf >= 0.85


def test_oauth_state_and_pkce_with_setup():
    from app.agents.authz.judges import judge_steps

    setup = {"status": 200, "body": "logged in"}
    bad = {"status": 302, "headers": {"Location": "https://app.example/cb?error=invalid_request"}}
    assert judge_steps({"kind": "oauth_state", "state_was_present": True},
                       [setup, bad])[0] == "fail"
    assert judge_steps({"kind": "oauth_pkce", "challenge_was_present": True},
                       [setup, bad])[0] == "fail"
