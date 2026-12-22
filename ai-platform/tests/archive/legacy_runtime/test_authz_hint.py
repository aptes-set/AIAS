"""Unit tests for the authz hint detector (frontend contract).

The hint drives the "add a second account" panel in the UI (Phase 1.2), so the
trigger conditions are pinned here: capability, claim wording, and object-id
endpoints.  A false negative means the UI never offers the second account; a
false positive means the panel nags on every ordinary recon step.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.runtime.authz_hint import detect_authz_need, endpoint_with_object_id


def frame(**kwargs):
    base = {
        "required_capability": "recon.http",
        "claim": "",
        "next_action": "",
        "gap": "",
        "args_hint": {},
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_capability_authz_idor_triggers():
    hint = detect_authz_need(frame(required_capability="authz.idor"))
    assert hint is not None
    assert "authz.idor" in hint["reason"]
    assert hint["suggested"] == "add_second_session"


@pytest.mark.parametrize(
    "claim",
    [
        "怀疑存在越权，需要验证对象级授权",
        "检查 IDOR：用户 A 能否读取用户 B 的订单",
        "水平权限问题",
        "可能的 BOLA 缺陷",
    ],
)
def test_claim_wording_triggers(claim):
    assert detect_authz_need(frame(claim=claim)) is not None


def test_object_id_endpoint_in_args_hint_triggers():
    hint = detect_authz_need(
        frame(args_hint={"url": "http://127.0.0.1:18182/api/users/bob/orders"})
    )
    assert hint is not None
    assert "object_id_in_endpoint" in hint["reason"]
    assert hint["endpoint"].endswith("/api/users/bob/orders")


def test_query_string_object_id_triggers():
    hint = detect_authz_need(
        frame(next_action="GET http://t/api/profile?userId=42 to read the profile")
    )
    assert hint is not None
    assert "userId=42" in hint["endpoint"] or "profile" in hint["endpoint"]


def test_plain_recon_does_not_trigger():
    assert (
        detect_authz_need(
            frame(
                required_capability="recon.browser",
                claim="抓取首页并提取 JS 资源",
                next_action="browser_capture http://t/",
                args_hint={"url": "http://t/"},
            )
        )
        is None
    )


def test_endpoint_without_object_id_is_none():
    assert endpoint_with_object_id(["http://t/login", "http://t/api/health"]) is None
    assert endpoint_with_object_id(["/v2/member/7/purchases"]) == "/v2/member/7/purchases"
