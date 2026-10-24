"""
代码执行沙箱（方案 B：进程内 subprocess）。

设计取舍：
- 零新增容器，Windows Docker Desktop 直接可用
- 隔离靠：独立临时 cwd + 白名单环境变量 + 超时 + 输出截断
- 不追求强隔离（渗透测试本身就要执行代码，用户知道风险）

调用约定：
    sandbox = CodeSandbox()
    result = await sandbox.run("python", "print(1+1)")
    # → {"exit_code": 0, "stdout": "2\n", "stderr": "", "truncated": False}
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from typing import Optional

logger = logging.getLogger(__name__)

ALLOWED_LANGUAGES = {"python", "bash"}
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
MAX_OUTPUT_CHARS = 8000
MAX_CODE_BYTES = 100_000


class CodeSandbox:
    async def run(
        self,
        language: str,
        code: str,
        timeout: int = DEFAULT_TIMEOUT,
        stdin: str = "",
    ) -> dict:
        if language not in ALLOWED_LANGUAGES:
            return {"error": f"unsupported language: {language}", "allowed": list(ALLOWED_LANGUAGES)}
        if not code or not code.strip():
            return {"error": "empty code"}
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            return {"error": f"code too large: {len(code)} bytes > {MAX_CODE_BYTES}"}

        timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
        workdir = tempfile.mkdtemp(prefix="sx-sbx-")

        try:
            if language == "python":
                script = os.path.join(workdir, "script.py")
                cmd = ["python3", "-u", script]
            else:
                script = os.path.join(workdir, "script.sh")
                cmd = ["bash", script]

            with open(script, "w", encoding="utf-8", newline="\n") as f:
                f.write(code)

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=workdir,
                stdin=asyncio.subprocess.PIPE if stdin else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._minimal_env(),
            )

            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(input=stdin.encode("utf-8") if stdin else None),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
                return {"error": f"timeout after {timeout}s", "exit_code": -1, "language": language}

            stdout = stdout_b.decode("utf-8", errors="replace")
            stderr = stderr_b.decode("utf-8", errors="replace")
            trunc = False
            if len(stdout) > MAX_OUTPUT_CHARS:
                stdout = self._truncate_middle(stdout, MAX_OUTPUT_CHARS)
                trunc = True
            if len(stderr) > MAX_OUTPUT_CHARS:
                stderr = self._truncate_middle(stderr, MAX_OUTPUT_CHARS)
                trunc = True

            return {
                "exit_code": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
                "truncated": trunc,
                "language": language,
            }
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _minimal_env(self) -> dict:
        # 只保留执行必要的环境变量，不泄漏 api key / db password
        return {
            "PATH": "/usr/local/bin:/usr/local/sbin:/usr/bin:/bin:/sbin",
            "HOME": "/tmp",
            "TMPDIR": "/tmp",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": "",
        }

    @staticmethod
    def _truncate_middle(text: str, limit: int) -> str:
        head = limit // 2
        tail = limit - head
        omitted = len(text) - limit
        return text[:head] + f"\n\n... [truncated {omitted} chars] ...\n\n" + text[-tail:]


_sandbox_singleton: Optional[CodeSandbox] = None


def get_sandbox() -> CodeSandbox:
    global _sandbox_singleton
    if _sandbox_singleton is None:
        _sandbox_singleton = CodeSandbox()
    return _sandbox_singleton
