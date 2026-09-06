import asyncio
import aiohttp
from core.base_plugin import BasePlugin
from utils.async_utils import collect_as_completed
from utils.logger import get_logger

logger = get_logger(__name__)


class ServiceVersionPlugin(BasePlugin):
    plugin_name = "service_version"
    plugin_type = "asset"
    plugin_version = "1.0.0"
    plugin_description = "服务版本识别：基于Banner和端口映射识别服务版本"

    PORT_SERVICE_MAP = {
        21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP",
        53: "DNS", 80: "HTTP", 110: "POP3", 143: "IMAP",
        443: "HTTPS", 445: "SMB", 1433: "MSSQL", 3306: "MySQL",
        3389: "RDP", 5432: "PostgreSQL", 6379: "Redis",
        8080: "HTTP-Proxy", 8443: "HTTPS-Alt", 27017: "MongoDB",
        9200: "Elasticsearch", 11211: "Memcached",
    }

    async def run(self, target, options=None):
        options = options or {}
        timeout = options.get("timeout", 5)
        ports = options.get("ports", list(self.PORT_SERVICE_MAP.keys()))
        max_concurrency = options.get("max_concurrency", 50)
        return await self._scan_async(target, timeout, ports, max_concurrency)

    async def _scan_async(self, target, timeout, ports, max_concurrency):
        host = target.replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in host:
            host, _ = host.rsplit(":", 1)

        sem = asyncio.Semaphore(max_concurrency)
        services = []

        async def check(port):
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
                    service_name = self.PORT_SERVICE_MAP.get(port, "unknown")
                    version = await self._grab_banner(host, port, timeout)
                    return {"port": port, "service": service_name, "version": version}
                except Exception:
                    return None

        tasks = [asyncio.create_task(check(p)) for p in ports]
        results = await collect_as_completed(tasks)
        services = [r for r in results if r]

        return {"target": target, "services": services, "total_scanned": len(ports)}

    async def _grab_banner(self, host, port, timeout):
        # 仅对常见服务探测，根据端口发送特定探测包
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
            if port in [80, 443, 8080, 8443]:
                writer.write(b"HEAD / HTTP/1.0\r\n\r\n")
            elif port == 22:
                pass
            elif port == 3306:
                writer.write(b"\x00\x00\x00\x00\x10")
            elif port == 6379:
                writer.write(b"PING\r\n")
            elif port == 27017:
                pass
            await writer.drain()
            data = await asyncio.wait_for(reader.read(200), timeout=timeout)
            writer.close()
            try:
                await writer.wait_closed()
            except:
                pass
            return data.decode(errors='ignore')[:200]
        except Exception:
            return None