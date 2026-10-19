"""M7 变异矩阵 + 差分测试（纯函数，无需容器/网络）。"""
from __future__ import annotations

import pytest

from app.collector.spec import RequestSpec, ResponseSpec
from app.collector.mutation import (
    list_dimensions, generate_variants, generate_one, compare_responses,
)


def _spec(**kw) -> RequestSpec:
    base = dict(method="GET", url="http://target.com/api/user?id=1")
    base.update(kw)
    return RequestSpec(**base)


def test_dimensions_8():
    assert set(list_dimensions()) == {
        "host", "method", "path", "ua", "cookie", "protocol", "contentType", "referer",
    }


def test_generate_variants_all():
    vs = generate_variants(_spec())
    assert len(vs) > 25
    dims = {d for d, _, _ in vs}
    assert {"host", "method", "path", "ua", "cookie", "protocol"} <= dims


def test_generate_one_host():
    s = generate_one(_spec(), "host", "X-Forwarded-Host")
    assert s is not None
    assert "X-Forwarded-Host" in (s.headers or {})


def test_generate_one_method():
    s = generate_one(_spec(method="GET"), "method", "POST")
    assert s is not None
    assert s.method == "POST"


def test_generate_one_missing():
    assert generate_one(_spec(), "host", "NOPE") is None
    assert generate_one(_spec(), "nope", "x") is None


def test_path_variants_via_generate_one():
    from urllib.parse import urlsplit
    s = generate_one(_spec(), "path", "//prefix")
    assert s is not None
    assert urlsplit(s.url).path.startswith("//")


def test_content_type_only_post():
    assert generate_variants(_spec(method="GET"), ["contentType"]) == []
    vs = generate_variants(_spec(method="POST", body="x=1"), ["contentType"])
    assert len(vs) == 4


def test_protocol_skip_current():
    vs = generate_variants(_spec(http_version="1.1"), ["protocol"])
    labels = [lbl for _, lbl, _ in vs]
    assert "HTTP/1.0" in labels and "HTTP/2" in labels
    assert "HTTP/1.1" not in labels


# ---------- 差分 ----------

def _resp(**kw) -> ResponseSpec:
    base = dict(status=200, body="ok", headers={"Server": "nginx"},
                body_hash="h1", elapsed_ms=100)
    base.update(kw)
    return ResponseSpec(**base)


def test_compare_no_diff():
    r = compare_responses(_resp(), [("host", "X-Forwarded-Host", _resp())])
    assert r["interestingCount"] == 0


def test_compare_status_diff():
    r = compare_responses(_resp(), [("host", "XFF", _resp(status=403))])
    row = r["rows"][0]
    assert row["diffStatus"] is True and row["interesting"] is True and row["score"] >= 10


def test_compare_length_diff():
    r = compare_responses(_resp(body="x" * 100), [("ua", "googlebot", _resp(body="x" * 500))])
    assert r["rows"][0]["diffLength"] is True


def test_compare_headers_diff():
    base = _resp(headers={"Server": "nginx"})
    v = _resp(headers={"Server": "nginx", "Set-Cookie": "sid=admin"})
    r = compare_responses(base, [("cookie", "role=admin", v)])
    assert "set-cookie" in r["rows"][0]["diffHeaders"]


def test_compare_error_interesting():
    r = compare_responses(_resp(), [("host", "Host", _resp(error="connect_error"))])
    assert r["rows"][0]["interesting"] is True
    assert r["rows"][0]["error"] == "connect_error"


def test_compare_sorted_by_score():
    weak = _resp(elapsed_ms=2000)              # 只时间差
    strong = _resp(status=500, headers={"Server": "x"})
    r = compare_responses(_resp(), [("ua", "weak", weak), ("host", "strong", strong)])
    assert r["rows"][0]["label"] == "strong"


def test_compare_json_serializable():
    import json
    r = compare_responses(_resp(), [("host", "XFF", _resp(status=403))])
    json.dumps(r)  # 不抛即通过


# ---------- dispatch 集成（mock 引擎） ----------

class FakeEngine:
    def __init__(self):
        self.calls = []

    async def execute(self, spec, user_id=0, task_id=""):
        self.calls.append(spec.url)
        # 人为制造 interesting：method 变异返回 403
        if spec.method == "POST":
            return ResponseSpec(status=403, body="denied", exchange_id=f"e{len(self.calls)}")
        return ResponseSpec(status=200, body="ok", body_hash="h", exchange_id=f"e{len(self.calls)}")


@pytest.mark.asyncio
async def test_dispatch_mutate_compare(monkeypatch):
    import app.agent.executor as ex_mod
    fake = FakeEngine()
    monkeypatch.setattr(
        "app.collector.http_engine.get_engine", lambda: fake, raising=True
    )
    from app.agent.executor import execute_tool
    r = await execute_tool(
        "mutate_compare",
        {
            "baseline": {"method": "GET", "url": "http://t.com/api"},
            "mutations": [
                {"dimension": "method", "value": "POST"},
                {"dimension": "ua", "value": "googlebot"},
            ],
            "label": "t",
        },
        user_id=1, task_id="1",
    )
    assert r.get("total") == 2
    assert r.get("interestingCount", 0) >= 1
    post_row = [x for x in r["rows"] if x["label"] == "POST"][0]
    assert post_row["interesting"] is True
    assert "curl" in post_row
