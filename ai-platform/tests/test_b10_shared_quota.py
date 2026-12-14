"""B10-01 regression suite: cross-process shared provider quota ledger."""
from __future__ import annotations

from app.providers.provider_pool import AcquireStatus, ProviderPool


def _pool(path, now=100.0):
    pool = ProviderPool(clock=lambda: now, shared_quota_path=str(path))
    pool.add_key("openai", "k1", rpm_quota=1, token_quota=10)
    return pool


def test_two_pools_share_rpm_quota(tmp_path):
    path = tmp_path / "quota.db"
    a = _pool(path)
    first = a.acquire("i1")
    assert first.status is AcquireStatus.READY and first.key.key_id == "k1"
    # 第二个 ProviderPool 模拟另一进程：acquire 前同步到同一份账本，立即排队
    b = _pool(path)
    second = b.acquire("i2")
    assert second.status is AcquireStatus.QUEUED
    assert second.eta_seconds > 0


def test_shared_token_usage_after_report_success(tmp_path):
    path = tmp_path / "quota.db"
    a = _pool(path)
    got = a.acquire("i1")
    assert got.status is AcquireStatus.READY
    a.report_success(got.key, tokens=10, intent_id="i1")
    b = _pool(path)
    third = b.acquire("i3")
    assert third.status is AcquireStatus.QUEUED
    # 账本里已有 token 用量（acquire/report_success 会 record 到共享账本）
    assert b._shared_quota.snapshot("k1", now=101.0, rpm_period=60.0,
                                    token_period=86400.0)["tokens"] == 10
