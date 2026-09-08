"""
Sentinel-X OS 指纹识别插件（v3）
支持：TCP SYN TTL 值分析 + 端口组合综合判断
可识别：Linux/Unix、Windows、网络设备
"""

import asyncio
import random
from typing import Dict, Any, Optional, List

from core.base_plugin import BasePlugin
from utils.logger import get_logger

logger = get_logger(__name__)

# 尝试导入 scapy
try:
    from scapy.all import IP, TCP, sr1, RandShort
    HAS_SCAPY = True
except ImportError:
    HAS_SCAPY = False
    logger.warning("scapy 不可用，OS 指纹将使用端口组合猜测（无 TTL 分析）")

# 端口 → 服务类型映射
PORT_SERVICE = {
    22: "ssh", 23: "telnet", 25: "smtp", 53: "dns",
    80: "http", 110: "pop3", 135: "msrpc", 139: "netbios",
    143: "imap", 161: "snmp", 443: "https", 445: "smb",
    993: "imaps", 995: "pop3s", 1433: "mssql", 3306: "mysql",
    3389: "rdp", 5432: "postgresql", 6379: "redis",
    8080: "http-alt", 8443: "https-alt", 27017: "mongodb",
}


class OSFingerprintPlugin(BasePlugin):
    plugin_name = "os_fingerprint"
    plugin_type = "asset"
    plugin_version = "3.0.0"
    plugin_description = "操作系统指纹识别：TCP SYN TTL 分析 + 端口组合综合判断"

    # TTL 范围 → OS 猜测
    TTL_RULES = [
        {"min": 0, "max": 64, "os": "Linux/Unix", "base_confidence": 0.7},
        {"min": 65, "max": 128, "os": "Windows", "base_confidence": 0.7},
        {"min": 129, "max": 255, "os": "网络设备", "base_confidence": 0.7},
    ]

    # 端口组合 → OS 推断
    PORT_RULES = [
        {"ports": [22, 80, 443], "os": "Linux/Unix", "boost": 0.12,
         "desc": "开放 SSH/HTTP/HTTPS（典型 Linux 服务器）"},
        {"ports": [135, 139, 445], "os": "Windows", "boost": 0.20,
         "desc": "开放 NetBIOS/SMB（典型 Windows）"},
        {"ports": [135, 139, 445, 3389], "os": "Windows", "boost": 0.25,
         "desc": "开放 NetBIOS/SMB/RDP（确定 Windows）"},
        {"ports": [80, 443, 161], "os": "网络设备", "boost": 0.25,
         "desc": "开放 HTTP/HTTPS/SNMP（典型网络设备）"},
        {"ports": [22, 3306, 5432], "os": "Linux/Unix", "boost": 0.15,
         "desc": "开放 SSH/MySQL/PostgreSQL（典型 Linux 数据库服务器）"},
        {"ports": [3389], "os": "Windows", "boost": 0.10,
         "desc": "开放 RDP（典型 Windows）"},
        {"ports": [23, 22], "os": "Linux/Unix", "boost": 0.05,
         "desc": "开放 Telnet/SSH（典型 Unix/Linux）"},
    ]

    SYN_PROBE_PORTS = [80, 443, 22, 8080, 8443]

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        执行 OS 指纹识别
        options:
          - timeout: 超时（默认3秒）
          - ports: 已知开放端口列表（如果提供，跳过 TCP 扫描）
          - use_scapy: 是否使用 scapy 进行 TTL 分析（默认 True）
        """
        options = options or {}
        timeout = options.get("timeout", 3)
        known_ports = options.get("ports", [])
        use_scapy = options.get("use_scapy", HAS_SCAPY)

        host = self._parse_host(target)

        if not known_ports:
            known_ports = await self._quick_port_scan(host, timeout)

        ttl = None
        if use_scapy and HAS_SCAPY:
            ttl = await self._get_ttl_from_syn(host, timeout)

        result = self._determine_os(ttl, known_ports)
        result["target"] = target
        result["host"] = host
        result["open_ports"] = known_ports

        return result

    def _parse_host(self, target: str) -> str:
        host = target.replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in host:
            host = host.rsplit(":", 1)[0]
        if "/" in host:
            host = host.split("/")[0]
        return host

    async def _quick_port_scan(self, host: str, timeout: float) -> List[int]:
        """快速端口扫描"""
        ports = [22, 80, 443, 135, 139, 445, 3389, 3306, 5432, 8080, 8443, 161]
        open_ports = []
        sem = asyncio.Semaphore(50)

        async def check_port(port):
            async with sem:
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(host, port), timeout=timeout
                    )
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except:
                        pass
                    return port, True
                except Exception:
                    return port, False

        tasks = [asyncio.create_task(check_port(p)) for p in ports]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, tuple) and r[1]:
                open_ports.append(r[0])
        return open_ports

    async def _get_ttl_from_syn(self, host: str, timeout: float) -> Optional[int]:
        """使用 scapy 发送 TCP SYN 包，捕获响应包的 TTL 值"""
        if not HAS_SCAPY:
            return None

        try:
            for port in self.SYN_PROBE_PORTS:
                ip_layer = IP(dst=host)
                tcp_layer = TCP(
                    sport=RandShort(),
                    dport=port,
                    flags="S",
                    seq=random.randint(1000, 9999)
                )

                ans = await asyncio.to_thread(
                    sr1,
                    ip_layer / tcp_layer,
                    timeout=timeout,
                    verbose=False,
                    retry=0
                )

                if ans is not None:
                    if ans.haslayer(TCP):
                        tcp = ans.getlayer(TCP)
                        if tcp.flags & 0x12 or tcp.flags & 0x04:  # SYN-ACK 或 RST
                            logger.debug(f"TTL 获取成功: {host} -> TTL={ans.ttl}")
                            return ans.ttl

            return None

        except Exception as e:
            logger.debug(f"TTL 获取失败 {host}: {e}")
            return None

    def _determine_os(self, ttl: Optional[int], ports: List[int]) -> Dict[str, Any]:
        evidence = []
        os_scores = {"Linux/Unix": 0.0, "Windows": 0.0, "网络设备": 0.0}
        port_rule_matched = False

        # 1. TTL 分析
        if ttl is not None:
            for rule in self.TTL_RULES:
                if rule["min"] <= ttl <= rule["max"]:
                    os_scores[rule["os"]] += rule["base_confidence"]
                    evidence.append(f"TTL={ttl} ({rule['os']} 范围)")
                    break

        # 2. 端口组合分析
        port_set = set(ports)
        for rule in self.PORT_RULES:
            rule_ports = set(rule["ports"])
            match_count = len(port_set & rule_ports)
            if match_count >= len(rule_ports) * 0.5:
                port_rule_matched = True
                os_scores[rule["os"]] += rule["boost"] + 0.3  # 添加基础分 0.3
                evidence.append(rule["desc"])

        # 3. 端口信息
        if ports:
            evidence.append(f"开放端口: {', '.join(map(str, sorted(ports)))}")

        # 选择得分最高的 OS
        best_os = max(os_scores, key=os_scores.get)
        best_score = os_scores[best_os]

        # 如果没有 TTL 但端口规则匹配，且得分仍然很低，给予最低置信度
        if ttl is None and port_rule_matched and best_score < 0.4:
            best_score = 0.5

        if best_score < 0.3:
            return {
                "os_guess": "Unknown",
                "confidence": 0.0,
                "evidence": evidence or ["无法确定 OS，请检查端口是否开放"],
                "ttl": ttl,
                "open_ports": ports,
            }

        confidence = min(0.95, max(0.4, best_score))

        # TTL 与端口组合一致时提高置信度
        ttl_os = None
        if ttl is not None:
            for rule in self.TTL_RULES:
                if rule["min"] <= ttl <= rule["max"]:
                    ttl_os = rule["os"]
                    break
        if ttl_os and ttl_os == best_os:
            confidence = min(0.95, confidence + 0.05)
            evidence.append(f"TTL 与端口组合一致，均指向 {best_os}")

        return {
            "os_guess": best_os,
            "confidence": round(confidence, 2),
            "evidence": evidence,
            "ttl": ttl,
            "open_ports": ports,
        }