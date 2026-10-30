"""AI 侧安全审计落盘（P4-3）。

为什么单独一个文件而不是塞进日志：出站决策（放行/拒绝）必须**可查询、可举证**，
且不能因为审计写失败就放行（治理要求"拒绝要有记录"，记录失败要看得见）。

格式：``<AUDIT_LOG_DIR>/egress-YYYYMMDD.jsonl``，一行一个事件：

```json
{"ts": 1759..., "iso": "2026-10-31T01:40:00+0800", "event": "egress.deny",
 "task_id": "abc", "tool": "http_request", "host": "169.254.169.254",
 "port": 80, "url": "http://169.254.169.254/latest/meta-data", "rule": "egress.blocked",
 "reason": "cloud metadata host blocked"}
```

写入失败只告警、不阻断主流程——但调用方（EgressPolicy）已经在拿到拒绝时返回 deny，
所以"审计失败"不会造成"悄悄放行"。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()


def audit_dir() -> Path:
    return Path(os.getenv("AUDIT_LOG_DIR", "data/audit"))


def audit_path(when: float | None = None) -> Path:
    ts = time.localtime(when if when is not None else time.time())
    return audit_dir() / f"egress-{time.strftime('%Y%m%d', ts)}.jsonl"


def record(event: str, **fields) -> None:
    """追加一条审计事件。永不抛异常。"""
    now = time.time()
    row = {
        "ts": now,
        "iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
        "event": event,
    }
    for key, value in fields.items():
        if value is None or value == "":
            continue
        row[key] = value
    try:
        path = audit_path(now)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, default=str)
        with _LOCK:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except (OSError, TypeError, ValueError) as exc:  # pragma: no cover - 磁盘异常
        logger.warning("audit write failed event=%s err=%s", event, exc)


def read_events(limit: int = 200, event: str | None = None) -> list[dict]:
    """读最近的审计事件（新→旧），供排查/测试用。"""
    try:
        path = audit_path()
    except OSError:
        return []
    if not path.is_file():
        return []
    rows: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if event and row.get("event") != event:
                    continue
                rows.append(row)
    except OSError:
        return []
    return list(reversed(rows))[: max(1, int(limit))]
