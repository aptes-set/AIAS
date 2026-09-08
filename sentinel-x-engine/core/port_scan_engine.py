"""
Sentinel-X 端口扫描引擎
TCP Connect 扫描使用纯异步实现（asyncio.open_connection + 信号量限流），
SYN 半开扫描（Linux root）与 UDP 扫描依赖多进程/scapy 的阻塞编排，
统一通过 asyncio.to_thread 包装，确保不阻塞事件循环。
支持 IPv4 和 IPv6
"""

import asyncio
import ipaddress
import multiprocessing
import os
import platform
import sys
from typing import List, Dict, Any, Optional

from core.service_identifier import ServiceIdentifier
from utils.async_utils import collect_as_completed, run_blocking_with_cleanup
from utils.logger import get_logger

logger = get_logger(__name__)

try:
    from scapy.all import IP, IPv6, TCP, sr1, RandShort
    SCAPY_AVAILABLE = True
except ImportError:
    SCAPY_AVAILABLE = False

# Windows 下 SelectorEventLoop 底层 select() 限制同时监听的 fd 数量（通常 512），
# 需为 MQ/Redis/日志等预留空间，扫描并发（≈同时打开的 socket 数）必须控制在 400 以下
WINDOWS_FD_SAFE_CONCURRENCY = 200


class PortScanEngine:
    """异步端口扫描引擎"""

    def __init__(
        self,
        timeout: float = 1.0,
        max_concurrency: int = 200,
        process_count: Optional[int] = None,
        use_syn: bool = True,
    ):
        self.timeout = timeout
        if sys.platform == "win32":
            # 即使调用方显式传入更大的值，也要钳制到安全上限，
            # 避免 select() 抛出 "too many file descriptors in select()"
            max_concurrency = min(max_concurrency, WINDOWS_FD_SAFE_CONCURRENCY)
        self.max_concurrency = max(1, max_concurrency)
        self.process_count = process_count or max(1, multiprocessing.cpu_count())
        self.use_syn = use_syn and SCAPY_AVAILABLE and self._can_use_syn()
        # 当前运行中的多进程扫描子进程，供取消时终止
        self._scan_processes: List[multiprocessing.Process] = []

    def _can_use_syn(self) -> bool:
        """判断是否可以使用 SYN 扫描（需要 Linux root 或管理员权限）"""
        if platform.system().lower() != "linux":
            return False
        try:
            return os.geteuid() == 0
        except AttributeError:
            return False

    async def scan_ports(
        self,
        target: str,
        ports: List[int],
        identify_services: bool = True,
        semaphore: Optional[asyncio.Semaphore] = None,
    ) -> List[Dict[str, Any]]:
        """
        扫描目标主机的端口列表
        返回开放端口及服务信息

        :param semaphore: 可选的全局共享信号量。多目标并发扫描时应传入同一信号量，
            保证所有目标同时打开的 socket 总数受统一限制（Windows 下避免 fd 超限）；
            不传时使用内部 self.max_concurrency 信号量。
        """
        # 解析目标地址
        target_ip = await self._resolve_target(target)

        if self.use_syn:
            # SYN 扫描依赖 scapy/多进程（阻塞），放到线程池执行；取消时终止子进程
            port_chunks = self._chunk_ports(ports, self.process_count)
            open_ports = await run_blocking_with_cleanup(
                self._syn_scan_multiprocess_sync, target_ip, port_chunks,
                on_cancel=self._terminate_scan_processes,
            )
        else:
            # TCP Connect 扫描为纯异步实现
            open_ports = await self._tcp_scan_async(target_ip, ports, semaphore)

        # 排序
        open_ports.sort()

        # 服务识别
        if identify_services and open_ports:
            service_identifier = ServiceIdentifier()
            service_results = await service_identifier.identify_services(
                target_ip, open_ports, self.timeout, min(500, self.max_concurrency),
                semaphore=semaphore,
            )
            results = []
            for port in open_ports:
                info = service_results.get(port, {})
                results.append({
                    "port": port,
                    "service": info.get("service", "unknown"),
                    "version": info.get("version"),
                    "banner": info.get("banner"),
                })
            return results

        return [{"port": p, "service": "unknown", "version": None, "banner": None} for p in open_ports]

    async def scan_udp_ports(
        self,
        target: str,
        ports: List[int],
        identify_services: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        UDP 端口扫描（多进程 + scapy，在线程池中编排，不阻塞事件循环）
        注意：UDP 服务识别不可靠，默认返回未知服务
        """
        if not SCAPY_AVAILABLE:
            logger.warning("scapy 不可用，无法进行 UDP 扫描")
            return []

        port_chunks = self._chunk_ports(ports, self.process_count)
        open_ports = await run_blocking_with_cleanup(
            self._udp_scan_multiprocess_sync, target, port_chunks,
            on_cancel=self._terminate_scan_processes,
        )
        open_ports.sort()

        return [{"port": p, "service": "unknown", "version": None, "banner": None} for p in open_ports]

    async def _resolve_target(self, target: str) -> str:
        """解析目标地址（域名转 IP，返回 IP 字符串）"""
        try:
            # 如果已经是 IP，直接返回
            ipaddress.ip_address(target)
            return target
        except ValueError:
            pass

        # 域名解析
        try:
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(target, None)
            if infos:
                return infos[0][4][0]
        except Exception:
            pass

        return target

    def _chunk_ports(self, ports: List[int], chunk_count: int) -> List[List[int]]:
        """将端口列表均匀分片"""
        if chunk_count <= 1 or len(ports) <= chunk_count:
            return [ports]

        chunk_size = max(1, len(ports) // chunk_count)
        chunks = []
        for i in range(0, len(ports), chunk_size):
            chunks.append(ports[i:i + chunk_size])
        return chunks[:chunk_count]

    async def _tcp_scan_async(
        self, target: str, ports: List[int], semaphore: Optional[asyncio.Semaphore] = None
    ) -> List[int]:
        """纯异步 TCP Connect 扫描，信号量控制并发

        连接创建（open_connection）位于信号量上下文内，因此信号量同时限制了
        任务数与实际同时打开的 socket 数；多目标扫描时传入共享信号量可统一限流。
        """
        sem = semaphore or asyncio.Semaphore(self.max_concurrency)

        async def check_port(port: int) -> Optional[int]:
            async with sem:
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(target, port), timeout=self.timeout
                    )
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
                    return port
                except Exception:
                    return None

        # collect_as_completed 在取消/异常时会取消并等待所有未完成任务后再传播
        tasks = [asyncio.create_task(check_port(p)) for p in ports]
        results = await collect_as_completed(tasks)
        return [r for r in results if r is not None]

    # ---- 以下为阻塞的多进程编排，只允许在 asyncio.to_thread 中调用 ----

    def _collect_multiprocess_results(self, queue, processes, per_get_timeout: float) -> List[int]:
        """阻塞收集多进程扫描结果（在线程池中执行）"""
        self._scan_processes = list(processes)
        try:
            open_ports = []
            for _ in processes:
                try:
                    result = queue.get(timeout=per_get_timeout)
                    open_ports.extend(result)
                except Exception:
                    pass
        finally:
            self._terminate_scan_processes()
        return open_ports

    def _terminate_scan_processes(self) -> None:
        """终止并等待所有扫描子进程（供取消回调与正常收尾使用）"""
        for p in self._scan_processes:
            if p.is_alive():
                p.terminate()
        for p in self._scan_processes:
            p.join(timeout=5)
        self._scan_processes = []

    def _syn_scan_multiprocess_sync(self, target: str, port_chunks: List[List[int]]) -> List[int]:
        """多进程 SYN 扫描（阻塞，需在线程池中执行）"""
        queue = multiprocessing.Queue()
        processes = []

        for chunk in port_chunks:
            p = multiprocessing.Process(
                target=_syn_scan_worker,
                args=(target, chunk, self.timeout, self.max_concurrency, queue)
            )
            p.start()
            processes.append(p)

        return self._collect_multiprocess_results(
            queue, processes, self.timeout * len(port_chunks) + 10
        )

    def _udp_scan_multiprocess_sync(self, target: str, port_chunks: List[List[int]]) -> List[int]:
        """多进程 UDP 扫描（阻塞，需在线程池中执行）"""
        queue = multiprocessing.Queue()
        processes = []

        for chunk in port_chunks:
            p = multiprocessing.Process(
                target=_udp_scan_worker,
                args=(target, chunk, self.timeout, self.max_concurrency, queue)
            )
            p.start()
            processes.append(p)

        return self._collect_multiprocess_results(
            queue, processes, self.timeout * len(port_chunks) + 10
        )

    async def discover_hosts(self, network: str) -> List[str]:
        """使用 TCP 探测发现存活主机"""
        try:
            net = ipaddress.ip_network(network, strict=False)
        except ValueError:
            return [network]

        sem = asyncio.Semaphore(min(500, self.max_concurrency))

        async def check_host(ip):
            async with sem:
                if await self._is_host_alive(str(ip)):
                    return str(ip)
                return None

        tasks = [asyncio.create_task(check_host(ip)) for ip in net.hosts()]
        results = await collect_as_completed(tasks)
        return [h for h in results if h]

    async def _is_host_alive(self, ip: str) -> bool:
        """TCP 80/443 探测主机存活（比ICMP更可靠）"""
        for port in [80, 443, 22, 3389]:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(ip, port), timeout=1.0
                )
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                return True
            except Exception:
                continue
        return False


def _udp_scan_worker(target: str, ports: List[int], timeout: float, max_concurrency: int, queue):
    """UDP 扫描工作进程（使用 scapy 发送 UDP，监听 ICMP 不可达）"""
    try:
        import asyncio as asyncio_mod
        from scapy.all import IP, UDP, ICMP, sr1

        async def scan_chunk():
            open_ports = []
            sem = asyncio_mod.Semaphore(max_concurrency)

            async def check_port(port):
                async with sem:
                    try:
                        pkt = IP(dst=target) / UDP(dport=port) / b"\x00"
                        resp = await asyncio_mod.to_thread(sr1, pkt, timeout=timeout, verbose=0)
                        if resp is None:
                            return port  # 无响应视为开放或过滤
                        elif resp.haslayer(ICMP):
                            icmp_type = resp.getlayer(ICMP).type
                            icmp_code = resp.getlayer(ICMP).code
                            if icmp_type == 3 and icmp_code == 3:
                                return None  # 端口不可达，关闭
                            else:
                                return port  # 其他 ICMP 错误视为开放
                        else:
                            return port
                    except Exception:
                        return None

            tasks = [asyncio_mod.create_task(check_port(p)) for p in ports]
            for task in asyncio_mod.as_completed(tasks):
                port = await task
                if port:
                    open_ports.append(port)
            return open_ports

        open_ports = asyncio_mod.run(scan_chunk())
        queue.put(open_ports)
    except Exception:
        queue.put([])


def _syn_scan_worker(target: str, ports: List[int], timeout: float, max_concurrency: int, queue):
    """SYN 扫描工作进程"""
    try:
        import asyncio as asyncio_mod
        from scapy.all import IP, IPv6, TCP, sr1, RandShort

        async def scan_chunk():
            open_ports = []
            sem = asyncio_mod.Semaphore(max_concurrency)

            async def check_port(port):
                async with sem:
                    try:
                        src_port = int(RandShort())
                        # 判断 IPv4 还是 IPv6
                        if ':' in target:
                            pkt = IPv6(dst=target) / TCP(sport=src_port, dport=port, flags="S")
                        else:
                            pkt = IP(dst=target) / TCP(sport=src_port, dport=port, flags="S")
                        resp = await asyncio_mod.to_thread(sr1, pkt, timeout=timeout, verbose=0)
                        if resp and resp.haslayer(TCP):
                            flags = resp.getlayer(TCP).flags
                            if flags & 0x12:
                                return port
                    except Exception:
                        pass
                    return None

            tasks = [asyncio_mod.create_task(check_port(p)) for p in ports]
            for task in asyncio_mod.as_completed(tasks):
                port = await task
                if port:
                    open_ports.append(port)
            return open_ports

        open_ports = asyncio_mod.run(scan_chunk())
        queue.put(open_ports)
    except Exception:
        queue.put([])
