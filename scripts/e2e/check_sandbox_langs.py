"""P4.5 沙箱多语言的**产品路径**验收（P45-05）。

为什么重写这一项：第一版 P45-05 只 `docker exec` 看了 java/php/node 二进制存在，
就宣称"沙箱多语言可用"——但 `execute_code` 的 language 白名单当时只有 python/bash，
模型根本跑不了 Java/PHP/Node。镜像里有 ≠ 能力可用。

本脚本走的就是工具链路（`app.sandbox.client.execute_code`，与 execute_code 工具同一个函数），
逐个语言真实执行并断言输出，五个语言全绿才算 PASS。

在 aias-ai 容器内执行：
    docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/check_sandbox_langs.py
退出码 0 = 五语言全部可执行。
"""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from app.sandbox.client import execute_code

CASES: list[tuple[str, str, str]] = [
    ("python", 'print("py-ok")', "py-ok"),
    ("bash", "echo bash-ok", "bash-ok"),
    ("php", '<?php echo "php-".PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;', "php-8.4"),
    (
        "node",
        'console.log("node-"+process.versions.node);',
        "node-20",
    ),
    (
        "java",
        'public class Probe { public static void main(String[] a){'
        ' System.out.println("java-"+System.getProperty("java.specification.version")); } }',
        "java-17",
    ),
]

RESULTS: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: Any = None) -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))


async def main() -> int:
    for language, code, expected in CASES:
        try:
            out = await execute_code(task_id="p45-multilang", language=language,
                                     code=code, timeout=90)
        except Exception as exc:  # noqa: BLE001 工具链路异常要显式暴露
            check(f"P45-05 {language} 可执行", False, f"{type(exc).__name__}: {exc}")
            continue
        stdout = (out or {}).get("stdout") or ""
        exit_code = (out or {}).get("exit_code")
        error = (out or {}).get("error")
        ok = exit_code == 0 and expected in stdout and not error
        check(f"P45-05 {language} 可执行（execute_code 产品路径）", ok,
              {"exit_code": exit_code, "stdout": stdout.strip()[:80],
               "error": error, "sandbox": (out or {}).get("sandbox")})

    summary = {
        "stage": "P4.5",
        "item": "P45-05",
        "path": "app.sandbox.client.execute_code (runner)",
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    print(json.dumps({"summary": {"pass": summary["pass"], "fail": summary["fail"]}},
                     ensure_ascii=False))
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
