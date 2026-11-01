from app.agent.report import finalize_from_task
from app.agent.tree import fingerprint, initial_tree, record_attempt


class _Task:
    hint = "拿到flag"
    events = [
        {"type": "thinking", "content": "正在分析业务逻辑"},
        {"type": "tool_call", "name": "http_request"},
        {"type": "tool_result", "result": {"exchange_id": "42"}},
    ]
    hypotheses = []
    report = None


def test_tree_duplicate_marks_hypothesis_dead():
    tree = initial_tree("http://target/", "找flag")
    args = {"method": "GET", "url": "http://target/"}
    first = record_attempt(tree, "http_request", args, status="failed")
    second = record_attempt(tree, "http_request", args, status="failed")
    assert first["fingerprint"] == second["fingerprint"]
    assert second["status"] == "duplicate"
    assert tree["hypotheses"][0]["status"] == "dead"
    assert tree["stats"]["duplicates"] == 1


def test_finalize_from_task_always_returns_report():
    out = finalize_from_task(_Task(), "用户主动停止")
    assert "收尾原因" in out
    assert "五位一体" in out
    assert "42" in out


def test_fingerprint_is_stable_for_dict_order():
    assert fingerprint("http_request", {"a": 1, "b": 2}) == fingerprint(
        "http_request", {"b": 2, "a": 1})
