"""B3-02 regression suite: HTTP/2 ALPN bridge + replay console."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.traffic.traffic_proxy import TrafficProxy

traffic_api = importlib.import_module("app.routers.traffic_api")


def test_proxy_has_http2_bridge():
    assert callable(TrafficProxy._serve_h2)
    assert callable(TrafficProxy._h2_forward_stream)
    import inspect

    src = inspect.getsource(TrafficProxy._handle_connect)
    assert "selected_alpn_protocol" in src and "h2" in src


def test_replay_console_route_serves_html():
    app = FastAPI()
    app.include_router(traffic_api.router)
    client = TestClient(app)
    res = client.get("/api/v1/traffic/console")
    assert res.status_code == 200, res.text
    assert "Traffic Replay Console" in res.text
    assert "exchanges" in res.text and "replay" in res.text
