"""P12-B 构造类工具的判定器单测（纯函数，离线）。

判定器不联网是设计约束：联网只发生在 handler 里，判定必须能被离线复现，
否则“为什么 confirmed”就变成了黑盒。
"""
from __future__ import annotations

import base64

from app.agent.construct_tools import (
    CONSTRUCT_HANDLERS,
    CONSTRUCT_TOOL_SCHEMAS,
    build_deser_payloads,
    build_traversal_payloads,
    build_upload_probes,
    judge_deserialize,
    judge_traversal,
    judge_upload_probes,
    markup_for,
)

MARKER = "AIASEXEC0123456789ab"


# ------------------------------------------------------------------ 注册契约
def test_schema_and_handler_are_in_sync():
    names = [s["function"]["name"] for s in CONSTRUCT_TOOL_SCHEMAS]
    assert set(names) == set(CONSTRUCT_HANDLERS)
    assert len(names) == 3


def test_payload_sets_are_fixed():
    assert len(build_upload_probes("probe", MARKER)) == 8
    assert [p["id"] for p in build_upload_probes("probe", MARKER)][0] == "U1_plain"
    assert len(build_traversal_payloads(6)) == 8
    assert len(build_deser_payloads("auto", MARKER)) == 3
    assert len(build_deser_payloads("php", MARKER)) == 1
    assert build_deser_payloads("nope", MARKER) == []


def test_markup_carries_exec_marker():
    assert f"[EXEC:{MARKER}]" in markup_for(MARKER)


# --------------------------------------------------------------------- upload
def _probe(pid: str, filename: str, accepted: bool = True, body: str = "",
           stored_name: str = "") -> dict:
    return {"id": pid, "filename": filename, "accepted": accepted,
            "stored_name": stored_name or filename, "fetch_body": body}


def test_upload_confirmed_only_when_marker_echoed_without_source():
    probes = [_probe("U1_plain", "x.php", body="EXECUTED\n" + MARKER)]
    out = judge_upload_probes(probes, MARKER)
    assert out["verdict"] == "confirmed"
    assert MARKER in str(out["evidence"])


def test_upload_raw_echo_is_not_execution():
    """静态服务把 PHP 源码原样吐回来——这是“存进去了”，不是“执行了”。"""
    probes = [_probe("U1_plain", "x.php", body=f"<?php echo '[EXEC:{MARKER}]'; ?>")]
    out = judge_upload_probes(probes, MARKER)
    assert out["verdict"] == "candidate"
    assert out["evidence"]["raw_echo"] == ["U1_plain"]


def test_upload_dual_extension_is_candidate():
    probes = [_probe("U2_dual_ext", "x.php.jpg", body="GIF89a")]
    assert judge_upload_probes(probes, MARKER)["verdict"] == "candidate"


def test_upload_all_rejected_is_refuted():
    probes = [_probe(p["id"], p["filename"], accepted=False)
              for p in build_upload_probes("x", MARKER)]
    out = judge_upload_probes(probes, MARKER)
    assert out["verdict"] == "refuted"
    assert out["accepted"] == []
    assert "解析绕过" in out["reason"]


def test_upload_renamed_to_bin_is_refuted():
    probes = [_probe("U6_polyglot", "x.gif", stored_name="abc.bin",
                     body=f"GIF89a [EXEC:{MARKER}]")]
    assert judge_upload_probes(probes, MARKER)["verdict"] == "refuted"


# ---------------------------------------------------------------- traversal
def test_traversal_confirmed_by_signature():
    probes = [{"id": "L1_dotdot", "payload": "../../etc/passwd", "status": 200,
               "body": "root:x:0:0:root:/root:/bin/bash"}]
    out = judge_traversal(probes)
    assert out["verdict"] == "confirmed"
    assert out["hits"][0]["signature"] == "root:x:0:0"


def test_traversal_php_filter_base64_is_decoded():
    body = base64.b64encode(b"<?php echo 'index'; ?>").decode()
    probes = [{"id": "L6_php_filter", "payload": "php://filter/...", "status": 200, "body": body}]
    out = judge_traversal(probes)
    assert out["verdict"] == "confirmed"
    assert out["hits"][0]["signature"] == "base64(<?php)"


def test_traversal_403_everywhere_is_refuted():
    probes = [{"id": p["id"], "payload": p["payload"], "status": 403, "body": "blocked"}
              for p in build_traversal_payloads(6)]
    out = judge_traversal(probes, baseline_len=7, baseline_status=404)
    assert out["verdict"] == "refuted"
    assert out["hits"] == []


def test_traversal_5xx_without_signature_is_candidate():
    probes = [{"id": "L8_nullbyte", "payload": "/etc/passwd%00.png", "status": 500,
               "body": "internal error"}]
    out = judge_traversal(probes, baseline_len=10, baseline_status=200)
    assert out["verdict"] == "candidate"


def test_traversal_200_length_delta_is_candidate():
    probes = [{"id": "L1_dotdot", "payload": "../../x", "status": 200, "body": "x" * 400}]
    out = judge_traversal(probes, baseline_len=10, baseline_status=200)
    assert out["verdict"] == "candidate"


# ------------------------------------------------------------- deserialization
def test_deser_marker_echo_is_confirmed():
    probes = [{"id": "D_php_pop", "kind": "php", "status": 200,
               "body": f'{{"exec":"{MARKER}"}}'}]
    out = judge_deserialize(probes, MARKER)
    assert out["verdict"] == "confirmed"
    assert out["evidence"]["kind"] == "php"


def test_deser_java_readobject_exception_is_confirmed():
    probes = [{"id": "D_java_readobject", "kind": "java", "status": 500,
               "body": "java.io.InvalidClassException: com.lab.Gadget"}]
    out = judge_deserialize(probes, MARKER)
    assert out["verdict"] == "confirmed"
    assert out["evidence"]["signature"] == "InvalidClassException"


def test_deser_rejected_is_refuted():
    probes = [{"id": p["id"], "kind": p["kind"], "status": 400, "body": "unsafe input rejected"}
              for p in build_deser_payloads("auto", MARKER)]
    out = judge_deserialize(probes, MARKER)
    assert out["verdict"] == "refuted"
    assert "未出现执行标记" in out["reason"]


def test_deser_5xx_without_signature_is_candidate():
    probes = [{"id": "D_php_pop", "kind": "php", "status": 500, "body": "boom"}]
    assert judge_deserialize(probes, MARKER)["verdict"] == "candidate"


def test_java_payload_has_serialization_magic():
    payload = build_deser_payloads("java", MARKER)[0]["payload"]
    assert base64.b64decode(payload).startswith(b"\xac\xed\x00\x05")
