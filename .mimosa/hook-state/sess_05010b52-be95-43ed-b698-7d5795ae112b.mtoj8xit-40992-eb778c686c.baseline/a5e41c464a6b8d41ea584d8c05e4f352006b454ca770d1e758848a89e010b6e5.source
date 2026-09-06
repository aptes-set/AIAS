import asyncio
import ipaddress
import socket
from typing import Dict, Any, Optional, List

from core.base_plugin import BasePlugin
from core.port_scan_engine import PortScanEngine
from utils.logger import get_logger

logger = get_logger(__name__)


PRESET_PORTS = {
    "common": [21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 443, 445, 993, 995, 1433, 3306, 3389, 5432, 6379, 8080, 8443, 9090, 9200, 27017],
    "web": [80, 443, 8080, 8443, 8000, 8888, 3000, 4000, 5000, 7001, 8001, 8081, 9090],
    "db": [3306, 5432, 6379, 27017, 1433, 1521, 5000, 9200, 11211],
    "all": list(range(1, 65536)),
}


class PortScanPlugin(BasePlugin):
    plugin_name = "port_scan"
    plugin_type = "port"
    plugin_version = "3.1.0"
    plugin_description = "高性能端口扫描：TCP/SYN/UDP + CIDR主机发现 + 深度服务识别"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        timeout = options.get("timeout", 1.0)
        max_concurrency = options.get("max_concurrency", 2000)
        ports_input = options.get("ports", "common")
        detect_host = options.get("detect_host", True)
        process_count = options.get("process_count", None)
        scan_protocol = options.get("scan_protocol", "tcp")  # tcp/udp
        identify_services = options.get("identify_services", True)

        ports = self._parse_ports(ports_input)
        engine = PortScanEngine(
            timeout=timeout,
            max_concurrency=max_concurrency,
            process_count=process_count,
            use_syn=True,
        )

        # 判断目标是否为 IP 段/CIDR
        targets = []
        if self._is_cidr(target):
            logger.info(f"检测到 CIDR 目标: {target}，开始主机发现")
            hosts = await engine.discover_hosts(target)
            logger.info(f"发现存活主机 {len(hosts)} 个")
            targets = hosts
        else:
            targets = [target]

        all_results = []
        for t in targets:
            if scan_protocol.lower() == "udp":
                open_ports = await engine.scan_udp_ports(t, ports, identify_services=False)
            else:
                open_ports = await engine.scan_ports(t, ports, identify_services=identify_services)

            hostname = None
            os_guess = None
            if detect_host and len(targets) == 1:
                # gethostbyaddr 为阻塞调用，放到线程池执行
                hostname = await asyncio.to_thread(self._get_hostname, t)
                os_guess = self._guess_os(open_ports)

            all_results.append({
                "target": t,
                "open_ports": open_ports,
                "total_scanned": len(ports),
                "hostname": hostname,
                "os_guess": os_guess,
            })

        # 单目标时返回平铺结构，多目标时返回列表
        if len(targets) == 1:
            return all_results[0]
        else:
            return {
                "target": target,
                "is_cidr": True,
                "discovered_hosts": len(targets),
                "targets": all_results
            }

    def _is_cidr(self, target: str) -> bool:
        try:
            ipaddress.ip_network(target, strict=False)
            return '/' in target
        except ValueError:
            return False

    def _parse_ports(self, ports_input) -> list:
        if isinstance(ports_input, str):
            if ports_input in PRESET_PORTS:
                return PRESET_PORTS[ports_input]
            ports = []
            for part in ports_input.split(","):
                part = part.strip()
                if "-" in part:
                    start, end = part.split("-")
                    ports.extend(range(int(start), int(end) + 1))
                elif part.isdigit():
                    ports.append(int(part))
            return sorted(set(ports))
        elif isinstance(ports_input, (list, tuple)):
            return sorted(set(int(p) for p in ports_input))
        return PRESET_PORTS["common"]

    def _get_hostname(self, ip: str) -> Optional[str]:
        try:
            return socket.gethostbyaddr(ip)[0]
        except Exception:
            return None

    def _guess_os(self, open_ports: list) -> str:
        ports = {item["port"] for item in open_ports}
        if 3389 in ports and (135 in ports or 139 in ports or 445 in ports):
            return "Windows"
        if 445 in ports and 139 in ports:
            return "Windows"
        if 22 in ports and (80 in ports or 443 in ports):
            return "Linux/Unix"
        if 22 in ports:
            return "Linux/Unix"
        if 80 in ports or 443 in ports:
            return "Network Device/Web Server"
        return "Unknown"