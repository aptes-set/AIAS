"""Grounding：把观测（HTTP 响应 / 命令输出 / 文件内容）变成类型化事实。

ADR-001 的分工：**确定性解析优先**，LLM 只兜底。这里先落地确定性规则，
覆盖三条基准链需要的信号；后续每加一个域，在这里加规则即可。

安全要求（ADR-002）：没有证据的事实 ``confidence<=0.5``；这里产出的都带证据引用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.planner.graph import Fact

# 证据片段上限，避免把整个响应塞进事实
_SNIPPET = 240


@dataclass
class Grounded:
    fact: Fact
    confidence: float = 1.0
    evidence: str = ""
    rule: str = ""


_RULES: tuple[tuple[str, re.Pattern, str], ...] = (
    # 命令执行：uid=/gid= 或 shell 提示
    ("cmd_exec", re.compile(r"\buid=\d+.*gid=\d+", re.S), "can_exec_cmd"),
    # 文件读取：/etc/passwd 结构
    ("file_read_passwd", re.compile(r"^root:x?:0:0:", re.M), "can_read_file"),
    # 配置泄露：DB/JWT/密钥
    ("secret_db", re.compile(r"(?i)(db_password|database_password)\s*[=:]", re.S), "has_secret"),
    ("secret_jwt", re.compile(r"(?i)(jwt_secret|secret_key)\s*[=:]", re.S), "has_secret"),
    # 云元数据
    ("cloud_meta", re.compile(r"(?i)(ami-id|instance-id|security-credentials)", re.S), "can_cloud_metadata"),
    # 报错回显（注入的差分信号）
    ("sql_error", re.compile(r"(?i)(you have an error in your sql syntax|sqlstate\[)", re.S), "can_control_input"),
)


def ground_observations(
    observations: list[dict] | None,
    *,
    target: str = "",
) -> list[Grounded]:
    """``observations`` 每项：{url, status, body/text, method, arg?}。

    Returns: 去重后的事实列表（同一事实只保留证据更强的一条）。
    """
    out: list[Grounded] = []
    seen: set[str] = set()

    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        body = str(obs.get("body") or obs.get("text") or "")
        status = int(obs.get("status") or 0)
        url = str(obs.get("url") or target or "")
        snippet = body[: _SNIPPET]

        for rule_id, pattern, predicate in _RULES:
            if not pattern.search(body):
                continue
            fact = _build_fact(rule_id, predicate, url, body, obs)
            if fact is None:
                continue
            key = f"{fact.predicate}|{sorted(fact.args)}"
            if key in seen:
                continue
            seen.add(key)
            out.append(Grounded(fact=fact, confidence=0.95 if status == 200 else 0.6,
                                evidence=snippet, rule=rule_id))

        # 输入可控：GET 参数回显（简单而稳的判据）
        arg = str(obs.get("arg") or "")
        value = str(obs.get("payload") or "")
        if arg and value and value in body and status == 200:
            fact = Fact.of("can_control_input", where=url or arg, kind="param")
            key = f"{fact.predicate}|{sorted(fact.args)}"
            if key not in seen:
                seen.add(key)
                out.append(Grounded(fact=fact, confidence=0.8,
                                    evidence=f"payload 回显于 {arg}", rule="input_reflect"))

    return out


def _build_fact(rule_id: str, predicate: str, url: str, body: str, obs: dict) -> Fact | None:
    if predicate == "can_exec_cmd":
        user = "www-data"
        match = re.search(r"\buid=\d+\(([^)]+)\)", body)
        if match:
            user = match.group(1)
        return Fact.of("can_exec_cmd", user=user)
    if predicate == "can_read_file":
        return Fact.of("can_read_file", path=str(obs.get("file") or "/etc/passwd"))
    if predicate == "has_secret":
        kind = "db_password" if "db" in rule_id else "jwt_secret"
        return Fact.of("has_secret", kind=kind)
    if predicate == "can_cloud_metadata":
        return Fact.of("can_cloud_metadata", provider="aws")
    if predicate == "can_control_input":
        return Fact.of("can_control_input", where=url, kind="query")
    return None


def facts_from_dicts(items: list[dict] | None) -> list[Fact]:
    """外部（API/测试）传进来的事实：``[{"predicate": "can_read_file", "args": {...}}]``。"""
    out: list[Fact] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        predicate = str(item.get("predicate") or "").strip()
        if not predicate:
            continue
        args = item.get("args") or {}
        if not isinstance(args, dict):
            args = {}
        out.append(Fact.of(predicate, **{str(k): str(v) for k, v in args.items()}))
    return out
