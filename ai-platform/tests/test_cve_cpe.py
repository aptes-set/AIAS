"""CP-7.2：CPE 解析与版本比较/区间匹配单测。"""

from app.cve.cpe import (
    compare_versions,
    escape,
    match_version,
    normalize_name,
    parse_cpe,
    unescape,
    version_in_range,
)


def test_parse_basic_cpe():
    c = parse_cpe("cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*")
    assert c is not None
    assert (c.part, c.vendor, c.product, c.version) == ("a", "apache", "http_server", "2.4.49")
    assert not c.is_wildcard_version


def test_parse_wildcard_version():
    c = parse_cpe("cpe:2.3:a:acme:widget:*:*:*:*:*:*:*:*")
    assert c.is_wildcard_version


def test_parse_cpe22_uri():
    c = parse_cpe("cpe:/a:apache:http_server:2.4.49")
    assert c is not None
    assert c.vendor == "apache"
    assert c.version == "2.4.49"


def test_parse_invalid_returns_none():
    assert parse_cpe("") is None
    assert parse_cpe("not-a-cpe") is None
    assert parse_cpe("cpe:2.3:a:onlyvendor") is None
    assert parse_cpe(None) is None


def test_parse_escaped_colon():
    c = parse_cpe(r"cpe:2.3:a:vendor:prod\:name:1.0:*:*:*:*:*:*:*")
    assert c is not None
    assert c.product == "prod:name"


def test_escape_unescape_roundtrip():
    raw = "a:b!c*d?e"
    assert unescape(escape(raw)) == raw


def test_normalize_name():
    assert normalize_name("  Apache HTTP Server ") == "apache_http_server"


def test_compare_equal_trailing_zero():
    assert compare_versions("1.0", "1.0.0") == 0


def test_compare_numeric_not_lexicographic():
    assert compare_versions("2.4.9", "2.4.49") == -1
    assert compare_versions("2.4.50", "2.4.49") == 1


def test_compare_prerelease_smaller():
    assert compare_versions("1.0.0-beta", "1.0.0") == -1


def test_compare_numeric_greater_than_alpha():
    assert compare_versions("1.0.1", "1.0.a") == 1


def test_compare_case_insensitive():
    assert compare_versions("1.0.0-BETA", "1.0.0-beta") == 0


def test_range_start_including_boundary():
    assert version_in_range("1.0", start_including="1.0")
    assert not version_in_range("0.9", start_including="1.0")


def test_range_start_excluding_boundary():
    assert not version_in_range("1.0", start_excluding="1.0")
    assert version_in_range("1.0.1", start_excluding="1.0")


def test_range_end_excluding_boundary():
    assert version_in_range("1.4.9", end_excluding="1.5")
    assert not version_in_range("1.5", end_excluding="1.5")


def test_range_end_including_boundary():
    assert version_in_range("1.5", end_including="1.5")
    assert not version_in_range("1.5.1", end_including="1.5")


def test_match_version_exact():
    ok, label = match_version("2.4.49", "2.4.49")
    assert ok and label == "exact"
    ok, _ = match_version("2.4.49", "2.4.50")
    assert not ok


def test_match_version_range():
    ok, label = match_version("*", "1.2", start_including="1.0", end_excluding="1.5")
    assert ok and label == "range"
    ok, _ = match_version("*", "1.6", start_including="1.0", end_excluding="1.5")
    assert not ok


def test_match_version_wildcard_without_range():
    ok, label = match_version("*", "9.9.9")
    assert ok and label == "wildcard"


def test_match_version_no_target_version():
    ok, label = match_version("*", "")
    assert ok and label == "wildcard"


def test_cpe_to_uri_roundtrip():
    uri = "cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*"
    assert parse_cpe(uri).to_uri() == uri
