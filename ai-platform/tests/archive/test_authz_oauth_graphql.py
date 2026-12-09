# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.oauth / graphql。
# 对应能力现由 app/agent/authz_tools.py 的 oauth_flow_map 与 graphql_schema_dump；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 · 4.3/4.4 OAuth 与 GraphQL 验证单测（离线）。"""
import json

from app.agents.authz import graphql as G
from app.agents.authz import oauth as O

AUTH_URL = (
    "https://idp.example.com/oauth/authorize?response_type=code&client_id=app1"
    "&redirect_uri=https%3A%2F%2Fapp.example.com%2Fcb&state=xyz&scope=openid"
    "&code_challenge=abc123&code_challenge_method=S256"
)


# ---------------- 查询串工具 ----------------

def test_query_helpers():
    assert O.query_params(AUTH_URL)["client_id"] == "app1"
    changed = O.set_query(AUTH_URL, redirect_uri="https://evil.example/cb")
    assert "evil.example" in changed
    dropped = O.drop_query(AUTH_URL, "state", "code_challenge")
    assert "state=" not in dropped and "code_challenge=" not in dropped


def test_extract_authorize_url_prefers_scored():
    text = f"login at https://app.example.com/login then {AUTH_URL}"
    assert O.extract_authorize_url(text) == AUTH_URL


# ---------------- redirect_uri ----------------

def test_judge_redirect_success_with_code():
    resp = {"status": 302, "headers": {"Location": "https://evil.example/cb?code=abc"}}
    verdict, conf, _ = O.judge_redirect_uri(resp, evil_host="evil.example")
    assert verdict == "success" and conf >= 0.85


def test_judge_redirect_uncertain_without_code():
    resp = {"status": 302, "headers": {"Location": "https://evil.example/cb"}}
    assert O.judge_redirect_uri(resp, evil_host="evil.example")[0] == "uncertain"


def test_judge_redirect_fail_when_stays_on_origin():
    resp = {"status": 302, "headers": {"Location": "https://app.example.com/cb?code=1"}}
    assert O.judge_redirect_uri(resp, evil_host="evil.example")[0] == "fail"


def test_judge_redirect_fail_on_400():
    resp = {"status": 400, "body": "invalid_request: redirect_uri mismatch"}
    assert O.judge_redirect_uri(resp)[0] == "fail"


# ---------------- state / implicit / pkce ----------------

def test_judge_state_success_and_fail():
    ok = {"status": 302, "headers": {"Location": "https://app.example.com/cb?code=1"}}
    assert O.judge_state(ok, state_was_present=True)[0] == "success"
    no = {"status": 400, "body": "invalid state"}
    assert O.judge_state(no)[0] == "fail"


def test_judge_implicit():
    ok = {"status": 302, "headers": {"Location": "https://app/cb#access_token=1&token_type=bearer"}}
    assert O.judge_implicit(ok)[0] == "success"
    no = {"status": 302, "headers": {"Location": "https://app/cb?error=unsupported_response_type"}}
    assert O.judge_implicit(no)[0] == "fail"


def test_judge_pkce():
    ok = {"status": 302, "headers": {"Location": "https://app/cb?code=1"}}
    assert O.judge_pkce(ok, challenge_was_present=True)[0] == "success"
    no = {"status": 400, "body": "code_challenge required"}
    assert O.judge_pkce(no, challenge_was_present=True)[0] == "fail"


def test_oauth_plan_branches():
    out = O.plan(AUTH_URL, evil_host="evil.example", attacker_session="s-a")
    assert out["ok"] is True
    ids = {b["id"] for b in out["branches"]}
    assert ids == {"oauth-redirect-uri", "oauth-state", "oauth-implicit", "oauth-pkce"}
    redirect = next(b for b in out["branches"] if b["id"] == "oauth-redirect-uri")
    assert "evil.example" in redirect["args"]["url"]
    assert redirect["args"]["followRedirects"] is False


def test_oauth_plan_without_url():
    assert O.plan("nothing here")["ok"] is False


# ---------------- GraphQL ----------------

def test_graphql_query_builders():
    assert "__schema" in G.INTROSPECTION_QUERY
    aliased = G.alias_query(count=5)
    assert aliased.count(":__typename") == 5
    assert G.depth_query(3).count("{") == 3


def test_judge_introspection():
    ok = {"status": 200, "body": json.dumps({"data": {"__schema": {"queryType": {"name": "Query"}}}})}
    assert G.judge_introspection(ok)[0] == "success"
    disabled = {"status": 200, "body": "Introspection is disabled by policy"}
    assert G.judge_introspection(disabled)[0] == "fail"
    errors = {"status": 200, "body": json.dumps({"errors": [{"message": "forbidden"}]})}
    assert G.judge_introspection(errors)[0] == "fail"


def test_judge_alias_batch():
    body = json.dumps({"data": {f"a{i}": "Query" for i in range(20)}})
    ok = {"status": 200, "body": body}
    assert G.judge_alias_batch(ok, expect_aliases=20)[0] == "success"
    err = {"status": 200, "body": json.dumps({"errors": [{"message": "too many aliases"}]})}
    assert G.judge_alias_batch(err)[0] == "fail"


def test_judge_depth():
    ok = {"status": 200, "body": json.dumps({"data": {"__typename": "Query"}})}
    assert G.judge_depth(ok, depth=8)[0] == "success"
    limited = {"status": 200, "body": json.dumps(
        {"errors": [{"message": "max query depth exceeded"}]})}
    assert G.judge_depth(limited)[0] == "fail"


def test_graphql_plan():
    out = G.plan("https://api.example.com/graphql 返回 GraphQL 错误")
    assert out["ok"] is True
    assert len(out["branches"]) == 3
    body = json.loads(out["branches"][0]["args"]["body"])
    assert "__schema" in body["query"]


def test_graphql_plan_without_endpoint():
    assert G.plan("just a normal page")["ok"] is False
