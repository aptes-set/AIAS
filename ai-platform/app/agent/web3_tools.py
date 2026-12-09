"""P5 Web3 域包：Solidity 静态风险扫描 + JSON-RPC 只读查询。

不执行合约、不签名交易；RPC 仅调用 eth_chainId/blockNumber/getBalance/getCode 等只读方法。
"""
from __future__ import annotations

import json
import re

import httpx

from app.security.egress import EgressBlocked, check_egress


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


async def web3_rpc(args: dict) -> dict:
    from urllib.parse import urlparse

    url = str(args.get("rpcUrl") or "").strip()
    method = str(args.get("method") or "eth_chainId").strip()
    params = args.get("params") or []
    read_only = {"eth_chainId", "eth_blockNumber", "eth_gasPrice", "eth_getBalance",
                 "eth_getCode", "eth_getTransactionCount", "eth_call",
                 "net_version", "web3_clientVersion"}
    if method not in read_only:
        return {"error": f"read-only RPC only, refused: {method}"}
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"error": "rpcUrl must be http(s)"}
    try:
        check_egress(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except EgressBlocked as exc:
        return {"error": str(exc)}
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            resp = await client.post(url, json=payload)
        body = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {"error": f"rpc: {type(exc).__name__}: {exc}"}
    if body.get("error"):
        return {"ok": False, "error": body["error"], "status": resp.status_code}
    return {"ok": True, "result": body.get("result"), "status": resp.status_code}


WEB3_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "solidity_scan",
        "description": "Static scan Solidity for tx.origin auth, delegatecall, selfdestruct, unchecked, timestamp randomness, low-level call.",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "Solidity source"}},
            "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "web3_rpc",
        "description": "Read-only JSON-RPC (eth_chainId/blockNumber/getBalance/getCode/call).",
        "parameters": {"type": "object", "properties": {
            "rpcUrl": {"type": "string"}, "method": {"type": "string"},
            "params": {"type": "array"}}, "required": ["rpcUrl", "method"]}}},
]

WEB3_HANDLERS = {"solidity_scan": solidity_scan, "web3_rpc": web3_rpc}
