import asyncio
import hashlib
from core.injection_point import InjectionPoint
import json
import socket
import time
from typing import Dict, Any, Optional, List

import aiohttp
import redis.asyncio as aioredis

from config import Config
from core.subdomain.engine import SubdomainScanEngine
from core.port_scan_engine import PortScanEngine
from core.fingerprint_engine import FingerprintEngine
from core.param_discovery import ParamDiscovery
from core.vuln_engine.sql_injection_engine import SQLInjectionEngine
from core.vuln_engine.xss_engine import XSSEngine
from core.vuln_engine.unauthorized_engine import UnauthorizedEngine
from core.vuln_engine.command_engine import CommandExecutionEngine
from core.vuln_engine.file_include_engine import FileInclusionEngine
from core.vuln_engine.path_traversal_engine import PathTraversalEngine
from core.vuln_engine.ssrf_engine import SSRFEngine
from core.vuln_engine.info_leak_engine import InfoLeakEngine
from core.cms_vuln_engine import CmsVulnTemplateEngine
from utils.async_utils import cancel_and_wait, gather_clean
from utils.logger import get_logger

logger = get_logger(__name__)


class AutoScanEngine:
    def __init__(self, config: Config, max_concurrency: int = 20):
        self.config = config
        self.max_concurrency = max_concurrency
        self.redis_client = self._init_redis()
        self.checkpoint_ttl = 86400
        # 最近一次被取消/异常中断时的部分结果，供 get_partial_result 降级使用
        self._last_partial_result: Optional[Dict[str, Any]] = None

        self.subdomain_engine = SubdomainScanEngine(max_concurrency=max_concurrency)
        self.port_engine = PortScanEngine(timeout=2.0, max_concurrency=200)
        self.fingerprint_engine = FingerprintEngine()
        self.param_discovery = ParamDiscovery()
        self.cms_vuln_engine = CmsVulnTemplateEngine()

        # 全局端口扫描信号量：所有目标共享，统一限制同一时刻打开的 socket 总数。
        # 事件循环原语须在运行中的事件循环内首次使用，故延迟到 scan() 中创建
        self.port_scan_semaphore: Optional[asyncio.Semaphore] = None

        self.vuln_engines = {
            "sql_injection": SQLInjectionEngine(),
            "xss": XSSEngine(),
            "unauthorized_access": UnauthorizedEngine(),
            "command_execution": CommandExecutionEngine(),
            "file_inclusion": FileInclusionEngine(),
            "path_traversal": PathTraversalEngine(),
            "ssrf": SSRFEngine(),
            "info_leak": InfoLeakEngine(),
        }

        self.ports_to_scan = [
            21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 443, 445,
            993, 995, 1433, 1521, 3306, 3389, 5432, 5900, 6379,
            7001, 7002, 8000, 8008, 8080, 8081, 8443, 8888, 9000,
            9090, 9200, 9300, 10000, 11211, 27017, 28017
        ]

    def _init_redis(self) -> Optional[aioredis.Redis]:
        # 异步客户端延迟建连，首次操作时才会真正连接 Redis
        try:
            return aioredis.Redis(
                host=self.config.redis_host,
                port=self.config.redis_port,
                db=self.config.redis_db,
                password=self.config.redis_password or None,
                decode_responses=True
            )
        except Exception as e:
            logger.warning(f"Redis 客户端初始化失败，断点续扫不可用: {e}")
            return None

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        # 支持自定义端口范围：从 options.ports 读取并覆盖默认端口列表
        custom_ports = options.get("ports")
        if custom_ports:
            if isinstance(custom_ports, list):
                # 后端已解析为数组，过滤非法端口
                self.ports_to_scan = [int(p) for p in custom_ports if 1 <= int(p) <= 65535]
            elif isinstance(custom_ports, str) and custom_ports.strip().lower() not in ("common", "web", "db", "all"):
                parsed = []
                for part in custom_ports.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    try:
                        if "-" in part:
                            start, end = part.split("-", 1)
                            s, e = int(start.strip()), int(end.strip())
                            if s > e or e - s > 1000:
                                continue
                            parsed.extend(range(s, e + 1))
                        else:
                            port = int(part)
                            if 1 <= port <= 65535:
                                parsed.append(port)
                    except (ValueError, TypeError):
                        continue
                if parsed:
                    self.ports_to_scan = parsed
            # "common"/"web"/"db"/"all" 或空字符串：保持引擎内置默认端口列表不变
        task_id = options.get("_task_id")
        checkpoint_cb = options.get("_checkpoint_callback")
        # 调度器传入的停止信号：超时后置位，引擎停止启动新任务但不中断已启动任务
        stop_event = options.get("_stop_event")
        # 实时进度回调：阶段完成后向调度器上报进度与增量结果，由后端实时入库
        progress_cb = options.get("_progress_callback")

        async def _emit(stage: str, progress: int, payload: Any = None):
            if not progress_cb:
                return
            try:
                await progress_cb(stage, progress, payload)
            except asyncio.CancelledError:
                # 任务被取消时上报协程也会立刻被取消，静默跳过，不掩盖外层取消
                pass
            except Exception as e:
                logger.warning(f"进度上报失败 stage={stage}: {e}")

        # 取消信号：当收到取消请求时设置，停止启动新任务，但等待已启动任务完成
        cancel_event = asyncio.Event()

        # 全局端口扫描信号量须在事件循环内创建（首次调用 scan 时初始化一次）
        if self.port_scan_semaphore is None:
            self.port_scan_semaphore = asyncio.Semaphore(200)

        # 已启动的主机扫描子任务（在 try 外初始化，保证取消清理时可访问）
        tasks: List[asyncio.Task] = []

        # 将取消事件传递给当前任务（可由调度器通过 task.cancel 触发）
        current_task = asyncio.current_task()
        if current_task:
            current_task.add_done_callback(lambda _: cancel_event.set())

        target_host = self._normalize_target(target)
        is_ip = self._is_ip(target_host)

        results = {
            "target": target,
            "target_host": target_host,
            "is_ip": is_ip,
            "start_time": time.time(),
            "subdomains": [],
            "assets": [],
            "evidence_graph": [],
            "completed": True,   # 默认为完整完成
        }

        try:
            await _emit("started", 2)

            # 阶段1：子域名枚举
            if not is_ip:
                if not await self._is_stage_completed(task_id, target_host, "subdomains"):
                    subdomains = await self._run_subdomain_enumeration(target_host)
                    results["subdomains"] = subdomains
                    await self._mark_stage_completed(task_id, target_host, "subdomains", subdomains, checkpoint_cb)
                else:
                    results["subdomains"] = await self._get_stage_result(task_id, target_host, "subdomains")
            else:
                results["subdomains"] = []

            # 子域名阶段完成，实时推送已发现的子域名
            await _emit("subdomains", 25, {"subdomains": results["subdomains"]})

            # 汇总目标
            targets_to_scan = [target_host]
            for sub in results["subdomains"]:
                domain = sub.get("domain") if isinstance(sub, dict) else sub
                if domain and domain not in targets_to_scan:
                    targets_to_scan.append(domain)

            # 阶段2：并发处理每个目标（可中断启动，但已启动的继续）
            sem = asyncio.Semaphore(self.max_concurrency)
            total_hosts = max(1, len(targets_to_scan))
            completed_hosts = 0

            async def _host_task(host):
                """单主机扫描：完成（或失败）后实时上报进度与该主机的增量结果"""
                nonlocal completed_hosts
                try:
                    asset_info = await self._process_single_host_wrapper(
                        host, task_id, checkpoint_cb, sem, self.port_scan_semaphore
                    )
                finally:
                    completed_hosts += 1
                await _emit("host", 25 + int(70 * completed_hosts / total_hosts), {"asset": asset_info})
                return asset_info

            for host in targets_to_scan:
                if cancel_event.is_set() or (stop_event and stop_event.is_set()):
                    # 取消/停止信号已设置，不再启动新任务
                    logger.warning("收到停止信号，停止启动新的主机扫描任务")
                    results["completed"] = False
                    break
                task = asyncio.create_task(_host_task(host))
                tasks.append(task)

            # 等待所有已启动的任务完成；被取消时先取消并等待这些子任务
            if tasks:
                asset_infos = await gather_clean(*tasks, return_exceptions=True)
                # 处理异常
                processed_assets = []
                for host, asset_info in zip(targets_to_scan[:len(tasks)], asset_infos):
                    if isinstance(asset_info, Exception):
                        logger.error(f"目标 {host} 子任务异常: {asset_info}")
                        processed_assets.append({"target": host, "error": str(asset_info)})
                    else:
                        processed_assets.append(asset_info)
                results["assets"] = processed_assets

                # 收集证据到图谱
                for asset in processed_assets:
                    for port_info in asset.get("open_ports", []):
                        results["evidence_graph"].append({
                            "type": "port",
                            "target": asset["target"],
                            "data": port_info,
                        })
                    fp = asset.get("fingerprint")
                    if fp:
                        results["evidence_graph"].append({
                            "type": "fingerprint",
                            "target": asset["target"],
                            "data": fp,
                        })
                    for vuln in asset.get("vulns", []):
                        results["evidence_graph"].append({
                            "type": "vuln",
                            "target": asset["target"],
                            "data": vuln,
                        })
            else:
                results["assets"] = []

        except asyncio.CancelledError:
            # 外部强制取消（如调度器直接 cancel）：先取消并等待所有已启动的
            # 主机子任务结束（包括其内部的端口扫描子任务），再重新抛出取消信号，
            # 避免遗留 pending 任务导致 "Task was destroyed" / "Event loop is closed"
            logger.warning("扫描任务被强制取消，清理未完成的子任务")
            results["completed"] = False
            self._last_partial_result = results
            await cancel_and_wait(tasks)
            raise
        except Exception as e:
            logger.error(f"扫描过程中发生异常: {e}")
            results["completed"] = False
            results["error"] = str(e)
            self._last_partial_result = results
        finally:
            # 清理可能存在的资源（无 session 需要关闭，此引擎未持有长期资源）
            pass

        results["end_time"] = time.time()
        results["elapsed_seconds"] = round(results["end_time"] - results["start_time"], 2)
        results["detail"] = f"自动扫描完成，共检查 {len(results['assets'])} 个目标"
        if not results["completed"]:
            results["detail"] += "（部分目标未开始扫描，已扫描部分的结果完整有效）"

        return results

    def get_partial_result(self) -> Optional[Dict[str, Any]]:
        """返回最近一次被取消/异常中断时已收集的部分结果；正常结束时为 None"""
        return self._last_partial_result

    async def cleanup_checkpoints(self, task_id: Optional[str]) -> int:
        """
        任务完整成功结束后清理其全部检查点，避免旧检查点被同目标的
        新任务错误复用（检查点与任务生命周期绑定）。
        停止/部分完成的任务保留检查点，供断点续扫恢复使用。
        """
        if not self.redis_client or not task_id:
            return 0
        pattern = f"checkpoint:{task_id}:*"
        deleted = 0
        try:
            cursor = 0
            while True:
                cursor, keys = await self.redis_client.scan(cursor=cursor, match=pattern, count=200)
                if keys:
                    deleted += await self.redis_client.delete(*keys)
                if cursor == 0:
                    break
        except Exception as e:
            logger.warning(f"清理任务检查点失败 task={task_id}: {e}")
        return deleted

    async def _process_single_host_wrapper(self, host, task_id, checkpoint_cb, sem, port_scan_semaphore):
        async with sem:
            return await self._process_single_host(host, task_id, checkpoint_cb, port_scan_semaphore)

    async def _process_single_host(
        self, host: str, task_id: str, checkpoint_cb, port_scan_semaphore: asyncio.Semaphore
    ) -> Dict[str, Any]:
        asset_info = {"target": host, "open_ports": [], "fingerprint": None, "vulns": []}

        # 端口扫描（分片内细粒度检查点：端口列表按块扫描，每块独立持久化，
        # 中途崩溃恢复时只重扫未完成块，不再重扫整个端口阶段）
        if not await self._is_stage_completed(task_id, host, "port_scan"):
            open_ports = await self._run_port_scan(host, task_id, port_scan_semaphore)
            asset_info["open_ports"] = open_ports
            await self._mark_stage_completed(task_id, host, "port_scan", open_ports, checkpoint_cb)
        else:
            asset_info["open_ports"] = await self._get_stage_result(task_id, host, "port_scan")

        web_ports = {80, 443, 8080, 8443, 8000, 8888, 3000, 4000, 5000}
        open_port_numbers = [p.get("port") if isinstance(p, dict) else p for p in asset_info["open_ports"]]
        has_web = any(port in web_ports for port in open_port_numbers)

        if has_web:
            base_url = f"http://{host}"
            if 443 in open_port_numbers:
                base_url = f"https://{host}"

            # 指纹识别
            if not await self._is_stage_completed(task_id, host, "fingerprint"):
                fingerprint = await self._run_fingerprint(base_url)
                asset_info["fingerprint"] = fingerprint
                await self._mark_stage_completed(task_id, host, "fingerprint", fingerprint, checkpoint_cb)
            else:
                asset_info["fingerprint"] = await self._get_stage_result(task_id, host, "fingerprint")

            # 自动发现带参数的 URL
            injection_points = await self.param_discovery.discover_points(base_url)
            logger.info(f"目标 {host} 发现 {len(injection_points)} 个注入点")

            # 漏洞检测（每个URL检测超时单独捕获，不中断；每个URL结果独立检查点）。
            # 同一目标的所有漏洞引擎共享一个 aiohttp 会话，复用连接池降低建连开销
            shared_connector = aiohttp.TCPConnector(ssl=False, limit=50)
            async with aiohttp.ClientSession(connector=shared_connector) as shared_session:
                if not await self._is_stage_completed(task_id, host, "vulns"):
                    vulns = await self._run_vuln_detection_smart(
                        host, asset_info, injection_points, base_url, task_id, shared_session
                    )
                    asset_info["vulns"] = vulns
                    await self._mark_stage_completed(task_id, host, "vulns", vulns, checkpoint_cb)
                else:
                    asset_info["vulns"] = await self._get_stage_result(task_id, host, "vulns")
        else:
            if not await self._is_stage_completed(task_id, host, "vulns"):
                vulns = await self._run_unauth_detection(host, asset_info["open_ports"])
                asset_info["vulns"] = vulns
                await self._mark_stage_completed(task_id, host, "vulns", vulns, checkpoint_cb)
            else:
                asset_info["vulns"] = await self._get_stage_result(task_id, host, "vulns")

        return asset_info

    async def _run_vuln_detection_smart(
        self, host: str, asset_info: Dict[str, Any], injection_points: List["InjectionPoint"], base_url: str,
        task_id: Optional[str] = None, shared_session: Optional["aiohttp.ClientSession"] = None,
    ) -> List[Dict[str, Any]]:
        vulns = []
        fingerprint = asset_info.get("fingerprint", {})
        cms = fingerprint.get("cms")
        framework = fingerprint.get("framework")
        language = fingerprint.get("language")

        # 限制单个目标上并发执行的漏洞引擎数量，避免打爆目标
        sem = asyncio.Semaphore(4)

        # 漏洞引擎共享的请求参数：注入共享会话，各引擎复用同一连接池
        engine_options = {"timeout": 10, "_shared_session": shared_session}

        async def run_engine(engine_name: str, url: str, label: str):
            """单个引擎调用独立捕获超时/异常，失败仅跳过该检测，不中断整体"""
            async with sem:
                try:
                    # 45s：容纳带基线对照+复现确认的检测流程（真实时间盲注需 3 次延迟探测）
                    return await asyncio.wait_for(
                        self.vuln_engines[engine_name].scan(url, dict(engine_options)), timeout=45
                    )
                except asyncio.TimeoutError:
                    logger.warning(f"{label}检测超时，跳过: {url}")
                except Exception as e:
                    logger.warning(f"{label}检测失败，跳过: {url} - {e}")
            return None

        async def run_engine_with_point(engine_name: str, point, label: str):
            """仅 SQLi 引擎接收 InjectionPoint；支持 GET/POST-form/POST-JSON"""
            async with sem:
                try:
                    return await asyncio.wait_for(
                        self.vuln_engines[engine_name].scan(point, dict(engine_options)), timeout=45
                    )
                except asyncio.TimeoutError:
                    logger.warning(f"{label}检测超时，跳过: {point.method} {point.url}")
                except Exception as e:
                    logger.warning(f"{label}检测失败，跳过: {point.method} {point.url} - {e}")
            return None

        async def run_cms_check(url: str) -> List[Dict[str, Any]]:
            async with sem:
                try:
                    return await asyncio.wait_for(
                        self.cms_vuln_engine.scan(url, cms, dict(engine_options)), timeout=30
                    )
                except asyncio.TimeoutError:
                    logger.warning(f"CMS漏洞模板检测超时，跳过: {url}")
                except Exception as e:
                    logger.warning(f"CMS漏洞模板检测失败，跳过: {url} - {e}")
            return []

        for pt_idx, point in enumerate(injection_points):
            logger.info(f"检测注入点: {point.method} {point.url}")
            # 分片内细粒度检查点：单个注入点的全部漏洞检测结果独立持久化，
            # 中断恢复时跳过已检测点，只补测剩余点
            pt_key = hashlib.md5(str(point.dedup_key()).encode('utf-8')).hexdigest()[:12]
            url_stage = f"vulns:pt_{pt_idx}_{pt_key}"
            if task_id and await self._is_stage_completed(task_id, host, url_stage):
                cached = await self._get_stage_result(task_id, host, url_stage)
                if isinstance(cached, list):
                    vulns.extend(cached)
                continue

            # 同一 URL 上互相独立的漏洞引擎并发执行
            jobs = [
                run_engine_with_point("sql_injection", point, "SQL注入"),
                run_engine("xss", point.url, "XSS"),
                run_engine("ssrf", point.url, "SSRF"),
            ]
            if language in ["php", "PHP"] or cms in ["WordPress", "Drupal", "Joomla", "ThinkPHP"]:
                jobs.append(run_engine("file_inclusion", point.url, "文件包含"))
                jobs.append(run_engine("path_traversal", point.url, "路径穿越"))
            if framework in ["Spring Boot", "Spring", "Java"] or language == "java":
                jobs.append(run_engine("command_execution", point.url, "命令执行"))

            url_vulns = []
            for result in await gather_clean(*jobs):
                if result and result.get("confidence", 0) > 0:
                    url_vulns.append(result)
            vulns.extend(url_vulns)

            if task_id:
                await self._mark_stage_completed(task_id, host, url_stage, url_vulns)

        # 信息泄露与 CMS 模板检测结果同样独立检查点（阶段收尾部分）
        common_stage = "vulns:common"
        if task_id and await self._is_stage_completed(task_id, host, common_stage):
            cached = await self._get_stage_result(task_id, host, common_stage)
            if isinstance(cached, list):
                vulns.extend(cached)
            return vulns

        common_vulns = []
        info_coro = run_engine("info_leak", base_url, "信息泄露")
        if cms:
            logger.info(f"发现 CMS: {cms}，执行 CMS 漏洞模板检测")
            info_result, cms_vulns = await gather_clean(info_coro, run_cms_check(base_url), return_exceptions=False)
            if cms_vulns:
                common_vulns.extend(cms_vulns)
        else:
            info_result = await info_coro
        if info_result and info_result.get("confidence", 0) > 0:
            common_vulns.append(info_result)
        vulns.extend(common_vulns)

        if task_id:
            await self._mark_stage_completed(task_id, host, common_stage, common_vulns)

        return vulns

    # 以下方法保持不变
    async def _run_subdomain_enumeration(self, domain: str) -> List[Dict[str, Any]]:
        result = await self.subdomain_engine.scan(
            domain=domain,
            dict_file="subdomain_dict.txt",
            enable_passive=False,
            enable_bruteforce=True,
            enable_axfr=False,
        )
        return result.get("subdomains", [])

    async def _run_port_scan(
        self,
        host: str,
        task_id: Optional[str] = None,
        port_scan_semaphore: Optional[asyncio.Semaphore] = None,
    ) -> List[Dict[str, Any]]:
        """
        分片内细粒度检查点的端口扫描：端口列表切成小块逐块扫描，
        每块完成后独立写入检查点（键：port_scan:port_chunk_<idx>）。
        任务中断恢复时，已完成的块直接读取检查点，仅重扫未完成块。
        """
        chunk_size = 50
        open_ports: List[Dict[str, Any]] = []
        chunks = [
            self.ports_to_scan[i:i + chunk_size]
            for i in range(0, len(self.ports_to_scan), chunk_size)
        ]
        for idx, chunk in enumerate(chunks):
            chunk_stage = f"port_scan:port_chunk_{idx}"
            if task_id and await self._is_stage_completed(task_id, host, chunk_stage):
                cached = await self._get_stage_result(task_id, host, chunk_stage)
                if isinstance(cached, list):
                    open_ports.extend(cached)
                continue
            chunk_result = await self.port_engine.scan_ports(
                host, chunk, identify_services=True, semaphore=port_scan_semaphore
            )
            open_ports.extend(chunk_result)
            if task_id:
                await self._mark_stage_completed(task_id, host, chunk_stage, chunk_result)
        return open_ports

    async def _run_fingerprint(self, url: str) -> Dict[str, Any]:
        return await self.fingerprint_engine.identify(url)

    async def _run_unauth_detection(self, host: str, open_ports: List) -> List[Dict[str, Any]]:
        result = await self.vuln_engines["unauthorized_access"].scan(host, {"timeout": 5})
        if result.get("confidence", 0) > 0:
            return [result]
        return []

    async def _is_stage_completed(self, task_id, target, stage):
        if not self.redis_client or not task_id:
            return False
        key = f"checkpoint:{task_id}:{target}:{stage}"
        try:
            return await self.redis_client.exists(key) == 1
        except Exception as e:
            logger.warning(f"检查断点状态失败: {e}")
            return False

    async def _mark_stage_completed(self, task_id, target, stage, data, checkpoint_cb=None):
        if self.redis_client and task_id:
            key = f"checkpoint:{task_id}:{target}:{stage}"
            try:
                await self.redis_client.set(key, json.dumps(data, ensure_ascii=False), ex=self.checkpoint_ttl)
            except Exception as e:
                logger.warning(f"写入断点失败: {e}")
        if checkpoint_cb:
            try:
                await checkpoint_cb(str(task_id), f"{target}:{stage}", data)
            except Exception as e:
                logger.warning(f"保存外部检查点失败: {e}")

    async def _get_stage_result(self, task_id, target, stage):
        if not self.redis_client or not task_id:
            return None
        key = f"checkpoint:{task_id}:{target}:{stage}"
        try:
            data = await self.redis_client.get(key)
        except Exception as e:
            logger.warning(f"读取断点失败: {e}")
            return None
        if data:
            return json.loads(data)
        return None

    def _normalize_target(self, target):
        t = target.lower().strip().rstrip(".")
        t = t.replace("http://", "").replace("https://", "")
        if "/" in t:
            t = t.split("/")[0]
        if ":" in t and t.count(":") == 1 and not self._is_ip(t.split(":")[0]):
            t = t.rsplit(":", 1)[0]
        return t

    def _is_ip(self, host):
        try:
            socket.inet_aton(host)
            return True
        except OSError:
            return False