"""Exploit-chain reasoning over research findings.

Single findings are rarely the point: ``read_file`` becomes account takeover
when it reads ``.env``; ``SSRF`` becomes cloud takeover when it reaches the
metadata service; ``upload`` plus ``path traversal`` becomes RCE.

This module builds a capability graph rather than a timeline: nodes are
*capabilities* (what the attacker can do now), edges are *enablers* (what that
capability unlocks).  Missing links are reported as ``gaps`` with the exact next
probe -- that is the actionable part for a researcher.
"""
from __future__ import annotations

from typing import Any

CAPABILITY = {
    "CWE-22": ("read_file", "读取任意文件", "high"),
    "CWE-434": ("write_file", "写入可控文件", "high"),
    "CWE-78": ("rce", "命令执行", "critical"),
    "CWE-95": ("rce", "代码执行", "critical"),
    "CWE-502": ("rce", "反序列化执行", "critical"),
    "CWE-1336": ("rce", "模板表达式执行", "critical"),
    "CWE-89": ("data_access", "数据库读写", "high"),
    "CWE-943": ("data_access", "NoSQL 数据访问", "high"),
    "CWE-639": ("data_access", "越权读取数据", "high"),
    "CWE-918": ("server_fetch", "服务端请求", "high"),
    "CWE-79": ("client_exec", "客户端脚本执行", "medium"),
    "CWE-601": ("redirect", "可信域跳转", "low"),
    "CWE-209": ("info_leak", "信息泄露", "low"),
    "CWE-798": ("credential", "凭据泄露", "critical"),
    "CWE-347": ("auth_bypass", "令牌伪造", "critical"),
    "CWE-287": ("auth_bypass", "认证绕过", "critical"),
    "CWE-862": ("auth_bypass", "缺失授权", "high"),
    "CWE-269": ("privilege", "权限提升", "critical"),
    "CWE-20": ("input_control", "输入可控", "low"),
}

# (from capability, to capability, enabler, probe to close the gap)
EDGES = [
    ("read_file", "credential", "读取 .env / 配置文件 / 私钥",
     "读取 .env、config/*.yml、~/.aws/credentials、id_rsa 并确认内容"),
    ("credential", "auth_bypass", "使用泄露凭据登录",
     "用泄露凭据登录管理端，确认权限边界"),
    ("data_access", "credential", "导出用户表/会话表",
     "确认可读取 user_account / session / token 字段"),
    ("credential", "privilege", "以高权限账号横向",
     "用管理员会话访问 /admin 接口"),
    ("server_fetch", "credential", "访问云元数据/内网配置中心",
     "请求 169.254.169.254 / consul / nacos，确认凭据返回"),
    ("server_fetch", "data_access", "访问内网数据库/Elasticsearch",
     "以 SSRF 访问内网 3306/9200/6379 的 HTTP 接口"),
    ("write_file", "rce", "写入 WebShell / 计划任务 / 启动脚本",
     "确认上传目录可被 Web 访问或可写 cron/authorized_keys"),
    ("read_file", "rce", "读取源码找二次注入/密钥",
     "读取应用源码与依赖版本，回到静态分析"),
    ("client_exec", "credential", "窃取管理员会话",
     "确认 Cookie 是否 HttpOnly；用 XSS 打管理员"),
    ("credential", "data_access", "以管理员身份访问数据",
     "用被劫持会话调用导出接口"),
    ("auth_bypass", "privilege", "访问仅管理员可用的功能",
     "枚举 /admin、/internal、/actuator 端点"),
    ("info_leak", "server_fetch", "泄露内网地址/主机名",
     "从错误页/JS 提取内网 host，构造 SSRF 目标"),
    ("redirect", "credential", "OAuth 授权码/令牌劫持",
     "把 redirect_uri 指向受控域，观察 code/token"),
    ("input_control", "data_access", "参数进入查询/存储层",
     "对可控参数做 SQL/NoSQL 差分探测"),
]

MITRE = {
    "rce": "TA0002 Execution / T1059",
    "credential": "TA0006 Credential Access / T1552",
    "auth_bypass": "TA0001 Initial Access / T1078",
    "data_access": "TA0009 Collection / T1005",
    "server_fetch": "TA0007 Discovery / T1046",
    "write_file": "TA0003 Persistence / T1505",
    "client_exec": "TA0001 Initial Access / T1189",
    "privilege": "TA0004 Privilege Escalation / T1068",
}


def _cap_for(cwe: str) -> tuple[str, str, str] | None:
    return CAPABILITY.get(cwe)


def build_research_chain(findings: list[dict], *, surface: dict | None = None,
                         target: str = "") -> dict[str, Any]:
    nodes: list[dict] = []
    by_cap: dict[str, list[str]] = {}

    for f in findings or []:
        if not isinstance(f, dict):
            continue
        cap_info = _cap_for(str(f.get("cwe", "")))
        if not cap_info:
            continue
        cap, label, impact = cap_info
        node = {
            "id": f"n{len(nodes) + 1}",
            "capability": cap,
            "label": label,
            "cwe": f.get("cwe"),
            "endpoint": f.get("endpoint", ""),
            "finding_id": f.get("id", ""),
            "confidence": int(f.get("confidence", 60)),
            "impact": impact,
            "confirmed": True,
        }
        nodes.append(node)
        by_cap.setdefault(cap, []).append(node["id"])

    # opportunities from the surface (unconfirmed but reachable)
    opportunities: list[dict] = []
    for ep in (surface or {}).get("endpoints", []) or []:
        low = (ep.get("path") or "").lower()
        if any(k in low for k in ("upload", "file", "image", "avatar")) and "write_file" not in by_cap:
            opportunities.append({"capability": "write_file", "endpoint": ep.get("id"),
                                  "reason": "存在上传/文件写入入口"})
        if any(k in low for k in ("admin", "internal", "manage")) and "auth_bypass" not in by_cap:
            opportunities.append({"capability": "auth_bypass", "endpoint": ep.get("id"),
                                  "reason": "存在管理面入口"})

    edges: list[dict] = []
    for src_cap, dst_cap, enabler, probe in EDGES:
        if src_cap in by_cap and dst_cap in by_cap:
            for s in by_cap[src_cap]:
                for d in by_cap[dst_cap]:
                    if s != d:
                        edges.append({"from": s, "to": d, "enabler": enabler,
                                      "probe": probe, "confidence": 70})

    # reachable chains (simple DFS, max depth 4, no cycles)
    chains: list[dict] = []

    def dfs(node_id: str, path: list[str], caps: list[str]):
        if len(path) >= 4:
            return
        outgoing = [e for e in edges if e["from"] == node_id]
        extended = False
        for e in outgoing:
            if e["to"] in path:
                continue
            extended = True
            dfs(e["to"], path + [e["to"]], caps + [next(n["capability"] for n in nodes if n["id"] == e["to"])])
        if not extended and len(path) >= 2:
            chains.append({"nodes": list(path), "capabilities": list(caps),
                           "impact": caps[-1]})

    for n in nodes:
        dfs(n["id"], [n["id"]], [n["capability"]])

    chains.sort(key=lambda c: (-len(c["nodes"]), c["impact"] == "critical"))
    # gaps: capabilities reachable from current ones but not yet confirmed
    gaps: list[dict] = []
    have = set(by_cap)
    for src_cap, dst_cap, enabler, probe in EDGES:
        if src_cap in have and dst_cap not in have:
            gaps.append({
                "from": src_cap, "to": dst_cap, "enabler": enabler, "next_probe": probe,
                "reason": f"已具备 {src_cap}，尚未确认 {dst_cap}",
            })
    # dedupe gaps by (from,to)
    seen, uniq_gaps = set(), []
    for g in gaps:
        k = (g["from"], g["to"])
        if k not in seen:
            seen.add(k)
            uniq_gaps.append(g)

    narrative = _narrative(nodes, edges, chains, uniq_gaps, opportunities)
    return {
        "target": target,
        "nodes": nodes,
        "edges": edges,
        "chains": chains[:10],
        "gaps": uniq_gaps[:12],
        "opportunities": opportunities[:10],
        "narrative": narrative,
        "mitre": {n["capability"]: MITRE[n["capability"]] for n in nodes
                  if n["capability"] in MITRE},
        "stats": {"findings": len(findings or []), "nodes": len(nodes),
                  "edges": len(edges), "chains": len(chains)},
    }


def _narrative(nodes, edges, chains, gaps, opportunities) -> list[str]:
    out: list[str] = []
    if not nodes:
        out.append("尚无已确认的能力节点：先完成至少一个 confirmed finding。")
    else:
        caps = sorted({n["capability"] for n in nodes})
        out.append("当前已确认能力：" + "、".join(caps))
    for c in chains[:3]:
        path = " → ".join(c["capabilities"])
        out.append(f"可达攻击链（{c['impact']}）：{path}")
    for g in gaps[:3]:
        out.append(f"缺口：{g['reason']}；下一步：{g['next_probe']}")
    for o in opportunities[:3]:
        out.append(f"机会点：{o['reason']}（{o['endpoint']}），值得优先探测 {o['capability']}")
    return out
