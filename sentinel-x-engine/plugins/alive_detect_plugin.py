"""
Sentinel-X 存活探测插件（v3）
支持：TCP Connect 探测 + ICMP Ping 探测
支持 CIDR 格式大网段扫描（192.168.1.0/24）
"""

import asyncio
import ipaddress
import platform
import socket
import re
import subprocess
from typing import List, Dict, Any, Optional, Tuple

from core.base_plugin import BasePlugin
from utils.async_utils import collect_as_completed
from utils.logger import get_logger

logger = get_logger(__name__)


class AliveDetectPlugin(BasePlugin):
    plugin_name = "alive_detect"
    plugin_type = "asset"
    plugin_version = "3.0.0"
    plugin_description = "主机存活探测：TCP Connect + ICMP Ping 双模探测，支持 CIDR 大网段扫描"

    DEFAULT_PORTS = [80, 443, 22, 3389, 8080, 8443, 21, 23, 25, 53, 110, 143, 993, 995, 3306, 5432, 6379, 27017]
    BATCH_SIZE = 50

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        执行存活探测
        options:
          - timeout: TCP 连接超时（默认3秒）
          - ports: 自定义端口列表
          - max_concurrency: TCP 并发数（默认200）
          - enable_icmp: 是否启用 ICMP 探测（默认True）
          - enable_tcp: 是否启用 TCP 探测（默认True）
          - ping_timeout: ping 超时（秒，默认2）
          - batch_size: 每批扫描IP数（默认50）
        """
        options = options or {}
        timeout = options.get("timeout", 3)
        ports = options.get("ports", self.DEFAULT_PORTS)
        max_concurrency = options.get("max_concurrency", 200)
        enable_icmp = options.get("enable_icmp", True)
        enable_tcp = options.get("enable_tcp", True)
        ping_timeout = options.get("ping_timeout", 2)
        batch_size = options.get("batch_size", self.BATCH_SIZE)

        targets = self._parse_targets(target)

        results = []
        total = len(targets)

        for i in range(0, total, batch_size):
            batch = targets[i:i + batch_size]
            logger.info(f"扫描批次 {i//batch_size + 1}/{(total + batch_size - 1)//batch_size}，{len(batch)} 个目标")
            batch_results = await self._scan_batch(
                batch, timeout, ports, max_concurrency,
                enable_icmp, enable_tcp, ping_timeout
            )
            results.extend(batch_results)

        alive_count = sum(1 for r in results if r["alive"])
        alive_hosts = [r["target"] for r in results if r["alive"]]

        return {
            "target": target,
            "alive_hosts": alive_hosts,
            "alive_count": alive_count,
            "total_targets": total,
            "results": results,
            "detail": f"存活 {alive_count}/{total} 个主机"
        }

    def _parse_targets(self, target: str) -> List[str]:
        """解析目标，支持 IP、域名、CIDR 格式"""
        target = target.strip()

        if target.startswith(("http://", "https://")):
            target = target.split("://")[1]

        # 先检测 CIDR 格式（如 192.168.1.0/24）
        if "/" in target and re.search(r"/\d{1,2}$", target):
            try:
                network = ipaddress.ip_network(target, strict=False)
                if network.prefixlen == 32:
                    return [str(network.network_address)]
                if network.prefixlen <= 8:
                    logger.warning(f"网段 {target} 过大，仅扫描前 65536 个 IP")
                    hosts = list(network.hosts())
                    return [str(h) for h in hosts[:65536]]
                return [str(h) for h in network.hosts()]
            except ValueError:
                pass

        # 处理路径和端口（非 CIDR 格式）
        if "/" in target and not target.endswith("/"):
            target = target.split("/")[0]
        if ":" in target and not target.startswith("["):
            target = target.rsplit(":", 1)[0]

        return [target]

    async def _scan_batch(self, targets, timeout, ports, max_concurrency,
                          enable_icmp, enable_tcp, ping_timeout):
        """扫描一批目标"""
        sem = asyncio.Semaphore(max_concurrency)

        async def scan_one(target: str) -> Dict[str, Any]:
            open_ports = []
            icmp_alive = False

            if enable_icmp:
                icmp_alive = await self._icmp_ping(target, ping_timeout)

            if enable_tcp:
                open_ports = await self._tcp_scan(target, ports, timeout, sem)

            alive = icmp_alive or len(open_ports) > 0

            return {
                "target": target,
                "alive": alive,
                "open_ports": sorted(open_ports),
                "icmp_alive": icmp_alive,
                "method": "tcp+icmp" if (icmp_alive and open_ports) else
                          "icmp" if icmp_alive else
                          "tcp" if open_ports else "none"
            }

        tasks = [asyncio.create_task(scan_one(t)) for t in targets]
        return await collect_as_completed(tasks)

    async def _icmp_ping(self, host: str, timeout: float) -> bool:
        """ICMP Ping 探测（使用系统 ping 命令）"""
        if not host:
            return False

        if platform.system().lower() == "windows":
            cmd = ["ping", "-n", "1", "-w", str(int(timeout * 1000)), host]
        else:
            cmd = ["ping", "-c", "1", "-W", str(int(timeout)), host]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=timeout + 1
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                return False

            if process.returncode != 0:
                return False

            output = stdout.decode("utf-8", errors="ignore").lower()

            if platform.system().lower() == "windows":
                if "回复从" in output or "reply from" in output:
                    return True
                if "ttl=" in output:
                    return True
            else:
                if "1 received" in output or "1 packets received" in output:
                    return True
                if "ttl=" in output:
                    return True

            return False

        except Exception as e:
            logger.debug(f"Ping 失败 {host}: {e}")
            return False

    async def _tcp_scan(self, host: str, ports: List[int], timeout: float,
                        sem: asyncio.Semaphore) -> List[int]:
        """TCP 端口探测"""
        open_ports = []

        async def check_port(port: int) -> Tuple[int, bool]:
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
        results = await collect_as_completed(tasks)
        return [p for p, is_open in results if is_open]