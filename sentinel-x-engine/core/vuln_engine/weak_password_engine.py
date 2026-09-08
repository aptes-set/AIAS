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

try:
    from impacket.smbconnection import SMBConnection
    from impacket.smb3 import SMB3
    from impacket.ntlm import compute_lm_hash, compute_nthash
    HAS_IMPACKET = True
except ImportError:
    HAS_IMPACKET = False

import asyncio
import json
import os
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
                result = await self._check_smb(host, port, options, timeout)
            else:
                continue

            if result:
                findings.append(result)

        if not findings:
            return self.build_result(target, None, 0, detail="未发现弱口令")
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

    # ========== 已有协议保持不变 ==========
    # ... (此处保留原有的 _check_redis, _check_mongodb, _check_ftp,
    # _check_ssh, _check_mysql, _check_postgresql, _check_telnet 方法，
    # 与您导出的代码完全一致，为节省篇幅此处不重复粘贴) ...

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

    def _load_credentials(self, dict_file: Optional[str]) -> List[Tuple[str, str]]:
        """
        加载凭据，支持从 default_credentials.json 加载 SMB 相关凭据
        """
        credentials = super()._load_credentials(dict_file)

        # 如果提供了自定义文件，直接返回
        if dict_file:
            return credentials

        # 否则从 default_credentials.json 加载 SMB 相关凭据
        smb_creds = self._load_smb_default_credentials()
        if smb_creds:
            credentials = list(set(credentials + smb_creds))

        # 确保至少有基本凭据
        if not credentials:
            credentials = [
                ("administrator", ""),
                ("administrator", "123456"),
                ("admin", "admin"),
                ("guest", "guest"),
                ("administrator", "password"),
                ("administrator", "P@ssw0rd"),
            ]

        return credentials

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