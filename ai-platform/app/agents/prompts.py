"""反向假设生成 prompt（CP-2 · 1.8）。

思路：正向假设容易"自我确认"，所以每条信号同时生成**反证分支**——
"如果这不是漏洞，应该观测到什么？" 反证分支失败（fail）反而是正向证据。

产出严格 JSON，解析后直接变成 `Branch`（branch_type / hypothesis / tool / args），
交给 `ExploitAgent` 执行、`BranchIntegrator` 整合。

无 LLM 时用 `fallback_branches()` 的确定性规则兜底，保证离线也能出分支。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from app.agents.branches import Branch, new_branch

REVERSE_HYPOTHESIS_SYSTEM = (
    "You are a security testing AI assistant. Always respond with valid JSON only, "
    "no markdown fences, no explanation."
)

REVERSE_HYPOTHESIS_PROMPT = """你是一名渗透测试规划 Agent。下面是一条来自侦察/执行阶段的观测信号：

{signal}

请生成最多 {max_branches} 条**验证分支**。每条分支必须是一个**正向命题**：
"参数/路径 X 存在 Y 漏洞"，不要写成"这不是漏洞"。

每条分支必须：
1) 给出可执行的一次 HTTP 请求（tool 固定为 http_request，args 含 method/url/headers/body 中必要字段）；
2) **args.expect 必填**，描述"**漏洞存在时**响应应满足的条件"，必须能从响应机械判定
   （status / status_in / contains / not_contains）。例如报错型 SQLi：
   {{"status": 500, "contains": ["SQL syntax"]}}；
3) hypothesis 必须与 expect 同向（expect 命中 = 漏洞存在 = success）；
4) 说明"反证成立"（没洞）与"反证不成立"（有洞）分别预期什么，仅作解释，不参与判定；
5) 不得编造观测里没有出现的域名、路径、参数名。

只输出严格 JSON：
{{
  "branches": [
    {{
      "branch_type": "injection | authz | concurrency | business_logic | protocol | credential | other",
      "hypothesis": "一句话假设",
      "falsification_test": "这条请求验证什么",
      "expected_if_false": "没洞时应看到什么",
      "expected_if_true": "有洞时应看到什么",
      "tool": "http_request",
      "args": {{
        "method": "GET",
        "url": "http://...",
        "expect": {{"status": 500, "contains": ["SQL syntax"]}}
      }},
      "mechanism_pattern_id": "可选的机制库 id"
    }}
  ]
}}

不要输出 JSON 以外的任何内容。"""


def render_reverse_hypotheses(signal: str | dict[str, Any], max_branches: int = 3) -> str:
    if not isinstance(signal, str):
        signal = json.dumps(signal, ensure_ascii=False, indent=2)
    return REVERSE_HYPOTHESIS_PROMPT.format(signal=signal, max_branches=max_branches)


def parse_branches(payload: Any, *, default_type: str = "other") -> list[Branch]:
    """把 LLM 返回（dict / JSON 字符串）解析成 Branch 列表；坏数据跳过不抛。"""
    data = payload
    if isinstance(data, str):
        data = _extract_json(data)
    if not isinstance(data, dict):
        return []
    raw = data.get("branches")
    if not isinstance(raw, list):
        return []

    out: list[Branch] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        args = item.get("args")
        if not isinstance(args, dict):
            args = {}
        # 容错：expect 可能被写在分支根上
        if not isinstance(args.get("expect"), dict):
            root_expect = item.get("expect")
            if isinstance(root_expect, dict):
                args = {**args, "expect": root_expect}
        out.append(
            new_branch(
                str(item.get("branch_type") or default_type),
                str(item.get("hypothesis") or ""),
                tool=item.get("tool") or None,
                args=args,
                mechanism_pattern_id=item.get("mechanism_pattern_id"),
                notes=str(item.get("falsification_test") or ""),
            )
        )
    return out[:10]


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except Exception:  # noqa: BLE001
        pass
    m = re.search(r"```json\s*(.*?)```", text, re.S)
    if m:
        try:
            v = json.loads(m.group(1))
            return v if isinstance(v, dict) else {}
        except Exception:  # noqa: BLE001
            pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            v = json.loads(m.group())
            return v if isinstance(v, dict) else {}
        except Exception:  # noqa: BLE001
            pass
    return {}


# ---- 无 LLM 兜底 ----

_HINTS: list[tuple[str, str]] = [
    ("sql", "injection"),
    ("syntax", "injection"),
    ("quote", "injection"),
    ("注入", "injection"),
    ("order", "authz"),
    ("user_id", "authz"),
    ("越权", "authz"),
    ("并发", "concurrency"),
    ("concurrent", "concurrency"),
    ("重复", "concurrency"),
    ("价格", "business_logic"),
    ("退款", "business_logic"),
    ("coupon", "business_logic"),
    ("redis", "protocol"),
    ("smb", "protocol"),
    ("ldap", "protocol"),
    ("password", "credential"),
    ("口令", "credential"),
]


def fallback_branches(signal: str | dict[str, Any], limit: int = 2) -> list[Branch]:
    """确定性兜底：按关键词给出"反证请求"骨架，保证离线有分支可执行。"""
    text = signal if isinstance(signal, str) else json.dumps(signal, ensure_ascii=False)
    low = text.lower()
    url = _first_url(text) or "http://target/"

    branch_type = "other"
    for hint, btype in _HINTS:
        if hint in low:
            branch_type = btype
            break

    branches = [
        new_branch(
            branch_type,
            "如果这是漏洞，参数扰动应产生可区分的响应差异",
            tool="http_request",
            args={"method": "GET", "url": url},
            notes="falsification: 基线请求与扰动请求响应一致则视为 fail",
        )
    ]
    if branch_type == "injection":
        branches.append(
            new_branch(
                "injection",
                "布尔盲注反证：AND 1=1 与 AND 1=2 的响应应当不同",
                tool="http_request",
                args={"method": "GET", "url": url},
                notes="falsification: 两者响应长度/内容一致则视为 fail",
            )
        )
    return branches[:limit]


def _first_url(text: str) -> Optional[str]:
    m = re.search(r"https?://[^\s\"'<>]+", text)
    return m.group(0) if m else None
