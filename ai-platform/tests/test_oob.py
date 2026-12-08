"""P6 OOB 单测：存储语义 / DNS 报文 / HTTP 回调端点 / 工具层。

全部离线：store 用进程内后端，DNS 监听绑本机随机端口，HTTP 用 TestClient。
跨任务隔离与 TTL 过期这两条负向用例是 P6 的验收重点，必须"正确失败"。
"""
from __future__ import annotations

import asyncio
import os
import socket
import struct
import time

import pytest

from app.agent.oob_tools import OOB_HANDLERS, OOB_TOOL_SCHEMAS, _oob_poll, _oob_probe
from app.oob import store as store_module
from app.oob.dns_server import (
    build_response,
    ensure_dns_server,
    extract_token,
    parse_question,
    stop_dns_server,
)
from app.oob.store import OobStore
from app.oob.templates import templates


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


@pytest.fixture()
def memory_store():
    store = OobStore(memory_only=True)
    store_module.set_store(store)
    yield store
    store_module.set_store(None)


# --------------------------------------------------------------- 存储语义
def test_store_token_roundtrip(memory_store):
    record = run(memory_store.create_token("task-1", kind="both", ttl=120, note="blind ssrf"))
    assert len(record["token"]) == 32
    fetched = run(memory_store.get_token(record["token"]))
    assert fetched and fetched["task_id"] == "task-1" and fetched["kind"] == "both"

    stored = run(memory_store.add_callback(record["token"], {"protocol": "http", "method": "GET",
                                                             "path": "/x", "source_ip": "1.2.3.4",
                                                             "body": "hello"}))
    assert stored and stored["task_id"] == "task-1"
    items = run(memory_store.list_callbacks(record["token"]))
    assert len(items) == 1 and items[0]["body"] == "hello"
    assert run(memory_store.count_callbacks(record["token"])) == 1
    assert run(memory_store.tokens_for_task("task-1")) == [record["token"]]


def test_store_expired_token_is_invisible(memory_store):
    record = run(memory_store.create_token("task-2", ttl=60))
    memory_store._mem_tokens[record["token"]]["expires_at"] = time.time() - 5
    assert run(memory_store.get_token(record["token"])) is None
    # 过期后回调也写不进去（不落噪音），查询为空
    assert run(memory_store.add_callback(record["token"], {"protocol": "http"})) is None
    assert run(memory_store.list_callbacks(record["token"])) == []


def test_store_unknown_token_rejected(memory_store):
    assert run(memory_store.get_token("0" * 32)) is None
    assert run(memory_store.add_callback("0" * 32, {"protocol": "dns"})) is None


def test_store_callback_trimmed(memory_store):
    record = run(memory_store.create_token("task-3"))
    for i in range(memory_store.max_callbacks + 7):
        run(memory_store.add_callback(record["token"], {"protocol": "http", "path": f"/{i}"}))
    items = run(memory_store.list_callbacks(record["token"], limit=1000))
    assert len(items) == memory_store.max_callbacks
    assert items[0]["path"] == f"/{memory_store.max_callbacks + 6}"


# --------------------------------------------------------------- DNS 报文
def _dns_query(qname: str, qtype: int = 1) -> bytes:
    header = struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    question = b"".join(bytes([len(p)]) + p.encode() for p in qname.split(".")) + b"\x00"
    return header + question + struct.pack("!HH", qtype, 1)


def test_dns_parse_question():
    token = "a" * 32
    packet = _dns_query(f"{token}.oob.local")
    qname, qtype, qclass, qend = parse_question(packet)
    assert qname == f"{token}.oob.local" and qtype == 1 and qclass == 1 and qend == len(packet)
    assert extract_token(qname) == token
    assert extract_token("noise.example.com") is None
    assert parse_question(b"\x00" * 5) is None


def test_dns_response_shape():
    token = "b" * 32
    packet = _dns_query(f"{token}.oob.local")
    _q, _t, _c, qend = parse_question(packet)
    answer = build_response(packet, qend, answer_ip="127.0.0.1")
    assert answer[:2] == packet[:2]  # 原样回 transaction id
    flags, qd, an = struct.unpack("!HHH", answer[2:8])
    assert flags & 0x8000  # QR=1
    assert qd == 1 and an == 1
    rdata = answer[-4:]
    assert socket.inet_ntoa(rdata) == "127.0.0.1"


def test_dns_nxdomain_when_no_token():
    packet = _dns_query("plain.oob.local")
    _q, _t, _c, qend = parse_question(packet)
    answer = build_response(packet, qend, rcode=3)
    flags, _qd, an = struct.unpack("!HHH", answer[2:8])
    assert flags & 0x0003 == 3 and an == 0


def test_dns_listener_records_callback(memory_store):
    token = run(memory_store.create_token("task-dns", kind="dns"))["token"]
    port = 15300 + (os.getpid() % 200)
    os.environ["OOB_DNS_PORT"] = str(port)
    os.environ["OOB_DNS_ENABLED"] = "1"

    def udp_roundtrip(packet: bytes) -> bytes:
        # 必须放线程里：阻塞 socket 会卡住事件循环，UDP 回包要等事件循环转一圈
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(3)
        try:
            sock.sendto(packet, ("127.0.0.1", port))
            reply, _addr = sock.recvfrom(512)
            return reply
        finally:
            sock.close()

    async def scenario():
        started = await ensure_dns_server(store=memory_store)
        assert started["ok"], started
        reply = await asyncio.to_thread(udp_roundtrip, _dns_query(f"{token}.oob.local"))
        assert reply[:2] == b"\x12\x34"
        items = []
        for _ in range(50):
            items = await memory_store.list_callbacks(token)
            if items:
                break
            await asyncio.sleep(0.05)
        await stop_dns_server()
        return items

    items = asyncio.new_event_loop().run_until_complete(scenario())
    assert items and items[0]["protocol"] == "dns"
    assert items[0]["path"] == f"{token}.oob.local"


# --------------------------------------------------------------- HTTP 端点
@pytest.fixture()
def client(memory_store):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.oob.routers import router, set_router_store

    set_router_store(memory_store)
    app = FastAPI()
    app.include_router(router)
    yield TestClient(app)
    set_router_store(None)


def test_http_callback_and_isolation(client):
    created = client.post("/api/internal/v1/oob/tokens",
                          json={"task_id": "task-http", "kind": "http", "ttl": 120}).json()
    token = created["token"]
    assert created["templates"]["http"].endswith(f"/oob/http/{token}")

    hit = client.get(f"/oob/http/{token}/deep/path", params={"x": "1"})
    assert hit.status_code == 200 and hit.json()["ok"] is True

    listing = client.get("/api/internal/v1/oob/callbacks",
                         params={"task_id": "task-http", "token": token}).json()
    assert listing["count"] == 1
    callback = listing["callbacks"][0]
    assert callback["method"] == "GET" and callback["protocol"] == "http"
    assert callback["suffix"] == "deep/path" and callback["query"] == "x=1"

    # 负向：跨任务读 callback 必须 403
    forbidden = client.get("/api/internal/v1/oob/callbacks",
                           params={"task_id": "other-task", "token": token})
    assert forbidden.status_code == 403

    # 负向：不存在的 token 两处都 404（TTL 过期同语义）
    assert client.get("/oob/http/" + "f" * 32).status_code == 404
    assert client.get("/api/internal/v1/oob/callbacks",
                      params={"task_id": "task-http", "token": "f" * 32}).status_code == 404

    health = client.get("/api/internal/v1/oob/health").json()
    assert health["ok"] is True and health["store"]["backend"] == "memory"


def test_http_callback_body_is_truncated(client):
    token = client.post("/api/internal/v1/oob/tokens",
                        json={"task_id": "task-body"}).json()["token"]
    client.post(f"/oob/http/{token}", content=b"x" * 200000)
    items = client.get("/api/internal/v1/oob/callbacks",
                       params={"task_id": "task-body", "token": token}).json()["callbacks"]
    assert len(items[0]["body"]) <= 9000


# --------------------------------------------------------------- 工具层
def test_tool_schemas_registered():
    names = [s["function"]["name"] for s in OOB_TOOL_SCHEMAS]
    assert names == ["oob_probe", "oob_poll"]
    assert set(OOB_HANDLERS) == set(names)
    for schema in OOB_TOOL_SCHEMAS:
        assert schema["function"]["parameters"]["type"] == "object"


def test_probe_returns_templates(memory_store):
    out = run(_oob_probe({"kind": "both", "note": "blind ssrf"}, task_id="task-tool"))
    assert out["ok"] and out["task_id"] == "task-tool"
    assert out["templates"]["http"].endswith(out["token"])
    assert out["templates"]["dns"] == f"{out['token']}.oob.local"
    assert "jndi" in out["templates"]["payloads"]["log4j"]


def test_probe_without_task_id_is_error(memory_store):
    out = run(_oob_probe({}, task_id=""))
    assert out["error"] == "task_id_required"


def test_poll_no_hit_then_hit(memory_store):
    token = run(memory_store.create_token("task-poll"))["token"]
    empty = run(_oob_poll({"token": token, "timeout": 0}, task_id="task-poll"))
    assert empty["ok"] and empty["hit"] is False

    run(memory_store.add_callback(token, {"protocol": "http", "method": "GET",
                                          "path": "/blind", "source_ip": "10.0.0.9",
                                          "body": "ping"}))
    hit = run(_oob_poll({"token": token, "timeout": 0}, task_id="task-poll"))
    assert hit["hit"] is True and hit["count"] == 1
    assert hit["callbacks"][0]["path"] == "/blind"
    # 没有 backend 可写证据时不能自封 confirmed（ttl 内但证据落库失败 → 明确报错字段）
    assert hit["evidence_ids"] == []
    assert "evidence_error" in hit or hit.get("verdict") == "observed_without_evidence"


def test_poll_hit_without_task_scope_is_not_confirmed(memory_store):
    token = run(memory_store.create_token("task-owner"))["token"]
    run(memory_store.add_callback(token, {"protocol": "dns", "path": f"{token}.oob.local"}))
    out = run(_oob_poll({"token": token, "timeout": 0}, task_id=""))
    assert out["hit"] is True
    assert out["verdict"] == "observed_without_evidence"
    assert out["evidence_ids"] == []


def test_poll_writes_evidence_when_backend_available(memory_store, monkeypatch):
    """命中后必须落 task_evidence，并把 evidence id 带回给模型（盲打→可引用证据）。"""
    from app.runtime.client import TaskRuntimeClient

    calls: list[dict] = []

    async def fake_add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        calls.append({"task_id": task_id, "type": evidence_type, "source": source,
                      "summary": summary, "payload": payload or {}})
        return {"id": "EV-OOB-1"}

    monkeypatch.setattr(TaskRuntimeClient, "add_evidence", fake_add_evidence)
    token = run(memory_store.create_token("task-evi"))["token"]
    run(memory_store.add_callback(token, {"protocol": "http", "method": "GET",
                                          "path": "/blind", "source_ip": "10.1.1.1",
                                          "body": "GET /blind"}))
    out = run(_oob_poll({"token": token, "timeout": 0}, task_id="task-evi"))
    assert out["hit"] is True and out["evidence_ids"] == ["EV-OOB-1"]
    assert out["verdict"] == "confirmed"
    assert calls and calls[0]["type"] == "oob_callback" and calls[0]["task_id"] == "task-evi"


def test_poll_cross_task_forbidden(memory_store):
    token = run(memory_store.create_token("owner-task"))["token"]
    run(memory_store.add_callback(token, {"protocol": "http", "path": "/x"}))
    out = run(_oob_poll({"token": token, "timeout": 0}, task_id="intruder-task"))
    assert out["error"] == "cross_task_forbidden"


def test_poll_unknown_token(memory_store):
    out = run(_oob_poll({"token": "e" * 32, "timeout": 0}, task_id="t"))
    assert out["error"] == "token_not_found_or_expired"


def test_templates_include_injection_variants():
    data = templates("c" * 32)
    assert data["payloads"]["xxe_external_entity"].startswith("<!ENTITY")
    assert "ssrf_no_scheme" in data["payloads"]
