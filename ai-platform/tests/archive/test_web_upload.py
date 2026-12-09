# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.web.upload。
# 对应能力现由 app/agent/construct_tools.py（build_upload_probes / judge_upload_probes），覆盖见 tests/test_construct_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-5 · 5.1 文件上传验证单测（离线，含二进制/表单/落地候选）。"""
import base64

from app.agents.web import upload as U

HTML = """
<form action="/upload.php" method="post" enctype="multipart/form-data">
  <input type="hidden" name="csrf_token" value="tok-123" />
  <input type="text" name="title" value="t" />
  <input type="file" name="avatar" />
  <button>upload</button>
</form>
"""


def test_find_upload_forms_collects_fields():
    forms = U.find_upload_forms(HTML)
    assert len(forms) == 1
    assert forms[0]["action"] == "/upload.php"
    assert forms[0]["file_field"] == "avatar"
    assert forms[0]["fields"] == {"csrf_token": "tok-123", "title": "t"}
    assert U.guess_file_field(HTML) == "avatar"
    assert U.find_upload_forms("<form><input name=x></form>") == []


def test_build_multipart_text_and_bytes():
    body, ctype = U.build_multipart(
        {"title": "t"}, file_field="f", filename="a.php", content="MARK",
        content_type="application/x-php", boundary="BOUND",
    )
    assert ctype == "multipart/form-data; boundary=BOUND"
    assert 'filename="a.php"' in body and "MARK" in body

    raw, ctype2 = U.build_multipart_bytes(
        {"title": "t"}, file_field="f", filename="a.png",
        content=b"\x89PNG\r\n\x1a\nDATA", content_type="image/png", boundary="B2",
    )
    assert isinstance(raw, bytes)
    assert b'filename="a.png"' in raw and b"\x89PNG\r\n\x1a\n" in raw
    assert ctype2.endswith("boundary=B2")


def test_filename_and_binary_variants():
    ids = {v["id"] for v in U.filename_variants("ABC")}
    assert {"ext-php", "double-ext", "null-byte"} <= ids
    binary = U.binary_variants("ABC", exec_mode=True, limit=5)
    assert binary[0]["content"].startswith(U.PNG_MAGIC)
    assert b"<?php echo" in binary[1]["content"]


def test_landing_candidates():
    cands = U.landing_candidates("https://t.example/api/upload")
    assert any(c.endswith("/api/uploads/{filename}") for c in cands)
    assert any(c.endswith("/uploads/{filename}") for c in cands)
    assert all("{filename}" in c for c in cands)


def _resp(status=200, body="ok", label="upload:send:ext-php"):
    return {"status": status, "body": body, "label": label}


def test_judge_accepted():
    assert U.judge_accepted([_resp(200)])[0] == "success"
    assert U.judge_accepted([_resp(403)])[0] == "fail"
    assert U.judge_accepted([_resp(200, "invalid file type")])[0] == "fail"
    assert U.judge_accepted([_resp(302, "", "upload:send:x")])[0] == "uncertain"
    assert U.judge_accepted([{"error": "timeout"}])[0] == "uncertain"


def test_judge_stored_multiple_landings():
    upload = _resp(200, "ok", "upload:send:ext-php")
    good = _resp(200, "hello UNIT_MARK", "upload:landing:ext-php:0")
    bad = _resp(200, "not found", "upload:landing:ext-php:1")
    verdict, conf, _ = U.judge_stored([upload, bad, good], "UNIT_MARK")
    assert verdict == "success" and conf >= 0.9

    all_404 = [upload, _resp(404, "", "upload:landing:x:0")]
    assert U.judge_stored(all_404, "M")[0] == "uncertain"
    denied = [upload, _resp(403, "", "upload:landing:x:0")]
    assert U.judge_stored(denied, "M")[0] == "uncertain"
    assert U.judge_stored([_resp(403)], "M")[0] == "fail"


def test_judge_exec_uses_last_landing():
    upload = _resp(200, "ok", "upload:send:x")
    first = _resp(200, "no", "upload:landing:x:0")
    last = _resp(200, "eval UNIT", "upload:landing:x:1")
    assert U.judge_exec([upload, first, last], "UNIT")[0] == "success"
    src = _resp(200, "<?php echo 'UNIT'; ?>", "upload:landing:x:0")
    assert U.judge_exec([upload, src], "UNIT")[0] == "fail"


def test_plan_derives_landings_and_fields():
    out = U.plan("POST https://t.example/upload.php multipart " + HTML,
                 marker="UNITMARK", max_branches=1)
    assert out["ok"] is True
    assert out["fields"]["csrf_token"] == "tok-123"
    assert out["landings"]
    b = out["branches"][0]
    assert b.judge["kind"] == "upload_stored"
    # upload(0) + 2 个落地候选（隐藏字段已有值，不需要先取表单）
    assert len(b.steps) == 3
    assert b.steps[0]["args"]["label"].startswith("upload:send")
    assert "tok-123" in b.steps[0]["args"]["body"]


def test_plan_explicit_landing_single_step():
    out = U.plan("POST https://t.example/upload.php", marker="UNITMARK",
                 landing_template="https://t.example/files/{filename}",
                 max_branches=1)
    b = out["branches"][0]
    assert b.judge["kind"] == "upload_stored"
    assert len(b.steps) == 2
    assert b.steps[1]["args"]["url"].endswith("sntl_UNITMARK.php")


def test_plan_binary_branch():
    out = U.plan("POST https://t.example/upload.php", marker="UNITMARK",
                 max_branches=5)
    binary = next(b for b in out["branches"] if "binary" in b.args["label"])
    assert binary.args["bodyBase64"]
    raw = base64.b64decode(binary.args["bodyBase64"])
    assert raw.startswith(b"--") and U.PNG_MAGIC in raw


def test_plan_exec_mode():
    out = U.plan("POST https://t.example/upload.php", marker="UNITMARK", mode="exec",
                 landing_template="https://t.example/files/{filename}", max_branches=1)
    b = out["branches"][0]
    assert out["mode"] == "exec"
    assert "<?php echo" in b.args["body"]
    assert b.judge["kind"] == "upload_exec"


def test_plan_missing_csrf_fetches_form():
    html = ('<form action="/upload.php" enctype="multipart/form-data">'
            '<input type="hidden" name="csrf_token" value="" />'
            '<input type="file" name="f" /></form>')
    out = U.plan("POST https://t.example/upload.php " + html, marker="M", max_branches=1)
    b = out["branches"][0]
    assert b.steps[0]["args"]["label"] == "upload:form"
    assert "{{s1.html:csrf_token}}" in b.steps[1]["args"]["body"]


def test_plan_requires_url():
    assert U.plan("没有 URL 的上传信号")["ok"] is False
