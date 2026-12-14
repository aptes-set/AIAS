"""S2-01：intent 分析挂接 + profile_ref + intent 级预算切片的回归测试。

四类断言，对应验收卡 S2-01 的四条语义：

1. **门禁 1 可回归化**：``ai-platform/app/**/*.py`` 里 ``analyze_intent`` 的定义
   恰好 1 处（AST 判定），并且门禁用的行首正则也恰好命中 1 次——两套口径都锁死，
   将来谁再补一个同名 def（或留个只匹配正则的空壳）都会立刻红。
2. **确定性**：同样的 (text, target, mode) 两次调用必须得到完全相同的 profile_ref，
   且 profile_id = sha256(text|target|mode) 前 12 位、plan_hash 与 plan 自洽。
3. **预算切片是真算式**：各 intent 的 limit 之和 <= 总池，单 intent 的 remaining
   按 ``max(0, limit - spent)`` 算；切出来的切片能被 TaskContext 直接接受。
4. **生产路径真写入**：``ReasoningRuntime._build_context``（worker → step 的唯一
   构造点）跑一次，``profile_ref`` 非空、``intent_budget`` 与同一 profile 的切片一致；
   老构造点不传新字段仍然可用，非法切片（负数 / 超总池）必须抛 ValidationError。
"""
from __future__ import annotations

import ast
import hashlib
import pathlib
import re

import pytest
from pydantic import ValidationError

from app.intent import planner
from app.runtime.models import TaskContext, intent_budget_remaining
from app.runtime.service import ReasoningRuntime

APP_DIR = pathlib.Path(__file__).resolve().parents[1] / "app"
PLANNER_PATH = APP_DIR / "intent" / "planner.py"

TEXT = "帮我测一下 https://app.example 的 IDOR 和越权，只读，不要爆破"
TARGET = "https://app.example"
# worker 传给 step 的任务级总池形状（见 app/runtime/worker.py 的 budgets()）。
POOL = {
    "steps": 3, "seconds": 12, "tokens": 900,
    "max_steps": 120, "max_seconds": 600, "max_tokens": 20000,
}


# --------------------------------------------------------------------------- #
# 1. analyze_intent 定义唯一（门禁 1 的可回归化）
# --------------------------------------------------------------------------- #
def _analyze_intent_defs() -> list[tuple[str, int]]:
    """返回所有 ``def analyze_intent`` 的 (相对路径, 行号)；AST 口径。"""
    found: list[tuple[str, int]] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        # utf-8-sig：仓库里有少数字符串模块带 BOM，ast.parse 遇到 BOM 会 SyntaxError。
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "analyze_intent":
                found.append((str(path.relative_to(APP_DIR)), node.lineno))
    return found


def test_analyze_intent_definition_unique_and_in_planner():
    found = _analyze_intent_defs()
    assert len(found) == 1, f"analyze_intent 定义必须恰好 1 处，实际 {found}"
    rel, _line = found[0]
    assert rel.replace("\\", "/") == "intent/planner.py"


def test_analyze_intent_line_start_regex_still_matches_once():
    """门禁 c_S2_01 用的是行首正则；空壳 def（AST 之外）也会被这里抓住。"""
    hits = 0
    for path in sorted(APP_DIR.rglob("*.py")):
        src = path.read_text(encoding="utf-8-sig", errors="replace")
        hits += len(re.findall(r"^def analyze_intent\b", src, re.M))
    assert hits == 1, f"^def analyze_intent 命中 {hits} 次（门禁要求恰好 1）"


# --------------------------------------------------------------------------- #
# 2. profile_ref 确定性
# --------------------------------------------------------------------------- #
def test_profile_ref_is_deterministic_and_self_consistent():
    first = planner.analyze_intent(TEXT, target=TARGET, mode="auto")
    second = planner.analyze_intent(TEXT, target=TARGET, mode="auto")
    assert first["profile_ref"] == second["profile_ref"], "同样的入参必须得到同一份 profile_ref"

    ref = first["profile_ref"]
    seed = "|".join((TEXT.strip(), TARGET.strip(), "auto"))
    assert ref["profile_id"] == hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    assert len(ref["profile_id"]) == 12
    assert ref["version"] == planner.INTENT_PROFILE_VERSION
    assert ref["plan_hash"] == first["plan"]["plan_hash"] == planner.plan_hash(first["plan"])
    assert ref["intent_count"] == len(first["plan"]["phases"]) >= 1


def test_profile_ref_changes_with_target_or_mode():
    base = planner.analyze_intent(TEXT, target=TARGET, mode="auto")["profile_ref"]
    other_target = planner.analyze_intent(TEXT, target="https://b.example", mode="auto")["profile_ref"]
    other_mode = planner.analyze_intent(TEXT, target=TARGET, mode="deep")["profile_ref"]
    assert base["profile_id"] != other_target["profile_id"]
    assert base["profile_id"] != other_mode["profile_id"]


# --------------------------------------------------------------------------- #
# 3. 预算切片：求和 <= 总池，剩余额度算式正确
# --------------------------------------------------------------------------- #
def test_budget_slices_never_exceed_total_pool():
    profile = planner.analyze_intent(TEXT, target=TARGET, mode="auto")
    slices = planner.budget_slices(profile, POOL)
    assert len(slices) == len(profile["plan"]["phases"]) >= 2

    assert sum(s["tokens_limit"] for s in slices) <= POOL["max_tokens"]
    assert sum(s["steps_limit"] for s in slices) <= POOL["max_steps"]
    for item in slices:
        assert 0 <= item["tokens_limit"] <= POOL["max_tokens"]
        assert 0 <= item["steps_limit"] <= POOL["max_steps"]
        assert item["tokens_spent"] == 0 and item["steps_spent"] == 0
        assert item["profile_id"] == profile["profile_ref"]["profile_id"]
        assert item["plan_hash"] == profile["plan"]["plan_hash"]
        assert item["version"] == planner.INTENT_PROFILE_VERSION
    # 预算确实被切开了，而不是全 0 的空壳。
    assert sum(s["tokens_limit"] for s in slices) > 0
    assert sum(s["steps_limit"] for s in slices) > 0


def test_budget_slice_prefers_earlier_phases_and_zero_pool_is_safe():
    profile = planner.analyze_intent(TEXT, target=TARGET, mode="auto")
    first = planner.budget_slice(profile, POOL)
    assert first == planner.budget_slices(profile, POOL)[0]
    assert first["index"] == 0

    # 总池没给额度（或全 0）时切片全 0，但结构完整、仍可被 TaskContext 接受。
    empty = planner.budget_slice(profile, {})
    assert empty["tokens_limit"] == 0 and empty["steps_limit"] == 0
    TaskContext(task_id="t-zero", target=TARGET, intent_budget=empty)


def test_intent_budget_remaining_math():
    profile = planner.analyze_intent(TEXT, target=TARGET, mode="auto")
    slice_ = planner.budget_slice(profile, POOL)

    # 刚切出来：剩余 = limit - 0
    fresh = intent_budget_remaining(slice_)
    assert fresh["tokens"] == slice_["tokens_limit"]
    assert fresh["steps"] == slice_["steps_limit"]

    # 花掉一部分：remaining = limit - spent（逐维独立）
    spent = dict(slice_, tokens_spent=slice_["tokens_limit"] // 3, steps_spent=1)
    after = intent_budget_remaining(spent)
    assert after["tokens"] == slice_["tokens_limit"] - slice_["tokens_limit"] // 3
    assert after["steps"] == max(0, slice_["steps_limit"] - 1)

    # 超支（spent > limit）不得出现负剩余
    overdrawn = dict(slice_, tokens_spent=slice_["tokens_limit"] + 500)
    assert intent_budget_remaining(overdrawn)["tokens"] == 0


# --------------------------------------------------------------------------- #
# 4. TaskContext：向后兼容 + 非法切片抛错 + 生产路径真写入
# --------------------------------------------------------------------------- #
def test_task_context_backward_compatible_without_new_fields():
    context = TaskContext(task_id="t-old", target="https://app.example")
    assert context.profile_ref == {}
    assert context.intent_budget == {}
    # 老构造点仍然能带任务级 budget 构造。
    legacy = TaskContext(task_id="t-old2", target="https://app.example",
                         budget={"max_tokens": 100, "max_steps": 10})
    assert legacy.intent_budget == {}


@pytest.mark.parametrize("bad", [
    {"tokens_limit": -1},
    {"steps_limit": -5},
    {"tokens_spent": -3},
    {"tokens_limit": "many"},
    {"steps_limit": 1.5},
])
def test_task_context_rejects_illegal_intent_budget(bad):
    with pytest.raises(ValidationError):
        TaskContext(task_id="t-bad", target=TARGET, intent_budget=bad)


def test_task_context_rejects_slice_larger_than_task_pool():
    with pytest.raises(ValidationError):
        TaskContext(task_id="t-big", target=TARGET,
                    budget={"max_tokens": 100, "max_steps": 5},
                    intent_budget={"tokens_limit": 100, "steps_limit": 6})
    # 恰好等于总池是合法的（份额可以吃满），不能误杀。
    ok = TaskContext(task_id="t-full", target=TARGET,
                     budget={"max_tokens": 100, "max_steps": 5},
                     intent_budget={"tokens_limit": 100, "steps_limit": 5})
    assert ok.intent_budget["tokens_limit"] == 100


def test_task_context_rejects_slice_larger_than_tokens_limit_pool():
    with pytest.raises(ValidationError):
        TaskContext(task_id="t-big2", target=TARGET,
                    budget={"tokens_limit": 50},
                    intent_budget={"tokens_limit": 51})


def test_build_context_attaches_real_profile_ref_and_slice():
    task = {"taskId": "t-s201", "target": TARGET, "scope": {}}
    context = ReasoningRuntime._build_context(
        task, [], tree={}, user_intent=TEXT, budget=dict(POOL),
        read_only=False, max_risk="high",
    )

    expected = planner.analyze_intent(TEXT, target=TARGET, mode="auto")
    assert context.profile_ref == expected["profile_ref"]
    assert context.profile_ref["profile_id"] and context.profile_ref["plan_hash"]
    assert context.profile_ref["version"] == planner.INTENT_PROFILE_VERSION

    assert context.intent_budget == planner.budget_slice(expected, POOL)
    assert context.intent_budget["profile_id"] == context.profile_ref["profile_id"]
    assert context.intent_budget["plan_hash"] == context.profile_ref["plan_hash"]
    assert 0 < context.intent_budget["tokens_limit"] <= POOL["max_tokens"]
    assert 0 < context.intent_budget["steps_limit"] <= POOL["max_steps"]
    # 剩余额度真的能从上下文里算出来（不是只写不读的摆设）。
    assert intent_budget_remaining(context.intent_budget)["tokens"] == \
        context.intent_budget["tokens_limit"]


def test_build_context_profile_ref_is_stable_across_steps():
    """同一个任务每步都会重建上下文；profile_ref 必须稳定，否则审计无法关联。"""
    task = {"taskId": "t-stable", "target": TARGET}
    first = ReasoningRuntime._build_context(
        task, [], tree={}, user_intent=TEXT, budget=dict(POOL),
        read_only=False, max_risk="high")
    second = ReasoningRuntime._build_context(
        task, [], tree={}, user_intent=TEXT, budget=dict(POOL),
        read_only=False, max_risk="high")
    assert first.profile_ref == second.profile_ref
    assert first.intent_budget == second.intent_budget
