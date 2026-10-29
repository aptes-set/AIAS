"""胞体条件整合：BranchIntegrator（CP-2 · 1.9，写死版）。

树突映射：分支各自局部调谐（local_verdict），胞体做条件整合（本模块）。
规则层（rule_context）与信号层（signal_context）显式分离，权重可配置，
CP-6 再把这里的"写死"升级成可配置/可学习。

铁律（与 CP-3 三闸门口径一致）：**没有证据的成功不算成功**。
success 分支若缺 evidence_ref，一律降级为 needs_human，不允许直接 confirmed。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from app.agents.branches import Branch, summarize


@dataclass
class IntegratorConfig:
    rule_weight: float = 0.6
    signal_weight: float = 0.4
    min_evidence_confidence: float = 0.6
    confirm_threshold: float = 0.7
    reject_threshold: float = 0.2
    max_branch_bonus: float = 0.15  # 多分支独立命中时的置信度加成上限


class BranchIntegrator:
    """把 `intent.branches[]` 整合为单个判定。"""

    def __init__(self, config: Optional[IntegratorConfig] = None) -> None:
        self.config = config or IntegratorConfig()

    def integrate(
        self,
        branches: Iterable[Branch],
        *,
        rule_context: Optional[dict[str, Any]] = None,
        signal_context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        items = list(branches)
        rule_context = rule_context or {}
        signal_context = signal_context or {}
        cfg = self.config

        summary = summarize(items)
        rationale: list[str] = []

        if not items:
            return self._result(
                "needs_human", 0.0, items,
                ["没有任何验证分支，无法判定"], summary, rule_context, signal_context,
            )

        positives = [
            b for b in items
            if b.local_verdict == "success"
            and b.confidence >= cfg.min_evidence_confidence
            and b.has_evidence()
        ]
        unevidenced = [
            b for b in items if b.local_verdict == "success" and not b.has_evidence()
        ]
        negatives = [b for b in items if b.local_verdict == "fail"]
        uncertain = [b for b in items if b.local_verdict == "uncertain"]

        if unevidenced:
            rationale.append(
                f"{len(unevidenced)} 条 success 分支缺少证据引用，已降级（fail-closed）"
            )

        if positives:
            best = max(positives, key=lambda b: b.confidence)
            base = best.confidence
            if len(positives) > 1:
                base = min(0.99, base + min(cfg.max_branch_bonus, 0.05 * (len(positives) - 1)))
                rationale.append(
                    f"{len(positives)} 条独立成功分支，置信度加成至 {base:.2f}"
                )
        elif negatives and not uncertain and not unevidenced:
            # 反证分支全部失败 = 没有漏洞迹象；confidence 语义始终是"漏洞存在的置信度"
            base = 0.05
            rationale.append(f"{len(negatives)} 条反证分支全部失败，指向无漏洞")
        else:
            base = 0.35
            rationale.append("成功/失败证据不足，需要更多分支或人工判定")

        combined = self._combine(base, rule_context, signal_context, rationale)

        if positives and combined >= cfg.confirm_threshold:
            verdict = "confirmed"
        elif not positives and negatives and not uncertain and not unevidenced:
            # 反证分支全部失败：规则层先验不能覆盖全量否证（falsification wins）
            verdict = "rejected"
            combined = min(combined, cfg.reject_threshold)
        else:
            verdict = "needs_human"

        if verdict == "needs_human" and unevidenced:
            rationale.append("需补齐证据后重跑，或转人工确认")

        return self._result(
            verdict, combined, items, rationale, summary, rule_context, signal_context,
        )

    # ---- 内部 ----

    def _combine(
        self,
        base: float,
        rule_context: dict[str, Any],
        signal_context: dict[str, Any],
        rationale: list[str],
    ) -> float:
        """规则层 / 信号层加权：missing 的一层权重按比例并入已有层。"""
        cfg = self.config
        parts: list[tuple[float, float]] = [(base, 1.0)]
        if rule_context.get("matched"):
            rc = float(rule_context.get("confidence") or 0.0)
            parts.append((rc, cfg.rule_weight))
            rationale.append(
                f"规则层命中 {rule_context.get('pattern_id') or rule_context.get('rule') or 'unknown'}"
                f"（conf={rc:.2f}）"
            )
        if signal_context.get("confidence") is not None:
            sc = float(signal_context.get("confidence") or 0.0)
            parts.append((sc, cfg.signal_weight))
            hint = signal_context.get("vuln_type_hint") or signal_context.get("signal") or "signal"
            rationale.append(f"信号层 {hint}（conf={sc:.2f}）")

        total_w = sum(w for _, w in parts)
        return max(0.0, min(1.0, sum(v * w for v, w in parts) / total_w))

    def _result(
        self,
        verdict: str,
        confidence: float,
        items: list[Branch],
        rationale: list[str],
        summary: dict[str, Any],
        rule_context: dict[str, Any],
        signal_context: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "verdict": verdict,  # confirmed | rejected | needs_human
            "confidence": round(float(confidence), 4),
            "rationale": rationale,
            "contributing_branch_ids": [
                b.branch_id for b in items if b.local_verdict == "success"
            ],
            "branch_summary": summary,
            "rule_context": rule_context,
            "signal_context": signal_context,
        }
