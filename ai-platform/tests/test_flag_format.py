from app.agent.report import augment_report


class _Task:
    hint = "JDHflag{...}"
    hypotheses = []
    events = [
        {"type": "tool_call", "name": "execute_code"},
        {"type": "thinking", "content": "JDHflag{abcd1234}"},
    ]


def test_custom_flag_prefix_is_recognized():
    out = augment_report("# report", _Task())
    assert "JDHflag{abcd1234}" in out


def test_script_flag_noise_is_not_a_candidate():
    class _Noise(_Task):
        events = [{"type": "thinking", "content": '"flag{","DASCTF","dasc"'}]

    out = augment_report("# report", _Noise())
    assert "未取得/未验证" in out
