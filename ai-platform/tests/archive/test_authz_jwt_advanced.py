# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.jwt_toolkit（forge_*）+ planner。
# 对应能力现由 app/agent/authz_tools.py 的 jwt_forge，覆盖见 tests/test_authz_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 补强：JWT 弱密钥扩展 / RS→HS 混淆 / kid 主动探针。"""
import hashlib
import hmac
import json
import time

from app.agents.authz import jwt_toolkit as J
from app.agents.authz import planner


def make_token(header=None, claims=None, key="secret", alg="HS256"):
    h = {"alg": alg, "typ": "JWT", **(header or {})}
    c = {"sub": "1", "role": "user", "exp": int(time.time()) + 3600, **(claims or {})}
    si = f"{J.b64url_encode(json.dumps(h).encode())}.{J.b64url_encode(json.dumps(c).encode())}"
    if alg.lower() == "none":
        sig = ""
    elif alg.upper().startswith(("RS", "ES", "PS")):
        sig = "c2lnbmF0dXJl"  # 非对称签名占位（本测试不校验 RSA）
    else:
        sig = J.sign_hmac(si, key, alg)
    return f"{si}.{sig}"


def test_weak_key_dictionary_expanded():
    assert len(J.DEFAULT_WEAK_KEYS) >= 100
    info = J.analyze(make_token(key="Passw0rd!"))
    assert info["weak_key"] == "Passw0rd!"


def test_forge_rs_hs_signature_is_hmac_with_pem():
    tok = make_token(alg="RS256")
    pem = "-----BEGIN PUBLIC KEY-----\nMIIB\n-----END PUBLIC KEY-----"
    forged = J.forge_rs_hs(tok, pem)
    parts = J.parse(forged)
    assert parts.alg == "HS256"
    expected = J.b64url_encode(
        hmac.new(pem.encode(), parts.signing_input.encode("ascii"), hashlib.sha256).digest()
    )
    assert parts.signature_b64 == expected


def test_forge_kid_variants():
    tok = make_token(header={"kid": "key-1"})
    traversal = J.forge_kid(tok, J.KID_PAYLOADS[0])
    assert J.parse(traversal).kid == J.KID_PAYLOADS[0]
    assert J.parse(traversal).alg == "none"
    signed = J.forge_kid(tok, "k2", key="secret")
    assert J.parse(signed).alg == "HS256"
    assert J.crack_weak_key(signed) == "secret"
    empty = J.forge_kid(tok, "")
    assert J.parse(empty).kid == ""


def test_analyze_kid_and_public_key_samples():
    tok = make_token(header={"kid": "key-1"})
    pem = "-----BEGIN PUBLIC KEY-----\nABC\n-----END PUBLIC KEY-----"
    info = J.analyze(tok, public_key=pem)
    assert "kid_traversal" in info["forged"]
    assert "kid_empty" in info["forged"]
    assert "rs_hs" in info["forged"]
    ids = {i["id"] for i in info["issues"]}
    assert "kid-injection" in ids or "privilege-claims" in ids


def test_plan_jwt_with_public_key_and_kid():
    tok = make_token(header={"kid": "key-1"})
    pem = "-----BEGIN PUBLIC KEY-----\nABC\n-----END PUBLIC KEY-----"
    out = planner.plan_jwt(
        f"GET https://api.example.com/me Authorization: Bearer {tok}",
        public_key=pem, jku_url="https://evil.example/jwks.json",
        max_branches=6,
    )
    labels = {b.args["label"] for b in out["branches"]}
    assert any("jwt:rs_hs" == x for x in labels)
    assert any("jwt:kid_traversal" == x for x in labels)
    assert any("jwt:jku_inject" == x for x in labels)
    assert all(b.judge["kind"] == "jwt" for b in out["branches"])


def test_forge_jku_header():
    tok = make_token()
    forged = J.forge_jku(tok, "https://evil.example/jwks.json", key="secret")
    parts = J.parse(forged)
    assert parts.header["jku"] == "https://evil.example/jwks.json"
    assert parts.alg == "HS256"
    assert J.crack_weak_key(forged) == "secret"
