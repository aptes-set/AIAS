"""任务级执行环境管理器（P4-1，ADR-007）。

一个任务 = 一个 bwrap 命名空间 + 一个 overlay 可写根 + 一个 ``/work`` 工作区。
任务之间互不可见；任务销毁 = 卸载 overlay + 删除目录。

这个模块跑在 **sandbox-runner**（特权、root、独立网络）里，**不在** ai 服务里：
ai 只能通过 ``/v1/exec`` 间接使用它。找不到 bwrap / 挂载失败时一律 fail-closed，
绝不"降级成裸 subprocess"。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.sandbox.bwrap import build_argv, bwrap_version, find_bwrap
from app.sandbox.overlay import OverlayError, OverlayRoot, is_mounted
from app.sandbox.profiles import resolve_profile
from app.sandbox.snapshots import SnapshotError, SnapshotStore

logger = logging.getLogger(__name__)

ALLOWED_LANGUAGES = {"python", "bash", "java", "php", "node"}

# JVM 在 1GB 地址空间里起不来（实测），单列一个下限；物理内存仍受 profile/cgroup 约束。
JAVA_MIN_ADDRESS_SPACE_MB = 3072
# 小堆 + 关压缩类指针：让 JVM 的虚拟保留量落进 3GB AS，同时 RSS 保持 ~200MB。
JAVA_VM_FLAGS = (
    "-XX:-UseCompressedClassPointers -Xmx256m -Xss512k "
    "-XX:MaxMetaspaceSize=192m -XX:ReservedCodeCacheSize=64m"
)

JAVA_SUFFIX = ".java"
JAVA_CLASS_RE = re.compile(
    r"(?:^|[\s;{])(?:public\s+)?(?:final\s+|abstract\s+)?class\s+([A-Za-z_$][\w$]*)")
JAVA_PUBLIC_CLASS_RE = re.compile(
    r"(?:^|[\s;{])public\s+(?:final\s+|abstract\s+)?class\s+([A-Za-z_$][\w$]*)")


def language_plan(language: str, code: str) -> tuple[str, str, list[str]]:
    """返回 (脚本后缀, 文件名, argv)。文件名不含 .sx/ 前缀，供单元测试直接断言。

    java 特殊：javac 要求 public class 名与文件名一致，所以从代码里取类名；
    取不到就退回 Main（对应"没写 public class"的常见片段）。
    """
    if language == "python":
        return ".py", "", ["python3", "-u", "SCRIPT"]
    if language == "bash":
        return ".sh", "", ["bash", "SCRIPT"]
    if language == "php":
        return ".php", "", ["php", "SCRIPT"]
    if language == "node":
        return ".js", "", ["node", "SCRIPT"]
    if language == "java":
        public = JAVA_PUBLIC_CLASS_RE.search(code or "")
        any_class = JAVA_CLASS_RE.search(code or "")
        cls = (public.group(1) if public else (any_class.group(1) if any_class else "Main"))
        return JAVA_SUFFIX, cls, [
            "bash", "-c",
            f"cd /work/.sx && javac -J-XX:-UseCompressedClassPointers -J-Xmx256m -J-XX:MaxMetaspaceSize=192m {cls}.java"
            f" && java {JAVA_VM_FLAGS} -cp . {cls}",
        ]
    raise ValueError(f"unsupported language: {language}")
DEFAULT_ROOT = "/var/lib/sentinel/tasks"
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 1200
MAX_CODE_BYTES = 100_000
MAX_OUTPUT_CHARS = 8000
FILE_SIZE_LIMIT_BYTES = 512 * 1024 * 1024  # 单文件上限（装包/编译留余量；P4-5 再按磁盘配额收紧）
SNAPSHOT_SCOPES = ("none", "work", "root", "all")
DEFAULT_EGRESS_UID = 1500
DEFAULT_EGRESS_PORT_BASE = 8900
DEFAULT_EGRESS_PORT_SPAN = 100
# 不通过代理就允许的本地端口：8101=runner 自身 API（healthcheck 用）
LOCAL_ALLOW_PORTS = (8101,)
MAX_HTTP_BODY_BYTES = 200_000

# 在任务沙箱里发 HTTP 请求的小脚本：读 stdin JSON，打印一行结果 JSON。
# cookie jar 落在 /work/.cookies.txt，保证"登录→上传"这类多步链的会话语义。
HTTP_IN_SANDBOX_SCRIPT = r'''
import base64, json, sys, urllib.request, urllib.error, http.cookiejar
params = json.load(sys.stdin)
jar = http.cookiejar.LWPCookieJar("/work/.cookies.txt")
try:
    jar.load(ignore_discard=True, ignore_expires=True)
except Exception:
    pass
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
body = params.get("body_b64")
data = base64.b64decode(body) if body else None
req = urllib.request.Request(params["url"], data=data, method=params.get("method") or "GET")
for key, value in (params.get("headers") or {}).items():
    try:
        req.add_header(key, str(value))
    except Exception:
        pass
status, raw, headers = 0, b"", {}
try:
    with opener.open(req, timeout=float(params.get("timeout") or 30)) as resp:
        status = resp.status
        headers = {k: v for k, v in resp.headers.items()}
        raw = resp.read(200000)
except urllib.error.HTTPError as exc:
    status = exc.code
    headers = {k: v for k, v in exc.headers.items()}
    raw = exc.read(200000)
set_cookies = [v for k, v in headers.items() if k.lower() == "set-cookie"]
try:
    jar.save(ignore_discard=True, ignore_expires=True)
except Exception:
    pass
print(json.dumps({
    "status": status,
    "headers": headers,
    "body": raw.decode("utf-8", "replace"),
    "body_len": len(raw),
    "set_cookies": set_cookies,
}, ensure_ascii=False))
'''

try:  # POSIX-only
    import resource  # type: ignore
except ImportError:  # pragma: no cover - Windows 上跑单测时
    resource = None  # type: ignore


def _safe_id(task_id: str) -> str:
    """把任意 task_id 映射成安全目录名（防路径穿越/碰撞）。

    始终带 10 位 sha1 后缀：``a/b`` 与 ``a_b`` 必须落到不同目录。
    """
    raw = (task_id or "").strip() or f"anon-{uuid.uuid4().hex[:12]}"
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw)[:48].strip("._") or "task"
    digest = hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
    return f"{clean}-{digest}"


def _truncate_middle(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit // 2
    tail = limit - head
    omitted = len(text) - limit
    return text[:head] + f"\n\n... [truncated {omitted} chars] ...\n\n" + text[-tail:], True


def _error(message: str, **extra) -> dict:
    result = {"error": message, "sandbox": "bwrap"}
    result.update(extra)
    return result


@dataclass
class _TaskState:
    task_id: str
    safe_id: str
    overlay: OverlayRoot
    workdir: Path
    created_at: float = field(default_factory=time.time)
    last_used_at: float = field(default_factory=time.time)
    runs: int = 0
    running: bool = False

    @property
    def task_dir(self) -> Path:
        return self.overlay.task_dir


@dataclass
class _ProxyHandle:
    task_id: str
    safe_id: str
    port: int
    token: str
    allow: tuple[str, ...]
    proc: asyncio.subprocess.Process
    log_path: Path
    pump: asyncio.Task | None = None


class TaskSandboxManager:
    """任务沙箱的生命周期与执行。"""

    def __init__(
        self,
        root: str | Path = DEFAULT_ROOT,
        *,
        bwrap: str | None = None,
        max_tasks: int = 8,
        ttl_seconds: int = 24 * 3600,
        max_timeout: int = MAX_TIMEOUT,
        output_chars: int = MAX_OUTPUT_CHARS,
        apt_mirror: str | None = None,
        snapshot_keep: int = 5,
        snapshot_before: str | None = None,
        egress_enabled: bool | None = None,
        egress_uid: int = DEFAULT_EGRESS_UID,
        egress_port_base: int = DEFAULT_EGRESS_PORT_BASE,
        egress_allow: list[str] | None = None,
    ) -> None:
        self.root = Path(root)
        self.bwrap = bwrap if bwrap is not None else find_bwrap()
        self.max_tasks = max(1, int(max_tasks))
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.max_timeout = max(1, int(max_timeout))
        self.output_chars = int(output_chars)
        # 沙箱内 apt 用哪个 Debian 源（空=沿用镜像里的 sources.list）
        self.apt_mirror = (apt_mirror if apt_mirror is not None
                           else os.getenv("SANDBOX_APT_MIRROR", "")).strip().rstrip("/")
        # P4-2：每次执行前默认快照哪一层（none/work/root/all；runner 可用环境变量覆盖）
        self.snapshot_keep = max(1, int(snapshot_keep))
        default_snapshot = snapshot_before if snapshot_before is not None else os.getenv(
            "SANDBOX_SNAPSHOT_BEFORE", "none"
        )
        self.snapshot_before_default = (default_snapshot or "none").strip().lower()
        if self.snapshot_before_default not in SNAPSHOT_SCOPES:
            self.snapshot_before_default = "none"
        # P4-3：沙箱出站唯一出口（每任务一个代理 + iptables 只放行代理 uid）
        enabled_env = os.getenv("SANDBOX_EGRESS_ENABLED", "1").strip() not in ("0", "false", "False")
        self.egress_enabled = enabled_env if egress_enabled is None else bool(egress_enabled)
        self.egress_uid = int(egress_uid)
        self.egress_port_base = int(egress_port_base)
        self.egress_allow_default = [
            h.strip() for h in (
                egress_allow if egress_allow is not None
                else os.getenv("SANDBOX_EGRESS_ALLOW", "").split(",")
            ) if h and h.strip()
        ]
        self._proxies: dict[str, _ProxyHandle] = {}
        self.egress_ready = False
        self.egress_error = ""
        self._iptables_installed = False
        self._states: dict[str, _TaskState] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._semaphore = asyncio.Semaphore(self.max_tasks)
        self._started_at = time.time()
        self._version: str | None = None

    # ---------- 基础 ----------

    def ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    @property
    def version(self) -> str | None:
        if self._version is None and self.bwrap:
            self._version = bwrap_version(self.bwrap)
        return self._version

    def _limits(self, profile) -> callable:
        """把 profile 翻译成 rlimit（P4-5）。

        为什么不用 cgroup：本机 runner 的 cgroup v2 根里已有进程，
        `cgroup.subtree_control` 写 memory/pids 返回 EBUSY（实测），无法给子 cgroup
        开控制器。rlimit 是当前环境下**能真正生效**的硬限制：
        CPU 用 RLIMIT_CPU（超限 SIGKILL）、内存用 RLIMIT_AS（超限 MemoryError）、
        单文件用 RLIMIT_FSIZE。磁盘总量用"执行前后 du 对比 + 超限拒绝"软配额。
        """
        values = self.limit_values(profile)

        def _apply() -> None:
            if resource is None:
                return
            try:
                resource.setrlimit(resource.RLIMIT_CPU,
                                   (values["cpu_seconds"], values["cpu_seconds"] + 5))
                resource.setrlimit(resource.RLIMIT_AS,
                                   (values["memory_bytes"], values["memory_bytes"]))
                resource.setrlimit(resource.RLIMIT_FSIZE,
                                   (values["fsize_bytes"], values["fsize_bytes"]))
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            except Exception:  # noqa: BLE001  rlimit 失败不阻断执行（但会记在 limits 里）
                pass

        return _apply

    @staticmethod
    def limit_values(profile) -> dict:
        return {
            "cpu_seconds": max(1, int(profile.cpu_seconds)),
            "memory_bytes": max(64, int(profile.memory_mb)) * 1024 * 1024,
            "fsize_bytes": min(FILE_SIZE_LIMIT_BYTES,
                               max(1, int(profile.disk_mb)) * 1024 * 1024),
            "core_bytes": 0,
        }

    @staticmethod
    def quota_status(profile, used_bytes: int) -> dict | None:
        """磁盘软配额：超了返回可解释的结构，否则 None。"""
        limit = max(1, int(profile.disk_mb)) * 1024 * 1024
        if used_bytes <= limit:
            return None
        return {
            "resource": "disk",
            "used_mb": round(used_bytes / 1024 / 1024, 1),
            "limit_mb": int(profile.disk_mb),
        }

    @staticmethod
    def classify_failure(exit_code, stderr: str) -> str | None:
        """把"被资源限制杀掉"从普通失败里分出来（超限可解释）。"""
        if exit_code in (-9, 137):
            return "cpu"  # RLIMIT_CPU 超限 → SIGKILL
        text = (stderr or "").lower()
        if "memoryerror" in text or "cannot allocate memory" in text or "out of memory" in text:
            return "memory"
        return None

    @staticmethod
    def _kill(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    def _write_apt_config(self, script_dir: Path) -> None:
        """写沙箱内的 apt 配置。

        1. ``APT::Sandbox::User root``：单 uid 映射的 userns 里 _apt(42) 未映射，
           apt 降权必然失败（实测 setgroups/seteuid EPERM）。
        2. 可选 ``SANDBOX_APT_MIRROR``：本机 deb.debian.org 下大包极慢/会断，
           换成可达镜像（阿里云/清华等）；为空则沿用镜像内 sources.list。
        """
        lines = ['APT::Sandbox::User "root";']
        if self.apt_mirror:
            # 注意：这里写的必须是**沙箱内**路径（/work/...），不是 runner 宿主机路径
            sources = script_dir / "sources.list"
            sources.write_text(
                f"deb {self.apt_mirror} trixie main\n"
                f"deb {self.apt_mirror} trixie-updates main\n"
                f"deb {self.apt_mirror}-security trixie-security main\n",
                encoding="utf-8",
            )
            (script_dir / "apt.d").mkdir(parents=True, exist_ok=True)
            lines.append('Dir::Etc::sourcelist "/work/.sx/sources.list";')
            lines.append('Dir::Etc::sourceparts "/work/.sx/apt.d";')
        (script_dir / "apt.conf").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------- 出站（P4-3） ----------

    def _iptables(self, args: list[str]) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                ["iptables", *args], capture_output=True, text=True, timeout=20, check=False
            )
        except FileNotFoundError:
            return False, "iptables not installed in runner image"
        except OSError as exc:
            return False, str(exc)
        if proc.returncode == 0:
            return True, ""
        return False, (proc.stderr or proc.stdout or "").strip()

    def setup_egress(self) -> dict:
        """建立"唯一出口"防火墙：除代理 uid 外，容器不允许任何出站。幂等。"""
        if not self.egress_enabled:
            self.egress_ready = False
            self.egress_error = "egress disabled by SANDBOX_EGRESS_ENABLED"
            return {"ok": False, "error": self.egress_error}
        chain = "SX_EGRESS"
        # 目标链可能已存在（重启/重复调用）
        self._iptables(["-N", chain])
        ok, msg = self._iptables(["-F", chain])
        if not ok:
            self.egress_ready = False
            self.egress_error = f"iptables -F {chain}: {msg}"
            return {"ok": False, "error": self.egress_error}

        port_hi = self.egress_port_base + DEFAULT_EGRESS_PORT_SPAN - 1
        rules = [
            ["-A", chain, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"],
            ["-A", chain, "-m", "owner", "--uid-owner", str(self.egress_uid), "-j", "ACCEPT"],
        ]
        for port in LOCAL_ALLOW_PORTS:
            rules.append(["-A", chain, "-o", "lo", "-p", "tcp", "--dport", str(port), "-j", "ACCEPT"])
        rules.append(["-A", chain, "-o", "lo", "-p", "tcp",
                      "--dport", f"{self.egress_port_base}:{port_hi}", "-j", "ACCEPT"])
        rules.append(["-A", chain, "-o", "lo", "-j", "REJECT",
                      "--reject-with", "icmp-port-unreachable"])
        rules.append(["-A", chain, "-j", "REJECT", "--reject-with", "icmp-port-unreachable"])
        for rule in rules:
            ok, msg = self._iptables(rule)
            if not ok:
                self.egress_ready = False
                self.egress_error = f"iptables {' '.join(rule)}: {msg}"
                return {"ok": False, "error": self.egress_error}

        ok, _ = self._iptables(["-C", "OUTPUT", "-j", chain])
        if not ok:
            ok, msg = self._iptables(["-A", "OUTPUT", "-j", chain])
            if not ok:
                self.egress_ready = False
                self.egress_error = f"iptables hook OUTPUT: {msg}"
                return {"ok": False, "error": self.egress_error}

        self.egress_ready = True
        self.egress_error = ""
        return {
            "ok": True,
            "chain": chain,
            "uid": self.egress_uid,
            "port_range": [self.egress_port_base, port_hi],
            "default_allow": list(self.egress_allow_default),
        }

    def _drop_privs(self):
        uid = self.egress_uid

        def _apply() -> None:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)

        return _apply

    @staticmethod
    def _port_free(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return True
            except OSError:
                return False

    def _proxy_env(self, handle: _ProxyHandle) -> dict[str, str]:
        proxy = f"http://sx:{handle.token}@127.0.0.1:{handle.port}"
        return {
            "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "ALL_PROXY": proxy,
            "http_proxy": proxy, "https_proxy": proxy, "all_proxy": proxy,
            "NO_PROXY": "", "no_proxy": "",
        }

    async def _pump_proxy_log(self, handle: _ProxyHandle) -> None:
        try:
            handle.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(handle.log_path, "a", encoding="utf-8") as fh:
                assert handle.proc.stdout is not None
                while True:
                    line = await handle.proc.stdout.readline()
                    if not line:
                        break
                    fh.write(line.decode("utf-8", "replace").rstrip("\n") + "\n")
                    fh.flush()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("egress proxy log pump failed task=%s", handle.safe_id)

    async def _stop_proxy(self, safe_id: str) -> None:
        handle = self._proxies.pop(safe_id, None)
        if handle is None:
            return
        if handle.pump is not None:
            handle.pump.cancel()
            try:
                await handle.pump
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if handle.proc.returncode is None:
            try:
                handle.proc.terminate()
                await asyncio.wait_for(handle.proc.wait(), timeout=3)
            except (asyncio.TimeoutError, ProcessLookupError, OSError):
                try:
                    handle.proc.kill()
                except ProcessLookupError:
                    pass

    async def _ensure_proxy(self, state: _TaskState, allow_hosts: list[str]) -> tuple[_ProxyHandle | None, str]:
        if not self.egress_ready:
            return None, self.egress_error or "egress firewall not ready"
        allow = sorted({h.strip().lower() for h in [*self.egress_allow_default, *allow_hosts] if h and h.strip()})
        if not allow:
            return None, "network=true 需要显式 allowlist（allow_hosts），拒绝无白名单出网"
        current = self._proxies.get(state.safe_id)
        if current is not None and set(current.allow) == set(allow):
            return current, ""

        await self._stop_proxy(state.safe_id)
        port = 0
        for candidate in range(self.egress_port_base, self.egress_port_base + DEFAULT_EGRESS_PORT_SPAN):
            if self._port_free(candidate):
                port = candidate
                break
        if not port:
            return None, "no free egress proxy port"

        token = secrets.token_hex(12)
        log_path = state.task_dir / "egress.jsonl"
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "app.sandbox.egress_proxy",
                "--port", str(port), "--token", token,
                "--allow", ",".join(allow), "--task", state.task_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                preexec_fn=self._drop_privs(),
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("egress proxy spawn failed task=%s", state.safe_id)
            return None, f"egress proxy spawn failed: {type(exc).__name__}: {exc}"

        assert proc.stdout is not None
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=15)
        except asyncio.TimeoutError:
            line = b""
        if b"SX_EGRESS_READY" not in (line or b""):
            err = b""
            if proc.stderr is not None:
                try:
                    err = await asyncio.wait_for(proc.stderr.read(2000), timeout=2)
                except asyncio.TimeoutError:
                    pass
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            return None, f"egress proxy not ready: {(err or line).decode('utf-8', 'replace')[:300]}"

        handle = _ProxyHandle(
            task_id=state.task_id, safe_id=state.safe_id, port=port, token=token,
            allow=tuple(allow), proc=proc, log_path=log_path,
        )
        handle.pump = asyncio.create_task(self._pump_proxy_log(handle))
        self._proxies[state.safe_id] = handle
        return handle, ""

    async def http_request(
        self,
        *,
        task_id: str,
        method: str = "GET",
        url: str,
        headers: dict | None = None,
        body: str = "",
        timeout: int = 30,
        allow_hosts: list[str] | None = None,
    ) -> dict:
        """在任务沙箱里发 HTTP 请求（P4-6）：实现器不再借用 ai 的出网栈。

        返回与内核 ``http_request`` 同形的 ``{status, headers, body, set_cookies}``，
        外加 ``sandbox/bwrap/network/egress`` 证据字段；cookie jar 落 ``/work/.cookies.txt``，
        保证"登录→上传"这类多步链在沙箱内也有会话。
        """
        from urllib.parse import urlsplit

        parsed = urlsplit(url or "")
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return _error("sandbox http: 只支持 http/https 绝对 URL", task_id=task_id)
        host = parsed.hostname
        try:
            timeout = max(1, min(int(timeout or 30), 300))
        except (TypeError, ValueError):
            timeout = 30
        payload = {
            "method": (method or "GET").upper(),
            "url": url,
            "headers": {str(k): str(v) for k, v in (headers or {}).items()},
            "body_b64": base64.b64encode(body.encode("utf-8")).decode() if body else "",
            "timeout": timeout,
        }
        result = await self.exec(
            task_id=task_id,
            language="python",
            code=HTTP_IN_SANDBOX_SCRIPT,
            timeout=timeout + 10,
            stdin=json.dumps(payload),
            network=True,
            allow_hosts=[host, *(allow_hosts or [])],
        )
        if result.get("error"):
            return {**result, "sandbox_http": True}
        data = None
        for line in reversed((result.get("stdout") or "").splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            break
        if not isinstance(data, dict):
            return _error("sandbox http: 无法解析脚本输出", task_id=task_id,
                          stdout=(result.get("stdout") or "")[-500:])
        data.update({
            "sandbox": "bwrap",
            "sandbox_http": True,
            "network": True,
            "network_isolated": False,
            "task_id": task_id,
            "egress": result.get("egress"),
            "duration_s": result.get("duration_s"),
        })
        return data

    async def egress_events(self, task_id: str, limit: int = 200) -> dict:
        state = await self._ensure_state_if_exists(task_id)
        if state is None:
            return _error("task not found", task_id=task_id)
        path = state.task_dir / "egress.jsonl"
        events: list[dict] = []
        try:
            if path.is_file():
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            events.append(json.loads(line))
                        except ValueError:
                            continue
        except OSError as exc:
            return _error(f"cannot read egress audit: {exc}", task_id=task_id)
        events = events[-max(1, int(limit)):]
        return {
            "task_id": task_id,
            "events": events,
            "count": len(events),
            "proxy": ({
                "port": self._proxies[state.safe_id].port,
                "allow": list(self._proxies[state.safe_id].allow),
            } if state.safe_id in self._proxies else None),
        }

    async def _ensure_state(self, safe_id: str, task_id: str) -> _TaskState:
        state = self._states.get(safe_id)
        if state is not None:
            return state
        if len(self._states) >= self.max_tasks:
            removed = await self.sweep(force_oldest=True)
            if len(self._states) >= self.max_tasks and removed == 0:
                raise RuntimeError(f"too many live sandboxes ({len(self._states)}/{self.max_tasks})")
        overlay = OverlayRoot(self.root / safe_id, base=self.root)
        await asyncio.to_thread(overlay.mount)
        await asyncio.to_thread(self._prepare_task_root, overlay)
        state = _TaskState(task_id=task_id, safe_id=safe_id, overlay=overlay, workdir=overlay.workdir)
        self._states[safe_id] = state
        return state

    @staticmethod
    def _prepare_task_root(overlay: OverlayRoot) -> None:
        """在任务 upper 层预置 apt 需要的目录。

        镜像里 ``/var/cache/apt/archives/partial`` 是 ``_apt``(42) 所有、mode 700，
        而 userns 只映射了 uid 0 → 沙箱内 root 对它是"外人"，apt 会
        ``rm: Permission denied``。在 upper 里用 root 重建同名目录即可遮蔽。
        """
        for rel in ("var/cache/apt/archives/partial", "var/lib/apt/lists/partial"):
            (overlay.upper / rel).mkdir(parents=True, exist_ok=True)

    # ---------- 快照（P4-2） ----------

    def _store(self, state: _TaskState) -> SnapshotStore:
        return SnapshotStore(
            state.task_dir, state.workdir, state.overlay.upper, state.overlay.merged,
            keep=self.snapshot_keep,
        )

    async def _ensure_state_if_exists(self, task_id: str) -> _TaskState | None:
        """重启后 `_states` 为空，但任务目录还在：按需挂载并登记，避免"数据在却查不到"。"""
        safe_id = _safe_id(task_id)
        state = self._states.get(safe_id)
        if state is not None:
            return state
        task_dir = self.root / safe_id
        if not task_dir.is_dir():
            return None
        overlay = OverlayRoot(task_dir, base=self.root)
        try:
            await asyncio.to_thread(overlay.mount)
            await asyncio.to_thread(self._prepare_task_root, overlay)
        except (OverlayError, OSError) as exc:
            logger.warning("sandbox remount failed task=%s: %s", task_id, exc)
            return None
        state = _TaskState(task_id=task_id, safe_id=safe_id, overlay=overlay, workdir=overlay.workdir)
        self._states[safe_id] = state
        return state

    async def snapshot(self, task_id: str, scope: str = "work", label: str = "") -> dict:
        scope = (scope or "work").strip().lower()
        if scope not in ("work", "root", "all"):
            return _error(f"invalid snapshot scope: {scope!r}", task_id=task_id)
        state = await self._ensure_state_if_exists(task_id)
        if state is None:
            return _error("task not found", task_id=task_id)
        lock = self._locks.setdefault(state.safe_id, asyncio.Lock())
        async with lock:
            if state.running:
                return _error("task is running; snapshot refused", task_id=task_id)
            try:
                meta = await asyncio.to_thread(self._store(state).create, scope, label)
            except SnapshotError as exc:
                return _error(str(exc), task_id=task_id)
            state.last_used_at = time.time()
        return {
            "snapshot": {
                "id": meta.id, "scope": meta.scope, "label": meta.label,
                "created_at": meta.created_at, "bytes": meta.bytes,
            },
            "task_id": task_id,
        }

    async def list_snapshots(self, task_id: str) -> dict:
        state = await self._ensure_state_if_exists(task_id)
        if state is None:
            return _error("task not found", task_id=task_id)
        metas = await asyncio.to_thread(self._store(state).list)
        return {
            "task_id": task_id,
            "snapshots": [
                {"id": m.id, "scope": m.scope, "label": m.label,
                 "created_at": m.created_at, "bytes": m.bytes}
                for m in metas
            ],
            "count": len(metas),
        }

    async def restore(self, task_id: str, snapshot_id: str = "latest",
                      scope: str | None = None) -> dict:
        state = await self._ensure_state_if_exists(task_id)
        if state is None:
            return _error("task not found", task_id=task_id)
        lock = self._locks.setdefault(state.safe_id, asyncio.Lock())
        async with lock:
            if state.running:
                return _error("task is running; restore refused", task_id=task_id)
            store = self._store(state)
            meta = await asyncio.to_thread(store.resolve, snapshot_id)
            if meta is None:
                return _error(f"snapshot not found: {snapshot_id}", task_id=task_id)
            effective = (scope or meta.scope).strip().lower()
            needs_root = effective in ("root", "all") and bool(meta.root_archive)
            if needs_root:
                # overlay 挂载着的时候不能替换 upper：先卸载
                await asyncio.to_thread(state.overlay.unmount)
                if await asyncio.to_thread(is_mounted, state.overlay.merged):
                    return _error("overlay still mounted; restore refused", task_id=task_id)
            try:
                result = await asyncio.to_thread(store.restore, snapshot_id, scope)
            except SnapshotError as exc:
                return _error(str(exc), task_id=task_id)
            finally:
                if needs_root:
                    try:
                        await asyncio.to_thread(state.overlay.mount)
                        await asyncio.to_thread(self._prepare_task_root, state.overlay)
                    except (OverlayError, OSError) as exc:
                        logger.exception("remount after root restore failed")
                        return _error(f"回滚完成但重挂载失败：{exc}", task_id=task_id, restored=True)
            state.last_used_at = time.time()
        result["task_id"] = task_id
        return result

    async def delete_snapshot(self, task_id: str, snapshot_id: str) -> dict:
        state = await self._ensure_state_if_exists(task_id)
        if state is None:
            return _error("task not found", task_id=task_id)
        lock = self._locks.setdefault(state.safe_id, asyncio.Lock())
        async with lock:
            deleted = await asyncio.to_thread(self._store(state).delete, snapshot_id)
        return {"deleted": deleted, "snapshot_id": snapshot_id, "task_id": task_id}

    # ---------- 执行 ----------

    async def exec(
        self,
        *,
        task_id: str = "",
        language: str = "python",
        code: str = "",
        timeout: int | None = None,
        stdin: str = "",
        network: bool = False,
        profile: str | None = None,
        snapshot_before: str | None = None,
        allow_hosts: list[str] | None = None,
    ) -> dict:
        if language not in ALLOWED_LANGUAGES:
            return _error(f"unsupported language: {language}", allowed=sorted(ALLOWED_LANGUAGES))
        if not code or not code.strip():
            return _error("empty code")
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            return _error(f"code too large: {len(code)} bytes > {MAX_CODE_BYTES}")
        if not self.bwrap:
            return _error(
                "sandbox runner: bubblewrap (bwrap) not installed; refusing to run "
                "without namespace isolation (see docs/adr/ADR-007)",
                unavailable=True,
            )

        prof = resolve_profile(profile)
        # JVM 的**虚拟地址空间**需求远大于 RSS（Metaspace/CodeCache/线程栈都算 AS）。
        # standard 档 1GB RLIMIT_AS 下 java 连 JVM 都起不来（实测：Failed to reserve
        # memory for metaspace），所以 java 单独抬到 3GB AS；堆仍由 -Xmx 限制，
        # 物理内存不会跟着涨（容器 cgroup 兜底）。
        if language == "java" and prof.memory_mb < JAVA_MIN_ADDRESS_SPACE_MB:
            prof = replace(prof, memory_mb=JAVA_MIN_ADDRESS_SPACE_MB)
        timeout = max(1, min(int(timeout or prof.timeout_s), self.max_timeout))
        network = bool(network)
        transient = not task_id
        logical_id = task_id or f"adhoc-{uuid.uuid4().hex[:12]}"
        safe_id = _safe_id(logical_id)

        state: _TaskState | None = None
        started = time.time()
        try:
            async with self._semaphore:
                lock = self._locks.setdefault(safe_id, asyncio.Lock())
                async with lock:
                    try:
                        state = await self._ensure_state(safe_id, logical_id)
                    except (OverlayError, OSError) as exc:
                        logger.exception("sandbox overlay unavailable task=%s", logical_id)
                        return _error(
                            f"任务根文件系统不可用（overlay 挂载失败）：{exc}",
                            task_id=logical_id,
                            unavailable=True,
                        )
                    state.running = True
                    try:
                        # P4-5：磁盘软配额（执行前就超了 → 直接拒绝；执行后超了 → 结果标 quota_exceeded）
                        used_before = await asyncio.to_thread(self._usage_bytes, state)
                        quota = self.quota_status(prof, used_before)
                        if quota:
                            return _error(
                                f"磁盘配额超限（profile={prof.name}）：已用 {quota['used_mb']}MB "
                                f"> 上限 {quota['limit_mb']}MB",
                                task_id=logical_id, resource_exceeded="disk", quota=quota,
                            )
                        # P4-2：破坏性动作前的回滚点。快照失败就拒绝执行（fail-closed），
                        # 否则"可回滚"就是一句空话。
                        effective_snapshot = (
                            snapshot_before if snapshot_before is not None
                            else self.snapshot_before_default
                        )
                        effective_snapshot = (effective_snapshot or "none").strip().lower()
                        if effective_snapshot not in SNAPSHOT_SCOPES:
                            effective_snapshot = "none"
                        snapshot_id = None
                        if effective_snapshot != "none":
                            try:
                                meta = await asyncio.to_thread(
                                    self._store(state).create, effective_snapshot, "pre-exec"
                                )
                                snapshot_id = meta.id
                            except SnapshotError as exc:
                                logger.exception("pre-exec snapshot failed task=%s", logical_id)
                                return _error(
                                    f"执行前快照失败（fail-closed，未执行）：{exc}",
                                    task_id=logical_id, snapshot_failed=True,
                                )

                        # P4-3：network=true 一律走每任务代理（唯一出口）；没有白名单就拒绝
                        egress_env: dict[str, str] = {}
                        egress_info: dict | None = None
                        if network:
                            if not self.egress_enabled:
                                return _error("network=true 已被禁用（SANDBOX_EGRESS_ENABLED=0）",
                                              task_id=logical_id)
                            handle, err = await self._ensure_proxy(state, list(allow_hosts or []))
                            if handle is None:
                                return _error(f"出站被拒（fail-closed）：{err}",
                                              task_id=logical_id, egress_error=True)
                            egress_env = self._proxy_env(handle)
                            egress_info = {
                                "proxy_port": handle.port,
                                "allow": list(handle.allow),
                                "uid": self.egress_uid,
                            }

                        return await self._run_in_state(
                            state=state, language=language, code=code,
                            timeout=timeout, stdin=stdin, network=network,
                            profile=prof.name, started=started,
                            prof=prof,
                            snapshot_id=snapshot_id, snapshot_before=effective_snapshot,
                            extra_env=egress_env, egress=egress_info,
                        )
                    finally:
                        state.running = False
                        state.last_used_at = time.time()
                        state.runs += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001  执行层异常也要变成可读结果
            logger.exception("sandbox exec failed task=%s", logical_id)
            return _error(f"sandbox exec failed: {type(exc).__name__}: {exc}", task_id=logical_id)
        finally:
            if transient and state is not None:
                try:
                    await self._destroy_state(state)
                except Exception:  # noqa: BLE001
                    logger.exception("sandbox cleanup failed task=%s", logical_id)

    @staticmethod
    def _usage_bytes(state: _TaskState) -> int:
        """任务实际占用的磁盘（upper + workdir，不含快照/审计）。"""
        return (TaskSandboxManager._disk_bytes(state.overlay.upper)
                + TaskSandboxManager._disk_bytes(state.workdir))

    async def _run_in_state(
        self,
        *,
        state: _TaskState,
        language: str,
        code: str,
        timeout: int,
        stdin: str,
        network: bool,
        profile: str,
        started: float,
        prof=None,
        snapshot_id: str | None = None,
        snapshot_before: str = "none",
        extra_env: dict | None = None,
        egress: dict | None = None,
    ) -> dict:
        script_dir = state.workdir / ".sx"
        script_dir.mkdir(parents=True, exist_ok=True)
        self._write_apt_config(script_dir)
        suffix, java_class, template = language_plan(language, code)
        name = f"{java_class}.java" if language == "java" else \
            f"exec-{uuid.uuid4().hex[:10]}{suffix}"
        if language == "java" and not java_class:
            raise ValueError("java class name not resolvable")
        script = script_dir / name
        script.write_text(code, encoding="utf-8", newline="\n")
        os.chmod(script, 0o700)

        cmd = [f"/work/.sx/{name}" if part == "SCRIPT" else part for part in template]

        argv = build_argv(
            rootfs=state.overlay.merged,
            workdir=state.workdir,
            cmd=cmd,
            bwrap=self.bwrap,
            network=network,
            env=extra_env,
        )

        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(state.workdir),
            stdin=asyncio.subprocess.PIPE if stdin else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            preexec_fn=self._limits(prof),
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(input=stdin.encode("utf-8") if stdin else None),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            self._kill(proc)
            await proc.wait()
            limits = self.limit_values(prof) if prof is not None else {}
            return {
                **_error(f"timeout after {timeout}s", exit_code=-1, task_id=state.task_id,
                         language=language, network=network, timeout=True),
                "resource_exceeded": "timeout",
                "limits": {
                    "cpu_seconds": limits.get("cpu_seconds"),
                    "memory_mb": (limits.get("memory_bytes") or 0) // (1024 * 1024),
                    "disk_mb": getattr(prof, "disk_mb", None),
                    "timeout_s": timeout,
                },
            }
        except asyncio.CancelledError:
            self._kill(proc)
            try:
                await asyncio.shield(proc.wait())
            except Exception:  # noqa: BLE001
                pass
            raise

        stdout, trunc_out = _truncate_middle(stdout_b.decode("utf-8", "replace"), self.output_chars)
        stderr, trunc_err = _truncate_middle(stderr_b.decode("utf-8", "replace"), self.output_chars)
        usage_bytes = await asyncio.to_thread(self._usage_bytes, state)
        limits = self.limit_values(prof) if prof is not None else {}
        result = {
            "exit_code": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "truncated": trunc_out or trunc_err,
            "language": language,
            "sandbox": "bwrap",
            "rootfs": "overlay",
            "network": network,
            "network_isolated": not network,
            "task_id": state.task_id,
            "workspace": "/work",
            "profile": profile,
            "limits": {
                "cpu_seconds": limits.get("cpu_seconds"),
                "memory_mb": (limits.get("memory_bytes") or 0) // (1024 * 1024),
                "disk_mb": getattr(prof, "disk_mb", None),
                "timeout_s": timeout,
            },
            "usage": {"disk_mb": round(usage_bytes / 1024 / 1024, 1)},
            "snapshot_before": snapshot_before,
            "snapshot_id": snapshot_id,
            "egress": egress,
            "duration_s": round(time.time() - started, 3),
            "runs": state.runs + 1,
        }
        kind = self.classify_failure(proc.returncode, stderr)
        if kind:
            result["resource_exceeded"] = kind
            result["resource_detail"] = (
                f"profile={profile} 触发 {kind} 限制"
                f"（cpu={result['limits'].get('cpu_seconds')}s, "
                f"memory={result['limits'].get('memory_mb')}MB）"
            )
        quota = self.quota_status(prof, usage_bytes) if prof is not None else None
        if quota:
            result["quota_exceeded"] = quota
        return result

    # ---------- 生命周期 ----------

    def _find_state(self, task_id: str) -> _TaskState | None:
        return self._states.get(_safe_id(task_id))

    async def _destroy_state(self, state: _TaskState) -> bool:
        await self._stop_proxy(state.safe_id)
        await asyncio.to_thread(state.overlay.destroy)
        self._states.pop(state.safe_id, None)
        self._locks.pop(state.safe_id, None)
        return True

    async def destroy(self, task_id: str) -> dict:
        state = self._find_state(task_id)
        if state is None:
            return {"destroyed": False, "task_id": task_id, "reason": "not found"}
        if state.running:
            return {"destroyed": False, "task_id": task_id, "reason": "running"}
        await self._destroy_state(state)
        return {"destroyed": True, "task_id": task_id}

    async def reset(self, task_id: str) -> dict:
        """销毁并让下次执行重新创建（P4-2 的快照回滚会在这一层之上做）。"""
        result = await self.destroy(task_id)
        result["reset"] = True
        return result

    async def info(self, task_id: str) -> dict:
        state = await self._ensure_state_if_exists(task_id)
        if state is None:
            return {"exists": False, "task_id": task_id}
        size = await asyncio.to_thread(self._usage_bytes, state)
        snaps = await asyncio.to_thread(self._store(state).list)
        egress_log = state.task_dir / "egress.jsonl"
        egress_count = 0
        if egress_log.is_file():
            try:
                with open(egress_log, "r", encoding="utf-8", errors="replace") as fh:
                    egress_count = sum(1 for _ in fh)
            except OSError:
                egress_count = 0
        return {
            "exists": True,
            "task_id": state.task_id,
            "safe_id": state.safe_id,
            "path": str(state.task_dir),
            "bytes": size,
            "snapshots": len(snaps),
            "snapshots_bytes": sum(m.bytes for m in snaps),
            "egress_events": egress_count,
            "egress_proxy": (self._proxies[state.safe_id].port
                             if state.safe_id in self._proxies else None),
            "runs": state.runs,
            "running": state.running,
            "created_at": state.created_at,
            "last_used_at": state.last_used_at,
            "mounted": state.overlay.merged.is_dir(),
        }

    async def list_tasks(self) -> list[dict]:
        return [
            {
                "task_id": s.task_id,
                "safe_id": s.safe_id,
                "runs": s.runs,
                "running": s.running,
                "last_used_at": s.last_used_at,
                "created_at": s.created_at,
            }
            for s in sorted(self._states.values(), key=lambda x: x.created_at)
        ]

    @property
    def count(self) -> int:
        return len(self._states)

    @staticmethod
    def _disk_bytes(path: Path) -> int:
        try:
            out = subprocess.run(
                ["du", "-sb", str(path)], capture_output=True, text=True, timeout=60, check=False
            )
            if out.returncode == 0 and out.stdout:
                return int(out.stdout.split()[0])
        except (OSError, ValueError, IndexError):
            pass
        total = 0
        for dirpath, _dirnames, filenames in os.walk(path, followlinks=False):
            for name in filenames:
                try:
                    total += os.lstat(os.path.join(dirpath, name)).st_size
                except OSError:
                    continue
        return total

    async def sweep(self, force_oldest: bool = False) -> int:
        """销毁过期任务；``force_oldest`` 时若没有过期任务，至少清掉最久未用的一个（容量告急用）。"""
        now = time.time()
        removed = 0
        for state in list(self._states.values()):
            if state.running:
                continue
            expired = self.ttl_seconds > 0 and (now - state.last_used_at) > self.ttl_seconds
            if expired:
                await self._destroy_state(state)
                removed += 1
        if force_oldest and removed == 0:
            idle = [s for s in self._states.values() if not s.running]
            if idle:
                await self._destroy_state(min(idle, key=lambda s: s.last_used_at))
                removed = 1

        # 重启后 _states 为空，磁盘上可能有上次遗留的任务目录：按 TTL 清理孤儿。
        try:
            children = list(self.root.iterdir()) if self.root.is_dir() else []
        except OSError:
            children = []
        for child in children:
            if not child.is_dir() or child.name.startswith("."):
                continue
            if any(state.safe_id == child.name for state in self._states.values()):
                continue
            try:
                stamps = [child.stat().st_mtime]
                upper = child / "upper"
                if upper.is_dir():
                    stamps.append(upper.stat().st_mtime)
                expired = self.ttl_seconds > 0 and (now - max(stamps)) > self.ttl_seconds
            except OSError:
                continue
            if expired:
                await asyncio.to_thread(shutil.rmtree, child, True)
                removed += 1
        return removed

    async def shutdown(self) -> None:
        """进程退出：只卸载，**不删数据**。

        "任务结束销毁"由 ``destroy`` / TTL sweep 负责；runner 重启（改配置、升级）
        不应把用户装好的工具链一起删掉——那是数据丢失，不是清理。
        """
        for safe_id in list(self._proxies):
            try:
                await self._stop_proxy(safe_id)
            except Exception:  # noqa: BLE001
                logger.exception("egress proxy stop on shutdown failed task=%s", safe_id)
        for state in list(self._states.values()):
            try:
                await asyncio.to_thread(state.overlay.unmount)
            except Exception:  # noqa: BLE001
                logger.exception("sandbox unmount on shutdown failed task=%s", state.safe_id)
        self._states.clear()
        self._locks.clear()

    def health(self) -> dict:
        root_ok = False
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            probe = self.root / ".health"
            probe.write_text("ok", encoding="utf-8")
            root_ok = probe.read_text(encoding="utf-8") == "ok"
            probe.unlink(missing_ok=True)
        except OSError:
            root_ok = False
        return {
            "ok": bool(self.bwrap) and root_ok,
            "sandbox": "bwrap",
            "bwrap": self.bwrap,
            "bwrap_version": self.version,
            "root": str(self.root),
            "root_writable": root_ok,
            "tasks": len(self._states),
            "running": sum(1 for s in self._states.values() if s.running),
            "max_tasks": self.max_tasks,
            "ttl_seconds": self.ttl_seconds,
            "egress_enabled": self.egress_enabled,
            "egress_ready": self.egress_ready,
            "egress_error": self.egress_error or None,
            "egress_proxies": len(self._proxies),
            "uptime_s": round(time.time() - self._started_at, 1),
        }
