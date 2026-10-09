from core.payload_transformer import (
    url_encode, double_url_encode, html_entity_encode,
    base64_encode, case_confuse_keywords, PayloadTransformer
)

def test_payload_url_encode():
    assert url_encode("<script>") == "%3Cscript%3E"

def test_payload_double_url_encode():
    assert "%253C" in double_url_encode("<")

def test_payload_html_entity():
    assert html_entity_encode("<>") == "&lt;&gt;"

def test_payload_base64():
    assert base64_encode("hello") == "aGVsbG8="

def test_payload_transformer_chain():
    p = PayloadTransformer()
    result = p.transform_chain("<", ["url_encode"])
    assert result == "%3C"
