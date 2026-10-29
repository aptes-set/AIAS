"""CP-5 · 5.3 反序列化入口验证单测（离线）。"""
import base64

from app.agents.web import deserialization as D


def test_detect_formats():
    assert "java" in D.detect("token=rO0ABXQABHRlc3Q=")
    assert "php" in D.detect('data=O:8:"stdClass":1:{s:4:"test";s:4:"test";}')
    assert "python" in D.detect("payload=" + D.base64_pickle(1))
    assert "dotnet" in D.detect("__VIEWSTATE=AAEAAAD/////AQAAAAAAAAAM")
    assert "yaml" in D.detect("!!python/object/apply:os.system []")
    assert D.detect("normal text") == []


def test_payloads_are_benign_and_malformed():
    java = {p["variant"]: p["value"] for p in D.payloads("java")}
    assert set(java) == {"benign", "malformed"}
    assert java["benign"].startswith("rO0AB")

    php = {p["variant"]: p["value"] for p in D.payloads("php")}
    assert php["benign"].startswith('O:8:"stdClass"')
    assert php["malformed"].count("{") == 1

    py = {p["variant"]: p["value"] for p in D.payloads("python")}
    assert base64.b64decode(py["benign"])  # 可解码
    assert D.payloads("dotnet") == []


def test_judge_deser_errors():
    v, conf, _ = D.judge(
        {"status": 500, "body": "java.io.StreamCorruptedException: invalid stream header"},
        {"format": "java", "variant": "malformed"},
    )
    assert v == "success" and conf >= 0.8
    assert D.judge({"status": 500, "body": "Warning: unserialize(): Error at offset 0"},
                   {"format": "php"})[0] == "success"
    assert D.judge({"status": 200, "body": "ok"}, {"format": "java"})[0] == "uncertain"
    assert D.judge({"status": 403})[0] == "fail"
    assert D.judge({"status": 200, "body": "blocked by waf"})[0] == "fail"


def test_plan_java():
    out = D.plan("POST http://t.example/api?token=rO0ABXQABHRlc3Q= java serialized 反序列化")
    assert out["ok"] is True
    assert out["format"] == "java"
    assert out["param"] == "token"
    assert len(out["branches"]) == 2
    b = out["branches"][0]
    assert b.judge == {"kind": "deser", "format": "java", "variant": "benign"}
    assert b.args["label"] == "deser:java:benign"


def test_plan_post_body():
    out = D.plan("http://t.example/api?token=rO0ABXQABHRlc3Q=", method="POST")
    b = out["branches"][0]
    assert b.args["method"] == "POST"
    assert b.args["body"].startswith("token=")
    assert "application/x-www-form-urlencoded" in b.args["headers"]["Content-Type"]


def test_plan_rejects_unsafe_formats():
    assert D.plan("AAEAAAD///// BinaryFormatter")["ok"] is False
    assert "BinaryFormatter" in D.plan("AAEAAAD///// BinaryFormatter")["reason"]
    assert D.plan("!!python/object/apply:os.system []")["ok"] is False


def test_plan_requires_url_and_param():
    assert D.plan("rO0ABXQABHRlc3Q= 反序列化")["ok"] is False
    assert D.plan("http://t.example/static")["ok"] is False
