import pytest
from pydantic import ValidationError

from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.tool_router import ToolRouter


def _manifests():
    return [
        {
            "name": "http_probe",
            "description": "HTTP request and response baseline",
            "risk": "low",
            "side_effects": "read",
            "domains": ["web"],
            "primitives": ["http"],
            "evidence_types": ["http_exchange"],
        },
        {
            "name": "idor_probe",
            "description": "Compare two authenticated users on one object",
            "risk": "medium",
            "side_effects": "read",
            "domains": ["web", "authz"],
            "primitives": ["authorization"],
            "evidence_types": ["http_exchange", "diff"],
        },
        {
            "name": "sqlmap_runner",
            "description": "SQL injection verification",
            "risk": "high",
            "side_effects": "write",
            "domains": ["web"],
            "primitives": ["sql"],
            "evidence_types": ["http_exchange"],
        },
        {
            "name": "destructive_probe",
            "description": "Write test",
            "risk": "critical",
            "side_effects": "write",
            "domains": ["web"],
            "primitives": ["write"],
            "evidence_types": ["http_exchange"],
        },
    ]


def _frame(capability="authz.idor"):
    return DecisionFrame(
        task_id="t1",
        current_hypothesis="H1",
        claim="A normal user can read another user's profile",
        gap="no two-account comparison",
        required_capability=capability,
        next_action="compare /api/profile?user_id=2 under user A",
        expected_result="200 with victim data",
        risk="medium",
        stop_condition="evidence or exclusion",
    )


def _context(**kwargs):
    return TaskContext(
        task_id="t1",
        target="https://example.test",
        max_risk=kwargs.pop("max_risk", "high"),
        read_only=kwargs.pop("read_only", False),
        **kwargs,
    )


def test_router_hard_filters_and_top_k():
    router = ToolRouter(_manifests(), top_k=3)
    routed = router.route(_frame(), _context(read_only=True))
    names = [item.name for item in routed]
    assert "destructive_probe" not in names
    assert "sqlmap_runner" not in names
    assert "idor_probe" in names
    assert len(routed) <= 3


def test_router_prefers_capability_match():
    router = ToolRouter(_manifests(), top_k=4)
    routed = router.route(_frame("authz.idor"), _context())
    assert routed[0].name == "idor_probe"
    assert routed[0].reasons["capability"] > 0


def test_router_respects_max_risk():
    router = ToolRouter(_manifests(), top_k=10)
    routed = router.route(_frame("web.sqli"), _context(max_risk="medium"))
    names = [item.name for item in routed]
    assert "sqlmap_runner" not in names
    assert "destructive_probe" not in names


def test_decision_frame_rejects_blank_action():
    with pytest.raises(ValidationError):
        DecisionFrame(
            task_id="t1",
            current_hypothesis="H1",
            claim="x",
            required_capability="recon.http",
            next_action=" ",
        )
