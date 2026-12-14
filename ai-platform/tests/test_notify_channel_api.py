"""B4-02 regression suite: notify channel config upsert/toggle/delete."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.notify.notifier import Notifier
from app.notify.notify_models import ChannelConfig
from app.notify.notify_store import MemoryDeliveryStore
from app.routers import notify_api


def _client():
    notifier = Notifier(store=MemoryDeliveryStore(), channels=[])
    notify_api.configure(notifier=notifier)
    app = FastAPI()
    app.include_router(notify_api.router)
    return notifier, TestClient(app)


def test_upsert_masks_secret_and_keeps_old_secret_on_blank():
    notifier, client = _client()
    try:
        created = client.post("/notify/channels", json={
            "channel_id": "ops", "kind": "webhook", "target": "https://hook.test/a",
            "secret": "s3cret-value", "template": "hello"})
        assert created.status_code == 201, created.text
        assert created.json()["created"] is True
        assert "s3cret-value" not in created.text
        assert created.json()["channel"]["channel_id"] == "ops"
        assert created.json()["channel"]["enabled"] is True
        stats = notifier.stats()
        assert stats["channels"] == 1

        # blank secret = keep old secret（响应仍 masked）
        updated = client.post("/notify/channels", json={
            "channel_id": "ops", "kind": "webhook", "target": "https://hook.test/b",
            "secret": ""})
        assert updated.status_code == 201 and updated.json()["created"] is False
        assert "s3cret-value" not in updated.text
        cfg = next(c for c in notifier.channel_configs if c.channel_id == "ops")
        assert cfg.secret == "s3cret-value" and cfg.target.endswith("/b")
        assert cfg.masked()["secret"] != "s3cret-value"

        listed = client.get("/notify/channels")
        assert listed.status_code == 200 and listed.json()["count"] == 1
        assert "s3cret-value" not in listed.text
    finally:
        notify_api.reset_notifier()


def test_toggle_delete_and_validation_errors():
    notifier, client = _client()
    try:
        assert client.post("/notify/channels", json={
            "channel_id": "ops", "kind": "webhook",
            "target": "https://hook.test/a"}).status_code == 201
        toggled = client.patch("/notify/channels/ops/enabled", json={"enabled": False})
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        assert notifier.channel_configs[0].enabled is False
        assert client.patch("/notify/channels/missing/enabled",
                            json={"enabled": True}).status_code == 404

        deleted = client.delete("/notify/channels/ops")
        assert deleted.status_code == 200 and deleted.json()["ok"] is True
        assert client.delete("/notify/channels/ops").status_code == 404
        assert notifier.channel_configs == []

        bad_kind = client.post("/notify/channels", json={
            "channel_id": "x", "kind": "nope", "target": "https://x.test"})
        assert bad_kind.status_code == 422
        bad_target = client.post("/notify/channels", json={
            "channel_id": "x", "kind": "webhook", "target": ""})
        assert bad_target.status_code == 422
        # 渠道注册/启停/删除直接调 Notifier 也成立
        direct = ChannelConfig("direct", "webhook", target="https://direct.test",
                               secret="keep-me")
        assert notifier.register_channel(direct).channel_id == "direct"
        assert notifier.set_enabled("direct", False).enabled is False
        assert direct.masked()["secret"] != "keep-me"  # keep secret masked
        assert notifier.remove_channel("missing") is False
    finally:
        notify_api.reset_notifier()
