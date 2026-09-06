import asyncio
import multiprocessing
import socket
import threading
from queue import Empty
from typing import List, Dict, Any, Optional, Set

from utils.async_utils import run_blocking_with_cleanup
from utils.logger import get_logger

logger = get_logger(__name__)


def _worker_process(domain: str, prefixes: List[str], wildcard_ips: List[str], max_concurrency: int, queue):
    """子进程爆破工作函数"""
    try:
        import asyncio as asyncio_mod

        async def worker():
            sem = asyncio_mod.Semaphore(max_concurrency)
            found = []
            wildcard_set = set(wildcard_ips)
            loop = asyncio_mod.get_running_loop()

            async def resolve_one(prefix):
                async with sem:
                    subdomain = f"{prefix}.{domain}"
                    try:
                        infos = await loop.getaddrinfo(subdomain, 0, type=socket.SOCK_STREAM)
                        ips = [info[4][0] for info in infos if ':' not in info[4][0]]
                        if ips:
                            if wildcard_set:
                                filtered_ips = [ip for ip in ips if ip not in wildcard_set]
                                if not filtered_ips:
                                    return None
                                ips = filtered_ips
                            return {"domain": subdomain, "ip": ips[0], "sources": ["dict"]}
                    except Exception:
                        pass
                    return None

            tasks = [asyncio_mod.create_task(resolve_one(p)) for p in prefixes]
            for task in asyncio_mod.as_completed(tasks):
                result = await task
                if result:
                    found.append(result)
            return found

        found = asyncio_mod.run(worker())
        queue.put(found)
    except Exception:
        queue.put([])


class ActiveBruteforcer:
    def __init__(self, max_concurrency: int = 200, process_count: Optional[int] = None):
        self.max_concurrency = max_concurrency
        self.process_count = process_count or max(1, multiprocessing.cpu_count())
        self._stop_event = threading.Event()
        self._processes: List[multiprocessing.Process] = []

    async def brute_force(
        self,
        domain: str,
        dict_file: str,
        wildcard_ips: Optional[Set[str]] = None,
    ) -> List[Dict[str, Any]]:
        prefixes = await asyncio.to_thread(self._load_dict, dict_file)
        logger.info(f"开始字典爆破: {domain}, 条目: {len(prefixes)}")

        if not prefixes:
            return []

        # 多进程编排（含阻塞的 queue.get / join）整体放到线程池，避免阻塞事件循环；
        # 协程被取消时先终止所有子进程，再等待编排线程退出
        all_results = await run_blocking_with_cleanup(
            self._brute_force_sync, domain, prefixes, list(wildcard_ips or []),
            on_cancel=self._terminate_processes,
        )

        logger.info(f"字典爆破完成: {len(all_results)} 个")
        return all_results

    def _brute_force_sync(
        self,
        domain: str,
        prefixes: List[str],
        wildcard_ips: List[str],
    ) -> List[Dict[str, Any]]:
        """阻塞的多进程爆破编排，只允许在线程池中调用"""
        self._stop_event.clear()
        chunk_size = max(1, len(prefixes) // self.process_count)
        chunks = [prefixes[i:i + chunk_size] for i in range(0, len(prefixes), chunk_size)]
        if len(chunks) > self.process_count:
            chunks = chunks[:self.process_count]

        queue = multiprocessing.Queue()
        processes = []
        for chunk in chunks:
            p = multiprocessing.Process(
                target=_worker_process,
                args=(domain, chunk, wildcard_ips, self.max_concurrency, queue)
            )
            p.start()
            processes.append(p)
        self._processes = processes

        all_results = []
        try:
            for idx, p in enumerate(processes):
                # 以短超时轮询取结果，保证停止信号能及时生效；
                # 子进程意外死亡（崩溃/无法启动）时不再无限空转
                while True:
                    if self._stop_event.is_set():
                        return all_results
                    try:
                        results = queue.get(timeout=1)
                        all_results.extend(results)
                        break
                    except Empty:
                        if not p.is_alive():
                            logger.warning(f"爆破子进程 {idx} 已退出但未返回结果，跳过")
                            break
        finally:
            self._terminate_processes()

        return all_results

    def _terminate_processes(self) -> None:
        """终止并等待所有爆破子进程（供取消回调与正常收尾使用）"""
        self._stop_event.set()
        for p in self._processes:
            if p.is_alive():
                p.terminate()
        for p in self._processes:
            p.join(timeout=5)
        self._processes = []

    def _load_dict(self, dict_file: str) -> List[str]:
        try:
            with open(dict_file, "r", encoding="utf-8") as f:
                return [line.strip() for line in f if line.strip() and not line.startswith("#")]
        except FileNotFoundError:
            logger.warning(f"字典文件不存在: {dict_file}")
            return []
