"""
Sentinel-X 异步服务识别引擎
支持并发探测所有开放端口，避免逐个探测的性能瓶颈
"""

import asyncio
import json
import os
import re
import ssl
from typing import List, Dict, Any, Optional, Tuple, Union

from utils.async_utils import cancel_and_wait
from utils.logger import get_logger
from utils.ssl_policy import build_ssl_context

logger = get_logger(__name__)

# 默认按 TLS 握手探测的端口
TLS_PORTS = {443, 465, 563, 614, 989, 990, 992, 993, 995, 8443, 8883, 9443}


class ServiceIdentifier:
    """异步服务识别引擎"""

    def __init__(self, fingerprint_file: Optional[str] = None):
        self.fingerprints = self._load_fingerprints(fingerprint_file)
        self.max_concurrency = 500

    def _load_fingerprints(self, fingerprint_file: Optional[str]) -> Dict[int, List[Dict[str, Any]]]:
        """加载服务指纹数据库，按端口组织"""
        if fingerprint_file is None:
            fingerprint_file = os.path.join(
                os.path.dirname(__file__), "..", "data", "service_fingerprints.json"
            )

        if not os.path.exists(fingerprint_file):
            logger.warning(f"指纹库不存在: {fingerprint_file}，使用内置最小指纹")
            return self._builtin_fingerprints()

        try:
            with open(fingerprint_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            result = {}
            for service in data.get("services", []):
                service_name = service.get("name", "unknown")
                ports = service.get("ports", [])
                probes = service.get("probes", [])
                for port in ports:
                    entry = {
                        "service": service_name,
                        "probes": probes
                    }
                    result.setdefault(port, []).append(entry)
            return result
        except Exception as e:
            logger.error(f"加载指纹库失败: {e}")
            return self._builtin_fingerprints()

    def _builtin_fingerprints(self) -> Dict[int, List[Dict[str, Any]]]:
        """内置最小指纹，确保无指纹库时可用"""
        return {
            80: [{"service": "HTTP", "probes": [
                {"payload": b"GET / HTTP/1.0\r\n\r\n", "match": r"HTTP/", "extract": r"Server:\s*(.+?)\r\n"}
            ]}],
            443: [{"service": "HTTPS", "probes": [
                {"payload": b"", "match": r"", "extract": None}
            ]}],
            22: [{"service": "SSH", "probes": [
                {"payload": b"", "match": r"SSH-", "extract": r"SSH-\d+\.\d+-(.+?)\r?\n"}
            ]}],
            3306: [{"service": "MySQL", "probes": [
                {"payload": b"", "match": r"mysql", "extract": r"(\d+\.\d+\.\d+)"}
            ]}],
            6379: [{"service": "Redis", "probes": [
                {"payload": b"PING\r\n", "match": r"\+PONG", "extract": None}
            ]}],
        }

    async def identify_services(
        self,
        target: str,
        open_ports: List[int],
        timeout: float = 2.0,
        max_concurrency: int = 500,
        semaphore: Optional[asyncio.Semaphore] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        并发识别所有开放端口的服务
        返回 {port: {service, version, banner}}

        :param semaphore: 可选的全局共享信号量；多目标并发扫描时传入，
            使识别阶段的连接创建与其他扫描阶段共享同一并发上限。
        """
        self.max_concurrency = max_concurrency
        sem = semaphore or asyncio.Semaphore(max_concurrency)

        async def identify_one(port: int) -> Tuple[int, Dict[str, Any]]:
            async with sem:
                result = await self._identify_single_port(target, port, timeout)
                return port, result

        tasks = [asyncio.create_task(identify_one(port)) for port in open_ports]
        results = {}
        try:
            for task in asyncio.as_completed(tasks):
                port, info = await task
                if info:
                    results[port] = info
        except BaseException:
            await cancel_and_wait(tasks)
            raise

        return results

    async def _identify_single_port(self, target, port, timeout):
        """
        单端口服务识别：
        1. 命中指纹库 -> 按探测序列逐个发包，达到该指纹 required 阈值即认定；
        2. 未命中或全部指纹未达阈值 -> 回退读取 banner 并猜测服务名。
        TLS 端口（443/8443 等）使用 SSL 包装连接，否则明文探测对 TLS 服务完全失效。
        """
        candidates = self.fingerprints.get(port, [])
        use_tls = port in TLS_PORTS

        if candidates:
            for candidate in candidates:
                service_name = candidate.get("service", "unknown")
                probes = candidate.get("probes", [])
                if not probes:
                    continue
                # 默认任一探测命中即认定（避免"要求一半探测匹配"导致漏识别），
                # 指纹库可通过 required 字段自定义阈值
                required_count = candidate.get("required", 1)
                matched_count = 0
                collected_banner = None
                version = None

                for probe in probes:
                    banner = await self._send_probe(target, port, probe.get("payload", b""), timeout, use_tls)
                    if banner is None:
                        continue
                    match_pattern = probe.get("match", "")
                    if match_pattern:
                        try:
                            if not re.search(match_pattern, banner, re.IGNORECASE):
                                continue
                        except re.error as e:
                            # 指纹库中的非法正则跳过该探测，避免中断服务识别
                            logger.warning(f"非法服务指纹正则，跳过探测: {match_pattern!r} - {e}")
                            continue
                    matched_count += 1
                    if collected_banner is None:
                        collected_banner = banner
                    if version is None:
                        version = self._extract_version(banner, probe.get("extract"))
                    if matched_count >= required_count:
                        break

                if matched_count >= required_count:
                    confidence = min(1.0, 0.5 + 0.1 * matched_count + (0.2 if version else 0))
                    return {"service": service_name, "version": version,
                            "banner": collected_banner or "", "confidence": confidence}

        # 未命中指纹：TLS 端口直接标注 HTTPS；其余回退读 banner 猜测
        if use_tls:
            if await self._tls_alive(target, port, timeout):
                return {"service": "HTTPS", "version": None, "banner": "", "confidence": 0.5}
            return None
        banner = await self._grab_banner(target, port, timeout)
        if banner:
            return {"service": self._guess_from_banner(banner), "version": None, "banner": banner, "confidence": 0.4}
        return None

    async def _tls_alive(self, target: str, port: int, timeout: float) -> bool:
        """仅验证 TLS 端口能否完成握手"""
        try:
            reader, writer = await asyncio.wait_for(
                self._open_connection(target, port, timeout, use_tls=True), timeout=timeout
            )
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return True
        except Exception:
            return False

    @staticmethod
    def _open_connection(target: str, port: int, timeout: float, use_tls: bool = False):
        """建立（可选 TLS 包装的）连接；TLS 上下文经统一 SSL 策略构建（默认校验证书，
        ALLOW_INSECURE_SSL=true 时降级并告警，见 utils/ssl_policy.py）"""
        if use_tls:
            ctx = build_ssl_context()
            return asyncio.open_connection(target, port, ssl=ctx)
        return asyncio.open_connection(target, port)

    async def _send_probe(
        self,
        target: str,
        port: int,
        payload: Union[str, bytes],
        timeout: float,
        use_tls: bool = False,
    ) -> Optional[str]:
        """
        发送探测包并读取响应。
        返回 None 表示连接/探测失败；连接成功但无响应返回空字符串。
        """
        if isinstance(payload, str):
            payload = payload.encode('utf-8')

        try:
            reader, writer = await asyncio.wait_for(
                self._open_connection(target, port, timeout, use_tls), timeout=timeout
            )
            if payload:
                writer.write(payload)
                await writer.drain()

            try:
                data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
            except asyncio.TimeoutError:
                data = b""

            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

            if data:
                return data.decode(errors='ignore').strip()
            return ""
        except Exception:
            return None

    async def _grab_banner(self, target: str, port: int, timeout: float) -> Optional[str]:
        """尝试读取服务 banner（某些服务连接后主动发送）"""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(target, port), timeout=timeout
            )
            await asyncio.sleep(0.3)
            try:
                data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                if data:
                    return data.decode(errors='ignore').strip()
            except asyncio.TimeoutError:
                pass

            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return None
        except Exception:
            return None

    def _extract_version(self, banner: str, extract_pattern: Optional[str]) -> Optional[str]:
        if not extract_pattern or not banner:
            return None
        try:
            m = re.search(extract_pattern, banner, re.IGNORECASE)
            if m:
                if m.groups():
                    return m.group(1).strip()
                return m.group(0).strip()
        except re.error as e:
            logger.warning(f"非法版本提取正则，忽略: {extract_pattern!r} - {e}")
        return None

    def _guess_from_banner(self, banner: str) -> str:
        """根据 banner 内容猜测服务名"""
        if not banner:
            return "unknown"
        banner_lower = banner.lower()
        if "ssh" in banner_lower:
            return "SSH"
        if "http" in banner_lower:
            return "HTTP"
        if "ftp" in banner_lower:
            return "FTP"
        if "smtp" in banner_lower:
            return "SMTP"
        if "mysql" in banner_lower:
            return "MySQL"
        if "postgresql" in banner_lower:
            return "PostgreSQL"
        if "redis" in banner_lower:
            return "Redis"
        if "mongodb" in banner_lower:
            return "MongoDB"
        if "memcached" in banner_lower:
            return "Memcached"
        return "unknown"