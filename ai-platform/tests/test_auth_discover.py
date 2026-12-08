"""DOM 字段识别（app/auth/discover.py）测试。

验收要点：label/aria-label/placeholder/name/autocomplete 都能用；识别不了**不猜类型**，
直接 ``needs_browser=True``；刷脸文本命中即 ``biometric_detected``。
"""
from __future__ import annotations

from app.auth.discover import discover

LOGIN_HTML = """
<form method="post">
  <label for="email">邮箱</label>
  <input id="email" name="email" type="text" required>

  <label>密码 <input name="pwd" type="password"></label>

  <input name="mobile" type="tel" placeholder="手机号" required>
  <input name="captchaCode" aria-label="图形验证码">
  <input name="email_code" placeholder="邮箱验证码">
  <select name="question" aria-label="安全问题">
    <option>母亲的名字</option>
    <option>第一所学校</option>
  </select>
  <input type="checkbox" name="remember" aria-label="记住我">
  <input name="custom_thing" type="text" placeholder="自定义问题">
</form>
"""


def _by_key(result: dict) -> dict[str, dict]:
    return {f["key"]: f for f in result["fields"]}


def test_maps_known_fields_to_chinese_labels():
    result = discover(LOGIN_HTML)
    fields = _by_key(result)

    assert fields["email"]["type"] == "email"
    assert fields["email"]["label"] == "邮箱"
    assert fields["email"]["required"] is True

    assert fields["password"]["type"] == "password"
    assert fields["password"]["label"] == "密码"

    assert fields["phone"]["type"] == "tel"
    assert fields["phone"]["label"] == "手机号"

    assert fields["captchaCode"]["type"] == "captcha"
    assert fields["captchaCode"]["label"] == "图形验证码"

    assert fields["email_code"]["type"] == "sms_code"
    assert fields["email_code"]["label"] == "邮箱验证码"

    assert fields["question"]["type"] == "select"
    assert fields["question"]["options"] == ["母亲的名字", "第一所学校"]

    assert fields["remember"]["type"] == "checkbox"


def test_unknown_field_is_not_guessed():
    result = discover(LOGIN_HTML)
    unknown_keys = {u["name"] for u in result["unknown_fields"]}
    assert "custom_thing" in unknown_keys
    unknown = next(u for u in result["unknown_fields"] if u["name"] == "custom_thing")
    assert unknown["type"] is None          # 不猜类型
    assert unknown["reason"]
    assert result["needs_browser"] is True


def test_all_fields_recognized_means_no_browser_fallback():
    html = """
    <form>
      <label for="u">用户名</label><input id="u" name="username">
      <label for="p">密码</label><input id="p" name="password" type="password">
    </form>
    """
    result = discover(html)
    assert result["needs_browser"] is False
    assert result["unknown_fields"] == []
    assert [f["key"] for f in result["fields"]] == ["username", "password"]


def test_conflicting_signals_require_browser():
    """标签写"邮箱"但 name 是 username → 冲突，交给浏览器而不是硬猜。"""
    html = '<label for="x">邮箱</label><input id="x" name="username" type="text">'
    result = discover(html)
    assert result["fields"] == []
    assert result["needs_browser"] is True
    assert result["unknown_fields"][0]["type"] is None


def test_autocomplete_signal():
    html = '<input name="f1" autocomplete="one-time-code">'
    result = discover(html)
    assert result["fields"][0]["type"] == "sms_code"
    assert result["fields"][0]["autocomplete"] == "one-time-code"


def test_biometric_page_text():
    result = discover("<html><body>请完成人脸识别</body></html>", page_text="活体检测中")
    assert result["biometric_detected"] is True
    assert "人脸" in result["biometric_hits"] or "活体" in result["biometric_hits"]


def test_custom_markers():
    result = discover("<div>Scan your FACEID</div>", biometric_markers=["faceid", "刷脸"])
    assert result["biometric_detected"] is True


def test_js_shell_hint():
    result = discover("<html><noscript>Please enable JavaScript</noscript></html>")
    assert result["needs_browser"] is True
    assert "js_shell" in result["hints"] or "反爬" in " ".join(result["reasons"])


def test_hidden_and_csrf_are_skipped():
    html = (
        '<input type="hidden" name="_csrf" value="x">'
        '<input type="hidden" name="token" value="y">'
        '<input name="email" type="email">'
    )
    result = discover(html)
    assert [f["key"] for f in result["fields"]] == ["email"]


def test_no_inputs_means_browser():
    result = discover("<html><body><div>loading…</div></body></html>")
    assert result["fields"] == []
    assert result["needs_browser"] is True


def test_duplicate_keys_get_suffixed():
    html = '<input name="email" type="email"><input name="email" type="email">'
    result = discover(html)
    keys = [f["key"] for f in result["fields"]]
    assert keys == ["email", "email_2"]
    assert result["fields"][1]["key_conflict"] is True


def test_malformed_html_does_not_raise():
    result = discover('<label for="a">邮箱<input name="email" type="email"')
    assert isinstance(result["fields"], list)
