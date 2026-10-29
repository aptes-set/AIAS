"""SMB2 协商探测（CP-3.2，纯 socket）。

只做 SMB2 NEGOTIATE：拿 dialect / 服务端状态，不做会话认证（不实现 NTLM），
因此 capability=detect_only；SMB 弱口令仍走 weak_password_engine（依赖 impacket，
当前镜像不可用时显式跳过，不静默假覆盖）。
"""
from __future__ import annotations

import asyncio
import struct

from . import ber, ntlm
from .base import ProbeResult, make_result

STATUS_SUCCESS = 0x00000000
STATUS_MORE_PROCESSING_REQUIRED = 0x00000116
SESSION_SETUP = 1

DIALECTS = (0x0202, 0x0210, 0x0300, 0x0302, 0x0311)
DIALECT_NAMES = {
    0x0202: "SMB 2.0.2",
    0x0210: "SMB 2.1",
    0x0300: "SMB 3.0",
    0x0302: "SMB 3.0.2",
    0x0311: "SMB 3.1.1",
}


def build_negotiate(dialects: tuple[int, ...] = DIALECTS) -> bytes:
    header = bytearray(64)
    header[0:4] = b"\xfeSMB"
    struct.pack_into("<H", header, 4, 64)   # StructureSize
    struct.pack_into("<H", header, 12, 0)   # Command = NEGOTIATE
    struct.pack_into("<H", header, 14, 1)   # CreditRequest
    body = struct.pack("<HHH", 36, len(dialects), 1)  # StructureSize, DialectCount, SecurityMode
    body += struct.pack("<H", 0)            # Reserved
    body += struct.pack("<I", 0)            # Capabilities
    body += b"\x00" * 16                    # ClientGuid
    body += b"\x00" * 8                     # ClientStartTime
    for d in dialects:
        body += struct.pack("<H", d)
    return bytes(header) + body


def parse_negotiate_response(data: bytes) -> dict:
    if len(data) < 72:
        raise ValueError(f"响应过短: {len(data)}")
    if data[0:4] != b"\xfeSMB":
        raise ValueError("不是 SMB2 响应")
    status = struct.unpack("<I", data[8:12])[0]
    command = struct.unpack("<H", data[12:14])[0]
    body = data[64:]
    structure_size = struct.unpack("<H", body[0:2])[0]
    security_mode = struct.unpack("<H", body[2:4])[0]
    dialect = struct.unpack("<H", body[4:6])[0]
    return {
        "status": status,
        "command": command,
        "structure_size": structure_size,
        "security_mode": security_mode,
        "dialect": f"0x{dialect:04x}",
        "dialect_name": DIALECT_NAMES.get(dialect, "unknown"),
        "signing_required": bool(security_mode & 0x02),
    }


async def probe(host: str, port: int = 445, timeout: float = 4.0) -> ProbeResult:
    res = make_result("smb", host, port, capability="detect")
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res
    res.reachable = True
    try:
        writer.write(build_negotiate())
        await writer.drain()
        data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        res.evidence = parse_negotiate_response(data)
    except Exception as e:  # noqa: BLE001
        res.error = f"probe: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass

    # SMBv1 启用是 MS17-010 等攻击面的前置条件，单独判定
    try:
        smb1 = await _probe_smb1(host, port, timeout)
        res.evidence["smb1_enabled"] = smb1
        if smb1:
            res.vulnerable = True
            res.evidence["weakness"] = "smb1_enabled"
    except Exception:  # noqa: BLE001
        pass
    return res


def build_smb1_negotiate() -> bytes:
    dialects = b"\x02NT LM 0.12\x00\x02SMB 2.002\x00\x02SMB 2.???\x00"
    header = (
        b"\xffSMB" + b"\x72" + b"\x00\x00\x00\x00" + b"\x18" + b"\x53\xc8"
        + b"\x00\x00" + b"\x00" * 8 + b"\x00\x00" + b"\x00\x00"
        + b"\x00\x00" + b"\x00\x00" + b"\x00\x00"
    )
    return header + b"\x00" + struct.pack("<H", len(dialects)) + dialects


async def _probe_smb1(host: str, port: int, timeout: float) -> bool:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port), timeout=timeout
    )
    try:
        writer.write(build_smb1_negotiate())
        await writer.drain()
        data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
        return data.startswith(b"\xffSMB")
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


# =====================================================
# SMB2 SESSION_SETUP + NTLMv2（弱口令验证）
# =====================================================

def _header(command: int, message_id: int, session_id: int = 0, status: int = 0,
            credit: int = 1) -> bytes:
    h = bytearray(64)
    h[0:4] = b"\xfeSMB"
    struct.pack_into("<H", h, 4, 64)
    struct.pack_into("<I", h, 8, status)
    struct.pack_into("<H", h, 12, command)
    struct.pack_into("<H", h, 14, credit)
    struct.pack_into("<Q", h, 24, message_id)
    struct.pack_into("<Q", h, 40, session_id)
    return bytes(h)


def spnego_init(ntlm_token: bytes) -> bytes:
    mech = ber.tlv(0x06, b"\x2b\x06\x01\x05\x05\x02")
    mech_types = ber.tlv(0xA0, ber.tlv(0x30, mech))
    mech_token = ber.tlv(0xA2, ber.tlv(0x04, ntlm_token))
    neg_init = ber.tlv(0x30, mech_types + mech_token)
    return ber.tlv(0x60, neg_init)


def spnego_response(ntlm_token: bytes) -> bytes:
    token_field = ber.tlv(0xA1, ber.tlv(0x04, ntlm_token))
    return ber.tlv(0xA1, ber.tlv(0x30, token_field))


def build_session_setup(session_id: int, token: bytes, message_id: int = 1) -> bytes:
    body = struct.pack(
        "<HBBIIHHQ",
        25,          # StructureSize
        0,           # Flags
        1,           # SecurityMode: signing enabled
        0,           # Capabilities
        0,           # Channel
        88,          # SecurityBufferOffset (64 + 24)
        len(token),
        0,           # PreviousSessionId
    ) + token
    return _header(SESSION_SETUP, message_id, session_id) + body


def parse_session_setup(data: bytes) -> dict:
    if len(data) < 72 or data[0:4] != b"\xfeSMB":
        raise ValueError("不是 SMB2 响应")
    status = struct.unpack("<I", data[8:12])[0]
    session_id = struct.unpack("<Q", data[40:48])[0]
    body = data[64:]
    sec_off, sec_len = struct.unpack("<HH", body[4:8])
    token = b""
    if sec_len and sec_off + sec_len <= len(data):
        token = data[sec_off:sec_off + sec_len]
    return {"status": status, "session_id": session_id, "token": token}


def _impacket_available() -> bool:
    try:
        import impacket.smbconnection  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _impacket_login_sync(host: str, port: int, username: str, password: str,
                         domain: str, timeout: float) -> bool:
    from impacket.smbconnection import SMBConnection

    conn = SMBConnection(host, host, sess_port=port, timeout=timeout)
    try:
        conn.login(username, password, domain)
        return True
    finally:
        try:
            conn.logoff()
        except Exception:  # noqa: BLE001
            pass


async def authenticate(
    host: str,
    port: int = 445,
    username: str = "",
    password: str = "",
    domain: str = "",
    timeout: float = 6.0,
) -> ProbeResult:
    """SMB 弱口令验证（单组凭据，调用方负责限速）。

    优先用 impacket.SMBConnection（成熟实现）；未安装时回退到内置 SMB2+SPNEGO+NTLMv2。
    """
    res = make_result("smb", host, port, capability="detect_auth")
    if not username:
        res.error = "username required"
        return res

    if _impacket_available():
        loop = asyncio.get_running_loop()
        try:
            ok = await asyncio.wait_for(
                loop.run_in_executor(
                    None, _impacket_login_sync,
                    host, port, username, password, domain, timeout,
                ),
                timeout=timeout + 3,
            )
        except asyncio.TimeoutError:
            res.error = "timeout"
            return res
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if isinstance(e, (ConnectionError, OSError, TimeoutError)) \
                    or "Connection refused" in msg or "timed out" in msg.lower():
                res.error = f"{type(e).__name__}: {msg[:160]}"
                return res
            res.reachable = True
            if "STATUS_LOGON_FAILURE" in msg or "STATUS_ACCESS_DENIED" in msg \
                    or "STATUS_ACCOUNT" in msg:
                res.vulnerable = False
                res.evidence = {"engine": "impacket", "authenticated": False,
                                "reason": msg[:160]}
                return res
            res.error = f"{type(e).__name__}: {msg[:160]}"
            return res

        res.reachable = True
        res.vulnerable = bool(ok)
        res.evidence = {"engine": "impacket", "authenticated": bool(ok), "domain": domain}
        return res

    # fallback: 内置实现（无 impacket 的镜像）
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res

    res.reachable = True
    try:
        # 1) negotiate
        writer.write(build_negotiate())
        await writer.drain()
        neg = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        parse_negotiate_response(neg)

        # 2) session setup with NTLMSSP Type1
        type1 = ntlm.build_negotiate(domain)
        writer.write(build_session_setup(0, spnego_init(type1), message_id=1))
        await writer.drain()
        r1 = parse_session_setup(await asyncio.wait_for(reader.read(4096), timeout=timeout))
        if r1["status"] != STATUS_MORE_PROCESSING_REQUIRED:
            res.error = f"unexpected status 0x{r1['status']:08x}"
            res.evidence = {"stage": "type1", "status": r1["status"]}
            return res

        raw2 = ntlm.find_type2(r1["token"])
        if raw2 is None:
            res.error = "no NTLM challenge in session setup response"
            return res
        challenge = ntlm.parse_challenge(raw2)

        # 3) session setup with NTLMSSP Type3
        type3 = ntlm.build_authenticate(
            username, password, domain,
            challenge["server_challenge"], challenge["target_info"],
        )
        writer.write(build_session_setup(r1["session_id"], spnego_response(type3), message_id=2))
        await writer.drain()
        r2 = parse_session_setup(await asyncio.wait_for(reader.read(4096), timeout=timeout))

        ok = r2["status"] == STATUS_SUCCESS
        res.vulnerable = ok
        res.evidence = {
            "stage": "type3",
            "status": r2["status"],
            "authenticated": ok,
            "domain": domain,
            "session_id": r2["session_id"],
        }
    except Exception as e:  # noqa: BLE001
        res.error = f"authenticate: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res

