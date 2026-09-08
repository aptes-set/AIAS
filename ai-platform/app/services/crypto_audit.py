"""JS 密码学逆向与审计服务（模块四）。

两层结构：
1. 提取层（纯规则，确定性）：正则识别 CryptoJS / WebCrypto / JSEncrypt 等加密调用，
   提取算法、密钥、IV、盐值、模式/填充参数与硬编码特征；
2. 审计层：将提取结果交 LLM 复核生成中文说明与修复建议；
   LLM 不可用或输出不合规时降级为规则模板结论，契约保持一致。
密钥/IV 为硬编码或弱算法时直接判高风险。
结果缓存键：crypto:{sha256(js_code)}，TTL 1 小时。
LLM 仅允许覆盖 risk_level/explanation/fix_suggestion（算法仅在提取层未识别时可补充）；
结构化 key_found/key_hardcoded/iv_fixed/algorithm 永远以提取层为准。
"""
from __future__ import annotations

import hashlib
import re
import time

from app.cache import cache
from app.concurrency import analyze_semaphore
from app.llm import llm

CRYPTO_SYSTEM_PROMPT = """你是密码学应用安全审计专家。基于给定的提取结果（算法/密钥/IV/盐值/模式）审计前端 JS 加密实现的风险，只输出 JSON：
{
  "algorithm": "检测到的主要算法名（如 AES-CBC、DES、RC4、AES-GCM、RSA、SM4），未检测到时填 unknown",
  "risk_level": "high|medium|low",
  "explanation": "中文说明：结合算法强度、密钥来源、IV/盐值确定性说明风险与可被利用的场景",
  "fix_suggestion": "中文修复建议：具体可执行"
}
判定基准：硬编码密钥/固定 IV/弱算法（DES、RC4、MD5、SHA1 做加密、ECB）为 high；
静态盐值、Math.random 参与密钥派生、ECB 模式为 medium；配置合理（AES-GCM+随机 IV+密钥来自服务端）为 low。
不要输出 JSON 以外的内容。"""

# 算法识别模式（按优先级排列，命中即记录）
_ALGO_PATTERNS: list[tuple[str, str]] = [
    (r"CryptoJS\.(AES|DES|TripleDES|RC4|RC4Drop|Rabbit|RabbitLegacy)\.(encrypt|decrypt)", "cryptojs-algo"),
    (r"crypto\.subtle\.(encrypt|decrypt)\(\s*\{[^}]*name\s*:\s*['\"]([^'\"]+)['\"]", "webcrypto-algo"),
    (r"JSEncrypt|setPublicKey|setPrivateKey", "rsa-jsencrypt"),
    (r"crypto\.subtle\.(digest|sign|verify|deriveKey|deriveBits)", "webcrypto-primitive"),
    (r"\b(MD5|SHA-?1|SHA1)\b", "weak-hash"),
]

# 弱算法关键字（加密用途下判定高风险）
_WEAK_ALGO_RE = re.compile(r"\b(DES|TripleDES|RC4|Rabbit|RC4Drop|MD5|SHA-?1)\b", re.IGNORECASE)
# 模式/填充识别
_MODE_RE = re.compile(r"mode\s*:\s*CryptoJS\.mode\.(\w+)")
_PADDING_RE = re.compile(r"pad\s*:\s*CryptoJS\.pad\.(\w+)")
# 硬编码密钥：字符串字面量作为密钥参数，或 enc.*.parse("...") 形式
_LITERAL_KEY_RE = re.compile(
    r"""(?:encrypt|decrypt|parse)\s*\(\s*[^,()]*,\s*['"]([^'"]{8,})['"]"""   # encrypt(data, "key...")
    r"""|CryptoJS\.enc\.\w+\.parse\(\s*['"]([^'"]{8,})['"]\s*\)"""           # enc.Utf8.parse("key")
)
# key/secret/password 类变量的明文字面量赋值
_KEYNAME_ASSIGN_RE = re.compile(
    r"""\b(?:api[_-]?key|apikey|secret(?:[_-]?key)?|passwd|password|access[_-]?key|auth[_-]?token)\b"""
    r"""\s*[:=]\s*['"]([^'"]{8,})['"]""",
    re.IGNORECASE,
)
# 固定 IV：对象属性 iv:/nonce: 携带字面量/固定 parse 值，或 const iv = ...parse('...') 声明形式
_FIXED_IV_RE = re.compile(
    r"""\b(?:iv|nonce)\b\s*[:=]\s*(?:CryptoJS\.enc\.\w+\.parse\(\s*['"]([^'"]+)['"]|['"]([^'"]+)['"])"""
)
# 固定盐值
_FIXED_SALT_RE = re.compile(r"""(?:PBKDF2|EvpKDF)\s*\([^)]*?['"]([^'"]{4,})['"]|salt\s*:\s*CryptoJS\.enc\.\w+\.parse\(\s*['"]([^'"]+)['"]""")
# Math.random 参与密钥/nonce 生成
_RANDOM_KEY_RE = re.compile(r"""(Math\.random|Date\.now)[^\n]{0,60}(key|iv|nonce|salt|token)|(key|iv|nonce|salt)[^\n]{0,60}(Math\.random|Date\.now)""", re.IGNORECASE)
# PEM 公私钥内联
_PEM_RE = re.compile(r"-----BEGIN (?:RSA )?(?:PUBLIC|PRIVATE) KEY-----")


def mask_secret(value: str, keep: int = 3) -> str:
    """脱敏展示：仅保留少量首部特征与长度信息，完整密钥不得进入审计结果。"""
    if not value:
        return "<empty>"
    return f"<masked:{value[:keep]}.../{len(value)}chars>"


def extract_crypto_params(code: str) -> dict:
    """正则提取加密调用与参数特征（确定性，无 LLM 参与）。"""
    findings: list[dict] = []
    algorithm = "unknown"
    key_found = False
    key_hardcoded = False
    iv_fixed = False
    weak_algo = False
    ecb_mode = False

    for pattern, kind in _ALGO_PATTERNS:
        for m in re.finditer(pattern, code):
            if kind == "cryptojs-algo":
                if algorithm in ("unknown", "none"):
                    algorithm = m.group(1)
                if _WEAK_ALGO_RE.fullmatch(m.group(1)):
                    weak_algo = True
            elif kind == "webcrypto-algo":
                if algorithm in ("unknown", "none"):
                    algorithm = m.group(2)
                if _WEAK_ALGO_RE.search(m.group(2)):
                    weak_algo = True
            elif kind == "rsa-jsencrypt" and algorithm in ("unknown", "none"):
                algorithm = "RSA"
            findings.append({"kind": kind, "value": m.group(0)[:120]})

    # 安全配置特征：WebCrypto AES-GCM 且 IV 由 crypto.getRandomValues 生成
    if "getRandomValues" in code and "AES-GCM" in code:
        findings.append({"kind": "safe-random-iv", "value": "AES-GCM IV 由 crypto.getRandomValues 生成"})

    if (mode := _MODE_RE.search(code)) :
        ecb_mode = mode.group(1).upper() == "ECB"
        findings.append({"kind": "mode", "value": mode.group(1)})
    if (pad := _PADDING_RE.search(code)):
        findings.append({"kind": "padding", "value": pad.group(1)})

    for m in _LITERAL_KEY_RE.finditer(code):
        value = m.group(1) or m.group(2)
        if value:
            key_found = True
            key_hardcoded = True
            # 脱敏展示：完整密钥不得进入审计结果
            findings.append({"kind": "hardcoded-key", "value": mask_secret(value)})
            break

    for m in _FIXED_IV_RE.finditer(code):
        value = m.group(1) or m.group(2)
        if value:
            iv_fixed = True
            findings.append({"kind": "fixed-iv", "value": f"<iv:{len(value)}chars>"})
            break

    for m in _FIXED_SALT_RE.finditer(code):
        value = m.group(1) or m.group(2)
        if value:
            findings.append({"kind": "fixed-salt", "value": f"<salt:{len(value)}chars>"})
            break

    if _RANDOM_KEY_RE.search(code):
        findings.append({"kind": "weak-random", "value": "Math.random/Date.now 参与密钥或 IV 生成"})
    if _PEM_RE.search(code):
        findings.append({"kind": "embedded-pem", "value": "源码内嵌 PEM 密钥内容"})

    return {
        "algorithm": algorithm,
        "key_found": key_found,
        "key_hardcoded": key_hardcoded,
        "iv_fixed": iv_fixed,
        "weak_algo": weak_algo,
        "ecb_mode": ecb_mode,
        "findings": findings[:20],
    }


def _rule_risk_level(ext: dict) -> str:
    """规则层风险判定：硬编码密钥/固定IV/弱算法 → high；安全 AES-GCM 配置 → low。"""
    if ext["key_hardcoded"] or ext["weak_algo"] or ext["iv_fixed"]:
        return "high"
    if ext["ecb_mode"] or any(f["kind"] in ("fixed-salt", "weak-random", "embedded-pem") for f in ext["findings"]):
        return "medium"
    return "low"


_FIX_TEMPLATES: dict[str, str] = {
    "high": "立即从源码移除硬编码密钥并轮换；密钥仅保存在服务端环境变量或密钥管理服务，前端通过自有后端代理完成加解密；弃用 DES/RC4/MD5/SHA1 等弱算法，统一采用 AES-256-GCM 并保证 IV/Nonce 由密码学安全随机数生成且一次一密。",
    "medium": "消除确定性参数：IV/盐值改为密码学安全随机生成并随密文传输；避免 ECB 模式；Math.random 不能用于任何密钥材料（改用 crypto.getRandomValues）；内嵌 PEM 密钥移至服务端。",
    "low": "保持当前算法配置（AES-GCM 等认证加密为佳），注意密钥轮换机制与随机数来源（crypto.getRandomValues/WebCrypto），并避免在前端日志中输出密钥与明文。",
}


def _rule_explanation(ext: dict, risk_level: str) -> str:
    parts = [f"【规则引擎审计】检测到加密调用：算法 {ext['algorithm']}。"]
    if ext["key_hardcoded"]:
        parts.append("密钥以字符串字面量硬编码于前端源码，等同于向所有访问者公开，攻击者可伪造/解密任意数据。")
    if ext["iv_fixed"]:
        parts.append("IV 为固定值，相同明文将产生相同密文，削弱语义安全性（CBC 下可能遭受选定明文攻击）。")
    if ext["weak_algo"]:
        parts.append("使用弱算法（DES/RC4/MD5/SHA1 等），现代算力下可被暴力破解或碰撞伪造。")
    if ext["ecb_mode"]:
        parts.append("ECB 模式不隐藏明文模式，存在分组重放风险。")
    if risk_level == "low":
        if any(f["kind"] == "safe-random-iv" for f in ext["findings"]):
            parts.append("采用 WebCrypto AES-GCM 且 IV 由 crypto.getRandomValues 生成，属于推荐的认证加密配置。")
        else:
            parts.append("未发现硬编码密钥、固定 IV 或弱算法等典型风险特征。")
    return " ".join(parts)[:600]


def _cache_key(code_snippet: str) -> str:
    return f"crypto:{hashlib.sha256(code_snippet.encode('utf-8')).hexdigest()}"


def _normalize_llm_result(ext: dict, raw: dict) -> dict | None:
    """校验 LLM 审计输出；结构化 key_found/key_hardcoded/iv_fixed/algorithm 以提取层为准，
    LLM 仅可覆盖 risk_level/explanation/fix_suggestion（算法仅在提取层未识别时补充）。"""
    risk_level = str(raw.get("risk_level") or "").strip().lower()
    explanation = str(raw.get("explanation") or "").strip()
    fix = str(raw.get("fix_suggestion") or "").strip()
    if risk_level not in ("high", "medium", "low") or not explanation or not fix:
        return None
    algorithm = ext["algorithm"]
    if algorithm in ("unknown", "none"):
        llm_algo = str(raw.get("algorithm") or "").strip()
        if llm_algo and llm_algo.lower() != "unknown":
            algorithm = llm_algo
    return {
        "algorithm": algorithm,
        "risk_level": risk_level,
        "explanation": explanation,
        "fix_suggestion": fix,
    }


async def analyze_crypto(js_code: str, asset: str | None = None) -> dict:
    """JS 密码学审计主入口：提取 → LLM 审计/规则兜底 → 缓存。

    asset 为来源文件路径（兼容 V4 调用形态 analyze_crypto(code, asset=...)）。
    """
    started = time.monotonic()
    file_path = asset or ""
    key = _cache_key(js_code)

    cached = await cache.get(key)
    if cached is not None:
        return {**cached, "cached": True, "elapsed_ms": int((time.monotonic() - started) * 1000)}

    # 提取层（确定性）
    ext = extract_crypto_params(js_code)
    rule_level = _rule_risk_level(ext)

    result: dict | None = None
    fallback = False
    if llm.available:
        user_payload = {
            "文件路径": file_path or "未知",
            "提取结果": {
                **{k: v for k, v in ext.items() if k != "findings"},
                "findings": [f["kind"] for f in ext["findings"]],
            },
            "代码片段": js_code[:6000],
        }
        async with analyze_semaphore:
            raw = await llm.chat_json(CRYPTO_SYSTEM_PROMPT, user_payload)
        if raw is not None:
            result = _normalize_llm_result(ext, raw)
        if result is None:
            fallback = True
    else:
        fallback = True

    if result is None:
        result = {
            "algorithm": ext["algorithm"],
            "risk_level": rule_level,
            "explanation": _rule_explanation(ext, rule_level),
            "fix_suggestion": _FIX_TEMPLATES[rule_level],
        }
        fallback = True

    payload = {
        **result,
        # 提取层结构化结论：供前端标签化展示与后续证据融合使用
        "key_found": ext["key_found"],
        "key_hardcoded": ext["key_hardcoded"],
        "iv_fixed": ext["iv_fixed"],
        "findings": ext["findings"],
        "file_path": file_path,
        "model": result.get("model") or llm.model_name,
        "fallback": fallback,
        "cached": False,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    await cache.set(key, {k: v for k, v in payload.items() if k not in ("cached", "elapsed_ms")})
    return payload
