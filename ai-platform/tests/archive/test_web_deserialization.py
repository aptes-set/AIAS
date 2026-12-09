# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.web.deserialization。
# 对应能力现由 app/agent/construct_tools.py（build_deser_payloads / judge_deserialize），覆盖见 tests/test_construct_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-5 · 5.3 反序列化入口验证（benign/malformed + 差分，.NET/YAML 安全探针）。"""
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
    assert base64.b64decode(py["benign"])
    # .NET/YAML 只投安全探针
    assert {p["variant"] for p in D.payloads("dotnet")} == {"benign", "malformed"}
    assert {p["variant"] for p in D.payloads("yaml")} == {"benign", "malformed"}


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


def test_judge_diff():
    benign = {"status": 200, "body": '{"ok":true}'}
    malformed_err = {"status": 500, "body": "java.io.StreamCorruptedException"}
    v, conf, _ = D.judge_diff([benign, malformed_err], {"format": "java"})
    assert v == "success" and conf >= 0.8

    status_diff = [benign, {"status": 400, "body": "bad"}]
    assert D.judge_diff(status_diff, {"format": "java"})[0] == "success"

    same = [{"status": 200, "body": "same"}, {"status": 200, "body": "same"}]
    assert D.judge_diff(same, {"format": "java"})[0] == "fail"
    assert D.judge_diff([benign], {"format": "java"})[0] == "uncertain"


def test_plan_java_has_diff_branch():
    out = D.plan("POST http://t.example/api?token=rO0ABXQABHRlc3Q= java serialized 反序列化")
    assert out["ok"] is True
    assert out["format"] == "java"
    assert out["param"] == "token"
    assert len(out["branches"]) == 2
    assert out["branches"][0].judge == {"kind": "deser", "format": "java", "variant": "benign"}
    diff = out["branches"][1]
    assert diff.judge["kind"] == "deser_diff"
    assert len(diff.steps) == 2


def test_plan_post_body():
    out = D.plan("http://t.example/api?token=rO0ABXQABHRlc3Q=", method="POST")
    b = out["branches"][0]
    assert b.args["method"] == "POST"
    assert b.args["body"].startswith("token=")
    assert "application/x-www-form-urlencoded" in b.args["headers"]["Content-Type"]


def test_plan_dotnet_and_yaml_use_safe_probes():
    dotnet = D.plan("http://t.example/api?viewstate=AAEAAAD/////AQAAAAAAAAAM BinaryFormatter")
    assert dotnet["ok"] is True
    assert dotnet["format"] == "dotnet"

    yaml = D.plan("http://t.example/api?data=!!python/object/apply:os.system [] yaml")
    assert yaml["ok"] is True
    assert yaml["format"] == "yaml"
    # 不允许真 gadget：payload 里不能出现 os.system / !!python
    for b in yaml["branches"]:
        body = (b.args or {}).get("body") or ""
        assert "os.system" not in body
        assert "!!python" not in body


def test_plan_requires_url_and_param():
    assert D.plan("rO0ABXQABHRlc3Q= 反序列化")["ok"] is False
    assert D.plan("http://t.example/static")["ok"] is False
