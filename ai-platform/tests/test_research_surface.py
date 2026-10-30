"""Attack-surface inventory tests."""
from app.research.surface import build_surface, classify_param


def test_html_form_inventory():
    html = """
    <html><body>
      <form action="/login" method="post">
        <input name="username" value="alice">
        <input name="password" type="password">
        <input name="remember" type="checkbox" value="1">
      </form>
      <a href="/product?id=7&sort=price">p</a>
    </body></html>
    """
    s = build_surface(html=html)
    ids = {e["id"] for e in s["endpoints"]}
    assert "POST /login" in ids
    assert "GET /product" in ids
    login = next(e for e in s["endpoints"] if e["id"] == "POST /login")
    names = {p["name"] for p in login["params"]}
    assert {"username", "password", "remember"} <= names


def test_js_fetch_method_inference():
    js = 'fetch("/api/users/1?role=admin", {method: "POST", body: JSON.stringify(x)})'
    s = build_surface(js=js)
    ep = next(e for e in s["endpoints"] if e["path"] == "/api/users/{id}")
    assert ep["method"] == "POST"
    names = {p["name"] for p in ep["params"]}
    assert "role" in names


def test_openapi_body_properties():
    spec = {
        "paths": {
            "/api/orders": {
                "post": {
                    "parameters": [{"name": "trace", "in": "header", "schema": {"type": "string"}}],
                    "requestBody": {"content": {"application/json": {"schema": {
                        "properties": {"price": {"type": "number"}, "coupon": {"type": "string"}}}}}},
                }
            }
        }
    }
    s = build_surface(openapi=spec)
    ep = s["endpoints"][0]
    by_name = {p["name"]: p for p in ep["params"]}
    assert by_name["price"]["semantic"] == "business"
    assert by_name["price"]["location"] == "body"
    assert by_name["trace"]["location"] == "header"


def test_capture_requests_dedupe():
    reqs = [
        {"method": "GET", "url": "/api/item?id=1"},
        {"method": "get", "url": "/api/item?id=2"},
    ]
    s = build_surface(requests=reqs)
    assert s["stats"]["endpoints"] == 1
    assert s["stats"]["params"] == 1


def test_param_classification_priority():
    assert classify_param("file_path").semantic == "file"
    assert classify_param("redirect_url").semantic == "url"
    assert classify_param("cmd").semantic == "command"
    assert classify_param("template").semantic == "template"
    assert classify_param("user_id").semantic == "identity"
    assert classify_param("amount").semantic == "business"


def test_high_value_scoring():
    s = build_surface(js='fetch("/admin/upload?file=x")')
    ep = s["endpoints"][0]
    assert ep["score"] >= 70
    assert ep["auth_hint"]
    assert s["high_value"]


def test_dynamic_path_normalisation():
    s = build_surface(js='fetch("/api/user/12345/profile")')
    assert any(e["path"] == "/api/user/{id}/profile" for e in s["endpoints"])


def test_malformed_inputs_never_raise():
    assert build_surface(html="<form", js="fetch(", openapi="{not json")["stats"]["endpoints"] >= 0


def test_large_js_does_not_backtrack():
    """Regression: the old $.ajax(.*?) pattern took 68s on 400KB."""
    import time
    js = "$.ajax({" * 20000
    started = time.monotonic()
    s = build_surface(js=js)
    assert time.monotonic() - started < 3.0
    assert s["stats"]["endpoints"] >= 0


def test_oversized_js_is_truncated_with_note():
    js = "fetch('/api/a');" + "x" * 600_000
    s = build_surface(js=js)
    assert any(n.startswith("js-truncated:") for n in s["notes"])
