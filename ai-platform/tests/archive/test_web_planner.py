# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.planning / verdicts / web.planner。
# 对应能力现由 app/agent/construct_tools.py 的探测 + judge_* 函数；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-5 Web 规划分派 / 统一 planning 门面 / 分支判定。"""
from app.agents import planning
from app.agents.verdicts import judge_steps
from app.agents.web import planner as W


def test_family_for_web():
    assert W.family_for("multipart/form-data upload 文件上传") == "upload"
    assert W.family_for("http://t/download?file=../../../etc/passwd 目录穿越") == "lfi"
    assert W.family_for("rO0ABXQABHRlc3Q= java serialized 反序列化") == "deser"
    assert W.family_for("普通页面") is None


def test_plan_dispatch():
    up = W.plan("POST https://t/upload.php multipart", family="upload")
    assert up["ok"] and up["family"] == "upload"
    lfi = W.plan("http://t/dl?file=x", family="lfi")
    assert lfi["ok"] and lfi["family"] == "lfi"
    de = W.plan("http://t/api?token=rO0ABXQABHRlc3Q=", family="deser")
    assert de["ok"] and de["family"] == "deser"
    assert W.plan("nothing", family="nope")["ok"] is False


def test_plan_summary_web():
    planned = W.plan("POST https://t/upload.php multipart", family="upload", max_branches=1)
    summary = W.plan_summary(planned)
    assert summary["count"] == 1
    assert summary["family"] == "upload"
    assert summary["details"]["upload_url"] == "https://t/upload.php"


def test_unified_planning_family_for():
    assert planning.family_for("Bearer eyJabc.eyJdef.ghi") in ("jwt", None)
    assert planning.family_for("multipart upload") == "upload"
    assert planning.family_for("../../etc/passwd") == "lfi"
    assert planning.family_for("normal page") is None


def test_unified_planning_dispatch():
    up = planning.plan("POST https://t/upload.php multipart", max_branches=1)
    assert up["family"] == "upload"
    lfi = planning.plan("http://t/dl?file=x")
    assert lfi["family"] == "lfi"
    jwt_signal = ("GET https://api.example.com/me Authorization: Bearer "
                  "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc")
    jwt_plan = planning.plan(jwt_signal)
    assert jwt_plan["family"] == "jwt"


def test_judge_steps_web_dispatch():
    assert judge_steps({"kind": "lfi"}, [{"status": 200, "body": "root:x:0:0"}])[0] == "success"
    assert judge_steps({"kind": "upload_accepted"}, [{"status": 403}])[0] == "fail"
    assert judge_steps({"kind": "deser", "format": "php"},
                       [{"status": 500, "body": "unserialize(): Error"}])[0] == "success"
    # authz 仍走原路径（IDOR 双响应 + 受害者标记）
    assert judge_steps(
        {"kind": "idor", "victim_marker": "v"},
        [{"status": 200, "body": '{"owner":"v"}'}, {"status": 403}],
    )[0] == "success"
