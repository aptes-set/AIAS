"""Campaign planning, safety gates and end-to-end discovery tests.

The discovery test plants an *unknown* SQL injection in a mock transport and
asserts that the engine finds it from a benign baseline -- no signature for this
endpoint exists anywhere in the codebase.
"""
import httpx
import pytest
from urllib.parse import parse_qs

from app.research.campaign import ResearchCampaign, SafetyPolicy, plan_campaign, run_campaign
from app.research.surface import build_surface


def test_plan_requires_target_and_reflects_surface():
    surface = build_surface(js='fetch("/api/item?id=1&file=x")')
    plan = plan_campaign("http://127.0.0.1:9", surface=surface, budget=20,
                         allowlist=["127.0.0.1"], allow_private=True)
    assert plan["plan"]["stats"]["probes"] > 0
    assert plan["plan"]["safety"]["destructive"] is False


def test_policy_blocks_non_allowlisted_host():
    p = SafetyPolicy(allowlist=["example.com"], authorization_confirmed=True)
    ok, reason = p.permits("http://evil.test/")
    assert ok is False
    assert "allowlist" in reason


def test_policy_blocks_private_by_default():
    p = SafetyPolicy(allowlist=["127.0.0.1"], authorization_confirmed=True)
    ok, reason = p.permits("http://127.0.0.1:8000/")
    assert ok is False
    assert "private" in reason


def test_policy_always_blocks_metadata():
    p = SafetyPolicy(allowlist=["169.254.169.254"], authorization_confirmed=True,
                     allow_private=True)
    ok, reason = p.permits("http://169.254.169.254/latest/meta-data/")
    assert ok is False
    assert "metadata" in reason


def test_policy_requires_authorization():
    p = SafetyPolicy(allowlist=["127.0.0.1"], allow_private=True)
    ok, reason = p.permits("http://127.0.0.1:8000/")
    assert ok is False
    assert "authorization" in reason


@pytest.mark.asyncio
async def test_campaign_discovers_planted_sqli():
    surface = build_surface(js='fetch("/api/item?id=1")')

    def handler(request: httpx.Request) -> httpx.Response:
        q = parse_qs(request.url.query.decode())
        value = (q.get("id") or [""])[0]
        if "'" in value or "SLEEP" in value:
            return httpx.Response(500, text="You have an error in your SQL syntax; check the manual")
        return httpx.Response(200, text="item 1 ok")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        result = await run_campaign(
            "http://127.0.0.1:8000", surface,
            allowlist=["127.0.0.1"], authorization_confirmed=True,
            allow_private=True, budget=40, max_requests=60, client=client,
        )
    assert result["stats"]["requests"] > 0
    assert result["findings"], result
    sqli = [f for f in result["findings"] if f["cwe"] == "CWE-89"]
    assert sqli
    f = sqli[0]
    assert f["severity"] == "critical"
    assert f["status"] in ("confirmed", "needs_review")
    assert f["evidence"]["signals"]
    assert f["remediation"]


@pytest.mark.asyncio
async def test_campaign_respects_request_budget():
    surface = build_surface(js='fetch("/api/item?id=1")')

    def handler(request):
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        result = await run_campaign(
            "http://127.0.0.1:8000", surface,
            allowlist=["127.0.0.1"], authorization_confirmed=True,
            allow_private=True, budget=20, max_requests=3, client=client,
        )
    assert result["stats"]["requests"] <= 3


@pytest.mark.asyncio
async def test_campaign_refuses_without_authorization():
    surface = build_surface(js='fetch("/api/item?id=1")')
    result = await run_campaign("http://127.0.0.1:8000", surface,
                                allowlist=["127.0.0.1"], authorization_confirmed=False,
                                allow_private=True)
    assert result["findings"] == []
    assert "authorization" in result["error"]


@pytest.mark.asyncio
async def test_campaign_does_not_flag_identical_responses():
    surface = build_surface(js='fetch("/api/item?id=1")')

    def handler(request):
        return httpx.Response(200, content=b"<html>static</html>")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        result = await run_campaign(
            "http://127.0.0.1:8000", surface,
            allowlist=["127.0.0.1"], authorization_confirmed=True,
            allow_private=True, budget=20, max_requests=30, client=client,
        )
    assert result["findings"] == []
