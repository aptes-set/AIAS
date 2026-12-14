"""
代码执行沙箱（方案 B：进程内 subprocess，CP-7 后加固）。

隔离手段（按可用性递进）：
1. 独立临时 cwd + 最小环境变量（不泄漏 API key / DB 密码）；
2. POSIX rlimit：CPU、地址空间、文件大小、进程数；
3. 独立 session（setsid），避免信号影响父进程；
4. 网络命名空间：若 ``unshare -n`` 可用则强制隔离；不可用时在结果里明确
   ``network_isolated=False``；
5. ``SANDBOX_STRICT=1`` 时，若拿不到网络隔离则**拒绝执行**（fail-closed）。

注意：本模块不是强隔离（无 gVisor/Firecracker）；需要强隔离时应把 execute_code
换成独立容器/微虚机执行器。
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Optional

from app.common.fs import safe_rmtree

try:  # POSIX-only; importing this on Windows breaks the whole module
    import resource  # type: ignore
except ImportError:  # pragma: no cover - exercised on Windows
    resource = None  # type: ignore

try:
    import signal
except ImportError:  # pragma: no cover
    signal = None  # type: ignore

logger = logging.getLogger(__name__)

ALLOWED_LANGUAGES = {"python", "bash"}
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
MAX_OUTPUT_CHARS = 8000
MAX_CODE_BYTES = 100_000
MEMORY_LIMIT_BYTES = 512 * 1024 * 1024
FILE_SIZE_LIMIT_BYTES = 16 * 1024 * 1024
MAX_PROCESSES = 64

_netns_state: Optional[bool] = None


def _netns_available() -> bool:
    """检测能否用 unshare 建立独立网络命名空间（结果缓存）。"""
    global _netns_state
    if _netns_state is not None:
        return _netns_state
    _netns_state = False
    if os.name != "posix" or not shutil.which("unshare"):
        return False
    try:
        proc = subprocess.run(
            ["unshare", "-n", "true"], capture_output=True, timeout=5, check=False
        )
        _netns_state = proc.returncode == 0
    except Exception:  # noqa: BLE001
        _netns_state = False
    if not _netns_state:
        logger.warning("sandbox: unshare -n 不可用，代码执行将没有网络隔离")
    return _netns_state


def _limits(timeout: int):
    def _apply() -> None:
        if resource is not None:
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout + 2))
                resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
                resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_BYTES))
                resource.setrlimit(resource.RLIMIT_NPROC, (MAX_PROCESSES, MAX_PROCESSES))
            except Exception:  # noqa: BLE001
                pass
        if os.name == "posix":
            try:
                os.setsid()
            except OSError:
                pass

    return _apply


def _kill_process(proc: asyncio.subprocess.Process) -> None:
    """Kill the whole process group so children do not survive cancellation."""
    if proc.returncode is not None:
        return
    try:
        if os.name == "posix" and signal is not None:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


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
        isolated = _netns_available()
        # Fail-closed by default: a same-uid child can read /proc/1/environ and
        # reach internal services, so running without netns is an explicit opt-in
        # for single-tenant labs only.
        strict = os.getenv("SANDBOX_STRICT", "1") == "1"
        allow_unisolated = os.getenv("SANDBOX_ALLOW_UNISOLATED", "0") == "1"
        if not isolated and strict and not allow_unisolated:
            return {
                "error": "network isolation unavailable; refusing to execute untrusted code "
                         "(set SANDBOX_ALLOW_UNISOLATED=1 only for a single-tenant lab)",
                "network_isolated": False,
                "strict": True,
            }

        workdir = tempfile.mkdtemp(prefix="sx-sbx-")

        try:
            if language == "python":
                script = os.path.join(workdir, "script.py")
                cmd = [sys.executable or "python3", "-u", script]
            else:
                script = os.path.join(workdir, "script.sh")
                bash = shutil.which("bash")
                if not bash:
                    return {"error": "bash not available on this host", "language": language}
                cmd = [bash, script]

            with open(script, "w", encoding="utf-8", newline="\n") as f:
                f.write(code)

            if isolated:
                cmd = ["unshare", "-n", "--"] + cmd

            popen_kwargs = {}
            if os.name == "posix":
                popen_kwargs["preexec_fn"] = _limits(timeout)

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=workdir,
                stdin=asyncio.subprocess.PIPE if stdin else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._minimal_env(),
                **popen_kwargs,
            )

            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(input=stdin.encode("utf-8") if stdin else None),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                _kill_process(proc)
                await proc.wait()
                return {"error": f"timeout after {timeout}s", "exit_code": -1,
                        "language": language, "network_isolated": isolated}
            except asyncio.CancelledError:
                # task cancellation must not leave the child alive
                _kill_process(proc)
                try:
                    await asyncio.shield(proc.wait())
                except Exception:  # noqa: BLE001
                    pass
                raise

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
                "network_isolated": isolated,
            }
        finally:
            # finally 里的删除曾经是裸 rmtree；workdir 由 mkdtemp 生成，
            # 因此要求「名字带 sx-sbx- 前缀 + 在系统临时目录之下」两个条件同时成立。
            safe_rmtree(workdir, require_prefix=True, prefixes=("sx-sbx-",),
                        must_be_under=(tempfile.gettempdir(),))

    def _minimal_env(self) -> dict:
        if os.name == "nt":
            # Windows Python needs SYSTEMROOT for os.urandom/ssl initialization;
            # still no secrets (no API keys, DB passwords, tokens).
            return {
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
                "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
                "PATH": os.environ.get("PATH", r"C:\Windows\System32"),
                "TEMP": os.environ.get("TEMP", tempfile.gettempdir()),
                "TMP": os.environ.get("TMP", tempfile.gettempdir()),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUNBUFFERED": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": "",
                "HTTP_PROXY": "http://127.0.0.1:9",
                "HTTPS_PROXY": "http://127.0.0.1:9",
                "NO_PROXY": "",
            }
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
            # 即便没有 netns，也让常见 HTTP 客户端默认走黑洞代理
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "",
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
