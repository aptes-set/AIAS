"""容器内写证据探针：调用**产品自己的**写函数，而不是手工拼 HTTP。

为什么要进容器：`app.clients.backend.write_http_exchange()` 会先跑 `_redact_payload()`
（脱敏 mock token / cookie / 大 body），再由 `_legacy_task_id()` 把 UUID 任务号映射成
60 bit 整数（http_exchange.task_id 是 bigint，不是 UUID）。手写 POST 会绕过脱敏，
也拼不对 taskId —— 第一版脚本就是在这里翻车（200 + code 40002）。

用法（由 scripts/migrate/phase5_traffic.py 调用）：
    docker exec aias-ai python /tmp/_phase5_writer.py '<json payload 列表>'
输出：一行 `PHASE5_WRITES=<json>`
"""
from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, "/app")

from app.clients import backend as backend_client  # noqa: E402
from app.collector.http_engine import _legacy_task_id  # noqa: E402


async def main() -> int:
    payloads = json.loads(sys.argv[1])
    results = []
    for item in payloads:
        task_uuid = item.pop("taskUuid", "")
        item["taskId"] = _legacy_task_id(task_uuid)
        written = await backend_client.write_http_exchange(item, user_id=1)
        results.append({"taskId": item["taskId"], "url": item.get("url"),
                        "result": written})
    print("PHASE5_WRITES=" + json.dumps(results, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
