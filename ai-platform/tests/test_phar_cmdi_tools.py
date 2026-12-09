"""PHAR / CMDI 单测：phar 容器格式 + 命令注入判定（含真实靶场端口）。

两块的共同点：判定必须"能自证"——
    phar  生成的字节流要能被自己的解析器按真实结构读回来（stub/manifest/签名/魔数）
    cmdi  回显要真是命令输出（uid=<数字>(），而不是响应里出现过 "id" 这个词
"""
from __future__ import annotations

import importlib.util
import pathlib
import tempfile

import httpx
import pytest

from app.services.cmdi_hunter import PAYLOAD_TEMPLATES, REFLECT_MARKER, CmdiHunter
from app.services.phar_hunter import (
    MAGIC,
    PharHunter,
    PhpUnserializeError,
    build_phar,
    extract_serialized,
    gadget_payload,
    parse_phar,
    php_serialize,
    php_unserialize,
)

def _repo_root() -> pathlib.Path:
    """仓库根：优先找带 labs/ 的那一层（容器只挂 app/tests/data，看不到 labs）。"""
    for parent in pathlib.Path(__file__).resolve().parents:
        if (parent / "labs").is_dir():
            return parent
    return pathlib.Path(__file__).resolve().parents[2]


ROOT = _repo_root()
HOST = "127.0.0.1"
PHAR_PORT = 18202
CMDI_PORT = 18203


requires_labs = pytest.mark.skipif(
    not (ROOT / "labs" / "phar" / "app.py").is_file(),
    reason="labs/ tree is not mounted here (host-only fixture)",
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
    return _module("lab_harness_pc_test", "labs/_harness.py")


def phar_lab():
    return _module("lab_phar_app_test", "labs/phar/app.py")


def cmdi_lab():
    return _module("lab_cmdi_app_test", "labs/cmdi/app.py")


# ---------------------------------------------------------------------------
# PHP 序列化
# ---------------------------------------------------------------------------
def test_php_serialize_roundtrip():
    value = {
        "cmd": "touch:/tmp/phar_hit",
        "nested": {"list": [1, 2, 3], "flag": True, "ratio": 0.5, "none": None},
        "label": "abc",
    }
    blob = php_serialize(value)
    assert php_unserialize(blob) == value


def test_php_serialize_uses_byte_lengths_for_unicode():
    blob = php_serialize({"名": "值"})
    assert blob.startswith(b"a:1:{")
    assert b's:3:"\xe5\x90\x8d"' in blob     # 名 = 3 bytes
    assert b's:3:"\xe5\x80\xbc"' in blob     # 值 = 3 bytes
    assert php_unserialize(blob) == {"名": "值"}


def test_php_unserialize_rejects_garbage():
    with pytest.raises(PhpUnserializeError):
        php_unserialize(b"x:1:{")


def test_extract_serialized_from_binary_blob():
    payload = php_serialize(gadget_payload("touch:/tmp/x"))
    blob = b"\x00\x01junk" + payload + b"\xff\xfe"
    assert extract_serialized(blob) == payload
    assert extract_serialized(b"no serialized data here") is None


# ---------------------------------------------------------------------------
# phar 容器
# ---------------------------------------------------------------------------
def test_build_phar_is_a_real_container():
    blob = build_phar(gadget_payload("touch:/tmp/phar_hit"))
    assert blob.endswith(MAGIC)
    assert b"__HALT_COMPILER();" in blob
    info = parse_phar(blob)
    assert info["stub"].startswith(b"<?php")
    assert info["api_version"] == "0x11"
    assert info["signature"] == "sha1"
    assert info["signature_valid"] is True
    assert info["metadata"] == {"Cfg": {"cmd": "touch:/tmp/phar_hit", "ttl": 0, "debug": False}}
    assert [row["name"] for row in info["files"]] == ["payload.txt"]
    assert info["manifest_len"] > 0


def test_parse_phar_detects_a_tampered_signature():
    blob = bytearray(build_phar({"cmd": "echo:x"}))
    blob[40] = (blob[40] + 1) % 256          # 改签名覆盖区内的一个字节
    info = parse_phar(bytes(blob))
    assert info["signature_valid"] is False


def test_parse_phar_rejects_non_phar():
    with pytest.raises(ValueError):
        parse_phar(b"<?php echo 1; ?>not a phar")


def test_build_phar_requires_halt_compiler_stub():
    with pytest.raises(ValueError):
        build_phar({"cmd": "echo:x"}, stub=b"<?php echo 1;")


# ---------------------------------------------------------------------------
# PHAR 靶场（真端口）
# ---------------------------------------------------------------------------
@requires_labs
def test_phar_lab_upload_then_trigger(tmp_path):
    hit_path = tmp_path / "phar_hit"
    with harness().run_lab(phar_lab().create_app, HOST, PHAR_PORT):
        base = f"http://{HOST}:{PHAR_PORT}"
        with PharHunter(base, hit_path=str(hit_path)) as hunter:
            result = hunter.run()
    assert result["status"] == "exploited"
    assert result["found"] is True
    assert result["upload_point"] == "/upload"
    response = result["trigger"]["response"]
    assert response["triggered"] is True
    assert response["gadget"] == "Cfg::__destruct"
    assert hit_path.is_file()
    assert "phar gadget executed" in hit_path.read_text("utf-8")


@requires_labs
def test_phar_lab_without_upload_point_says_so(tmp_path):
    with harness().run_lab(lambda: phar_lab().create_app("noupload"), HOST, PHAR_PORT):
        base = f"http://{HOST}:{PHAR_PORT}"
        with PharHunter(base, hit_path=str(tmp_path / "phar_hit")) as hunter:
            result = hunter.run()
    assert result["status"] == "no_upload_point"
    assert result["found"] is False
    assert len(result["probed_paths"]) >= 3
    assert not (tmp_path / "phar_hit").exists()


@requires_labs
def test_phar_lab_reports_missing_serialized_metadata():
    """上传一个没有序列化元数据的文件：靶场必须诚实说"没触发"。"""
    with harness().run_lab(phar_lab().create_app, HOST, PHAR_PORT):
        base = f"http://{HOST}:{PHAR_PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            client.post(
                f"{base}/upload", params={"name": "plain.png"}, content=b"\x89PNG plain"
            )
            resp = client.get(f"{base}/run", params={"file": "plain.png"})
    body = resp.json()
    assert resp.status_code == 200
    assert body["triggered"] is False
    assert "no serialized metadata" in body["detail"]


# ---------------------------------------------------------------------------
# CMDI
# ---------------------------------------------------------------------------
@requires_labs
def test_split_injection_handles_all_separators():
    assert cmdi_lab().split_injection("127.0.0.1;id") == ("127.0.0.1", ["id"])
    assert cmdi_lab().split_injection("127.0.0.1|id") == ("127.0.0.1", ["id"])
    assert cmdi_lab().split_injection("127.0.0.1$(id)") == ("127.0.0.1", ["id"])
    assert cmdi_lab().split_injection("127.0.0.1`id`") == ("127.0.0.1", ["id"])
    assert cmdi_lab().split_injection("127.0.0.1") == ("127.0.0.1", [])


def test_reflect_marker_is_strict():
    assert REFLECT_MARKER.search("uid=1000(labuser) gid=1000(labuser)")
    assert not REFLECT_MARKER.search("execute id now")
    assert not REFLECT_MARKER.search("guid=2")
    assert not REFLECT_MARKER.search("valid=1")
    assert not REFLECT_MARKER.search("PING 127.0.0.1 (127.0.0.1): 56 data bytes")


@requires_labs
def test_cmdi_reflected_hit_and_baseline_clean():
    with harness().run_lab(cmdi_lab().create_app, HOST, CMDI_PORT):
        base = f"http://{HOST}:{CMDI_PORT}"
        with CmdiHunter(base) as hunter:
            result = hunter.check_reflected()
    assert result["hit"] is True
    assert "uid=" in result["output"]
    assert result["payload"] in [tpl.format(b="127.0.0.1") for tpl in PAYLOAD_TEMPLATES]
    assert len(result["baseline"]) == 5
    assert result["false_positive"] == 0


@requires_labs
def test_cmdi_blind_hits_the_sink():
    with harness().run_lab(cmdi_lab().create_app, HOST, CMDI_PORT):
        base = f"http://{HOST}:{CMDI_PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            def sink():
                return client.get(f"{base}/_sink").json()["lookups"]

            with CmdiHunter(base) as hunter:
                blind = hunter.check_blind(sink_reader=sink)
    assert blind["hit"] is True
    assert blind["sink_after"] > blind["sink_before"]
    assert any(blind["marker"] in row for row in blind["new_sink_entries"])


def test_cmdi_events_shape():
    result = {
        "hits": [
            {"type": "command_injection", "variant": "reflected", "payload": "127.0.0.1;id"}
        ]
    }
    events = CmdiHunter.to_events(result)
    assert events[0]["type"] == "cmdi_hit"
    empty = CmdiHunter.to_events({"hits": [], "reflected": {}, "blind": {}})
    assert empty[0]["type"] == "cmdi_not_found"
