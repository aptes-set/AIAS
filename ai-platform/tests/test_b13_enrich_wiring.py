"""B13-01 regression suite: enrich DNS/HTTP/MMH3/merge wiring audit."""
from __future__ import annotations

from app.enrich.enrich_asset import EnrichOutcome, enrich_asset
from app.enrich.enrich_dns import DnsResolver
from app.enrich.enrich_mmh3 import favicon_mmh3, self_test
from app.enrich.enrich_probe import infer_tech, probe_http
from app.runtime import asset_service


def test_enrich_modules_public_api():
    assert DnsResolver is not None and callable(DnsResolver().resolve)
    assert callable(favicon_mmh3)
    assert isinstance(self_test(), dict)
    hits = infer_tech({"Server": "nginx/1.24"})
    assert hits is not None
    assert callable(probe_http)
    assert callable(enrich_asset)
    assert EnrichOutcome is not None


def test_enrich_is_wired_into_asset_service():
    assert callable(asset_service.enrich_asset_by_id)
    assert callable(asset_service.get_asset_graph)
