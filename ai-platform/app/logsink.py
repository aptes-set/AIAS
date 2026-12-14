"""A9-03：进程内日志汇聚（ARTEX ``server/logsink.go`` 对照）。

ARTEX 把标准日志 tee 进一个内存 ring，并通过订阅者把新行实时推给 ``/api/logs`` 页面
（仍然写 stderr，终端不受影响）。AIAS 之前只有 uvicorn/业务 logger，没有统一日志面。

本模块提供一个 ``logging.Handler``：

* **有界 ring**：默认 3000 行；每条带单调 ``seq``，支持 ``since`` 增量拉取；
* **非阻塞订阅**：每个订阅者一个 ``queue.Queue``；满时丢新行但不阻塞记录日志的线程；
* **结构化字段**：``seq/ts/level/tag/text/db_id``，``tag`` 取消息开头的 ``[tag]``；
* **安装幂等**：``install_log_sink()`` 只往 root logger 挂一次；不会重复收同一行；
* **不吞日志**：自身异常交给 ``logging.Handler.handleError``，root 的其它 handler 照常输出。

不依赖数据库（持久化是后续 B1 的范围）；进程重启后 ring 清空，这是日志缓存的正常语义。
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

DEFAULT_CAPACITY = 3000
DEFAULT_MAXSIZE = 256
_TAG_RE = re.compile(r"^\s*\[([^\]]+)\]")


@dataclass
class LogLine:
    seq: int
    ts: float
    level: str
    tag: str
    text: str
    db_id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LogSink(logging.Handler):
    """有界日志环 + 订阅者；本身是 logging.Handler。"""

    def __init__(self, capacity: int = DEFAULT_CAPACITY, *,
                 clock=None, level: int = logging.INFO) -> None:
        super().__init__(level=level)
        self.capacity = max(1, int(capacity))
        self._ring: deque[LogLine] = deque(maxlen=self.capacity)
        self._lock = threading.RLock()
        self._subs: set[queue.Queue] = set()
        self.seq = 0
        self.dropped = 0
        self._clock = clock or time.time
        self._formatter = logging.Formatter("%(message)s")

    # ------------------------------------------------------------ logging
    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self._formatter.format(record)
            tag_match = _TAG_RE.match(text)
            tag = tag_match.group(1) if tag_match else ""
            line = LogLine(seq=0, ts=float(self._clock()),
                           level=str(record.levelname or "INFO").lower(),
                           tag=tag, text=text,
                           db_id=int(getattr(record, "db_id", 0) or 0))
            with self._lock:
                self.seq += 1
                line.seq = self.seq
                self._ring.append(line)
                subscribers = list(self._subs)
            for subscriber in subscribers:
                try:
                    subscriber.put_nowait(line.to_dict())
                except queue.Full:
                    with self._lock:
                        self.dropped += 1
        except Exception:  # noqa: BLE001 - logging handler 绝不能拖垮调用方
            self.handleError(record)

    # ------------------------------------------------------------ 读取
    def snapshot(self, *, limit: int = 200, since: int = 0, level: str = "",
                 tag: str = "") -> list[dict[str, Any]]:
        with self._lock:
            rows = [line for line in self._ring if line.seq > int(since or 0)]
        wanted_level = str(level or "").strip().lower()
        wanted_tag = str(tag or "").strip()
        if wanted_level:
            rows = [line for line in rows if line.level == wanted_level]
        if wanted_tag:
            rows = [line for line in rows if line.tag == wanted_tag]
        try:
            count = int(limit)
        except (TypeError, ValueError):
            count = 200
        if count <= 0:
            count = 200
        return [line.to_dict() for line in rows[-count:]]

    def recent(self, limit: int = 200) -> list[dict[str, Any]]:
        return self.snapshot(limit=limit, since=0)

    # ------------------------------------------------------------ 订阅
    def subscribe(self, maxsize: int = DEFAULT_MAXSIZE) -> queue.Queue:
        subscriber: queue.Queue = queue.Queue(maxsize=max(1, int(maxsize)))
        with self._lock:
            self._subs.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue) -> bool:
        with self._lock:
            existed = subscriber in self._subs
            self._subs.discard(subscriber)
            return existed

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def reset(self) -> None:
        with self._lock:
            self._ring.clear()
            self._subs.clear()
            self.seq = 0
            self.dropped = 0


# ---------------------------------------------------------------- 安装/单例
_ROOT_LOCK = threading.RLock()
_DEFAULT: LogSink | None = None
_INSTALLED = False


def get_log_sink() -> LogSink:
    global _DEFAULT
    with _ROOT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = LogSink()
        return _DEFAULT


def set_log_sink(sink: LogSink | None) -> LogSink | None:
    global _DEFAULT
    with _ROOT_LOCK:
        old = _DEFAULT
        _DEFAULT = sink
        return old


def install_log_sink(sink: LogSink | None = None, *,
                     level: int = logging.INFO) -> LogSink:
    """把 sink 挂到 root logger（幂等）；返回实际使用的 sink。"""
    global _INSTALLED
    with _ROOT_LOCK:
        target = sink or get_log_sink()
        target.setLevel(level)
        root = logging.getLogger()
        if target not in root.handlers:
            root.addHandler(target)
        _INSTALLED = True
        return target


def uninstall_log_sink(sink: LogSink | None = None) -> bool:
    global _INSTALLED
    with _ROOT_LOCK:
        target = sink or _DEFAULT
        if target is None:
            return False
        root = logging.getLogger()
        removed = False
        if target in root.handlers:
            root.removeHandler(target)
            removed = True
        _INSTALLED = False
        return removed


def log_sink_installed() -> bool:
    return bool(_INSTALLED)


__all__ = [
    "DEFAULT_CAPACITY", "DEFAULT_MAXSIZE", "LogLine", "LogSink", "get_log_sink",
    "install_log_sink", "log_sink_installed", "set_log_sink", "uninstall_log_sink",
]
