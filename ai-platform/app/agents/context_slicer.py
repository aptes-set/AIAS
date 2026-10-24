"""v1.2 §3.4 上下文切片。

v1.0 只说"按需取切片"，没有策略 —— 等于把整个 DAG 塞进 prompt。
这里把它定死为固定 5 段、总预算 8k：

    summary 1k | intent 1k | facts 2k | observations 2.5k | experience 1.5k

三条规则：
  1. 服务端已有的数据不许让 LLM 在 tool_call 里复述（那是 P2-7 的病根）。
  2. 超预算就截断并标记 truncated，不静默丢 —— 否则模型会以为"没有更多事实"。
  3. facts 按 confidence 降序保留：低置信度的先被挤掉。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

#: 中文为主，1.6 字符/token 是保守估计（宁可高估预算，不可超）
CHARS_PER_TOKEN = 1.6
TOTAL_TOKEN_LIMIT = 8_000

SEGMENT_CAPS: dict[str, int] = {
    "summary": 1_000,
    "intent": 1_000,
    "facts": 2_000,
    "observations": 2_500,
    "experience": 1_500,
}

#: 排列顺序即优先级：靠前的段先占预算
SEGMENT_ORDER = ("summary", "intent", "facts", "observations", "experience")

TRUNC_MARK = "\n...[截断]..."


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


def _fit(text: str, cap_tokens: int) -> tuple[str, bool]:
    """把一段文本压到 cap 以内；返回 (文本, 是否截断)。"""
    if estimate_tokens(text) <= cap_tokens:
        return text, False
    max_chars = max(1, int(cap_tokens * CHARS_PER_TOKEN) - len(TRUNC_MARK))
    return text[:max_chars] + TRUNC_MARK, True


@dataclass(slots=True)
class Segment:
    name: str
    text: str
    tokens: int
    truncated: bool = False


@dataclass(slots=True)
class SliceResult:
    text: str
    segments: list[Segment] = field(default_factory=list)
    total_tokens: int = 0
    dropped_facts: int = 0
    dropped_experiences: int = 0

    @property
    def truncated(self) -> bool:
        return any(s.truncated for s in self.segments)


class ContextSlicer:
    def __init__(
        self,
        *,
        total_limit: int = TOTAL_TOKEN_LIMIT,
        caps: dict[str, int] | None = None,
        max_facts: int = 40,
        max_observations: int = 6,
        max_experiences: int = 3,
    ) -> None:
        self.total_limit = total_limit
        self.caps = dict(SEGMENT_CAPS if caps is None else caps)
        self.max_facts = max_facts
        self.max_observations = max_observations
        self.max_experiences = max_experiences

    # -- 渲染 -------------------------------------------------------------
    @staticmethod
    def _render_facts(facts: Iterable["_FactLike"], budget_tokens: int) -> tuple[list[str], int, bool]:
        items = sorted(facts, key=lambda f: getattr(f, "confidence", 0.0), reverse=True)
        lines: list[str] = []
        used = 0
        dropped = 0
        truncated = False
        for f in items:
            line = f"- [{getattr(f, 'confidence', 0.0):.2f}] {getattr(f, 'content', '')}"
            cost = estimate_tokens(line)
            if used + cost > budget_tokens:
                dropped += 1
                continue
            lines.append(line)
            used += cost
        if dropped:
            truncated = True
        return lines, dropped, truncated

    def slice(
        self,
        *,
        summary: str,
        intent: str,
        facts: Sequence["_FactLike"] = (),
        observations: Sequence[str] = (),
        experiences: Sequence[str] = (),
    ) -> SliceResult:
        segments: list[Segment] = []
        dropped_facts = 0
        dropped_exp = 0

        # 1) summary / intent：各自硬 cap
        for name, body in (("summary", summary), ("intent", intent)):
            text, trunc = _fit(body or "", self.caps[name])
            segments.append(Segment(name, text, estimate_tokens(text), trunc))

        # 2) facts：按置信度降序，超 cap 的丢弃并计数（含被 max_facts 截掉的部分）
        all_facts = list(facts)
        capped_facts = all_facts[: self.max_facts]
        fact_lines, budget_dropped, facts_trunc = self._render_facts(
            capped_facts, self.caps["facts"]
        )
        dropped_facts = (len(all_facts) - len(capped_facts)) + budget_dropped
        if dropped_facts:
            facts_trunc = True
        fact_text = "\n".join(fact_lines)
        segments.append(Segment("facts", fact_text, estimate_tokens(fact_text), facts_trunc))

        # 3) observations：只保留最近 N 条，从尾部往前装
        obs = list(observations)[-self.max_observations :]
        obs_lines: list[str] = []
        obs_used = 0
        for line in reversed(obs):
            rendered = f"- {line}"
            cost = estimate_tokens(rendered)
            if obs_used + cost > self.caps["observations"]:
                break
            obs_lines.insert(0, rendered)
            obs_used += cost
        obs_text = "\n".join(obs_lines)
        segments.append(
            Segment("observations", obs_text, estimate_tokens(obs_text), len(obs_lines) < len(obs))
        )

        # 4) experience：调用方按相关度排好序，取前 N 条；被 max_experiences 挤掉的也要计数
        all_exp = list(experiences)
        exp = all_exp[: self.max_experiences]
        dropped_exp = len(all_exp) - len(exp)
        exp_lines: list[str] = []
        exp_used = 0
        for i, item in enumerate(exp):
            rendered = f"- {item}"
            cost = estimate_tokens(rendered)
            if exp_used + cost > self.caps["experience"]:
                dropped_exp += len(exp) - i
                break
            exp_lines.append(rendered)
            exp_used += cost
        exp_text = "\n".join(exp_lines)
        segments.append(
            Segment("experience", exp_text, estimate_tokens(exp_text), dropped_exp > 0)
        )

        total = estimate_tokens(self._render(segments))

        # 5) 总预算兜底：从最低优先级往前削（按**渲染后**的 token 算，标题开销也算进去）
        if total > self.total_limit:
            for seg in reversed(segments):
                overflow = total - self.total_limit
                if overflow <= 0:
                    break
                if seg.tokens <= 0:
                    continue
                target = max(0, seg.tokens - overflow)
                seg.text, _ = _fit(seg.text, target)
                seg.tokens = estimate_tokens(seg.text)
                seg.truncated = True
                total = estimate_tokens(self._render(segments))

        rendered = self._render(segments)
        return SliceResult(
            text=rendered,
            segments=segments,
            total_tokens=estimate_tokens(rendered),
            dropped_facts=dropped_facts,
            dropped_experiences=dropped_exp,
        )

    @staticmethod
    def _render(segments: Sequence[Segment]) -> str:
        titles = {
            "summary": "## 目标",
            "intent": "## 当前意图",
            "facts": "## 已知事实",
            "observations": "## 近期观察",
            "experience": "## 历史经验",
        }
        blocks: list[str] = []
        for seg in segments:
            if not seg.text:
                continue
            blocks.append(f"{titles[seg.name]}\n{seg.text}")
        return "\n\n".join(blocks)


class _FactLike:
    """仅用于类型提示：任何带 confidence / content 的对象都能传进来。"""

    confidence: float
    content: str
