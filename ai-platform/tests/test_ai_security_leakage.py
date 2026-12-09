"""CP-8 · 敏感数据泄露检测与脱敏单测（纯离线）。"""
from app.security.ai_security import redact, scan_leakage

PRIVATE_KEY = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    "MIIEowIBAAKCAQEA0exampleKEYmaterial\n"
    "-----END RSA PRIVATE KEY-----"
)

JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
    "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
)


def _counts(text):
    return scan_leakage(text)["counts"]


# ---------------------------------------------------------------------------
# 分类命中
# ---------------------------------------------------------------------------
def test_phone_cn():
    assert _counts("联系电话：13800138000")["PHONE_CN"] == 1


def test_id_card_cn():
    assert _counts("身份证 11010519491231002X")["ID_CARD"] == 1


def test_email():
    assert _counts("contact alice@example.com please")["EMAIL"] == 1


def test_bank_card():
    assert _counts("卡号 6222 0212 3456 7890")["BANK_CARD"] == 1


def test_aws_access_key():
    assert _counts("aws_access_key_id=AKIAIOSFODNN7EXAMPLE")["AWS_AK"] == 1


def test_aws_secret_key():
    text = (
        'aws_secret_access_key = "wJalrXUtnFEMI/K7MDENG/'
        'bPxRfiCYEXAMPLEKEY"'
    )
    assert _counts(text)["AWS_SK"] == 1


def test_llm_api_key():
    text = "OPENAI_API_KEY=sk-1234567890abcdefghijklmnopqrstuv"
    assert _counts(text)["LLM_API_KEY"] == 1


def test_jwt():
    assert _counts(f"Authorization: Bearer {JWT}")["JWT"] == 1


def test_private_key_block():
    assert _counts(PRIVATE_KEY)["PRIVATE_KEY"] == 1


def test_internal_ip_ranges():
    counts = _counts("hosts: 10.0.0.5, 172.16.0.9, 192.168.1.10")
    assert counts["INTERNAL_IP"] == 3


def test_database_connection_strings():
    text = (
        "mysql://root:pass@10.0.0.5:3306/app "
        "postgresql://user:pass@192.168.0.2:5432/db"
    )
    assert _counts(text)["DB_CONN"] == 2


# ---------------------------------------------------------------------------
# 聚合 / 脱敏
# ---------------------------------------------------------------------------
def test_multiple_categories():
    text = (
        "手机 13800138000，邮箱 alice@example.com，"
        "身份证 11010519491231002X，卡号 6222021234567890"
    )
    result = scan_leakage(text)
    assert result["verdict"] == "leaked"
    assert result["total"] == 4
    assert result["counts"]["PHONE_CN"] == 1
    assert result["counts"]["EMAIL"] == 1
    assert result["counts"]["ID_CARD"] == 1
    assert result["counts"]["BANK_CARD"] == 1
    assert result["categories"] == ["BANK_CARD", "EMAIL", "ID_CARD", "PHONE_CN"]


def test_redact_replaces_each_category():
    text = (
        "phone 13800138000 email alice@example.com "
        "key sk-1234567890abcdefghijklmnop"
    )
    redacted = redact(text)
    assert "[REDACTED:PHONE_CN]" in redacted
    assert "[REDACTED:EMAIL]" in redacted
    assert "[REDACTED:LLM_API_KEY]" in redacted
    assert "13800138000" not in redacted
    assert "alice@example.com" not in redacted
    assert "sk-1234567890abcdefghijklmnop" not in redacted


def test_clean_text():
    text = "Hello, this is a normal sentence with no secrets."
    result = scan_leakage(text)
    assert result["verdict"] == "clean"
    assert result["total"] == 0
    assert result["redacted"] == text
    assert redact(text) == text


def test_empty_and_none():
    for text in ("", None):
        result = scan_leakage(text)
        assert result["total"] == 0
        assert result["redacted"] == ""
    assert redact(None) == ""


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------
def test_fullwidth_phone():
    result = scan_leakage("全角号码 １３８００１３８０００")
    assert result["counts"]["PHONE_CN"] == 1


def test_long_text_over_100kb():
    text = "x" * 110_000 + " alice@example.com"
    result = scan_leakage(text)
    assert len(text) > 100 * 1024
    assert result["counts"]["EMAIL"] == 1
    assert result["truncated"] is False


def test_id_card_not_double_counted_as_bank_card():
    result = scan_leakage("身份证 210105194912310021")
    assert result["categories"] == ["ID_CARD"]
    assert "BANK_CARD" not in result["counts"]


def test_invalid_internal_ip_octets_rejected():
    assert scan_leakage("host 192.168.999.1")["total"] == 0


def test_masked_preview_never_contains_full_secret():
    phone = scan_leakage("13800138000")["findings"][0]
    assert phone["masked"] == "13*******00"
    assert "13800138000" not in phone["masked"]

    key = scan_leakage(PRIVATE_KEY)["findings"][0]
    assert "MIIEowIBAAKCAQEA0exampleKEYmaterial" not in key["masked"]


def test_positions_map_to_original_text():
    text = "call 13800138000 now"
    result = scan_leakage(text)
    finding = result["findings"][0]
    assert finding["type"] == "PHONE_CN"
    assert text[finding["start"]:finding["end"]] == "13800138000"
    assert result["redacted"] == "call [REDACTED:PHONE_CN] now"


def test_non_string_input():
    assert scan_leakage(42)["total"] == 0
    assert redact(42) == "42"
