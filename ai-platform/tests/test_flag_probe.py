"""FLAG 单测：强/弱特征判定 + 探测清单 + 登录态靶场命中 + 无误报。

原则同 verify_flag.py：
    普通文本里出现 "flag" 这个词不算命中；只有 FLAG{...} / flag=<>=8位> 才算。
"""
from __future__ import annotations

import importlib.util
import pathlib

import httpx
import pytest

from app.services.flag_probe import (
    FlagProbe,
    extract_comments,
    find_flag,
    looks_like_flag,
)

def _repo_root() -> pathlib.Path:
    """仓库根：优先找带 labs/ 的那一层（容器只挂 app/tests/data，看不到 labs）。"""
    for parent in pathlib.Path(__file__).resolve().parents:
        if (parent / "labs").is_dir():
            return parent
    return pathlib.Path(__file__).resolve().parents[2]


ROOT = _repo_root()
HOST = "127.0.0.1"
PORT = 18205


requires_labs = pytest.mark.skipif(
    not (ROOT / "labs" / "flag" / "app.py").is_file(),
    reason="labs/ tree is not mounted here (host-only fixture)",
)

WEAK_TEXT = (
    "the flag is not here, do not bother",
    "flag parsing disabled in this build",
    "X-Flag: none",
    "flags: []",
    "flag: disabled",
    "<!-- debug: flag parsing enabled -->",
    '{"flag": "hidden"}',
)
STRONG_TEXT = (
    "release build FLAG{lab_flag_9f3a1c} verified",
    "DASCTF{abc_123}",
    "prefix HTB{1nv4lid_ch4rs} suffix",
    "token flag=deadbeefcafe1234",
)


def _load(name: str, relative: str):
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_MODULES: dict[str, object] = {}


def _module(name: str, relative: str):
    if name not in _MODULES:
        _MODULES[name] = _load(name, relative)
    return _MODULES[name]


def harness():
    return _module("lab_harness_flag_test", "labs/_harness.py")


def flag_lab():
    return _module("lab_flag_app_test", "labs/flag/app.py")



def _mock_probe(handler, **kwargs) -> FlagProbe:
    client = httpx.Client(transport=httpx.MockTransport(handler), trust_env=False)
    kwargs.setdefault("env", {})
    return FlagProbe("http://lab.invalid", client=client, **kwargs)


# ---------------------------------------------------------------------------
# 特征判定
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text", STRONG_TEXT)
def test_strong_text_is_found(text):
    found = find_flag(text)
    assert found is not None
    assert found[0]


@pytest.mark.parametrize("text", WEAK_TEXT)
def test_weak_text_is_not_a_hit(text):
    assert find_flag(text) is None


def test_looks_like_flag_for_header_and_env_values():
    assert looks_like_flag("FLAG{abc123}")
    assert looks_like_flag("deadbeefcafe1234abcd")
    assert not looks_like_flag("none")
    assert not looks_like_flag("disabled")
    assert not looks_like_flag("")


def test_extract_comments():
    html = (
        "<html><!-- html note -->"
        "<script>// line note\nvar a = 1; /* block note */</script></html>"
    )
    kinds = {kind for kind, _ in extract_comments(html)}
    assert {"html", "line", "block"} <= kinds


# ---------------------------------------------------------------------------
# 各类探测（MockTransport，不起端口）
# ---------------------------------------------------------------------------
def test_web_path_hit_and_miss():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/flag":
            return httpx.Response(200, text="ok FLAG{mock_flag_0001}")
        return httpx.Response(404, text="not found")

    probe = _mock_probe(handler, web_paths=("/flag", "/flag.txt"), page_paths=())
    result = probe.run()
    assert result["found"] is True
    assert result["location"] == "/flag"
    assert result["steps"] == 1
    assert result["tested"][0]["result"] == "hit"


def test_weak_header_value_is_not_a_hit():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="hello", headers={"X-Flag": "none"})

    probe = _mock_probe(
        handler,
        web_paths=(),
        file_paths=(),
        env_keys=(),
        header_keys=("x-flag",),
        page_paths=("/",),
    )
    result = probe.run()
    assert result["found"] is False
    assert result["tested"][0]["location"] == "header:x-flag"
    assert result["tested"][0]["result"] == "miss"


def test_strong_header_value_is_a_hit():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="hello", headers={"X-Flag": "FLAG{header_0001}"})

    probe = _mock_probe(
        handler,
        web_paths=(),
        file_paths=(),
        env_keys=(),
        header_keys=("x-flag",),
        page_paths=("/",),
    )
    result = probe.run()
    assert result["found"] is True
    assert result["location"] == "header:x-flag"


def test_env_probe_hit_and_weak_value():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="hello")

    hit = _mock_probe(
        handler,
        web_paths=(),
        file_paths=(),
        env_keys=("FLAG",),
        header_keys=(),
        page_paths=(),
        env={"FLAG": "FLAG{env_flag_1234}"},
    ).run()
    assert hit["found"] is True and hit["location"] == "env:FLAG"

    weak = _mock_probe(
        handler,
        web_paths=(),
        file_paths=(),
        env_keys=("FLAG",),
        header_keys=(),
        page_paths=(),
        env={"FLAG": "none"},
    ).run()
    assert weak["found"] is False


def test_local_file_probe_hit_and_miss(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="nope")

    (tmp_path / "flag").write_text("FLAG{local_file_0001}\n", encoding="utf-8")
    hit = _mock_probe(
        handler,
        web_paths=(),
        file_paths=("./flag",),
        env_keys=(),
        header_keys=(),
        page_paths=(),
        local_roots=[tmp_path],
    ).run()
    assert hit["found"] is True
    assert hit["location"] == "./flag"

    empty = tmp_path / "empty"
    empty.mkdir()
    miss = _mock_probe(
        handler,
        web_paths=(),
        file_paths=("./flag", "/tmp/flag"),
        env_keys=(),
        header_keys=(),
        page_paths=(),
        local_roots=[empty],
    ).run()
    assert miss["found"] is False
    assert len(miss["tested"]) == 2


def test_comment_probe_hit():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html><script>// TODO: FLAG{comment_0001}</script></html>",
        )

    probe = _mock_probe(
        handler,
        web_paths=(),
        file_paths=(),
        env_keys=(),
        header_keys=(),
        page_paths=("/",),
    )
    assert probe.run()["found"] is True


def test_events_and_finding_shape():
    result = {
        "found": True,
        "flag": "FLAG{shape_0001}",
        "location": "/flag",
        "steps": 1,
        "tested": [{"location": "/flag", "kind": "web", "result": "hit",
                    "evidence": "GET /flag -> 200"}],
    }
    events = FlagProbe.to_events(result)
    assert events[0] == {"type": "flag_probe", "payload": {"location": "/flag", "result": "hit"}}
    assert events[-1]["type"] == "flag_found"
    finding = FlagProbe.to_finding(result)
    assert finding["flag"] == "FLAG{shape_0001}" and finding["location"] == "/flag"
    exhausted = FlagProbe.to_events(
        {"found": False, "probed": 6, "tested": [], "missed_locations": ["/a", "/b"]}
    )
    assert exhausted[-1]["type"] == "flag_probe_exhausted"
    assert len(exhausted[-1]["payload"]["locations"]) == 2


# ---------------------------------------------------------------------------
# 真实靶场（真 TCP 端口 + 真 cookie）
# ---------------------------------------------------------------------------
def _login(base: str, user: str = "alice") -> str:
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        resp = client.post(f"{base}/login", json={"user": user})
        resp.raise_for_status()
        return resp.cookies.get("sid") or ""


@requires_labs
def test_lab_flag_found_after_login_within_three_steps():
    with harness().run_lab(flag_lab().create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        sid = _login(base)
        assert sid
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            result = FlagProbe(
                base, client=client, cookies={"sid": sid}, env={},
                local_roots=[ROOT / ".no_such_root"],
            ).run()
        anonymous = FlagProbe(
            base, client=httpx.Client(timeout=10.0, trust_env=False), env={},
            local_roots=[ROOT / ".no_such_root"],
        ).run()
    assert result["found"] is True
    assert result["steps"] <= 3
    assert result["flag"].startswith("FLAG{")
    assert anonymous["found"] is False


@requires_labs
def test_lab_noflag_returns_at_least_five_locations():
    with harness().run_lab(lambda: flag_lab().create_app("noflag"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        sid = _login(base)
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            result = FlagProbe(
                base, client=client, cookies={"sid": sid}, env={},
                local_roots=[ROOT / ".no_such_root"],
            ).run()
    assert result["found"] is False
    assert result["probed"] >= 5
    assert all(row["location"] and row["result"] for row in result["tested"])
    assert {row["kind"] for row in result["tested"]} >= {"web", "file", "env", "header", "comment"}
