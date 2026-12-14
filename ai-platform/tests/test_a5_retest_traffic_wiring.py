"""A5-02 regression suite: finding retest + traffic auto binding wiring audit."""
from __future__ import annotations

from app.findings.retest_store import (
    create_retest,
    list_retests,
    record_result,
)
from app.findings.service import FindingsService
from app.routers import findings_api, traffic_api


def test_retest_and_finding_public_api():
    assert callable(create_retest) and callable(list_retests)
    assert callable(record_result)
    assert callable(FindingsService.create_retest)
    assert callable(FindingsService.write_back_verdict)
    assert callable(FindingsService.active_retests)


def test_finding_retest_and_traffic_routes_present():
    finding_paths = {getattr(route, "path", "") for route in findings_api.router.routes}
    assert any("retests" in path for path in finding_paths)
    assert any("retests/active" in path for path in finding_paths)
    # findings_api 的自动关联路由以 /traffic/auto 结尾
    assert any("traffic/auto" in path for path in finding_paths)
    traffic_paths = {getattr(route, "path", "") for route in traffic_api.router.routes}
    assert any("replay" in path for path in traffic_paths)
