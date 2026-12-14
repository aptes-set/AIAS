"""B6-01 regression suite: release channel signature chain verification."""
from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from app.selfupdate.selfupdate_service import SelfUpdateService
from app.selfupdate.selfupdate_signature import (
    ReleaseSignatureError,
    verify_ed25519,
    verify_signature_chain,
)


def _keypair():
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    return key, pub.decode("utf-8")


def test_ed25519_and_key_chain_verification():
    key, pub = _keypair()
    payload = b"aias-1.2.3 sha256=abc\n"
    sig = base64.b64encode(key.sign(payload)).decode("ascii")
    assert verify_ed25519(payload, sig, pub) is True
    assert verify_ed25519(payload + b"x", sig, pub) is False
    _, other_pub = _keypair()
    # 密钥轮换链：旧/新可信公钥里任一验证通过
    assert verify_signature_chain(payload, [sig], [other_pub, pub]) is True
    assert verify_signature_chain(payload, [sig], [other_pub]) is False
    assert verify_signature_chain(payload, [], [pub]) is False
    assert ReleaseSignatureError is not None


def test_service_verify_release_signature_uses_configured_keys():
    key, pub = _keypair()
    payload = b"pkg.tar.zst"
    sig = base64.b64encode(key.sign(payload)).decode("ascii")
    svc = SelfUpdateService(current="aias.exe", signature_public_keys=[pub])
    assert svc.verify_release_signature(payload, sig) is True
    assert svc.verify_release_signature(payload + b"!", sig) is False
    assert svc.signature_public_keys == (pub,)
