from plugins.alive_detect_plugin import AliveDetectPlugin
from plugins.http_header_plugin import HttpHeaderPlugin
from plugins.cookie_audit_plugin import CookieAuditPlugin
from plugins.config_check_plugin import ConfigCheckPlugin
from plugins.sensitive_file_plugin import SensitiveFilePlugin
from plugins.api_route_plugin import ApiRoutePlugin
from plugins.authorized_pentest_plugin import AuthorizedPentestPlugin
from plugins.auto_scan_asset_plugin import AutoScanAssetPlugin
from plugins.os_fingerprint_plugin import OSFingerprintPlugin
from plugins.service_version_plugin import ServiceVersionPlugin
from plugins.web_fingerprint_plugin import WebFingerprintPlugin

def test_alive_parse_http_target():
    p = AliveDetectPlugin()
    assert p._parse_targets("http://127.0.0.1:8080/test") == ["127.0.0.1"]
    assert AliveDetectPlugin.plugin_name == "alive_detect"

def test_http_header_validation():
    assert HttpHeaderPlugin.SECURITY_HEADERS["X-Frame-Options"]["validate"]("DENY") is True
    assert HttpHeaderPlugin.plugin_name == "http_header"

def test_cookie_sensitive_pattern():
    assert "session" in CookieAuditPlugin.SENSITIVE_COOKIE_PATTERNS
    assert CookieAuditPlugin.plugin_name == "cookie_audit"

def test_config_check_contains_actuator():
    assert any(x["path"] == "/actuator" for x in ConfigCheckPlugin.CONFIG_CHECKS)
    assert ConfigCheckPlugin.plugin_name == "config_check"

def test_sensitive_file_contains_env():
    assert any(x[0] == "/.env" for x in SensitiveFilePlugin.SENSITIVE_FILES)
    assert SensitiveFilePlugin.plugin_name == "sensitive_file"

def test_api_route_and_remaining_plugin_inventory():
    assert any("/admin/" in x for x in ApiRoutePlugin.API_PATTERNS)
    remaining = [
        AuthorizedPentestPlugin, AutoScanAssetPlugin, OSFingerprintPlugin,
        ServiceVersionPlugin, WebFingerprintPlugin,
    ]
    assert [c.plugin_name for c in remaining] == [
        "authorized_pentest", "auto_scan_asset", "os_fingerprint",
        "service_version", "web_fingerprint"
    ]
