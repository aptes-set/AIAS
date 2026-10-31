from app.agent.report import augment_report


class _Task:
    hint = "找到flag"
    hypotheses = [{"id": "H1", "claim": "coin"}]
    events = [
        {"type": "tool_call", "name": "fetch_js_content"},
        {"type": "tool_result", "result": {"exchange_id": "42"}},
        {"type": "thinking", "content": "DASCTF{abcd}"},
    ]


def test_augment_adds_five_lenses_and_flag():
    out = augment_report("# report", _Task())
    assert "## 五位一体分析" in out
    assert "fetch_js_content" in out
    assert "42" in out
    assert "DASCTF{abcd}" in out


def test_augment_does_not_duplicate():
    assert augment_report("## 五位一体分析\n- x", _Task()).count("## 五位一体分析") == 1
