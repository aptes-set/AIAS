"""CP-5 · 5.1 文件上传验证单测（离线）。"""
from app.agents.web import upload as U

HTML = """
<form action="/upload.php" method="post" enctype="multipart/form-data">
  <input type="text" name="title" />
  <input type="file" name="avatar" />
  <button>upload</button>
</form>
"""


def test_find_upload_forms_and_field():
    forms = U.find_upload_forms(HTML)
    assert len(forms) == 1
    assert forms[0]["action"] == "/upload.php"
    assert forms[0]["file_field"] == "avatar"
    assert U.guess_file_field(HTML) == "avatar"
    assert U.find_upload_forms("<form><input name=x></form>") == []


def test_build_multipart_structure():
    body, ctype = U.build_multipart(
        {"title": "t"}, file_field="f", filename="a.php", content="MARK",
        content_type="application/x-php", boundary="BOUND",
    )
    assert ctype == "multipart/form-data; boundary=BOUND"
    assert 'name="title"' in body and "t" in body
    assert 'filename="a.php"' in body
    assert "Content-Type: application/x-php" in body
    assert "MARK" in body
    assert body.startswith("--BOUND")
    assert body.rstrip().endswith("--BOUND--")


def test_filename_variants_cover_bypasses():
    ids = {v["id"] for v in U.filename_variants("ABC")}
    assert {"ext-php", "double-ext", "null-byte"} <= ids


def test_judge_accepted():
    assert U.judge_accepted({"status": 200})[0] == "success"
    assert U.judge_accepted({"status": 403})[0] == "fail"
    assert U.judge_accepted({"status": 200, "body": "invalid file type"})[0] == "fail"
    assert U.judge_accepted({"status": 302, "headers": {"Location": "/login"}})[0] == "fail"
    assert U.judge_accepted({"error": "timeout"})[0] == "uncertain"
    assert U.judge_accepted({"status": 500})[0] == "uncertain"


def test_judge_stored():
    up = {"status": 200, "body": "ok"}
    landing = {"status": 200, "body": "hello UNIT_MARK world"}
    verdict, conf, _ = U.judge_stored(up, landing, "UNIT_MARK")
    assert verdict == "success" and conf >= 0.9
    assert U.judge_stored(up, {"status": 404}, "UNIT_MARK")[0] == "uncertain"
    assert U.judge_stored({"status": 403}, {"status": 200}, "M")[0] == "fail"
    assert U.judge_stored(up, {"status": 200, "body": "no marker"}, "M")[0] == "uncertain"


def test_judge_exec():
    ok, conf, _ = U.judge_exec({"status": 200, "body": "eval: UNIT"}, "UNIT")
    assert ok == "success" and conf >= 0.85
    assert U.judge_exec({"status": 200, "body": "<?php echo 'UNIT'; ?>"}, "UNIT")[0] == "fail"
    assert U.judge_exec({"status": 500}, "UNIT")[0] == "uncertain"


def test_plan_stored_without_landing():
    out = U.plan("POST https://t.example/upload.php multipart 上传", marker="UNITMARK")
    assert out["ok"] is True
    assert out["family"] == "upload"
    assert out["marker"] == "UNITMARK"
    assert len(out["branches"]) == 3
    b = out["branches"][0]
    assert b.judge["kind"] == "upload_accepted"
    assert len(b.steps) == 1
    assert "multipart/form-data" in b.args["headers"]["Content-Type"]
    assert "UNITMARK" in b.args["body"]
    assert 'filename="sntl_UNITMARK.php"' in b.args["body"]


def test_plan_stored_with_landing():
    out = U.plan("POST https://t.example/upload.php", marker="UNITMARK",
                 landing_template="https://t.example/files/{filename}")
    b = out["branches"][0]
    assert b.judge["kind"] == "upload_stored"
    assert len(b.steps) == 2
    assert b.steps[1]["args"]["url"].endswith("sntl_UNITMARK.php")
    assert b.steps[1]["args"]["label"].startswith("upload:landing:")


def test_plan_exec_mode():
    out = U.plan("POST https://t.example/upload.php", marker="UNITMARK", mode="exec",
                 landing_template="https://t.example/files/{filename}")
    b = out["branches"][0]
    assert out["mode"] == "exec"
    assert "<?php echo" in b.args["body"]
    assert b.judge["kind"] == "upload_exec"


def test_plan_requires_url():
    assert U.plan("没有 URL 的上传信号")["ok"] is False
