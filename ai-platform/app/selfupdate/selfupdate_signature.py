"""B6-01：发布渠道签名链（Ed25519 信任链 + 密钥轮换）。

发布清单（SUMS）可用渠道私钥做 Ed25519 分离签名；客户端配置一串可信公钥
（发布渠道密钥链，支持轮换）。验证时任一可信公钥验证通过即接受；全部失败视
为签名无效。私钥只在发布侧，本模块只做验证，不生成/保存私钥。
"""
from __future__ import annotations

import base64
from typing import Iterable

try:  # cryptography 是项目依赖；缺失时给出明确错误，不做弱校验兜底
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
except Exception:  # pragma: no cover - 环境缺依赖时运行期报错
    InvalidSignature = Exception  # type: ignore[assignment]
    Ed25519PublicKey = None  # type: ignore[assignment]
    load_pem_public_key = None  # type: ignore[assignment]


class ReleaseSignatureError(ValueError):
    """签名无效/配置错误。"""


def _decode_signature(signature: str | bytes) -> bytes:
    if isinstance(signature, bytes):
        return signature
    text = str(signature or "").strip()
    if not text:
        raise ReleaseSignatureError("签名为空")
    try:
        return base64.b64decode(text, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise ReleaseSignatureError(f"签名不是合法 base64：{exc}") from exc


def _load_key(public_key: str | bytes):
    if load_pem_public_key is None:
        raise ReleaseSignatureError("缺少 cryptography，无法校验发布签名")
    raw = public_key.encode("utf-8") if isinstance(public_key, str) else public_key
    try:
        key = load_pem_public_key(raw)
    except Exception as exc:  # noqa: BLE001
        raise ReleaseSignatureError(f"公钥无法解析：{exc}") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ReleaseSignatureError("只接受 Ed25519 公钥")
    return key


def verify_ed25519(payload: bytes, signature: str | bytes,
                   public_key: str | bytes) -> bool:
    """单个公钥验证分离签名；坏签名/坏公钥返回 False（不抛）。"""
    try:
        key = _load_key(public_key)
        key.verify(_decode_signature(signature), bytes(payload))
        return True
    except (ReleaseSignatureError, InvalidSignature, Exception):
        return False


def verify_signature_chain(payload: bytes, signatures: Iterable[str | bytes],
                           trusted_keys: Iterable[str | bytes]) -> bool:
    """签名链验证：任一可信公钥 × 任一签名通过即接受（支持渠道密钥轮换）。"""
    sigs = list(signatures)
    keys = list(trusted_keys)
    if not sigs or not keys:
        return False
    for signature in sigs:
        for key in keys:
            if verify_ed25519(bytes(payload), signature, key):
                return True
    return False


__all__ = ["ReleaseSignatureError", "verify_ed25519", "verify_signature_chain"]
