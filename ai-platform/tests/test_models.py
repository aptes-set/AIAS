"""数据模型单测：指纹、乐观锁、状态机、claim。"""

from __future__ import annotations

import unittest

from app.models import (
    ALLOWED_FINDING_TRANSITIONS,
    Fact,
    FactType,
    Finding,
    FindingStatus,
    IllegalTransition,
    Intent,
    IntentStatus,
    OptimisticLockError,
    Severity,
    TargetProfile,
    canonical_url,
    finding_fingerprint,
    next_pending,
    summarize_findings,
    target_hash,
    tech_fingerprint,
)


class UrlAndHashTest(unittest.TestCase):
    def test_hash_is_bare_hex64(self) -> None:
        h = target_hash("https://example.com/app")
        self.assertEqual(len(h), 64)
        self.assertFalse(h.startswith("sha256:"))
        int(h, 16)  # 必须是合法 hex

    def test_canonical_strips_default_port_and_fragment(self) -> None:
        self.assertEqual(canonical_url("HTTPS://Example.COM:443/a#frag"), "https://example.com/a")

    def test_canonical_drops_userinfo(self) -> None:
        self.assertEqual(canonical_url("https://user:pass@example.com/x"), "https://example.com/x")

    def test_two_spellings_same_hash(self) -> None:
        self.assertEqual(
            target_hash("https://Example.com:443/app/"),
            target_hash("https://example.com/app/"),
        )

    def test_empty_path_becomes_root(self) -> None:
        self.assertEqual(canonical_url("http://example.com"), "http://example.com/")

    def test_bad_url_raises(self) -> None:
        with self.assertRaises(ValueError):
            canonical_url("")


class FingerprintTest(unittest.TestCase):
    def test_finding_fingerprint_stable(self) -> None:
        a = finding_fingerprint("task-1", "IDOR", "http://t/a?x=1", "id")
        b = finding_fingerprint("task-1", "idor", "http://t/a?x=1", "id")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)

    def test_finding_fingerprint_param_sensitive(self) -> None:
        a = finding_fingerprint("task-1", "idor", "http://t/a", "id")
        b = finding_fingerprint("task-1", "idor", "http://t/a", "uid")
        self.assertNotEqual(a, b)

    def test_tech_fingerprint_order_insensitive(self) -> None:
        a = tech_fingerprint({"language": ["java"], "framework": ["spring-boot"]}, {"spring-boot": "2.6.3"})
        b = tech_fingerprint({"framework": ["spring-boot"], "language": ["java"]}, {"spring-boot": "2.6.3"})
        self.assertEqual(a, b)

    def test_tech_fingerprint_ignores_target(self) -> None:
        # 同一技术栈的两个目标必须得到同一个指纹，否则经验复用不了
        stack = {"framework": ["spring-boot"]}
        self.assertEqual(tech_fingerprint(stack), tech_fingerprint(dict(stack)))


class TargetProfileTest(unittest.TestCase):
    def test_bump_increments_version(self) -> None:
        p = TargetProfile.new("task-1", 7, "http://t/")
        p2 = p.bump(p.version, recon_rounds=1)
        self.assertEqual(p2.version, 1)
        self.assertEqual(p2.recon_rounds, 1)

    def test_bump_conflict_raises(self) -> None:
        p = TargetProfile.new("task-1", 7, "http://t/")
        with self.assertRaises(OptimisticLockError):
            p.bump(99, recon_rounds=1)

    def test_add_endpoint_dedupes(self) -> None:
        p = TargetProfile.new("task-1", 7, "http://t/")
        self.assertTrue(p.add_endpoint({"path": "/a", "method": "GET"}))
        self.assertFalse(p.add_endpoint({"path": "/a", "method": "GET"}))
        self.assertTrue(p.add_endpoint({"path": "/a", "method": "POST"}))
        self.assertEqual(len(p.endpoints), 2)

    def test_to_row_serializes_json_columns(self) -> None:
        p = TargetProfile.new("task-1", 7, "http://t/", tech_stack={"framework": ["spring"]})
        row = p.to_row()
        self.assertIsInstance(row["tech_stack"], str)
        self.assertEqual(row["tech_stack"][:1], "{")
        self.assertNotIn("id", row)


class FindingStateMachineTest(unittest.TestCase):
    def _finding(self, **kw):
        base = dict(
            task_id="task-1", user_id=7, vuln_type="idor", severity=Severity.HIGH,
            location_url="http://t/api/order/1", location_method="GET",
            title="水平越权", description="用户 A 访问用户 B 订单",
            evidence_ids=[100, 101],
        )
        base.update(kw)
        return Finding(**base)

    def test_default_is_candidate(self) -> None:
        f = self._finding()
        self.assertIs(f.status, FindingStatus.CANDIDATE)
        self.assertEqual(len(f.fingerprint), 64)

    def test_fingerprint_autofilled(self) -> None:
        f = self._finding()
        self.assertEqual(
            f.fingerprint,
            finding_fingerprint("task-1", "idor", "http://t/api/order/1", None),
        )

    def test_candidate_to_confirmed(self) -> None:
        f = self._finding()
        f2 = f.transition(FindingStatus.CONFIRMED, confidence=0.9)
        self.assertIs(f2.status, FindingStatus.CONFIRMED)
        self.assertEqual(f2.confidence, 0.9)

    def test_false_positive_is_terminal(self) -> None:
        f = self._finding().transition(FindingStatus.FALSE_POSITIVE)
        self.assertEqual(ALLOWED_FINDING_TRANSITIONS[FindingStatus.FALSE_POSITIVE], frozenset())
        with self.assertRaises(IllegalTransition):
            f.transition(FindingStatus.CONFIRMED)

    def test_cannot_skip_review(self) -> None:
        # 已 confirmed 不能再回 candidate：Review 只能往后推
        f = self._finding().transition(FindingStatus.CONFIRMED, confidence=0.8)
        with self.assertRaises(IllegalTransition):
            f.transition(FindingStatus.CANDIDATE)

    def test_confirm_without_evidence_or_confidence_raises(self) -> None:
        f = self._finding(evidence_ids=[])
        with self.assertRaises(IllegalTransition):
            f.transition(FindingStatus.CONFIRMED)

    def test_no_evidence_but_explicit_confidence_allowed(self) -> None:
        f = self._finding(evidence_ids=[])
        f2 = f.transition(FindingStatus.CONFIRMED, confidence=0.6)
        self.assertIs(f2.status, FindingStatus.CONFIRMED)

    def test_invalid_confidence_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self._finding(confidence=1.5)


class IntentClaimTest(unittest.TestCase):
    def test_claim_moves_to_verifying(self) -> None:
        it = Intent(task_id="t", intent_id="intent-1", attack_pattern_id="idor-horizontal",
                    hypothesis="订单接口可能 IDOR")
        it2 = it.claim(it.version)
        self.assertIs(it2.status, IntentStatus.VERIFYING)
        self.assertEqual(it2.attempts, 1)
        self.assertEqual(it2.version, 1)

    def test_claim_is_cas(self) -> None:
        it = Intent(task_id="t", intent_id="intent-1", attack_pattern_id="x", hypothesis="h")
        it2 = it.claim(0)
        # 用旧 version 再领一次必须失败（对应 UPDATE ... WHERE version=? 影响 0 行）
        with self.assertRaises(OptimisticLockError):
            it2.claim(0)

    def test_claim_exhausted_raises(self) -> None:
        it = Intent(task_id="t", intent_id="intent-1", attack_pattern_id="x", hypothesis="h",
                    attempts=20, max_attempts=20, version=3)
        with self.assertRaises(IllegalTransition):
            it.claim(3)

    def test_next_pending_prefers_pending(self) -> None:
        a = Intent(task_id="t", intent_id="a", attack_pattern_id="x", hypothesis="h",
                   status=IntentStatus.VERIFYING)
        b = Intent(task_id="t", intent_id="b", attack_pattern_id="x", hypothesis="h")
        self.assertIs(next_pending([a, b]), b)

    def test_next_pending_returns_none_when_done(self) -> None:
        a = Intent(task_id="t", intent_id="a", attack_pattern_id="x", hypothesis="h",
                   status=IntentStatus.CONFIRMED)
        self.assertIsNone(next_pending([a]))


class FactAndSummaryTest(unittest.TestCase):
    def test_fact_requires_type_for_fact_node(self) -> None:
        f = Fact(task_id="t", fact_id="fact-1", fact_type=FactType.OBSERVATION,
                 content="/actuator/env 可访问", confidence=0.95)
        row = f.to_node_row()
        self.assertEqual(row["node_type"], "fact")
        self.assertEqual(row["fact_type"], "observation")

    def test_summary_counts_only_confirmed(self) -> None:
        sev = Severity.HIGH
        confirmed = Finding(task_id="t", user_id=1, vuln_type="x", severity=sev,
                            location_url="http://t/a", location_method="GET",
                            title="t", description="d", evidence_ids=[1],
                            status=FindingStatus.CONFIRMED)
        candidate = Finding(task_id="t", user_id=1, vuln_type="y", severity=sev,
                            location_url="http://t/b", location_method="GET",
                            title="t", description="d")
        summary = summarize_findings([confirmed, candidate])
        self.assertEqual(summary["high"], 1)
        self.assertEqual(summary["critical"], 0)


if __name__ == "__main__":
    unittest.main()
