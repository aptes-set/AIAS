"""攻击树（CP-2 · 1.10）：MITRE ATT&CK 战术链 + Finding 挂载。

当前实现是"线性战术链 + 漏洞类型到战术的映射"，作为 CP-6 TDG 的骨架：
- CP-6 会把线性链升级成带依赖/代价的动态规划；
- 本模块只负责：结构合法、可持久化、前端可读、可被 ExploitAgent 查询"下一个未探索战术"。

持久化方式：作为 `attack_state` 的一条 fact 节点（content JSON: {"attack_tree": {...}}），
不新增表/列。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

# MITRE ATT&CK Enterprise 战术（顺序即攻击链顺序）
TACTICS: list[tuple[str, str, str]] = [
    ("reconnaissance", "TA0043", "侦察"),
    ("initial-access", "TA0001", "初始访问"),
    ("execution", "TA0002", "执行"),
    ("persistence", "TA0003", "持久化"),
    ("privilege-escalation", "TA0004", "权限提升"),
    ("defense-evasion", "TA0005", "防御绕过"),
    ("credential-access", "TA0006", "凭据访问"),
    ("discovery", "TA0007", "发现"),
    ("lateral-movement", "TA0008", "横向移动"),
    ("collection", "TA0009", "收集"),
    ("exfiltration", "TA0010", "外带"),
    ("impact", "TA0011", "影响"),
]

STATUSES = ("unexplored", "in_progress", "achieved", "blocked")

# 漏洞类型 → 战术（保守映射：只映射有明确语义的，其余归 initial-access）
VULN_TO_TACTIC = {
    "sqli": "initial-access",
    "sql_injection": "initial-access",
    "ssti": "execution",
    "rce": "execution",
    "command_injection": "execution",
    "deserialization": "execution",
    "file_upload": "execution",
    "lfi": "discovery",
    "path_traversal": "discovery",
    "ssrf": "discovery",
    "idor": "collection",
    "bola": "collection",
    "xss": "collection",
    "info_leak": "discovery",
    "information_disclosure": "discovery",
    "privilege_escalation": "privilege-escalation",
    "broken_access_control": "privilege-escalation",
    "weak_password": "credential-access",
    "default_credentials": "credential-access",
    "jwt": "credential-access",
    "oauth": "credential-access",
    "smb": "lateral-movement",
    "rdp": "lateral-movement",
    "winrm": "lateral-movement",
    "business_logic": "impact",
    "race_condition": "impact",
    "prompt_injection": "defense-evasion",
}

TACTIC_NAMES = {t[0]: t[2] for t in TACTICS}


@dataclass
class AttackNode:
    node_id: str
    tactic: str
    tactic_id: str
    name: str
    parent_id: Optional[str] = None
    status: str = "unexplored"
    intent_ids: list[str] = field(default_factory=list)
    finding_ids: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    notes: str = ""

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            self.status = "unexplored"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AttackTree:
    nodes: list[AttackNode] = field(default_factory=list)
    target: str = ""
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S"))

    def by_tactic(self, tactic: str) -> Optional[AttackNode]:
        for n in self.nodes:
            if n.tactic == tactic:
                return n
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "created_at": self.created_at,
            "nodes": [n.to_dict() for n in self.nodes],
            "summary": self.summary(),
        }

    def summary(self) -> dict[str, Any]:
        counts = {s: 0 for s in STATUSES}
        for n in self.nodes:
            counts[n.status] = counts.get(n.status, 0) + 1
        return {
            "total": len(self.nodes),
            "achieved": counts["achieved"],
            "unexplored": counts["unexplored"],
            "blocked": counts["blocked"],
        }


def build_attack_tree(target: str = "") -> AttackTree:
    """构建线性战术链（parent 指向前一战术）。"""
    nodes: list[AttackNode] = []
    prev: Optional[str] = None
    for tactic, tactic_id, name in TACTICS:
        node = AttackNode(
            node_id=f"at-{tactic}",
            tactic=tactic,
            tactic_id=tactic_id,
            name=name,
            parent_id=prev,
        )
        nodes.append(node)
        prev = node.node_id
    return AttackTree(nodes=nodes, target=target)


def map_vuln_to_tactic(vuln_type: str) -> str:
    key = (vuln_type or "").strip().lower()
    return VULN_TO_TACTIC.get(key, "initial-access")


def mark_achieved(tree: AttackTree, tactic: str, *, finding_id: Optional[str] = None,
                 intent_id: Optional[str] = None, evidence_ref: Optional[str] = None) -> Optional[AttackNode]:
    node = tree.by_tactic(tactic)
    if node is None:
        return None
    node.status = "achieved"
    if finding_id and finding_id not in node.finding_ids:
        node.finding_ids.append(str(finding_id))
    if intent_id and intent_id not in node.intent_ids:
        node.intent_ids.append(str(intent_id))
    if evidence_ref and evidence_ref not in node.evidence_refs:
        node.evidence_refs.append(str(evidence_ref))
    return node


def apply_findings(tree: AttackTree, findings: list[dict[str, Any]]) -> AttackTree:
    """把 finding 列表挂到对应战术节点，并把节点标为 achieved。"""
    for f in findings or []:
        tactic = map_vuln_to_tactic(str(f.get("vuln_type") or f.get("vulnType") or ""))
        mark_achieved(
            tree,
            tactic,
            finding_id=f.get("id") or f.get("finding_id"),
            intent_id=f.get("intent_id") or f.get("intentId"),
        )
    return tree


def next_unexplored(tree: AttackTree) -> Optional[AttackNode]:
    """返回第一个未探索且前置战术已达成的节点（线性链：只看直接 parent）。"""
    achieved = {n.tactic for n in tree.nodes if n.status == "achieved"}
    for node in tree.nodes:
        if node.status != "unexplored":
            continue
        parent = next((n for n in tree.nodes if n.node_id == node.parent_id), None)
        if parent is None or parent.tactic in achieved:
            return node
    return None


def tree_from_dict(data: dict[str, Any]) -> AttackTree:
    nodes = [AttackNode(**{k: v for k, v in n.items() if k in AttackNode.__dataclass_fields__})
             for n in (data.get("nodes") or []) if isinstance(n, dict)]
    return AttackTree(nodes=nodes, target=data.get("target") or "",
                      created_at=data.get("created_at") or "")
