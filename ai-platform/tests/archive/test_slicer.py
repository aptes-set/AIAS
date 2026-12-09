# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.context_slicer（分段预算/截断）。
# 对应能力现由 app/runtime/projection.py（分区限额 + trim），覆盖见 tests/test_runtime_p45_projection.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""上下文切片单测：预算、优先级、截断标记。"""

from __future__ import annotations

import unittest

from app.agents.context_slicer import (
    SEGMENT_CAPS,
    TOTAL_TOKEN_LIMIT,
    ContextSlicer,
    estimate_tokens,
)
from app.models import Fact, FactType


def make_facts(n: int, *, chars: int = 200) -> list[Fact]:
    return [
        Fact(
            task_id="t", fact_id=f"fact-{i:02d}", fact_type=FactType.OBSERVATION,
            content=f"fact-{i} " + ("x" * chars), confidence=(i + 1) / (n + 1),
        )
        for i in range(n)
    ]


class EstimatorTest(unittest.TestCase):
    def test_estimator_scales(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("a" * 160), 100)
        self.assertGreaterEqual(estimate_tokens("a" * 161), 101)


class SegmentCapTest(unittest.TestCase):
    def test_summary_is_capped(self) -> None:
        slicer = ContextSlicer()
        res = slicer.slice(summary="y" * 20_000, intent="goal")
        seg = next(s for s in res.segments if s.name == "summary")
        self.assertLessEqual(seg.tokens, SEGMENT_CAPS["summary"] + 20)
        self.assertTrue(seg.truncated)

    def test_intent_capped(self) -> None:
        slicer = ContextSlicer()
        res = slicer.slice(summary="s", intent="z" * 50_000)
        seg = next(s for s in res.segments if s.name == "intent")
        self.assertTrue(seg.truncated)
        self.assertLessEqual(seg.tokens, SEGMENT_CAPS["intent"] + 20)


class FactPriorityTest(unittest.TestCase):
    def test_high_confidence_kept_low_dropped(self) -> None:
        facts = make_facts(40, chars=300)
        res = ContextSlicer().slice(summary="s", intent="i", facts=facts)
        self.assertGreater(res.dropped_facts, 0)
        seg = next(s for s in res.segments if s.name == "facts")
        kept_lines = [ln for ln in seg.text.splitlines() if ln.startswith("- [")]
        self.assertTrue(kept_lines)
        # 保留的必须是最高的那批：最后一条保留的置信度 >= 被丢弃的最高置信度
        kept_min = min(float(ln[3:7]) for ln in kept_lines)
        self.assertGreaterEqual(kept_min, 0.5)

    def test_facts_rendered_in_desc_order(self) -> None:
        facts = make_facts(5, chars=10)
        res = ContextSlicer().slice(summary="s", intent="i", facts=facts)
        seg = next(s for s in res.segments if s.name == "facts")
        values = [float(ln[3:7]) for ln in seg.text.splitlines()]
        self.assertEqual(values, sorted(values, reverse=True))


class ObservationTest(unittest.TestCase):
    def test_keeps_most_recent_six(self) -> None:
        obs = [f"obs-{i}" for i in range(20)]
        res = ContextSlicer().slice(summary="s", intent="i", observations=obs)
        seg = next(s for s in res.segments if s.name == "observations")
        self.assertIn("obs-19", seg.text)
        self.assertNotIn("obs-0 ", seg.text)
        self.assertEqual(len(seg.text.splitlines()), 6)

    def test_empty_observations_no_section(self) -> None:
        res = ContextSlicer().slice(summary="s", intent="i")
        self.assertNotIn("近期观察", res.text)


class TotalBudgetTest(unittest.TestCase):
    def test_total_within_limit_under_pressure(self) -> None:
        slicer = ContextSlicer()
        res = slicer.slice(
            summary="w" * 30_000,
            intent="q" * 30_000,
            facts=make_facts(60, chars=800),
            observations=["o" * 900 for _ in range(20)],
            experiences=["e" * 900 for _ in range(10)],
        )
        self.assertLessEqual(res.total_tokens, TOTAL_TOKEN_LIMIT)
        self.assertTrue(res.truncated)

    def test_small_input_not_truncated(self) -> None:
        res = ContextSlicer().slice(summary="目标", intent="假设", facts=make_facts(2, chars=20))
        self.assertFalse(res.truncated)
        self.assertEqual(res.dropped_facts, 0)


class ExperienceTest(unittest.TestCase):
    def test_only_three_experiences(self) -> None:
        res = ContextSlicer().slice(
            summary="s", intent="i",
            experiences=[f"exp-{i}" for i in range(10)],
        )
        seg = next(s for s in res.segments if s.name == "experience")
        self.assertEqual(len(seg.text.splitlines()), 3)
        self.assertGreater(res.dropped_experiences, 0)


if __name__ == "__main__":
    unittest.main()
