"""ToolForge（P4-4）：生成 → 回归 → 注册临时工具。

规则（不可妥协）：

1. **必须先过回归**：至少 1 个用例，全部通过才注册；任一失败 → 不注册，返回失败用例；
2. 工具代码只在**任务沙箱**里执行（`execute_code`，进程/命名空间隔离、默认断网），
   绝不在 ai 进程内 `exec`；
3. 注册是**受审计**的动作：propose / 每个用例 / register / execute / remove 都写
   `data/audit/forge-*.jsonl`；
4. 名字必须是 ``forge_`` 前缀且不与既有工具冲突，注册后 LLM 当轮就能看到它；
5. 注册表落盘到 ``data/forge/registry.json``，重启后按**代码哈希**校验后恢复。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from app.kernel import ToolSpec, register, registered_names, unregister
from app.security import audit

logger = logging.getLogger(__name__)

NAME_RE = re.compile(r"^forge_[a-z][a-z0-9_]{2,40}$")
ALLOWED_LANGUAGES = ("python", "bash")
MAX_CODE_BYTES = 60_000
MAX_CASES = 20
DEFAULT_CASE_TIMEOUT = 60


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class ForgeCase:
    name: str
    stdin: str = ""
    expect_exit: int = 0
    expect_stdout_contains: str = ""
    expect_stdout_regex: str = ""
    timeout: int = DEFAULT_CASE_TIMEOUT

    @classmethod
    def parse(cls, data: dict, index: int) -> "ForgeCase":
        if not isinstance(data, dict):
            raise ValueError(f"case[{index}] 必须是对象")
        try:
            timeout = int(data.get("timeout") or DEFAULT_CASE_TIMEOUT)
        except (TypeError, ValueError):
            timeout = DEFAULT_CASE_TIMEOUT
        return cls(
            name=str(data.get("name") or f"case-{index + 1}"),
            stdin=str(data.get("stdin") or ""),
            expect_exit=int(data.get("expect_exit", 0)),
            expect_stdout_contains=str(data.get("expect_stdout_contains") or ""),
            expect_stdout_regex=str(data.get("expect_stdout_regex") or ""),
            timeout=max(1, min(timeout, 600)),
        )


class ToolForge:
    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory or os.getenv("FORGE_DIR", "data/forge"))
        self.registry_path = self.directory / "registry.json"
        self._tools: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._loaded = False

    # ---------- 持久化 ----------

    async def ensure_loaded(self) -> None:
        if not self._loaded:
            await self.load()

    def _save(self) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            payload = {"version": 1, "tools": list(self._tools.values())}
            tmp = self.registry_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.registry_path)
        except OSError:
            logger.exception("toolforge: 注册表落盘失败")

    async def load(self) -> dict:
        """启动时恢复已注册工具（按代码哈希校验，防篡改/损坏）。"""
        async with self._lock:
            self._loaded = True
            if not self.registry_path.is_file():
                return {"loaded": 0}
            try:
                payload = json.loads(self.registry_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                logger.exception("toolforge: 注册表损坏，跳过加载")
                return {"loaded": 0, "error": "registry corrupt"}
            loaded = 0
            for entry in payload.get("tools") or []:
                try:
                    if not self._valid_entry(entry):
                        logger.warning("toolforge: skip invalid entry %s", entry.get("name"))
                        continue
                    if entry.get("code_sha256") != _sha256(entry["code"]):
                        logger.warning("toolforge: skip hash mismatch %s", entry["name"])
                        audit.record("forge.load_reject", name=entry.get("name"),
                                     rule="forge.hash_mismatch")
                        continue
                    # 同名覆盖：落盘注册表是唯一真值源（forge_ 前缀不会撞内置工具）
                    self._register_runtime(entry)
                    self._tools[entry["name"]] = entry
                    loaded += 1
                except Exception:  # noqa: BLE001  单条坏数据不能拖垮启动
                    logger.exception("toolforge: load entry failed")
            return {"loaded": loaded}

    @staticmethod
    def _valid_entry(entry: dict) -> bool:
        return (
            isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and NAME_RE.match(entry["name"]) is not None
            and isinstance(entry.get("code"), str)
            and entry.get("language") in ALLOWED_LANGUAGES
        )

    # ---------- 生成 / 回归 / 注册 ----------

    async def forge(
        self,
        *,
        name: str,
        description: str,
        code: str,
        cases: list[dict],
        language: str = "python",
        timeout: int = DEFAULT_CASE_TIMEOUT,
        task_id: str = "",
        created_by: str = "agent",
    ) -> dict:
        name = (name or "").strip()
        if not NAME_RE.match(name):
            return {"registered": False, "error": "工具名必须匹配 ^forge_[a-z][a-z0-9_]{2,40}$"}
        if language not in ALLOWED_LANGUAGES:
            return {"registered": False, "error": f"unsupported language: {language}"}
        if not isinstance(code, str) or not code.strip():
            return {"registered": False, "error": "empty code"}
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            return {"registered": False, "error": f"code too large (> {MAX_CODE_BYTES} bytes)"}
        if not isinstance(cases, list) or not cases:
            return {"registered": False, "error": "至少需要 1 个回归用例"}
        if len(cases) > MAX_CASES:
            return {"registered": False, "error": f"用例过多（最多 {MAX_CASES} 个）"}
        try:
            parsed = [ForgeCase.parse(case, i) for i, case in enumerate(cases)]
        except (TypeError, ValueError) as exc:
            return {"registered": False, "error": f"用例格式错误：{exc}"}

        async with self._lock:
            if name in registered_names():
                return {"registered": False, "error": f"工具名已存在：{name}"}
            audit.record("forge.propose", name=name, task_id=task_id or None,
                         language=language, cases=len(parsed),
                         code_sha256=_sha256(code), created_by=created_by)
            results = []
            for case in parsed:
                results.append(await self._run_case(name, language, code, case))
            failures = [r for r in results if not r["ok"]]
            if failures:
                audit.record("forge.reject", name=name, task_id=task_id or None,
                             rule="forge.regression_failed",
                             failed=[f["name"] for f in failures])
                return {
                    "registered": False,
                    "name": name,
                    "error": "回归未通过，工具未注册",
                    "cases": results,
                    "failed": [f["name"] for f in failures],
                }

            entry = {
                "name": name,
                "description": description or name,
                "language": language,
                "code": code,
                "timeout": max(1, min(int(timeout or DEFAULT_CASE_TIMEOUT), 600)),
                "created_at": time.time(),
                "created_by": created_by,
                "code_sha256": _sha256(code),
                "cases": [{"name": c.name, "stdin": c.stdin} for c in parsed],
            }
            self._register_runtime(entry)
            self._tools[name] = entry
            self._save()
            audit.record("forge.register", name=name, task_id=task_id or None,
                         code_sha256=entry["code_sha256"], cases=len(parsed))
            return {
                "registered": True,
                "name": name,
                "cases": results,
                "registered_at": entry["created_at"],
                "note": "已注册为临时工具（仅本进程生命周期 + 落盘恢复）",
            }

    async def _run_case(self, name: str, language: str, code: str, case: ForgeCase) -> dict:
        from app.sandbox.client import execute_code  # 延迟导入：测试可替换

        started = time.time()
        try:
            result = await execute_code(
                task_id="", language=language, code=code,
                timeout=case.timeout, stdin=case.stdin, network=False,
            )
        except Exception as exc:  # noqa: BLE001  沙箱故障也算用例失败（fail-closed）
            result = {"error": f"{type(exc).__name__}: {exc}"}
        stdout = str(result.get("stdout") or "")
        stderr = str(result.get("stderr") or "")
        exit_code = result.get("exit_code")
        ok = True
        reason = ""
        if result.get("error"):
            ok, reason = False, f"sandbox error: {result['error']}"
        elif exit_code != case.expect_exit:
            ok, reason = False, f"exit_code={exit_code} (expected {case.expect_exit})"
        elif case.expect_stdout_contains and case.expect_stdout_contains not in stdout:
            ok, reason = False, f"stdout 不含期望片段: {case.expect_stdout_contains!r}"
        elif case.expect_stdout_regex:
            try:
                if not re.search(case.expect_stdout_regex, stdout):
                    ok, reason = False, f"stdout 不匹配正则: {case.expect_stdout_regex!r}"
            except re.error as exc:
                ok, reason = False, f"正则无效: {exc}"
        detail = {
            "name": case.name,
            "ok": ok,
            "exit_code": exit_code,
            "duration_s": round(time.time() - started, 3),
            "stdout": stdout[:1500],
            "stderr": stderr[:800],
        }
        if reason:
            detail["reason"] = reason
        audit.record("forge.regression", name=name, case=case.name, ok=ok,
                     exit_code=exit_code, reason=reason or None)
        return detail

    # ---------- 运行时注册 ----------

    def _register_runtime(self, entry: dict) -> None:
        name = entry["name"]
        tool_def = dict(entry)

        async def _handler(args: dict, task_id: str = "") -> dict:
            from app.sandbox.client import execute_code

            audit.record("forge.execute", name=name, task_id=task_id or None)
            return await execute_code(
                task_id=task_id or "",
                language=tool_def["language"],
                code=tool_def["code"],
                timeout=int(tool_def.get("timeout") or DEFAULT_CASE_TIMEOUT),
                stdin=json.dumps(args or {}, ensure_ascii=False),
                network=False,
            )

        register(ToolSpec(
            name=name,
            handler=_handler,
            extra=("task_id",),
            risk="medium",
            side_effects="exec",
            domains=("forge",),
            description=entry.get("description") or name,
        ))
        self._attach_schema(entry)

    @staticmethod
    def _attach_schema(entry: dict) -> None:
        """把动态工具挂到 LLM 可见的工具列表上（ALL_TOOLS / TOOL_NAMES）。"""
        try:
            from app.agent import tools as tools_mod
        except Exception:  # noqa: BLE001
            logger.exception("toolforge: cannot attach schema (tools import failed)")
            return
        schema = {
            "type": "function",
            "function": {
                "name": entry["name"],
                "description": (
                    f"{entry.get('description') or entry['name']}"
                    "（ToolForge 临时工具：入参以 JSON 从 stdin 传入，结果看 stdout）"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "input": {"type": "string", "description": "传给脚本 stdin 的 JSON 字符串"},
                    },
                    "required": [],
                },
            },
        }
        tools_mod.ALL_TOOLS[:] = [t for t in tools_mod.ALL_TOOLS
                                  if t.get("function", {}).get("name") != entry["name"]]
        tools_mod.ALL_TOOLS.append(schema)
        tools_mod.TOOL_NAMES.add(entry["name"])

    # ---------- 销毁 ----------

    async def remove(self, name: str, *, reason: str = "manual") -> dict:
        async with self._lock:
            if name not in self._tools:
                return {"removed": False, "error": "not found"}
            self._tools.pop(name, None)
            unregister(name)
            self._detach_schema(name)
            self._save()
            audit.record("forge.remove", name=name, rule=reason)
            return {"removed": True, "name": name}

    @staticmethod
    def _detach_schema(name: str) -> None:
        try:
            from app.agent import tools as tools_mod
        except Exception:  # noqa: BLE001
            return
        tools_mod.ALL_TOOLS[:] = [t for t in tools_mod.ALL_TOOLS
                                  if t.get("function", {}).get("name") != name]
        tools_mod.TOOL_NAMES.discard(name)

    # ---------- 查询 ----------

    def list_tools(self) -> list[dict]:
        return sorted(self._tools.values(), key=lambda t: t.get("created_at", 0), reverse=True)

    def get(self, name: str) -> dict | None:
        return self._tools.get(name)


_forge: ToolForge | None = None


def get_forge() -> ToolForge:
    global _forge
    if _forge is None:
        _forge = ToolForge()
    return _forge


def set_forge(forge: ToolForge | None) -> None:
    """测试用：替换单例。"""
    global _forge
    _forge = forge
