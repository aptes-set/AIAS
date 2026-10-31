"""主循环顾问（P3 第二波）：把"能搜"变成"真的这么打"。

职责：
1. ``observe(result)``   把工具结果 ground 成事实，写进 FactStore；
2. ``advise(goal)``      在当前事实下算下一步：返回 {primitive, why, expected_evidence}；
3. ``mark_failed``       失败时写否定事实，搜索不再重复踩坑。

它**不执行**任何动作，也不调 LLM——只给编排器一段可读的建议，
由编排器注入 Prompt，LLM 仍负责把原语参数变成真实请求（ADR-001 分工）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.catalog.predicates import GOAL_PRESETS
from app.planner.facts import FactStore
from app.planner.graph import Fact, default_graph
from app.planner.grounding import ground_observations
from app.planner.search import PlanResult, explain_gap, plan_next

logger = logging.getLogger(__name__)


@dataclass
class Advice:
    goal: dict = field(default_factory=dict)
    found: bool = False
    primitive: str = ""
    name: str = ""
    risk: str = ""
    why: str = ""
    expected_evidence: dict = field(default_factory=dict)
    missing: list[dict] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    #: 反向规划：从目标倒推"先拿什么"（走不通时才有内容）
    gap: list[str] = field(default_factory=list)
    budget_exhausted: bool = False

    def as_dict(self) -> dict:
        return {
            "goal": self.goal,
            "found": self.found,
            "primitive": self.primitive,
            "name": self.name,
            "risk": self.risk,
            "why": self.why,
            "expected_evidence": self.expected_evidence,
            "missing": self.missing,
            "path": self.path,
            "gap": self.gap,
            "budget_exhausted": self.budget_exhausted,
        }

    def to_prompt(self) -> str:
        """给 LLM 看的一段话（简短、可执行、不啰嗦）。"""
        if not self.found:
            if self.budget_exhausted:
                return "规划器判断：本任务步骤预算已用尽，停止自动扩展；请人工决定是否追加预算或换目标。"
            if not self.missing and not self.gap:
                return ""
            gaps = "；".join(
                f"{m.get('predicate')}({', '.join(f'{k}={v}' for k, v in (m.get('args') or {}).items())})"
                for m in self.missing[:3]
            )
            head = (f"规划器判断：当前事实不足以达成目标 {self.goal.get('predicate')}。"
                    f"缺这些前置：{gaps}。" if gaps else
                    f"规划器判断：当前事实不足以达成目标 {self.goal.get('predicate')}。")
            if self.gap:
                return head + "倒推路径：\n" + "\n".join(self.gap[:5])
            return head + "优先去补最靠前的一个。"
        signal = (self.expected_evidence or {}).get("signal") or ""
        return (
            f"规划器建议的下一步原语：{self.primitive}（{self.name}，风险 {self.risk}）。"
            f"理由：{self.why}。"
            f"预期证据：{signal}；必须带对照请求（control），否则只能算候选。"
        )


class LoopAdvisor:
    """一个任务一个实例；持有事实库。"""

    def __init__(self, goal: dict | None = None, *, max_steps: int = 40) -> None:
        self.store = FactStore()
        self.goal = dict(goal or {})
        self.graph = default_graph()
        #: 失败过的原语（负经验）：搜索时剪枝，避免一遍遍重试同一条死路
        self.failed_primitives: set[str] = set()
        #: 工作记忆的步骤预算：跨断点续跑累计，不因重启归零
        self.max_steps = max(1, int(max_steps))
        self.spent_steps = 0

    @property
    def remaining_steps(self) -> int:
        return max(0, self.max_steps - self.spent_steps)

    def consume_step(self) -> bool:
        """占用一步预算；返回 False 表示预算已尽。"""
        if self.spent_steps >= self.max_steps:
            return False
        self.spent_steps += 1
        return True

    # ---------------------------------------------------------------- 事实

    def observe(self, result: dict, *, url: str = "") -> int:
        """把一次工具结果 ground 成事实。返回新增事实条数。"""
        if not isinstance(result, dict):
            return 0
        observations = [{"url": url or result.get("url") or "",
                         "status": result.get("status") or 0,
                         "body": result.get("body") or result.get("body_preview") or ""}]
        added = 0
        for grounded in ground_observations(observations):
            before = len(self.store)
            self.store.add(grounded.fact.predicate, grounded.fact.args_dict,
                           confidence=grounded.confidence, rule=grounded.rule,
                           evidence=grounded.evidence)
            if len(self.store) > before:
                added += 1
        return added

    def add_fact(self, predicate: str, args: dict | None = None, **kw) -> None:
        self.store.add(predicate, args, **kw)

    def mark_failed(self, primitive: str, *, reason: str = "") -> int:
        """原语执行失败 → 记负经验（否定事实 + 加进剪枝集合）。"""
        prim = next((p for p in self.graph.primitives if p.id == primitive), None)
        if prim is None:
            return 0
        self.failed_primitives.add(primitive)
        count = 1
        for effect in prim.effects:
            args = {k: "*" for k, v in (effect.get("args") or {}).items()
                    if isinstance(v, str) and v.startswith("$")}
            self.store.negate(effect["predicate"], args, confidence=0.7,
                              rule=f"failed:{primitive}", evidence=reason[:200])
            count += 1
        return count

    # ---------------------------------------------------------------- 建议

    def advise(self, goal: dict | None = None) -> Advice:
        target = dict(goal or self.goal or {})
        if not target.get("predicate"):
            return Advice(goal=target, found=False)
        if self.remaining_steps <= 0:
            return Advice(goal=target, found=False, budget_exhausted=True,
                          why=f"步骤预算已用尽（{self.spent_steps}/{self.max_steps}）")

        facts = self._searchable_facts()
        result: PlanResult = plan_next(
            facts, target, graph=self.graph,
            excluded=frozenset(self.failed_primitives),
        )
        if not result.found:
            return Advice(
                goal=target,
                found=False,
                missing=self._flatten_missing(result.blocked),
                gap=explain_gap(target, facts, graph=self.graph),
            )
        head = result.next_action()
        return Advice(
            goal=target,
            found=True,
            primitive=head.get("primitive", ""),
            name=head.get("name", ""),
            risk=head.get("risk", ""),
            why=head.get("why", ""),
            expected_evidence=head.get("expected_evidence") or {},
            path=[s.primitive for s in result.path],
        )

    def _searchable_facts(self) -> list[Fact]:
        """搜索用的事实：排除已被证否的谓词（负经验直接剪枝）。"""
        facts: list[Fact] = []
        for fact in self.store.positive():
            clause = {"predicate": fact.predicate, "args": fact.args_dict}
            if self.store.is_negated(clause):
                continue
            facts.append(fact)
        return facts

    @staticmethod
    def _flatten_missing(blocked: list[dict]) -> list[dict]:
        out: list[dict] = []
        for item in blocked or []:
            for missing in item.get("missing") or []:
                out.append({"predicate": missing.get("predicate"),
                            "args": missing.get("args") or {},
                            "via": item.get("primitive") or ""})
        return out[:5]

    # ---------------------------------------------------------------- 断点续跑

    def snapshot(self) -> dict:
        """导出可续跑的状态（事实 + 已失败原语）。"""
        return {
            "goal": dict(self.goal),
            "facts": self.store.as_list(),
            "failed_primitives": sorted(self.failed_primitives),
            "max_steps": self.max_steps,
            "spent_steps": self.spent_steps,
        }

    @classmethod
    def restore(cls, snapshot: dict | None) -> "LoopAdvisor":
        """从快照恢复（断点续跑用；事实、剪枝集合与步数预算都还原）。"""
        snapshot = snapshot or {}
        advisor = cls(snapshot.get("goal") or {},
                      max_steps=int(snapshot.get("max_steps") or 40))
        advisor.store = FactStore.load(snapshot.get("facts") or [])
        advisor.failed_primitives = set(snapshot.get("failed_primitives") or [])
        advisor.spent_steps = max(0, int(snapshot.get("spent_steps") or 0))
        return advisor

    # ---------------------------------------------------------------- 目标选择

    def default_goal(self, *, ctf: bool = False, focus: list[str] | None = None) -> dict:
        """没显式目标时，按任务性质给一个默认目标。"""
        focus = [str(f).lower() for f in (focus or [])]
        if ctf or "flag" in focus:
            return dict(GOAL_PRESETS["flag"])
        if any(f in focus for f in ("rce", "command", "cmd", "upload", "deserialization")):
            return dict(GOAL_PRESETS["shell"])
        if any(f in focus for f in ("idor", "authz", "auth", "jwt", "oauth")):
            return dict(GOAL_PRESETS["admin"])
        if "sqli" in focus:
            return {"predicate": "has_data", "args": {"class": "*"}}
        return {}
