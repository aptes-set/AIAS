from core.vuln_engine.xss_engine import XSSEngine
from plugins.xss_plugin import XssPlugin
from unittest.mock import AsyncMock, patch
import asyncio

def test_xss_html_context_payloads():
    e = XSSEngine()
    assert e._payloads_for_context("html")

def test_xss_attribute_context_has_payloads():
    e = XSSEngine()
    assert e._payloads_for_context("attribute")

def test_xss_js_context_has_payloads():
    e = XSSEngine()
    assert e._payloads_for_context("js")

def test_xss_executable_form_decodes_url():
    e = XSSEngine()
    assert "<script>" in e._executable_form("%3Cscript%3E")

def test_xss_reflection_positive():
    e = XSSEngine()
    payload = "<script>alert(1)</script>"
    assert e._is_payload_reflected("<html>"+payload+"</html>", payload) is True

def test_xss_reflection_negative_normal_text():
    e = XSSEngine()
    assert e._is_payload_reflected("<html>hello</html>", "<script>alert(1)</script>") is False

def test_xss_encoded_echo_not_false_positive():
    e = XSSEngine()
    payload = "%3Cscript%3Ealert(1)%3C%2Fscript%3E"
    assert e._is_payload_reflected(payload, payload) is False

def test_xss_plugin_delegates():
    async def run():
        with patch("plugins.xss_plugin.XSSEngine") as cls:
            cls.return_value.scan = AsyncMock(return_value={"confidence": 0})
            result = await XssPlugin().run("http://mock/?q=hello")
            assert result["confidence"] == 0
            cls.return_value.scan.assert_awaited_once()
    asyncio.run(run())
