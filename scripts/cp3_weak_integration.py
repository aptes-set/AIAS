"""弱口令引擎真实协议集成验证（跑在 sentinel-engine-tools 容器内）。

只读探测项目自身依赖的 Redis / MySQL，验证 AUTH 与握手解析正确。
"""
import asyncio
import json
import os
import sys

from core.vuln_engine.weak_password_engine import WeakPasswordEngine

REDIS_PWD = os.environ.get("REDIS_PASSWORD", "")
MYSQL_PWD = os.environ.get("MYSQL_ROOT_PASSWORD", "")

fails = []


def report(name, ok, detail=""):
    print(f"{'[PASS]' if ok else '[FAIL]'} {name} {detail}")
    if not ok:
        fails.append(name)


async def main():
    engine = WeakPasswordEngine()

    # Redis：正确密码应命中；错误密码应返回 None
    good = await engine._check_redis("redis", 6379, [("", REDIS_PWD)], 3)
    report("redis_correct_password_hit", good is not None,
           f"detail={good['detail'] if good else None}")

    bad = await engine._check_redis("redis", 6379, [("", "wrong-password-xyz")], 3)
    report("redis_wrong_password_miss", bad is None, f"got={bad is not None}")

    # MySQL：正确 root 密码应命中
    my = await engine._check_mysql("mysql", 3306, [("root", MYSQL_PWD)], 5)
    report("mysql_correct_password_hit", my is not None,
           f"detail={my['detail'] if my else None}")

    bad_my = await engine._check_mysql("mysql", 3306, [("root", "wrong-password-xyz")], 5)
    report("mysql_wrong_password_miss", bad_my is None, f"got={bad_my is not None}")

    print(json.dumps({"fails": fails}))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
