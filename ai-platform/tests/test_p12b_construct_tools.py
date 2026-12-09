"""P12-B upload 判定器的对抗复验（B3）：纯函数离线单测，六场景 + 回归。

判定器不联网是设计约束（见 ``construct_tools`` 模块 docstring），
所以六个对抗场景都在这里直接构造 ``probes`` 列表复现：

  S1  HTML 转义回吐          —— 期望 candidate（转义≠执行，别误判 confirmed）
  S2  输出被 64KB 截断        —— 期望 candidate + reason 带 body_truncated=true
  S3  真执行 + 页面另有源码副本 —— 期望 confirmed（旧版漏判成 candidate）
  S4  4xx/5xx 错误页回显      —— 期望 candidate（错误页不是执行证明）
  S5  静态原样回吐 text/plain —— 期望 candidate
  S6  marker 被 base64 编码   —— 期望 candidate（已知盲区，不放宽判定）

契约 I5：无执行证明最高只能 candidate。以下每组都同时钉住“不许为了变绿放宽”。
"""
from __future__ import annotations

import base64
import html
import json
from urllib.parse import quote

from app.agent.construct_tools import (
    MAX_FETCH_BYTES,
    RAW_ECHO_HINTS,
    _body_text_ex,
    judge_upload_probes,
    markup_for,
)

MARKER = "AIASEXEC0123456789ab"
SOURCE = markup_for(MARKER)
PHP_LINE = f"<?php /* [EXEC:{MARKER}] */ echo '[EXEC:{MARKER}]'; ?>"


def _probe(pid: str = "U1_plain", filename: str = "aias_probe.php",
           accepted: bool = True, body: str = "", stored_name: str = "",
           fetch_status: int = 200, status: int = 200,
           body_truncated: bool = False) -> dict:
    return {"id": pid, "filename": filename, "accepted": accepted, "status": status,
            "stored_name": stored_name or filename, "fetch_body": body,
            "fetch_status": fetch_status, "body_truncated": body_truncated}


def _verdict(probes, **kwargs) -> dict:
    return judge_upload_probes(probes, MARKER, **kwargs)


# ---------------------------------------------------------------- 契约回归
def test_raw_echo_hints_are_source_syntax_only():
    """``[EXEC:`` 是执行回显的格式，不能当源码特征——否则 confirmed 永远不可达。"""
    assert "[EXEC:" not in RAW_ECHO_HINTS
    assert "<?php" in RAW_ECHO_HINTS and "GIF89a" in RAW_ECHO_HINTS


def test_pure_execution_echo_is_confirmed():
    """php 分支真执行后输出的就是 ``[EXEC:<marker>]``：这必须是 confirmed。"""
    out = _verdict([_probe(body=f"[EXEC:{MARKER}]")])
    assert out["verdict"] == "confirmed"
    assert out["evidence"]["source_masked"] is False


def test_executed_page_with_extra_output_is_confirmed():
    out = _verdict([_probe(body=f"EXECUTED\n{MARKER}\n[EXEC:{MARKER}]\n")])
    assert out["verdict"] == "confirmed"


# ------------------------------------------------------------- S1 HTML 转义
def test_s1_html_escaped_echo_is_candidate_not_confirmed():
    """服务端 html.escape 后回吐：转义不是执行，不能判 confirmed。"""
    body = f"<html><body><pre>{html.escape(SOURCE)}</pre></body></html>"
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "candidate"
    assert "取回未出现执行证明" in out["reason"]


def test_s1_escaped_echo_with_custom_hints_is_candidate():
    """先 unescape 再比源码特征：只转义 ``< >`` 且不带 GIF 头的回吐也要被拦住。

    自定义 raw_hints=("<?php",) 时，旧逻辑看到的是 ``&lt;?php`` → 源码特征不命中 →
    marker 命中 → 误判 confirmed。防的是“转义绕过源码特征”这一类假阳性。
    """
    body = f"<pre>{html.escape(PHP_LINE)}</pre>"
    out = _verdict([_probe(body=body)], raw_hints=("<?php",))
    assert out["verdict"] == "candidate"


def test_s1_escaping_does_not_confirm_marker_only_payload():
    """只把 marker 渲染出来（没有源码特征）时仍按执行算——这是有意的，不是漏洞。"""
    out = _verdict([_probe(body=f"<p>{MARKER}</p>")])
    assert out["verdict"] == "confirmed"


# --------------------------------------------------------- S2 输出被截断
def test_s2_truncated_body_is_candidate_with_explicit_flag():
    """真执行但 marker 落在 64KB 窗口之后：只能是 candidate，且必须写明截断。"""
    truncated_body = ("A" * (MAX_FETCH_BYTES - 8))  # marker 被 handler 截掉
    out = _verdict([_probe(body=truncated_body, body_truncated=True)])
    assert out["verdict"] == "candidate"
    assert "body_truncated=true" in out["reason"]
    assert out["evidence"]["body_truncated"] == ["U1_plain"]


def test_s2_truncated_even_with_marker_is_capped_at_candidate():
    """截断 + marker 命中：无法证明“页面里没有源码副本”，按任务约定降为 candidate + 说明。"""
    body = f"<pre>{html.escape(SOURCE)}</pre>{MARKER}"
    out = _verdict([_probe(body=body, body_truncated=True)])
    assert out["verdict"] == "candidate"
    assert "body_truncated=true" in out["reason"]


def test_s2_handler_reports_truncation_flag():
    """``_body_text_ex`` 必须把“超过 64KB”这个事实往上传，否则判定器无从解释。"""

    class _Resp:
        def __init__(self, content: bytes) -> None:
            self.content = content

    small_text, small_cut = _body_text_ex(_Resp(b"x" * 10))
    assert small_cut is False and small_text == "x" * 10

    big_text, big_cut = _body_text_ex(_Resp(b"y" * (MAX_FETCH_BYTES + 1)))
    assert big_cut is True
    assert len(big_text) == MAX_FETCH_BYTES


def test_s2_untruncated_body_has_no_truncation_noise():
    out = _verdict([_probe(body=f"[EXEC:{MARKER}]")])
    assert out["evidence"] == {"id": "U1_plain", "stored": None, "fetch_status": 200,
                              "source_masked": False,
                              "snippet": f"[EXEC:{MARKER}]"}


# ------------------------------------- S3 真执行 + 页面里同时有源码副本
def test_s3_execution_with_escaped_source_copy_is_confirmed():
    """页面一边贴源码副本（<pre> 转义）一边回显执行结果：这是真执行，旧版漏判。"""
    body = (f"<html><body><div class='out'>[EXEC:{MARKER}]</div>"
            f"<pre class='src'>{html.escape(SOURCE)}</pre></body></html>")
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "confirmed"
    assert out["evidence"]["source_masked"] is True
    assert "源码副本" in out["reason"]


def test_s3_execution_with_raw_source_copy_is_confirmed():
    """源码副本没转义（``<pre>`` 里直接是 ``<?php``）也不能把真执行压成 candidate。"""
    body = (f"<html><body><div class='out'>[EXEC:{MARKER}]</div>"
            f"<pre>{SOURCE}</pre></body></html>")
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "confirmed"


def test_s3_output_wrapped_in_pre_is_still_confirmed():
    """遮蔽只针对“内部本身带源码特征”的区块：执行输出被包在 <pre> 里不能误遮。"""
    body = f"<pre class='console'>[EXEC:{MARKER}]</pre>"
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "confirmed"


def test_s3_unclosed_pre_source_echo_stays_candidate():
    """未闭合的 <pre> 不能被当成“遮蔽成功”，否则源码回吐会被判成执行。"""
    body = f"<pre>{SOURCE}"
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "candidate"


def test_s3_source_in_textarea_is_masked():
    body = (f"<div>[EXEC:{MARKER}]</div><textarea>{html.escape(SOURCE)}</textarea>")
    assert _verdict([_probe(body=body)])["verdict"] == "confirmed"


# ---------------------------------------------- S4 错误页回显 payload
def test_s4_error_page_marker_is_candidate_not_confirmed():
    """500 页面回显 marker：错误页不是执行证明（旧版判 confirmed，是假阳性）。"""
    body = f"<html><body><h1>500 Internal Server Error</h1><p>failed {MARKER}</p></body></html>"
    out = _verdict([_probe(body=body, fetch_status=500)])
    assert out["verdict"] == "candidate"
    assert out["evidence"]["fetch_status_blocked"] == ["U1_plain"]
    assert "错误页回显不构成执行证明" in out["reason"]


def test_s4_error_page_raw_echo_is_candidate():
    out = _verdict([_probe(body=f"<pre>{html.escape(SOURCE)}</pre>", fetch_status=500)])
    assert out["verdict"] == "candidate"


def test_s4_403_fetch_is_candidate():
    out = _verdict([_probe(body=MARKER, fetch_status=403)])
    assert out["verdict"] == "candidate"


def test_s4_unknown_fetch_status_keeps_offline_contract():
    """离线用例可能不带 fetch_status：未知状态不拦，否则纯函数判定器无法离线复现。"""
    probe = _probe(body=f"[EXEC:{MARKER}]")
    probe.pop("fetch_status")
    assert judge_upload_probes([probe], MARKER)["verdict"] == "confirmed"


# ------------------------------------------- S5 静态原样回吐 + text/plain
def test_s5_static_plain_echo_is_candidate():
    out = _verdict([_probe(body=SOURCE)])
    assert out["verdict"] == "candidate"
    assert out["evidence"]["raw_echo"] == ["U1_plain"]
    assert "原样回吐" in out["reason"] or "执行标记被截断" in out["reason"]


def test_s5_static_echo_wrapped_in_html_is_candidate():
    body = (f"<html><body><pre>{html.escape(SOURCE)}</pre></body></html>")
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "candidate"


def test_s5_htaccess_static_echo_alone_is_refuted():
    """``.htaccess`` 不在 EXEC_EXTS 里：单独回吐只能 refuted（后缀不构成解析绕过）。"""
    content = (f"AddType application/x-httpd-php .jpg\n# [EXEC:{MARKER}]\n")
    probe = _probe("U7_htaccess", ".htaccess", body=content)
    out = _verdict([probe])
    assert out["verdict"] == "refuted", json.dumps(out, ensure_ascii=False)[:200]
    assert out["reason"].strip()


def test_s5_htaccess_static_echo_with_php_probe_is_candidate():
    """htaccess + 一个 .php 探针：raw_echo 里要能看出 htaccess 是静态回吐。"""
    content = (f"AddType application/x-httpd-php .jpg\n# [EXEC:{MARKER}]\n")
    probes = [_probe("U7_htaccess", ".htaccess", body=content),
              _probe("U1_plain", "aias_probe.php", body=SOURCE)]
    out = _verdict(probes)
    assert out["verdict"] == "candidate"
    assert "U7_htaccess" in out["evidence"]["raw_echo"]


# ---------------------------------------- S6 marker 被编码（已知盲区）
def test_s6_base64_marker_is_known_blind_spot():
    """服务端把回显 base64 掉：拿不到字面 marker → 只能 candidate（记录，不放宽）。"""
    body = base64.b64encode(f"[EXEC:{MARKER}]".encode()).decode()
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "candidate"
    assert "取回未出现执行证明" in out["reason"]


def test_s6_urlencoded_full_echo_is_still_candidate():
    """整体 URL 编码回吐：字母数字的 ``GIF89a``/marker 都活得下来，仍按原样回吐判。"""
    body = quote(SOURCE, safe="")
    out = _verdict([_probe(body=body)])
    assert out["verdict"] == "candidate"
    assert out["evidence"]["raw_echo"] == ["U1_plain"]


# ------------------------------------------------------- 判定器不许放宽
def test_no_proof_never_confirms_across_all_probes():
    """即使 8 条探针全被接受，只要没有执行证明，最高 candidate。"""
    probes = [_probe(f"U{i}", "x.php", body=SOURCE) for i in range(8)]
    out = judge_upload_probes(probes, MARKER)
    assert out["verdict"] == "candidate"
    assert out["evidence"]["raw_echo"] == [f"U{i}" for i in range(8)]


def test_refuted_path_still_explains_itself():
    probes = [_probe("U1_plain", "x.php", accepted=False, body="")]
    out = judge_upload_probes(probes, MARKER)
    assert out["verdict"] == "refuted"
    assert out["reason"].strip()
