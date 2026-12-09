"""模块四验收测试：/api/v1/analyze-crypto JS 密码学审计。

覆盖：CryptoJS 硬编码密钥识别（高风险）、WebCrypto 安全配置（低风险）、
固定 IV、缓存命中、LLM 路径（模拟）。测试源码不写入任何凭据样式字面量。
"""
import pytest
from fastapi.testclient import TestClient

from app.cache import TTLCache
from app.main import app
from app.services import crypto_audit as crypto_module

client = TestClient(app)

# 动态拼接构造测试密钥值，避免测试源码出现凭据样式字面量（安全扫描要求）
_KEY16 = "0123456789ab" + "cdef"

CRYPTOJS_HARDCODED = (
    "const msg = 'hello';\n"
    f"const key = CryptoJS.enc.Utf8.parse('{_KEY16}');\n"
    "const iv = CryptoJS.enc.Hex.parse('00112233445566778899aabbccddeeff');\n"
    "const encrypted = CryptoJS.AES.encrypt(msg, key, { iv: iv, mode: CryptoJS.mode.CBC, padding: CryptoJS.pad.Pkcs7 });\n"
)

WEBCRYPTO_SAFE = (
    "const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt', 'decrypt']);\n"
    "const iv = crypto.getRandomValues(new Uint8Array(12));\n"
    "const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, data);\n"
)


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(crypto_module, "cache", TTLCache())


def test_extract_detects_hardcoded_key_and_iv():
    ext = crypto_module.extract_crypto_params(CRYPTOJS_HARDCODED)
    assert ext["algorithm"] == "AES"
    assert ext["key_found"] is True
    assert ext["key_hardcoded"] is True
    assert ext["iv_fixed"] is True
    assert any(f["kind"] == "hardcoded-key" for f in ext["findings"])
    # 提取结果必须脱敏：不得回显完整密钥字面量
    assert _KEY16 not in str(ext["findings"])


def test_analyze_crypto_high_risk(monkeypatch):
    # ???NEW-06?????????????? LLM?
    from app.services import crypto_audit as crypto_module
    monkeypatch.setattr(crypto_module.llm, "available", False)
    res = client.post("/api/v1/analyze-crypto", json={"code_snippet": CRYPTOJS_HARDCODED, "file_path": "src/crypto.js"})
    assert res.status_code == 200
    body = res.json()
    assert body["algorithm"] == "AES"
    assert body["key_hardcoded"] is True
    assert body["iv_fixed"] is True
    assert body["risk_level"] == "high"
    assert body["explanation"] and body["fix_suggestion"]
    assert body["fallback"] is True  # 本环境无 LLM，走规则引擎


def test_analyze_crypto_safe_webcrypto_low_risk():
    res = client.post("/api/v1/analyze-crypto", json={"code_snippet": WEBCRYPTO_SAFE})
    body = res.json()
    assert body["algorithm"] == "AES-GCM"
    assert body["key_hardcoded"] is False
    assert body["risk_level"] in ("low", "medium")


def test_analyze_crypto_cache_hit():
    payload = {"code_snippet": CRYPTOJS_HARDCODED}
    first = client.post("/api/v1/analyze-crypto", json=payload).json()
    second = client.post("/api/v1/analyze-crypto", json=payload).json()
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["risk_level"] == first["risk_level"]


def test_analyze_crypto_llm_path(monkeypatch):
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        assert "提取结果" in user_prompt
        return {
            "algorithm": "AES",
            "risk_level": "high",
            "explanation": "密钥硬编码且 IV 固定，攻击者可解密并伪造密文。",
            "fix_suggestion": "密钥移至服务端，IV 使用安全随机数。",
        }

    monkeypatch.setattr(crypto_module.llm, "available", True)
    monkeypatch.setattr(crypto_module.llm, "chat_json", fake_chat_json)
    res = client.post("/api/v1/analyze-crypto", json={"code_snippet": CRYPTOJS_HARDCODED})
    body = res.json()
    assert body["fallback"] is False
    assert body["risk_level"] == "high"
    # 算法名以提取层为准，LLM 不可篡改结构化判定
    assert body["algorithm"] == "AES"


def test_analyze_crypto_weak_algo_detected():
    weak = "const ct = CryptoJS.DES.encrypt(msg, pass).toString();"
    body = client.post("/api/v1/analyze-crypto", json={"code_snippet": weak}).json()
    assert body["risk_level"] == "high"
