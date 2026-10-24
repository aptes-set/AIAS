"""SP-04 脱敏单测（25 例）。

用 unittest.TestCase 而非 pytest 原生写法：本地无 pytest 也能 `python -m unittest` 跑，
进仓库后 pytest 直接收集，无需改代码。
"""

from __future__ import annotations

import hashlib
import json
import unittest

from app.collector import redact as R


class HeaderRedactionTest(unittest.TestCase):
    def test_authorization_masked(self) -> None:
        out = R.redact_headers({"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig"})
        self.assertEqual(out["Authorization"], R.MASK)

    def test_header_name_case_insensitive(self) -> None:
        out = R.redact_headers({"AUTHORIZATION": "Basic dXNlcjpwYXNz"})
        self.assertEqual(out["AUTHORIZATION"], R.MASK)

    def test_cookie_keeps_names(self) -> None:
        out = R.redact_headers({"Cookie": "sid=abc123; theme=dark"})
        self.assertEqual(out["Cookie"], "sid=***; theme=***")

    def test_set_cookie_keeps_attributes(self) -> None:
        raw = "sid=abc123; Path=/; HttpOnly; SameSite=Lax; Secure"
        out = R.redact_headers({"Set-Cookie": raw})
        self.assertEqual(out["Set-Cookie"], "sid=***; Path=/; HttpOnly; SameSite=Lax; Secure")

    def test_custom_secret_header_masked(self) -> None:
        out = R.redact_headers({"X-Api-Key": "sk-live-123"})
        self.assertEqual(out["X-Api-Key"], R.MASK)

    def test_benign_header_untouched(self) -> None:
        out = R.redact_headers({"Content-Type": "application/json", "Accept": "*/*"})
        self.assertEqual(out["Content-Type"], "application/json")
        self.assertEqual(out["Accept"], "*/*")

    def test_repeated_header_list(self) -> None:
        out = R.redact_headers({"Set-Cookie": ["a=1; Path=/", "b=2; HttpOnly"]})
        self.assertEqual(out["Set-Cookie"], ["a=***; Path=/", "b=***; HttpOnly"])


class JsonRedactionTest(unittest.TestCase):
    def test_top_level_secret(self) -> None:
        body = json.dumps({"username": "u1", "password": "p@ss"})
        res = R.redact_body(body, "application/json")
        payload = json.loads(res.body)
        self.assertEqual(payload["password"], R.MASK)
        self.assertEqual(payload["username"], "u1")

    def test_nested_secret(self) -> None:
        body = json.dumps({"data": {"auth": {"token": "abc"}, "id": 7}})
        res = R.redact_body(body, "application/json; charset=utf-8")
        payload = json.loads(res.body)
        self.assertEqual(payload["data"]["auth"]["token"], R.MASK)
        self.assertEqual(payload["data"]["id"], 7)

    def test_json_array(self) -> None:
        body = json.dumps([{"session": "s1"}, {"name": "ok"}])
        payload = json.loads(R.redact_body(body, "application/json").body)
        self.assertEqual(payload[0]["session"], R.MASK)
        self.assertEqual(payload[1]["name"], "ok")

    def test_benign_json_unchanged(self) -> None:
        body = json.dumps({"orderId": 1, "amount": 99.5})
        res = R.redact_body(body, "application/json")
        self.assertEqual(json.loads(res.body), {"orderId": 1, "amount": 99.5})


class FormAndTextTest(unittest.TestCase):
    def test_form_secret_masked(self) -> None:
        res = R.redact_body("user=u1&password=p%40ss&csrf_token=xyz", "application/x-www-form-urlencoded")
        self.assertIn("password=***", res.body)
        self.assertIn("csrf_token=***", res.body)
        self.assertIn("user=u1", res.body)

    def test_form_benign(self) -> None:
        res = R.redact_body("page=2&size=20", "application/x-www-form-urlencoded")
        self.assertEqual(res.body, "page=2&size=20")

    def test_text_jwt_masked(self) -> None:
        token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
        res = R.redact_body(f"token is {token} here", "text/plain")
        self.assertNotIn(token, res.body)
        self.assertIn(R.MASK, res.body)

    def test_text_bearer_masked(self) -> None:
        res = R.redact_body("Authorization: Bearer abcdef123456", "text/plain")
        self.assertEqual(res.body, "Authorization: Bearer ***")

    def test_text_aws_key_masked(self) -> None:
        res = R.redact_body("key=AKIAIOSFODNN7EXAMPLE", "text/plain")
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", res.body)


class BinaryAndFailureTest(unittest.TestCase):
    def test_binary_omitted(self) -> None:
        res = R.redact_body(b"\x89PNG\r\n\x1a\n binary", "image/png")
        self.assertTrue(res.omitted)
        self.assertIsNone(res.body)
        self.assertFalse(res.stored)
        self.assertEqual(len(res.sha256), 64)

    def test_multipart_omitted(self) -> None:
        res = R.redact_body("--b\r\nContent-Disposition: form-data\r\n\r\nx\r\n--b--",
                            "multipart/form-data; boundary=b")
        self.assertTrue(res.omitted)

    def test_empty_body(self) -> None:
        res = R.redact_body("", "application/json")
        self.assertEqual(res.body, "")
        self.assertFalse(res.omitted)

    def test_bad_json_fail_closed(self) -> None:
        res = R.redact_body("{not json", "application/json")
        self.assertTrue(res.failed)
        self.assertTrue(res.omitted)
        self.assertIsNone(res.body)

    def test_sha256_of_original(self) -> None:
        raw = json.dumps({"password": "p"})
        res = R.redact_body(raw, "application/json")
        self.assertEqual(res.sha256, hashlib.sha256(raw.encode()).hexdigest())
        self.assertEqual(res.original_length, len(raw.encode()))


class IdempotencyAndPlaceholderTest(unittest.TestCase):
    def test_idempotent_json(self) -> None:
        body = json.dumps({"password": "p", "note": "Bearer abcdef123456"})
        once = R.redact_body(body, "application/json")
        twice = R.redact_body(once.body, "application/json")
        self.assertEqual(once.body, twice.body)

    def test_placeholder_preserved(self) -> None:
        body = json.dumps({"token": "{{secret:ai_session:88:cookie}}"})
        res = R.redact_body(body, "application/json")
        self.assertEqual(json.loads(res.body)["token"], "{{secret:ai_session:88:cookie}}")

    def test_mask_text_idempotent(self) -> None:
        once = R.mask_text("Bearer abcdef123456")
        self.assertEqual(once, "Bearer ***")
        self.assertEqual(R.mask_text(once), once)


class TruncateAndCurlTest(unittest.TestCase):
    def test_truncation_flag(self) -> None:
        res = R.redact_body("A" * 5000, "text/plain", max_bytes=1024)
        self.assertTrue(res.truncated)
        self.assertLessEqual(len(res.body.encode()), 1200)

    def test_curl_header_masked(self) -> None:
        curl = "curl -H 'Cookie: sid=abc' -H 'X-Api-Key: k1' http://t/x"
        out = R.redact_curl(curl)
        self.assertNotIn("sid=abc", out)
        self.assertNotIn("k1", out)
        self.assertIn("Cookie: sid=***", out)

    def test_exchange_bundle(self) -> None:
        out = R.redact_exchange(
            request_headers={"Cookie": "sid=abc"},
            request_body=json.dumps({"password": "p"}),
            request_content_type="application/json",
            response_body=b"\x00\x01",
            response_content_type="application/octet-stream",
        )
        self.assertEqual(out["request_headers"]["Cookie"], "sid=***")
        self.assertTrue(out["response_body_omitted"])
        self.assertFalse(out["redaction_failed"])


if __name__ == "__main__":
    unittest.main()
