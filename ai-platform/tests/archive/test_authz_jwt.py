# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.jwt_toolkit。
# 对应能力现由 app/agent/authz_tools.py（decode_jwt / analyze_claims / judge_alg_none / judge_kid_traversal / judge_weak_hmac），覆盖见 tests/test_authz_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 · 4.2 JWT 工具链单测（离线，无网络）。"""
import json
import time

import pytest

from app.agents.authz import jwt_toolkit as J


def make_token(claims=None, header=None, key="secret", alg="HS256"):
    h = {"alg": alg, "typ": "JWT", **(header or {})}
    c = {"sub": "1", "role": "user", "exp": int(time.time()) + 3600, **(claims or {})}
    si = f"{J.b64url_encode(json.dumps(h).encode())}.{J.b64url_encode(json.dumps(c).encode())}"
    sig = J.sign_hmac(si, key, alg) if alg.lower() != "none" else ""
    return f"{si}.{sig}"


def test_parse_and_looks_like():
    tok = make_token()
    assert J.looks_like_jwt(tok)
    parts = J.parse(tok)
    assert parts.alg == "HS256"
    assert parts.claims["sub"] == "1"
    assert parts.signature_b64


def test_parse_rejects_garbage():
    with pytest.raises(J.JwtError):
        J.parse("not-a-token")
    with pytest.raises(J.JwtError):
        J.parse("a.b.c")
    # 合法 base64 但不是 JSON：必须收敛成 JwtError 而不是 UnicodeDecodeError
    with pytest.raises(J.JwtError):
        J.parse("not.a.jwt")
    assert J.analyze("not.a.jwt")["valid"] is False


def test_find_jwts_dedup_and_order():
    a, b = make_token(), make_token({"sub": "2"})
    text = f"Authorization: Bearer {a}; cookie={b}; again {a}"
    found = J.find_jwts(text)
    assert found == [a, b]


def test_analyze_alg_none():
    tok = J.forge_alg_none(make_token())
    info = J.analyze(tok, now=time.time())
    ids = {i["id"] for i in info["issues"]}
    assert "alg-none" in ids
    assert info["worst_severity"] == "critical"
    assert "alg_none" in info["forged"]


def test_analyze_weak_key_hit():
    info = J.analyze(make_token(), now=time.time())
    assert info["weak_key"] == "secret"
    assert any(i["id"] == "weak-hmac-key" for i in info["issues"])
    assert "hs256_weak_key" in info["forged"]


def test_analyze_strong_key_not_cracked():
    key = "k" * 48 + "-not-in-wordlist"
    info = J.analyze(make_token(key=key), now=time.time())
    assert info["weak_key"] is None
    assert not any(i["id"] == "weak-hmac-key" for i in info["issues"])


def test_analyze_kid_and_jku():
    tok = make_token(header={"kid": "../../etc/passwd", "jku": "https://evil.example/jwks.json"})
    ids = {i["id"] for i in J.analyze(tok, now=time.time())["issues"]}
    assert "kid-injection" in ids
    assert "jku-external" in ids


def test_analyze_exp_claims():
    expired = J.analyze(make_token({"exp": int(time.time()) - 10}), now=time.time())
    assert expired["expired"] is True
    no_exp = make_token({"exp": None})
    # exp=None 仍会出现在 claims；构造真正缺失的 token
    import base64
    h64 = J.b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    c64 = J.b64url_encode(json.dumps({"sub": "1"}).encode())
    si = f"{h64}.{c64}"
    tok = f"{si}.{J.sign_hmac(si, 'secret')}"
    missing = J.analyze(tok, now=time.time())
    assert missing["has_exp"] is False
    assert any(i["id"] == "no-exp" for i in missing["issues"])


def test_forged_samples_decode_and_carry_patch():
    tok = make_token()
    none_tok = J.forge_alg_none(tok, {"role": "admin"})
    parts = J.parse(none_tok)
    assert parts.alg == "none"
    assert parts.claims["role"] == "admin"
    assert parts.signature_b64 == ""

    resigned = J.forge_hmac(tok, "secret", claims_patch={"is_admin": True})
    assert J.parse(resigned).claims["is_admin"] is True
    assert J.crack_weak_key(resigned) == "secret"


def test_plan_jwt_builds_branches():
    from app.agents.authz import planner

    tok = make_token()
    out = planner.plan_jwt(f"GET https://api.example.com/me Authorization: Bearer {tok}")
    assert out["ok"] is True
    assert out["branches"]
    b = out["branches"][0]
    assert b.branch_type == "authz"
    assert b.judge["kind"] == "jwt"
    assert b.args["headers"]["Authorization"].startswith("Bearer eyJ")


def test_plan_jwt_requires_token_and_url():
    from app.agents.authz import planner

    assert planner.plan_jwt("no token here")["ok"] is False
    tok = make_token()
    out = planner.plan_jwt(f"Bearer {tok}")
    assert out["ok"] is False
    assert "URL" in out["reason"]
