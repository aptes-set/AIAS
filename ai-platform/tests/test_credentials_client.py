"""凭据解析回归（P1 Step 4）。

重点不是"能取到"，而是：取不到时要老实返回 None、日志里不能出现明文。
"""
from __future__ import annotations

import pytest

from app.security import credentials as cred


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def json(self):
        return self._payload


class _Client:
    def __init__(self, resp=None, exc=None):
        self._resp = resp
        self._exc = exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        if self._exc:
            raise self._exc
        return self._resp


@pytest.mark.asyncio
async def test_resolve_returns_fields(monkeypatch):
    monkeypatch.setattr(cred.httpx, "AsyncClient",
                        lambda **kw: _Client(_Resp({"code": 200, "data": {"fields": {"token": "t"}}})))
    assert await cred.resolve(1, 1) == {"token": "t"}


@pytest.mark.asyncio
async def test_resolve_returns_none_when_backend_down(monkeypatch):
    monkeypatch.setattr(cred.httpx, "AsyncClient",
                        lambda **kw: _Client(exc=RuntimeError("boom")))
    assert await cred.resolve(2, 1) is None
    assert cred.resolve_stats()["error"] >= 1


@pytest.mark.asyncio
async def test_resolve_returns_none_when_not_found(monkeypatch):
    monkeypatch.setattr(cred.httpx, "AsyncClient",
                        lambda **kw: _Client(_Resp({"code": 200, "data": None})))
    assert await cred.resolve(3, 1) is None


@pytest.mark.asyncio
async def test_resolve_without_id_short_circuits():
    assert await cred.resolve(0, 1) is None


def test_mask_hides_most_of_secret():
    assert cred.mask("supersecrettoken", keep=4).endswith("oken")
    assert "secret" not in cred.mask("supersecrettoken", keep=4)
    assert cred.mask("") == ""
