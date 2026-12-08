"""
Sentinel-X 弱口令检测引擎
支持协议：Redis、MongoDB、FTP、SSH、MySQL、PostgreSQL、Telnet、SMB
多凭据字典，支持外部字典文件
"""
try:
    import paramiko
    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False

try:
    import pymysql
    HAS_PYMYSQL = True
except ImportError:
    HAS_PYMYSQL = False

# P1-1：SMB 弱口令以前被静默跳过——原因是这里把 impacket 的导入写错成
# ``from impacket.ntlm import compute_lm_hash, compute_nthash``（这两个名字在 impacket
# 里根本不存在，本项目也没用到），整个 try 失败 → HAS_IMPACKET=False → 就算装了 impacket
# 也永远只返回 skipped。现在只导入真正用到的 SMBConnection/SMB3，并额外探测 impacket 版本，
# 便于日志判断。
HAS_IMPACKET = False
IMPACKET_VERSION = ""
try:
    from impacket.smbconnection import SMBConnection  # noqa: F401

    try:
        from impacket.smb3 import SMB3  # noqa: F401
    except ImportError:  # 极旧版本没有 smb3 模块，SMB2 走 smbconnection 即可
        SMB3 = None  # type: ignore[assignment]

    try:
        from importlib.metadata import version as _pkg_version

        IMPACKET_VERSION = _pkg_version("impacket")
    except Exception:  # noqa: BLE001  版本号拿不到不影响能力判断
        IMPACKET_VERSION = "unknown"
    HAS_IMPACKET = True
except ImportError:
    HAS_IMPACKET = False

import asyncio
import ftplib
import hashlib
import json
import os
import struct
from typing import Dict, Any, Optional, List, Tuple, Set
from collections import defaultdict

from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class WeakPasswordEngine(BaseVulnEngine):
    """弱口令检测引擎"""

    def __init__(self):
        super().__init__()
        self.vuln_name = "弱口令"
        self.level = "高危"

        # SMB 默认用户名列表
        self.smb_usernames = [
            "administrator", "admin", "guest", "root", "user",
            "Administrator", "Admin", "Guest", "Root", "User",
            "test", "operator", "backup", "support", "sysadmin",
            "sa", "oracle", "postgres", "mysql", "mongo",
            "tomcat", "weblogic", "jboss", "jenkins", "git",
            "apache", "nginx", "ftp", "smb", "smbuser"
        ]

        # SMB 默认密码列表（补充弱密码字典）
        self.smb_passwords = [
            "", "123456", "password", "admin", "P@ssw0rd",
            "12345678", "qwerty", "abc123", "passw0rd",
            "12345", "1234", "test", "guest", "root",
            "toor", "changeme", "default", "letmein",
            "welcome", "admin123", "password123", "123456789"
        ]

        # 各协议通用兜底凭据（字典文件不可用时的最小集合）
        self.common_credentials: List[Tuple[str, str]] = [
            ("root", ""), ("root", "root"), ("root", "123456"), ("root", "toor"),
            ("admin", "admin"), ("admin", "123456"), ("admin", "password"),
            ("administrator", ""), ("administrator", "123456"),
            ("administrator", "P@ssw0rd"), ("administrator", "password"),
            ("postgres", "postgres"), ("postgres", ""), ("mysql", "mysql"),
            ("redis", "redis"), ("guest", "guest"), ("test", "test"),
        ]

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        执行弱口令检测
        options:
          - timeout: 连接超时（默认3秒）
          - ports: 要检测的端口列表
          - dict_file: 自定义凭据文件
          - protocols: 要检测的协议列表，默认全检测
          - smb_username: SMB 用户名列表（覆盖默认）
          - smb_password: SMB 密码列表（覆盖默认）
          - concurrency: 并发数（SMB协议使用，默认5）
        """
        options = options or {}
        timeout = options.get("timeout", 3)
        ports = options.get("ports", [6379, 27017, 21, 22, 3306, 5432, 23, 445])
        dict_file = options.get("dict_file")
        protocols_to_check = options.get("protocols", [
            "redis", "mongodb", "ftp", "ssh", "mysql", "postgresql", "telnet", "smb"
        ])

        credentials = self._load_credentials(dict_file)
        host = target.replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in host and not host.startswith("["):
            host, _ = host.rsplit(":", 1)

        findings = []
        skipped: List[str] = []
        capability_gaps: List[str] = []
        for port in ports:
            protocol_name = self._get_protocol_name(port)
            if protocol_name not in protocols_to_check:
                continue

            if port in [6379]:
                result = await self._check_redis(host, port, credentials, timeout)
            elif port in [27017]:
                result = await self._check_mongodb(host, port, credentials, timeout)
            elif port == 21:
                result = await self._check_ftp(host, port, credentials, timeout)
            elif port == 22:
                result = await self._check_ssh(host, port, credentials, timeout)
            elif port == 3306:
                result = await self._check_mysql(host, port, credentials, timeout)
            elif port == 5432:
                result = await self._check_postgresql(host, port, credentials, timeout)
            elif port == 23:
                result = await self._check_telnet(host, port, credentials, timeout)
            elif port == 445:
                if not HAS_IMPACKET:
                    # P1-1：能力缺失必须显式暴露成 capability_gap，不能混进“未发现弱口令”
                    skipped.append("smb:impacket_not_installed")
                    capability_gaps.append("smb")
                    logger.warning("SMB 弱口令检测不可用：impacket 未安装（结果标记 capability_gap）")
                    continue
                result = await self._check_smb(host, port, options, timeout)
            else:
                continue

            if result:
                findings.append(result)

        if not findings:
            detail = "未发现弱口令"
            if skipped:
                detail += f"（已跳过：{', '.join(skipped)}）"
            evidence: Dict[str, Any] = {}
            if skipped:
                evidence["skipped"] = skipped
            if capability_gaps:
                # 明确告诉上层：这些协议**没测**，不能当成“安全”
                evidence["capability_gap"] = capability_gaps
                evidence["impacket_version"] = IMPACKET_VERSION or "not-installed"
            return self.build_result(target, evidence or None, 0, detail=detail)
        # 返回第一个发现，或者返回所有发现
        return findings[0] if len(findings) == 1 else self.build_result(
            target, {"findings": findings}, 0.85, detail=f"发现 {len(findings)} 个弱口令"
        )

    def _get_protocol_name(self, port: int) -> str:
        mapping = {
            6379: "redis", 27017: "mongodb", 21: "ftp", 22: "ssh",
            3306: "mysql", 5432: "postgresql", 23: "telnet", 445: "smb"
        }
        return mapping.get(port, "unknown")

    # ========== 通用凭据裁剪 ==========

    def _candidate_creds(
        self,
        credentials: List[Tuple[str, str]],
        limit: int,
        presets: Optional[List[Tuple[str, str]]] = None,
    ) -> List[Tuple[str, str]]:
        """去重并裁剪候选凭据，presets 优先，避免对单个端口发起无界爆破。"""
        out: List[Tuple[str, str]] = []
        seen: Set[Tuple[str, str]] = set()
        for pair in list(presets or []) + list(credentials or []) + self.common_credentials:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                continue
            user, pwd = str(pair[0]), str(pair[1])
            if (user, pwd) in seen:
                continue
            seen.add((user, pwd))
            out.append((user, pwd))
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _close_writer(writer) -> None:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass

    # ========== Redis ==========

    async def _check_redis(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        """Redis 未授权 + 弱口令（AUTH 校验后 PING）。"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Redis 连接失败 {host}:{port}: {e}")
            return None

        try:
            writer.write(b"PING\r\n")
            await writer.drain()
            first = await asyncio.wait_for(reader.read(256), timeout=timeout)

            if first.startswith(b"+PONG"):
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "Redis",
                        "username": "(none)",
                        "password": "(none)",
                        "request": "PING",
                        "response": first.decode("utf-8", "replace").strip()[:120],
                        "detail": "无需 AUTH 即返回 PONG",
                    },
                    0.95,
                    vuln_name="Redis 未授权访问",
                    detail="Redis 未授权访问（无密码）",
                )

            if not (first.startswith(b"-") and (b"NOAUTH" in first or b"WRONGPASS" in first)):
                return None

            candidates = self._candidate_creds(
                credentials, 24, [("", "redis"), ("", "root"), ("", "123456"), ("default", "redis")]
            )
            for user, pwd in candidates:
                if not pwd:
                    continue
                cmd = f"AUTH {pwd}\r\n" if not user else f"AUTH {user} {pwd}\r\n"
                writer.write(cmd.encode())
                await writer.drain()
                resp = await asyncio.wait_for(reader.read(256), timeout=timeout)
                if not resp.startswith(b"+OK"):
                    continue
                writer.write(b"PING\r\n")
                await writer.drain()
                pong = await asyncio.wait_for(reader.read(256), timeout=timeout)
                if pong.startswith(b"+PONG"):
                    return self.build_result(
                        f"{host}:{port}",
                        {
                            "protocol": "Redis",
                            "username": user or "(default)",
                            "password": pwd,
                            "request": "AUTH + PING",
                            "response": pong.decode("utf-8", "replace").strip()[:120],
                        },
                        0.9,
                        detail=f"Redis 弱口令: {user or '(default)'}/{pwd}",
                    )
            return None
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Redis 检测异常 {host}:{port}: {e}")
            return None
        finally:
            self._close_writer(writer)

    # ========== MongoDB ==========

    @staticmethod
    def _mongodb_ismaster_query() -> bytes:
        """构造 OP_QUERY(admin.$cmd, {isMaster:1, helloOk:true})，无需 pymongo。"""

        def cstr(s: str) -> bytes:
            return s.encode() + b"\x00"

        body = b"\x10" + cstr("isMaster") + struct.pack("<i", 1)
        body += b"\x08" + cstr("helloOk") + b"\x01"
        doc = struct.pack("<i", len(body) + 5) + body + b"\x00"
        payload = (
            struct.pack("<iiii", 0, 1, 0, 2004)  # header 占位
            + struct.pack("<i", 0)  # flags
            + b"admin.$cmd\x00"
            + struct.pack("<ii", 0, -1)  # skip, return
            + doc
        )
        return struct.pack("<i", len(payload)) + payload[4:]

    async def _check_mongodb(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        """MongoDB 未授权（isMaster 是否要求认证）。"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
        except Exception as e:  # noqa: BLE001
            logger.debug(f"MongoDB 连接失败 {host}:{port}: {e}")
            return None

        try:
            writer.write(self._mongodb_ismaster_query())
            await writer.drain()
            data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
            if not data:
                return None
            low = data.lower()
            if b"requires authentication" in low or b"not authorized" in low:
                return None
            if b"ismaster" in low and (b"maxwireversion" in low or b"max_wire_version" in low):
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "MongoDB",
                        "username": "(none)",
                        "password": "(none)",
                        "request": "OP_QUERY admin.$cmd {isMaster:1}",
                        "response": data[:200].decode("utf-8", "replace"),
                    },
                    0.85,
                    vuln_name="MongoDB 未授权访问",
                    detail="MongoDB isMaster 无需认证即可访问",
                )
            return None
        except Exception as e:  # noqa: BLE001
            logger.debug(f"MongoDB 检测异常 {host}:{port}: {e}")
            return None
        finally:
            self._close_writer(writer)

    # ========== FTP ==========

    def _ftp_login_sync(self, host: str, port: int, user: str, pwd: str, timeout: int) -> bool:
        ftp = ftplib.FTP()
        try:
            ftp.connect(host, port, timeout=timeout)
            ftp.login(user, pwd)
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            try:
                ftp.close()
            except Exception:  # noqa: BLE001
                pass

    async def _check_ftp(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        loop = asyncio.get_running_loop()
        candidates = self._candidate_creds(
            credentials, 16, [("anonymous", "anonymous"), ("anonymous", ""), ("ftp", "ftp")]
        )
        for user, pwd in candidates:
            ok = await loop.run_in_executor(
                None, self._ftp_login_sync, host, port, user, pwd, timeout
            )
            if ok:
                anonymous = user.lower() == "anonymous"
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "FTP",
                        "username": user,
                        "password": pwd or "(empty)",
                        "anonymous": anonymous,
                        "detail": "FTP 匿名登录成功" if anonymous else "FTP 弱口令",
                    },
                    0.85 if anonymous else 0.9,
                    vuln_name="FTP 匿名访问" if anonymous else "FTP 弱口令",
                    detail=f"FTP {'匿名' if anonymous else '弱口令'}: {user}/{pwd or '(empty)'}",
                )
        return None

    # ========== SSH ==========

    def _ssh_login_sync(self, host: str, port: int, user: str, pwd: str, timeout: int) -> bool:
        import paramiko

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=host,
                port=port,
                username=user,
                password=pwd,
                timeout=timeout,
                banner_timeout=timeout,
                auth_timeout=timeout,
                allow_agent=False,
                look_for_keys=False,
            )
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    async def _check_ssh(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        if not HAS_PARAMIKO:
            logger.debug("paramiko 未安装，跳过 SSH 检测")
            return None
        loop = asyncio.get_running_loop()
        candidates = self._candidate_creds(credentials, 16, [("root", "root"), ("root", "123456")])
        for user, pwd in candidates:
            if not pwd:
                continue
            ok = await loop.run_in_executor(
                None, self._ssh_login_sync, host, port, user, pwd, timeout
            )
            if ok:
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "SSH",
                        "username": user,
                        "password": pwd,
                        "detail": "SSH 密码认证成功",
                    },
                    0.9,
                    detail=f"SSH 弱口令: {user}/{pwd}",
                )
        return None

    # ========== MySQL ==========

    def _mysql_login_sync(self, host: str, port: int, user: str, pwd: str, timeout: int) -> bool:
        import pymysql

        conn = None
        try:
            conn = pymysql.connect(
                host=host,
                port=port,
                user=user,
                password=pwd,
                connect_timeout=timeout,
                read_timeout=timeout,
                write_timeout=timeout,
                charset="utf8mb4",
            )
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

    async def _check_mysql(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        if not HAS_PYMYSQL:
            logger.debug("pymysql 未安装，跳过 MySQL 检测")
            return None
        loop = asyncio.get_running_loop()
        candidates = self._candidate_creds(
            credentials, 16, [("root", ""), ("root", "root"), ("root", "123456")]
        )
        for user, pwd in candidates:
            ok = await loop.run_in_executor(
                None, self._mysql_login_sync, host, port, user, pwd, timeout
            )
            if ok:
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "MySQL",
                        "username": user,
                        "password": pwd or "(empty)",
                        "detail": "MySQL 登录成功",
                    },
                    0.9,
                    detail=f"MySQL 弱口令: {user}/{pwd or '(empty)'}",
                )
        return None

    # ========== PostgreSQL（原生 v3 协议，无三方驱动） ==========

    @staticmethod
    def _pg_startup_packet(user: str, database: str) -> bytes:
        params = (
            b"user\x00" + user.encode() + b"\x00"
            + b"database\x00" + database.encode() + b"\x00"
            + b"\x00"
        )
        body = struct.pack("!i", 196608) + params  # protocol 3.0
        return struct.pack("!i", len(body) + 4) + body

    @staticmethod
    def _pg_md5_password(password: str, user: str, salt: bytes) -> bytes:
        inner = hashlib.md5((password + user).encode()).hexdigest().encode()
        return b"md5" + hashlib.md5(inner + salt).hexdigest().encode()

    async def _pg_read_message(self, reader, timeout: int):
        typ = await asyncio.wait_for(reader.readexactly(1), timeout=timeout)
        length = struct.unpack("!i", await asyncio.wait_for(reader.readexactly(4), timeout=timeout))[0]
        payload = await asyncio.wait_for(reader.readexactly(max(0, length - 4)), timeout=timeout)
        return typ, payload

    async def _pg_try_login(
        self, host: str, port: int, user: str, pwd: str, timeout: int
    ) -> Optional[str]:
        """返回 'ok' / 'fail' / 'unsupported'(SCRAM) / None(连接失败)。"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
        except Exception:  # noqa: BLE001
            return None
        try:
            writer.write(self._pg_startup_packet(user, user or "postgres"))
            await writer.drain()
            while True:
                typ, payload = await self._pg_read_message(reader, timeout)
                if typ == b"R":
                    subtype = struct.unpack("!i", payload[:4])[0]
                    if subtype == 0:
                        continue
                    if subtype == 3:  # cleartext
                        msg = pwd.encode() + b"\x00"
                    elif subtype == 5:  # md5
                        msg = self._pg_md5_password(pwd, user, payload[4:8]) + b"\x00"
                    elif subtype == 10:  # SASL / SCRAM：不实现
                        return "unsupported"
                    else:
                        return "fail"
                    writer.write(b"p" + struct.pack("!i", len(msg) + 4) + msg)
                    await writer.drain()
                elif typ == b"E":
                    return "fail"
                elif typ == b"Z":  # ReadyForQuery
                    return "ok"
        except Exception:  # noqa: BLE001
            return "fail"
        finally:
            self._close_writer(writer)

    async def _check_postgresql(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        candidates = self._candidate_creds(
            credentials, 12, [("postgres", "postgres"), ("postgres", ""), ("postgres", "123456")]
        )
        for user, pwd in candidates:
            state = await self._pg_try_login(host, port, user, pwd, timeout)
            if state == "ok":
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "PostgreSQL",
                        "username": user,
                        "password": pwd or "(empty)",
                        "detail": "PostgreSQL 登录成功（原生 v3 协议）",
                    },
                    0.9,
                    detail=f"PostgreSQL 弱口令: {user}/{pwd or '(empty)'}",
                )
            if state == "unsupported":
                logger.debug("PostgreSQL 使用 SCRAM 认证，跳过凭据尝试")
                return None
        return None

    # ========== Telnet ==========

    async def _check_telnet(
        self, host: str, port: int, credentials: List[Tuple[str, str]], timeout: int
    ) -> Optional[Dict[str, Any]]:
        candidates = self._candidate_creds(credentials, 10, [("root", ""), ("admin", "admin")])
        for user, pwd in candidates:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port), timeout=timeout
                )
            except Exception:  # noqa: BLE001
                return None
            try:
                banner = b""
                try:
                    banner = await asyncio.wait_for(reader.read(1024), timeout=timeout)
                except asyncio.TimeoutError:
                    pass
                low = banner.lower()
                if b"login" not in low and b"username" not in low:
                    return None
                writer.write(user.encode() + b"\r\n")
                await writer.drain()
                try:
                    prompt = await asyncio.wait_for(reader.read(1024), timeout=timeout)
                except asyncio.TimeoutError:
                    prompt = b""
                if b"password" not in prompt.lower():
                    continue
                writer.write(pwd.encode() + b"\r\n")
                await writer.drain()
                try:
                    after = await asyncio.wait_for(reader.read(2048), timeout=timeout)
                except asyncio.TimeoutError:
                    after = b""
                alow = after.lower()
                failed = any(k in alow for k in (b"incorrect", b"failed", b"denied", b"invalid"))
                success = any(k in alow for k in (b"last login", b"welcome", b"#", b"$", b">"))
                if success and not failed:
                    return self.build_result(
                        f"{host}:{port}",
                        {
                            "protocol": "Telnet",
                            "username": user,
                            "password": pwd or "(empty)",
                            "banner": banner[:120].decode("utf-8", "replace"),
                            "detail": "Telnet 登录后出现 shell 提示符",
                        },
                        0.75,
                        detail=f"Telnet 弱口令: {user}/{pwd or '(empty)'}",
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug(f"Telnet 检测异常 {host}:{port}: {e}")
            finally:
                self._close_writer(writer)
        return None

    # ========== SMB 协议实现 ==========

    async def _check_smb(self, host: str, port: int, options: Dict[str, Any], timeout: int) -> Optional[Dict[str, Any]]:
        """
        SMB 弱口令检测
        支持 SMBv1 和 SMBv2/v3
        """
        if not HAS_IMPACKET:
            logger.debug("impacket 未安装，跳过 SMB 检测")
            return None

        # 获取用户名和密码列表
        usernames = options.get("smb_usernames", self.smb_usernames)
        passwords = options.get("smb_passwords", self.smb_passwords)

        # 加载密码字典
        weak_passwords = self._load_weak_password_dict()
        if weak_passwords:
            passwords = list(set(passwords + weak_passwords))

        # 添加常见组合
        credentials_to_try = self._build_smb_credentials(usernames, passwords)

        # 并发控制
        concurrency = options.get("concurrency", 5)
        semaphore = asyncio.Semaphore(concurrency)

        # 优先尝试匿名登录
        result = await self._try_smb_anonymous(host, port, timeout)
        if result:
            return result

        # 并发尝试凭证
        tasks = []
        for username, password in credentials_to_try[:100]:  # 限制尝试数量，避免过长
            tasks.append(self._try_smb_credential(
                host, port, username, password, timeout, semaphore
            ))

        # 按顺序执行（但内部并发）
        for task in asyncio.as_completed(tasks):
            result = await task
            if result:
                return result

        return None

    def _load_weak_password_dict(self) -> List[str]:
        """加载弱密码字典文件"""
        try:
            dict_path = os.path.join(
                os.path.dirname(__file__), "..", "..", "data", "weak_password_dict.json"
            )
            if not os.path.exists(dict_path):
                return []
            with open(dict_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("passwords", [])[:500]  # 取前500条，避免过载
        except Exception as e:
            logger.debug(f"加载弱密码字典失败: {e}")
            return []

    def _build_smb_credentials(self, usernames: List[str], passwords: List[str]) -> List[Tuple[str, str]]:
        """构建 SMB 凭证组合"""
        credentials = []
        # 优先尝试常见组合
        common_pairs = [
            ("administrator", ""), ("admin", ""), ("guest", ""),
            ("administrator", "123456"), ("admin", "admin"),
            ("administrator", "password"), ("administrator", "P@ssw0rd"),
            ("guest", "guest"), ("root", "root"),
        ]
        for u, p in common_pairs:
            if u in usernames or u.lower() in [x.lower() for x in usernames]:
                credentials.append((u, p))

        # 用户名 + 密码组合
        for username in usernames[:10]:  # 限制用户名数量
            for password in passwords[:20]:  # 限制密码数量
                if (username, password) not in credentials:
                    credentials.append((username, password))

        # 特殊组合：用户名作为密码
        for username in usernames[:10]:
            if (username, username) not in credentials:
                credentials.append((username, username))

        return credentials

    async def _try_smb_anonymous(self, host: str, port: int, timeout: int) -> Optional[Dict[str, Any]]:
        """尝试 SMB 匿名登录"""
        try:
            result = await asyncio.get_running_loop().run_in_executor(
                None,
                self._smb_connect_sync,
                host, port, "", "", timeout
            )
            if result:
                username, password, shares, permission = result
                return self.build_result(
                    f"{host}:{port}",
                    {
                        "protocol": "SMB",
                        "username": username or "(anonymous)",
                        "password": password or "(empty)",
                        "shares": shares or [],
                        "permission": permission or "read_only",
                        "detail": "匿名登录成功"
                    },
                    0.85,
                    detail="SMB匿名/空密码登录"
                )
        except Exception as e:
            logger.debug(f"SMB匿名登录失败: {e}")
        return None

    async def _try_smb_credential(
        self, host: str, port: int, username: str, password: str,
        timeout: int, semaphore: asyncio.Semaphore
    ) -> Optional[Dict[str, Any]]:
        """尝试单个 SMB 凭证"""
        async with semaphore:
            try:
                result = await asyncio.get_running_loop().run_in_executor(
                    None,
                    self._smb_connect_sync,
                    host, port, username, password, timeout
                )
                if result:
                    found_username, found_password, shares, permission = result
                    return self.build_result(
                        f"{host}:{port}",
                        {
                            "protocol": "SMB",
                            "username": found_username,
                            "password": found_password,
                            "shares": shares or [],
                            "permission": permission or "read_only",
                            "detail": "SMB弱口令"
                        },
                        0.9,
                        detail=f"SMB弱口令: {found_username}/{found_password}"
                    )
            except Exception as e:
                logger.debug(f"SMB连接失败 {username}/{password}: {e}")
            return None

    def _smb_connect_sync(self, host: str, port: int, username: str, password: str, timeout: int):
        """
        同步 SMB 连接函数（在 executor 中运行）
        返回 (username, password, shares, permission) 或 None
        """
        try:
            import socket
            socket.setdefaulttimeout(timeout)

            # 尝试 SMBv2/v3 优先
            for smb_version in [2, 1]:
                try:
                    conn = SMBConnection(
                        remoteName=host,
                        remotePort=port,
                        timeout=timeout,
                        prefer_smb2=(smb_version >= 2)
                    )
                    # 尝试登录
                    conn.login(username, password)

                    # 获取共享列表
                    shares = []
                    permission = "read_only"
                    try:
                        share_list = conn.listShares()
                        for share in share_list:
                            share_name = share["shi1_sharename"].decode('utf-8', errors='ignore').strip('\x00')
                            if share_name and not share_name.endswith('$'):
                                shares.append(share_name)
                            elif share_name in ["IPC$", "ADMIN$"]:
                                continue
                            else:
                                shares.append(share_name)
                    except Exception:
                        pass

                    # 尝试判断权限：尝试在共享中创建文件
                    if shares:
                        for share in shares[:3]:
                            try:
                                conn.createFile(share, f"_sentinel_test_{username}", desiredAccess=0x10000000)  # GENERIC_WRITE
                                conn.deleteFile(share, f"_sentinel_test_{username}")
                                permission = "read_write"
                                break
                            except Exception:
                                continue

                    # 关闭连接
                    try:
                        conn.logoff()
                    except Exception:
                        pass

                    return (username, password, shares[:10], permission)

                except Exception as e:
                    logger.debug(f"SMBv{smb_version} 连接失败: {e}")
                    continue

            return None

        except ImportError as e:
            logger.debug(f"impacket 导入失败: {e}")
            return None
        except Exception as e:
            logger.debug(f"SMB连接异常: {e}")
            return None

    # ========== 加载凭据（增强） ==========

    def _load_smb_default_credentials(self) -> List[Tuple[str, str]]:
        """从 default_credentials.json 加载 SMB 相关凭据"""
        try:
            cred_path = os.path.join(
                os.path.dirname(__file__), "..", "..", "data", "default_credentials.json"
            )
            if not os.path.exists(cred_path):
                return []

            with open(cred_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                entries = data.get("credentials", [])

            smb_creds = []
            for entry in entries:
                protocol = entry.get("protocol", "")
                # 匹配 smb/rdp/auto 或直接标记为 windows
                if any(k in protocol.lower() for k in ["smb", "rdp", "auto", "windows"]):
                    username = entry.get("username", "")
                    password = entry.get("password", "")
                    if username:
                        smb_creds.append((username, password))

                # 同时也包含 Windows 相关的通用组合
                if "windows" in entry.get("vendor", "").lower():
                    username = entry.get("username", "")
                    password = entry.get("password", "")
                    if username:
                        smb_creds.append((username, password))

            return smb_creds[:50]  # 限制数量
        except Exception as e:
            logger.debug(f"加载 SMB 默认凭据失败: {e}")
            return []

    # 注意：此处需要保留原有的 _load_credentials 方法
    # 但由于父类方法存在，我们用上述方法覆盖它
    def _load_credentials(self, dict_file: Optional[str]) -> List[Tuple[str, str]]:
        """增强版凭据加载"""
        if dict_file:
            try:
                with open(dict_file, "r", encoding="utf-8") as f:
                    lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]
                creds = []
                for line in lines:
                    if ":" in line:
                        username, password = line.split(":", 1)
                        creds.append((username.strip(), password.strip()))
                    else:
                        creds.append((line.strip(), ""))
                return creds if creds else self.common_credentials
            except FileNotFoundError:
                return self.common_credentials

        # 从 default_credentials.json 加载
        base_creds = self._load_smb_default_credentials()
        if base_creds:
            return base_creds
        return self.common_credentials