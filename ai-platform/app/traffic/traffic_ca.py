"""S5.5-01 流量录制代理 —— 本地 CA 与动态域名证书。

对齐 ARTEX ``traffic/ca.go`` 的语义：MITM 录制必须能对**任意**目标域签出一张客户端
信任的证书，所以这里只做「本地自签根 + 按需签发 leaf」两件事，不做系统信任库写入。

设计要点：

* 根证书 10 年自签，进程内生成，也可 PEM 落盘（``ca.pem`` / ``ca-key.pem``）复用——
  否则每次起进程都换一张根证书，浏览器/客户端要重新导入，录制不可用。
* leaf 证书按 CONNECT 目标 / SNI 动态签发，带进程内缓存：同一域名第二次请求直接
  返回同一张证书对象（命中不重签）；RSA 签名是昂贵的，逐请求重签会让代理吞吐塌掉。
* 缓存同时负责「证书文件已落盘」：``ssl.SSLContext.load_cert_chain`` 只吃文件路径，
  所以命中缓存意味着文件也已存在，不必再写盘。
* leaf 不带 ``clientAuth``、不带 ``CA:TRUE``，有效期一年；只服务录制。
* ``load_verify_context()`` 给出「只信本 CA」的客户端上下文：测试与 ``httpx`` 用它
  验证 MITM 链路，同时这也是上游校验的默认锚点。
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
import ssl
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.common.fs import safe_rmtree

__all__ = [
    "CertificateAuthority",
    "LeafCertificate",
    "CertificateError",
    "is_ip_address",
    "safe_host_label",
]

ONE_DAY = dt.timedelta(days=1)


class CertificateError(RuntimeError):
    """证书层错误：签发失败、PEM 损坏、缓存目录不可用等。"""


def is_ip_address(text: str) -> bool:
    """``text`` 是否是 IP 字面量（决定 SAN 用 IPAddress 还是 DNSName）。"""
    try:
        ipaddress.ip_address((text or "").strip().strip("[]"))
    except ValueError:
        return False
    return True


def _ascii_host(host: str) -> str:
    """IDN/大小写归一：证书 SAN 只接受 ASCII A-label。"""
    raw = (host or "").strip().strip("[]").split("/")[0]
    if not raw:
        return ""
    if is_ip_address(raw):
        return raw.lower()
    try:
        return raw.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return raw.lower()


def safe_host_label(host: str) -> str:
    """把域名变成可安全落盘的文件名（``*.a.b`` / IPv6 冒号都要能写）。"""
    label = _ascii_host(host) or "unknown"
    out: list[str] = []
    for ch in label:
        if ch.isalnum() or ch in ".-_":
            out.append(ch)
        elif ch == "*":
            out.append("wildcard")
        else:
            out.append("_")
    text = "".join(out).strip("._") or "unknown"
    return text[:120]


@dataclass
class LeafCertificate:
    """一张已签发的 leaf 证书：内存 PEM + 落盘路径 + 有效期。"""

    host: str
    serial: int
    cert_pem: bytes
    key_pem: bytes
    cert_file: Path
    key_file: Path
    not_before: dt.datetime
    not_after: dt.datetime

    @property
    def chain_file(self) -> Path:
        """leaf + CA 的证书链文件（``load_cert_chain`` 用这一个就够）。"""
        return self.cert_file

    def is_valid_at(self, when: dt.datetime | None = None) -> bool:
        moment = when or dt.datetime.now(dt.timezone.utc)
        return self.not_before <= moment <= self.not_after

    def as_dict(self) -> dict[str, Any]:
        """给日志/证据用的摘要，不含私钥。"""
        cert = x509.load_pem_x509_certificate(self.cert_pem)
        return {
            "host": self.host,
            "serial": self.serial,
            "cert_file": str(self.cert_file),
            "not_before": self.not_before.isoformat(),
            "not_after": self.not_after.isoformat(),
            "sha256": cert.fingerprint(hashes.SHA256()).hex(),
        }


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def cert_validity(cert: x509.Certificate) -> tuple[dt.datetime, dt.datetime]:
    """取 (not_before, not_after)，新版 cryptography 的 naive 属性已弃用。"""
    before = getattr(cert, "not_valid_before_utc", None)
    after = getattr(cert, "not_valid_after_utc", None)
    if before is not None and after is not None:
        return before, after
    return (cert.not_valid_before.replace(tzinfo=dt.timezone.utc),  # pragma: no cover
            cert.not_valid_after.replace(tzinfo=dt.timezone.utc))


def _new_key(key_size: int = 2048) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=key_size)


def _key_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )


def _cert_pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _name(common_name: str, org: str = "AIAS Traffic") -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "traffic-recorder"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )


def _subject_alt_names(host: str) -> list[x509.GeneralName]:
    """域名给 DNSName（含单层泛域），IP 给 IPAddress——两套都覆盖才能录 127.0.0.1。"""
    host = _ascii_host(host)
    if not host:
        return [x509.DNSName("localhost")]
    if is_ip_address(host):
        return [x509.IPAddress(ipaddress.ip_address(host))]
    names: list[x509.GeneralName] = [x509.DNSName(host)]
    if host.count(".") >= 2 and not host.startswith("*."):
        names.append(x509.DNSName("*." + host.split(".", 1)[1]))
    return names


class CertificateAuthority:
    """自签根 CA + 动态 leaf 签发器（线程安全，进程内缓存）。"""

    def __init__(
        self,
        *,
        common_name: str = "AIAS Traffic Recorder CA",
        org: str = "AIAS Traffic",
        key_size: int = 2048,
        ca_days: int = 3650,
        leaf_days: int = 365,
        workdir: str | os.PathLike[str] | None = None,
        persist: bool = False,
    ) -> None:
        self.common_name = common_name
        self.org = org
        self.key_size = int(key_size)
        self.ca_days = int(ca_days)
        self.leaf_days = int(leaf_days)
        self._lock = threading.RLock()
        self._leaves: dict[str, LeafCertificate] = {}
        self._contexts: dict[str, ssl.SSLContext] = {}
        self.hits = 0
        self.misses = 0
        self._owns_dir = workdir is None
        self._dir = Path(workdir) if workdir is not None else Path(
            tempfile.mkdtemp(prefix="aias-traffic-ca-")
        )
        self._dir.mkdir(parents=True, exist_ok=True)
        (self._dir / "leaves").mkdir(exist_ok=True)
        self._ca_key: rsa.RSAPrivateKey = _new_key(self.key_size)
        self._ca_cert: x509.Certificate = self._build_ca_cert()
        self.ca_cert_path = self._dir / "ca.pem"
        self.ca_key_path = self._dir / "ca-key.pem"
        self.ca_cert_path.write_bytes(_cert_pem(self._ca_cert))
        self.ca_key_path.write_bytes(_key_pem(self._ca_key))
        if persist:
            self.save(self._dir)

    # ------------------------------------------------------------------ 根证书
    def _build_ca_cert(self) -> x509.Certificate:
        subject = _name(self.common_name, self.org)
        now = _utcnow()
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(self._ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - ONE_DAY)
            .not_valid_after(now + dt.timedelta(days=self.ca_days))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self._ca_key.public_key()),
                critical=False,
            )
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                           critical=False)
        )
        return builder.sign(private_key=self._ca_key, algorithm=hashes.SHA256())

    @property
    def ca_cert(self) -> x509.Certificate:
        return self._ca_cert

    @property
    def ca_pem(self) -> bytes:
        return _cert_pem(self._ca_cert)

    @property
    def workdir(self) -> Path:
        return self._dir

    @property
    def ca_fingerprint(self) -> str:
        """SHA-256 指纹，日志里区分「哪张根证书签的」。"""
        return self._ca_cert.fingerprint(hashes.SHA256()).hex()

    def save(self, directory: str | os.PathLike[str] | None = None) -> tuple[Path, Path]:
        """PEM 落盘（cert + key），返回两条路径；``directory`` 缺省用工作目录。"""
        target = Path(directory) if directory is not None else self._dir
        target.mkdir(parents=True, exist_ok=True)
        cert_path = target / "ca.pem"
        key_path = target / "ca-key.pem"
        cert_path.write_bytes(self.ca_pem)
        key_path.write_bytes(_key_pem(self._ca_key))
        return cert_path, key_path

    @classmethod
    def load(
        cls,
        directory: str | os.PathLike[str],
        *,
        leaf_days: int = 365,
        key_size: int = 2048,
    ) -> "CertificateAuthority":
        """从磁盘复用一张已有根证书（客户端不必重新导入）。"""
        root = Path(directory)
        cert_path, key_path = root / "ca.pem", root / "ca-key.pem"
        if not cert_path.exists() or not key_path.exists():
            raise CertificateError(f"CA PEM 缺失：{cert_path} / {key_path}")
        try:
            cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
            key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        except Exception as exc:  # noqa: BLE001 - 统一转成证书层错误
            raise CertificateError(f"CA PEM 无法解析：{exc}") from exc
        if not isinstance(key, rsa.RSAPrivateKey):
            raise CertificateError("CA 私钥必须是 RSA")
        obj = cls.__new__(cls)
        obj.common_name = cert.subject.get_attributes_for_oid(
            NameOID.COMMON_NAME)[0].value
        obj.org = "AIAS Traffic"
        obj.key_size = int(key_size)
        obj.ca_days = max(1, (cert_validity(cert)[1] - cert_validity(cert)[0]).days)
        obj.leaf_days = int(leaf_days)
        obj._lock = threading.RLock()
        obj._leaves = {}
        obj._contexts = {}
        obj.hits = obj.misses = 0
        obj._owns_dir = False
        obj._dir = root
        (obj._dir / "leaves").mkdir(parents=True, exist_ok=True)
        obj._ca_key = key
        obj._ca_cert = cert
        obj.ca_cert_path = cert_path
        obj.ca_key_path = key_path
        return obj

    # ------------------------------------------------------------------ leaf 签发
    def leaf_for(self, host: str, *, force: bool = False) -> LeafCertificate:
        """按域名取 leaf 证书；缓存命中直接返回同一对象，不重签。"""
        key = _ascii_host(host)
        if not key:
            raise CertificateError("leaf 签发需要目标域名")
        with self._lock:
            cached = self._leaves.get(key)
            if cached is not None and not force and cached.is_valid_at():
                self.hits += 1
                return cached
            leaf = self._issue(key)
            self._leaves[key] = leaf
            self.misses += 1
            self._contexts.pop(key, None)
            return leaf

    issue_leaf = leaf_for  # 语义别名：调用方两种读法都成立

    def _issue(self, host: str) -> LeafCertificate:
        leaf_key = _new_key(self.key_size)
        now = _utcnow()
        not_before = now - ONE_DAY
        not_after = now + dt.timedelta(days=self.leaf_days)
        sans = _subject_alt_names(host)
        subject_cn = host if len(host) <= 64 else host[:64]
        builder = (
            x509.CertificateBuilder()
            .subject_name(_name(subject_cn, self.org))
            .issuer_name(self._ca_cert.subject)
            .public_key(leaf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(not_before)
            .not_valid_after(not_after)
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=True,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    self._ca_key.public_key()
                ),
                critical=False,
            )
        )
        try:
            cert = builder.sign(private_key=self._ca_key, algorithm=hashes.SHA256())
        except Exception as exc:  # noqa: BLE001
            raise CertificateError(f"leaf 签发失败 {host}: {exc}") from exc
        label = safe_host_label(host)
        cert_file = self._dir / "leaves" / f"{label}.pem"
        key_file = self._dir / "leaves" / f"{label}.key"
        # 链文件：leaf 在前、CA 在后，客户端只拿到「本 CA 签的」这一条链。
        cert_file.write_bytes(_cert_pem(cert) + self.ca_pem)
        key_file.write_bytes(_key_pem(leaf_key))
        return LeafCertificate(
            host=host,
            serial=cert.serial_number,
            cert_pem=_cert_pem(cert),
            key_pem=_key_pem(leaf_key),
            cert_file=cert_file,
            key_file=key_file,
            not_before=not_before,
            not_after=not_after,
        )

    def leaf_pem(self, host: str) -> bytes:
        """只要 PEM 字符串的调用方（比对/证据）用这个。"""
        return self.leaf_for(host).cert_pem

    def cached_hosts(self) -> list[str]:
        with self._lock:
            return sorted(self._leaves)

    def cache_stats(self) -> dict[str, Any]:
        with self._lock:
            return {"hits": self.hits, "misses": self.misses, "leaves": len(self._leaves)}

    def reset_cache(self) -> None:
        with self._lock:
            self._leaves.clear()
            self._contexts.clear()
            self.hits = self.misses = 0

    # ------------------------------------------------------------------ SSL 上下文
    def server_context(
        self,
        host: str,
        *,
        alpn: Iterable[str] = ("http/1.1",),
        min_version: ssl.TLSVersion = ssl.TLSVersion.TLSv1_2,
    ) -> ssl.SSLContext:
        """MITM 服务端上下文：按目标域签 leaf，握手时只允许 http/1.1。"""
        key = _ascii_host(host) or "localhost"
        with self._lock:
            cached = self._contexts.get(key)
            if cached is not None:
                return cached
            leaf = self.leaf_for(key)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = min_version
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            ctx.load_cert_chain(certfile=str(leaf.cert_file), keyfile=str(leaf.key_file))
            protocols = [p for p in alpn if p]
            if protocols:
                try:
                    ctx.set_alpn_protocols(protocols)
                except NotImplementedError:  # pragma: no cover - 老 OpenSSL
                    pass
            observed: dict[str, Any] = {}

            def _sni(sock: ssl.SSLObject, server_name: str, _ctx: ssl.SSLContext) -> None:
                observed["sni"] = (server_name or "").lower()
                if not server_name:
                    return
                if _ascii_host(server_name) != key:
                    # 握手已开始，换证书不安全：只记录偏差，供录制报告提示。
                    observed["sni_mismatch"] = _ascii_host(server_name)

            try:
                ctx.sni_callback = _sni
            except (AttributeError, ValueError):  # pragma: no cover
                pass
            ctx._aias_observed_sni = observed  # type: ignore[attr-defined]
            self._contexts[key] = ctx
            return ctx

    def sni_observed(self, host: str) -> dict[str, Any]:
        """取该上下文里握手回调记录到的真实 SNI（录制报告用）。"""
        ctx = self._contexts.get(_ascii_host(host) or "localhost")
        return dict(getattr(ctx, "_aias_observed_sni", {}) or {}) if ctx else {}

    def load_verify_context(
        self,
        *,
        check_hostname: bool = True,
        also_default: bool = False,
    ) -> ssl.SSLContext:
        """「只信本 CA」的客户端上下文：客户端/httpx 用它验 MITM，上游校验也用它。"""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = bool(check_hostname)
        if also_default:
            ctx.load_default_certs()
        ctx.load_verify_locations(cafile=str(self.ca_cert_path))
        return ctx

    def client_context(self, *, alpn: Iterable[str] = ("http/1.1",)) -> ssl.SSLContext:
        """上游连接用：校验对端证书（默认锚点=本 CA 时适合录制自有自签站）。"""
        ctx = self.load_verify_context()
        protocols = [p for p in alpn if p]
        if protocols:
            try:
                ctx.set_alpn_protocols(protocols)
            except NotImplementedError:  # pragma: no cover
                pass

        def _sni(sock: ssl.SSLObject, server_name: str, _ctx: ssl.SSLContext) -> None:
            return None

        try:
            ctx.sni_callback = _sni
        except (AttributeError, ValueError):  # pragma: no cover
            pass
        return ctx

    # ------------------------------------------------------------------ 生命周期
    def cleanup(self) -> None:
        """删除临时工作目录（``workdir`` 由调用方给的时候不删）。"""
        with self._lock:
            self._leaves.clear()
            self._contexts.clear()
            if self._owns_dir:
                # 只删自己 mkdtemp 出来的目录：前缀 aias-traffic-ca- + 在系统临时目录之下。
                # 原来这里是裸 rmtree，_dir 一旦被配成空串就是删进程 CWD。
                safe_rmtree(self._dir, require_prefix=True,
                            prefixes=("aias-traffic-ca-",),
                            must_be_under=(tempfile.gettempdir(),))

    def close(self) -> None:
        self.cleanup()

    def __enter__(self) -> "CertificateAuthority":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.cleanup()

    def __repr__(self) -> str:  # pragma: no cover - 排错用
        return (
            f"CertificateAuthority(cn={self.common_name!r}, "
            f"dir={str(self._dir)!r}, leaves={len(self._leaves)})"
        )
