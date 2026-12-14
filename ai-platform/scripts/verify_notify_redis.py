"""A6 余项：在**真 Redis** 上跑一遍 `ExternalNotifyQueue`（不是 FakeRedis 替身）。

为什么单独一个脚本：`tests/test_notify_queue.py` 用的是手写 `FakeRedis`（覆盖 9 个命令，
够单测但不证明真 Redis 的多命令行为对得上）。这里用 docker 起的真 redis:7-alpine，
走一遍：enqueue → dequeue（优先级顺序）→ ack → nack → depth → 清空。

用法::

    docker run -d --rm -p 16379:6379 --name aias-redis-a6 redis:7-alpine
    python scripts/verify_notify_redis.py --redis-url redis://127.0.0.1:16379/0
    docker rm -f aias-redis-a6

每次运行用**独立 key 前缀**（`aias:notify:verify:<pid>-<ts>`），跑完删掉自己的 key：
否则上一次崩溃留下的租约（还没到期）会让下一次 `dequeue` 一条都取不到——
第一版脚本就是这么假红的，别把"残留租约"当成"队列坏了"。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.notify import (  # noqa: E402
    ExternalNotifyQueue,
    NotifyEvent,
    NotifyKind,
)


def make_event(kind, event_id, priority, task_id="T-1"):
    return NotifyEvent.create(kind, severity="info", task_id=task_id,
                              finding_id="F-1", payload={"priority": priority},
                              event_id=event_id)


def _wipe(client, prefix: str) -> int:
    """删掉本脚本自己的 key（只删 prefix 下的，不碰别的数据）。"""
    removed = 0
    for key in client.scan_iter(match=prefix + "*"):
        removed += int(client.delete(key) or 0)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--redis-url", default="redis://127.0.0.1:16379/0")
    args = parser.parse_args(argv)

    prefix = f"aias:notify:verify:{os.getpid()}-{int(time.time())}"
    queue = ExternalNotifyQueue(args.redis_url, key_prefix=prefix)
    if queue.degraded:
        print(f"FAIL: 没连上真 redis（降级了：{queue.degraded_reason}）")
        return 2

    try:
        now = 1_000_000.0
        entries = {
            "low-a": queue.enqueue(make_event(NotifyKind.TASK_FINISHED, "e-A", "low"), now=now),
            "critical": queue.enqueue(make_event(NotifyKind.BUDGET_ALERT, "e-B", "critical"), now=now),
            "low-b": queue.enqueue(make_event(NotifyKind.TASK_FINISHED, "e-C", "low"), now=now),
            "normal": queue.enqueue(make_event(NotifyKind.FINDING_CREATED, "e-D", "normal"), now=now),
        }
        labels = {e.item_id: label for label, e in entries.items()}
        label_of = lambda e: labels.get(e.item_id, e.item_id)  # noqa: E731

        assert queue.depth() == 4, f"depth 应为 4，实际 {queue.depth()}"
        by_prio = queue.depth_by_priority()
        assert by_prio.get(0) == 1 and by_prio.get(2) == 1 and by_prio.get(3) == 2, by_prio

        got = [label_of(e) for e in queue.dequeue(limit=4, now=now, owner="verify")]
        print("出队顺序:", got)
        assert got == ["critical", "normal", "low-a", "low-b"], got

        # 出队即 ZREM（条目进入"在飞"状态）：depth 归零，且租约未到期前不许被别的 worker 再取
        assert queue.depth() == 0, f"dequeue 后 depth 应为 0（在飞不计入队列深度），实际 {queue.depth()}"
        assert queue.dequeue(limit=4, now=now, owner="verify") == [], \
            "租约未到期时不该再次出队到同一批条目"

        # ack 一条直接删掉；nack 一条按 retry_at 回到队列，到期前取不到、到期后能取到
        assert queue.ack(entries["critical"].item_id) is True
        victim = entries["low-b"]
        assert queue.nack(victim.item_id, retry_at=now + 5) is True
        assert queue.dequeue(limit=10, now=now + 1, owner="verify") == [], \
            "retry_at 未到不该出队"
        again = queue.dequeue(limit=10, now=now + 6, owner="verify")
        assert [label_of(e) for e in again] == ["low-b"], [label_of(e) for e in again]

        for entry in again:
            queue.ack(entry.item_id)
        assert queue.depth() == 0, queue.depth()
        # 剩下的在飞条目（租约到期）由 purge_expired 回收回队列，再取出并 ack 干净——证明没有泄漏
        released = queue.purge_expired(now + 1000)
        assert released == 2, f"purge_expired 应回收 2 条过期租约，实际 {released}"
        drained = queue.dequeue(limit=10, now=now + 1000, owner="verify")
        assert sorted(label_of(e) for e in drained) == ["low-a", "normal"], \
            sorted(label_of(e) for e in drained)
        for entry in drained:
            queue.ack(entry.item_id)
        assert queue.dequeue(limit=10, now=now + 2000, owner="verify") == []

        print(json.dumps({"redis": args.redis_url, "key_prefix": prefix, "queue": queue.kind,
                          "degraded": queue.degraded, "order": got,
                          "depth_after": queue.depth()}, ensure_ascii=False))
        return 0
    finally:
        try:
            _wipe(queue._client, prefix)
        except Exception:  # noqa: BLE001 - 清理失败不影响结论
            pass
        queue.close()


if __name__ == "__main__":
    sys.exit(main())
