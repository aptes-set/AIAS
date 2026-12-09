"""P14 多租户：actor 解析 + fail-closed 单测（不依赖 HTTP 栈）。

真栈负向证据在 ``scripts/e2e/verify_tenant.py``（T-01..T-04）；
本文件只锁住"函数级语义"，防止有人把 fail-closed 改回隐式 public。
"""
from __future__ import annotations

import asyncio

import pytest

from app.kb.governance import (
    PUBLIC_TENANT,
    RetrievalActor,
    TenantRequired,
    acting_as,
    current_actor,
    require_actor,
    resolve_actor,
    tenant_for_engagement,
)


def test_tenant_for_engagement_maps_none_to_public():
    assert tenant_for_engagement(None) == PUBLIC_TENANT
    assert tenant_for_engagement(0) == PUBLIC_TENANT
    assert tenant_for_engagement("7") == "engagement:7"


def test_resolve_actor_requires_a_source():
    assert resolve_actor(tenant="engagement:7") == RetrievalActor(
        tenant="engagement:7", user_id="", roles=())
    assert resolve_actor(engagement_id=7).tenant == "engagement:7"
    # 既无 tenant 也无 engagement → None（绝不返回 public）
    assert resolve_actor() is None
    assert resolve_actor(tenant="  ") is None


def test_require_actor_fails_closed_without_context():
    with acting_as(None):
        assert current_actor() is None
        with pytest.raises(TenantRequired) as info:
            require_actor(purpose="unit")
        assert info.value.error == "tenant_required"
        assert info.value.reason == "missing_actor"


def test_acting_as_nests_and_restores():
    outer = RetrievalActor(tenant="engagement:1", user_id="u1", roles=("USER",))
    inner = RetrievalActor(tenant="engagement:2", user_id="u2", roles=("ADMIN",))
    with acting_as(outer):
        assert require_actor().tenant == "engagement:1"
        with acting_as(inner):
            assert require_actor().tenant == "engagement:2"
        assert require_actor().tenant == "engagement:1"
    with acting_as(None):
        assert current_actor() is None


def test_acl_hides_other_tenant_and_keeps_public():
    from app.kb.governance import KnowledgeMeta, acl_allows

    private = KnowledgeMeta(tenant="engagement:1")
    public = KnowledgeMeta(tenant=PUBLIC_TENANT)
    actor_a = RetrievalActor(tenant="engagement:1")
    actor_b = RetrievalActor(tenant="engagement:2")
    assert acl_allows(private, actor_a) is True
    assert acl_allows(private, actor_b) is False
    assert acl_allows(public, actor_a) is True
    assert acl_allows(public, actor_b) is True


def test_mechanism_lookup_fails_closed():
    from app.agent.mechanism_tools import mechanism_lookup

    with acting_as(None):
        result = asyncio.run(mechanism_lookup({"signal": "jwt"}))
    assert result["ok"] is False
    assert result["error"] == "tenant_required"


def test_mechanism_lookup_uses_actor_tenant():
    from app.agent.mechanism_tools import mechanism_lookup
    from app.mechanisms.catalog import load_catalog

    if not load_catalog():
        pytest.skip("mechanism catalog missing")
    with acting_as(RetrievalActor(tenant="engagement:9", roles=("USER",))):
        result = asyncio.run(mechanism_lookup({}))
    assert result["ok"] is True
    assert result["tenant"] == "engagement:9"


def test_retriever_search_fails_closed(monkeypatch):
    from app.kb.retriever import HybridRetriever

    retriever = HybridRetriever(auto_load=False)
    with acting_as(None):
        with pytest.raises(TenantRequired):
            asyncio.run(retriever.search("anything", top_k=1))


def test_default_actor_scope_is_explicit_public():
    from app.tenant import default_actor_scope, public_actor

    with acting_as(None):
        with default_actor_scope("unit"):
            assert require_actor().tenant == public_actor().tenant

    explicit = RetrievalActor(tenant="engagement:5")
    with acting_as(explicit):
        with default_actor_scope("unit"):
            # 已有租户不得被降级成 public
            assert require_actor().tenant == "engagement:5"


def test_outbound_headers_from_actor():
    from app.tenant import outbound_tenant_headers

    with acting_as(RetrievalActor(tenant="engagement:3", roles=("USER", "ADMIN"))):
        headers = outbound_tenant_headers()
    assert headers["X-Tenant"] == "engagement:3"
    assert headers["X-Roles"] == "USER,ADMIN"
