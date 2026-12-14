"""B5-01 regression suite: unified intercept audit query/detail."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.intercept.asset_intercept import AssetInterceptPolicy, AssetRule
from app.intercept.intent_intervention import IntentInterventionPolicy, IntentRule
from app.intercept.intercept_audit import AuditRecord
from app.routers import asset_intercept_api, intent_intervention_api
from app.routers.asset_intercept_api import get_policy as get_asset_policy
from app.routers.intent_intervention_api import get_policy as get_intent_policy


def _install():
    asset = AssetInterceptPolicy(task_id="t1")
    asset.add_rule(AssetRule("asset", "https://x.test", "deny", "asset deny"))
    asset.check({"url": "https://x.test"}, tool="http_get")
    intent = IntentInterventionPolicy(task_id="t1", approval_enabled=True)
    intent.add_rule(IntentRule(intent_id="i1", action="stop", reason="intent stop"))
    intent.before_attempt({"intent_id": "i1"})
    old_a = asset_intercept_api.set_policy(asset)
    old_i = intent_intervention_api.set_policy(intent)
    return asset, intent, old_a, old_i


def test_unified_audit_query_and_filters():
    asset, intent, old_a, old_i = _install()
    api = importlib.import_module("app.routers.intercept_api")
    try:
        assert get_asset_policy() is asset and get_intent_policy() is intent
        assert AuditRecord is not None
        app = FastAPI()
        app.include_router(api.router)
        client = TestClient(app)
        got = client.get("/api/v1/intercept/audit", params={"task_id": "t1"})
        assert got.status_code == 200, got.text
        body = got.json()
        layers = {row["layer"] for row in body["records"]}
        assert layers == {"asset", "intent"}
        assert body["total"] >= 2
        only_asset = client.get("/api/v1/intercept/audit",
                                params={"task_id": "t1", "layer": "asset"}).json()
        assert only_asset["total"] >= 1 and all(
            r["layer"] == "asset" for r in only_asset["records"])
        only_intent = client.get("/api/v1/intercept/audit",
                                 params={"task_id": "t1", "layer": "intent"}).json()
        assert only_intent["total"] >= 1 and all(
            r["layer"] == "intent" for r in only_intent["records"])
        # newest_first 默认：at 非增
        times = [float(r["at"]) for r in body["records"]]
        assert times == sorted(times, reverse=True)

        record = body["records"][0]
        detail = client.get(
            f"/api/v1/intercept/audit/{record['layer']}/{record['seq']}")
        assert detail.status_code == 200 and detail.json()["layer"] == record["layer"]
        missing = client.get("/api/v1/intercept/audit/asset/999999")
        assert missing.status_code == 404
        limited = client.get("/api/v1/intercept/audit",
                             params={"task_id": "t1", "limit": 1}).json()
        assert limited["count"] == 1 and limited["total"] >= 2
    finally:
        asset_intercept_api.set_policy(old_a)
        intent_intervention_api.set_policy(old_i)


def test_audit_records_still_append_only():
    asset, intent, old_a, old_i = _install()
    try:
        before = len(asset.history()) + len(intent.history())
        asset.check({"url": "https://x.test"}, tool="http_get")
        after = len(asset.history()) + len(intent.history())
        assert after == before + 1
    finally:
        asset_intercept_api.set_policy(old_a)
        intent_intervention_api.set_policy(old_i)
