"""P5 Web3 域包：Solidity 静态风险扫描（只读、离线）。

不执行合约、不连链；只做确定性模式匹配，输出行号/规则/风险。
"""
from __future__ import annotations

import re


_RULES = (
    ("solidity.tx_origin_auth", re.compile(r"\btx\.origin\b"), "high",
     "tx.origin 用于授权可被钓鱼绕过"),
    ("solidity.delegatecall", re.compile(r"\.delegatecall\s*\("), "high",
     "delegatecall 可能执行任意逻辑"),
    ("solidity.selfdestruct", re.compile(r"\bselfdestruct\s*\("), "medium",
     "selfdestruct 可销毁合约"),
    ("solidity.unchecked", re.compile(r"\bunchecked\s*\{"), "medium",
     "unchecked 块可能整数溢出"),
    ("solidity.timestamp_random", re.compile(r"\bblock\.timestamp\b"), "medium",
     "时间戳可被矿工影响，不适合随机数"),
    ("solidity.low_level_call", re.compile(r"\.call\s*\{"), "medium",
     "低级 call 需检查返回值/重入"),
)


def scan_solidity(code: str) -> dict:
    text = code or ""
    findings = []
    for rule, pattern, risk, message in _RULES:
        for match in pattern.finditer(text):
            line = text[:match.start()].count("\n") + 1
            findings.append({"rule": rule, "risk": risk, "line": line,
                             "message": message, "evidence": match.group(0)})
    return {"findings": findings, "count": len(findings),
            "risk": _risk(findings)}


def _risk(findings: list[dict]) -> str:
    levels = {f["risk"] for f in findings}
    if "high" in levels:
        return "high"
    return "medium" if "medium" in levels else "info"


async def solidity_scan(args: dict) -> dict:
    return scan_solidity(str(args.get("code") or args.get("source") or ""))


WEB3_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "solidity_scan",
        "description": "Static scan Solidity for tx.origin auth, delegatecall, selfdestruct, unchecked, timestamp randomness, low-level call.",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "Solidity source"}},
            "required": ["code"]}}},
]

WEB3_HANDLERS = {"solidity_scan": solidity_scan}
