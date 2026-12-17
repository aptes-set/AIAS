package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P1-2 / P1-3 验收：finding 只写 task_finding（UUID 不截断）+ 假设状态可显式改。
 *
 * <p>P1-2：AI 的 finding_create 走 {@code POST /api/internal/v1/tasks/{taskId}/tree/finding}，
 * 必须落到 task_finding。AI-first 合同下 confirmed 按 AI 输出保存：无 evidence 不拒绝，
 * 但给出的 evidence 必须是本任务真实存在的数据（跨任务引用仍拒绝）。</p>
 *
 * <p>P1-3：tree_update 之前是 no-op，现在通过 PATCH 假设状态真正落库。</p>
 */
@SpringBootTest
@Transactional
class TaskTreeFindingContractIntegrationTest {

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private TaskTreeService taskTreeService;

    @Autowired
    private JdbcTemplate jdbc;

    private TaskView newTask(String target) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(target);
        return taskRuntimeService.create(1L, request);
    }

    @Test
    void addFindingWithoutHypothesisLandsInTaskFinding() {
        TaskView task = newTask("https://finding-no-hypothesis.example");
        Map<String, Object> evidence = taskTreeService.addEvidence(
                task.getTaskId(), "tool_result", "nuclei_scan", "exposed .git", Map.of("path", "/.git"));
        String evidenceId = String.valueOf(evidence.get("id"));

        Map<String, Object> finding = taskTreeService.addFinding(
                task.getTaskId(), null, "Git 目录泄露", "high", "confirmed", List.of(evidenceId));

        assertEquals("confirmed", finding.get("status"));
        assertNull(finding.get("hypothesis_id"), "无假设的 finding 必须允许（V24 放宽）");
        assertEquals(List.of(evidenceId), finding.get("evidence_ids"));
        assertEquals(1, taskTreeService.findings(task.getTaskId()).size());
    }

    @Test
    void confirmedWithoutEvidenceIsAcceptedAsAiConfirmed() {
        TaskView task = newTask("https://finding-gate.example");
        Map<String, Object> finding = taskTreeService.addFinding(
                task.getTaskId(), null, "无证据的结论", "critical", "confirmed", List.of());

        assertEquals("confirmed", finding.get("status"));
        assertEquals("confirmed", finding.get("ai_verdict"));
        assertEquals("ai_confirmed", finding.get("verification_level"));
        assertEquals(List.of(), finding.get("evidence_ids"));
        assertEquals(1, taskTreeService.findings(task.getTaskId()).size());
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT status, ai_verdict, verification_level, evidence_ids FROM task_finding WHERE id = ?",
                finding.get("id"));
        assertEquals("confirmed", row.get("status"));
        assertEquals("confirmed", row.get("ai_verdict"));
        assertEquals("ai_confirmed", row.get("verification_level"));
    }

    @Test
    void evidenceFromAnotherTaskIsRejected() {
        TaskView mine = newTask("https://finding-mine.example");
        TaskView other = newTask("https://finding-other.example");
        Map<String, Object> foreign = taskTreeService.addEvidence(
                other.getTaskId(), "tool_result", "http_request", "foreign", Map.of());
        String foreignId = String.valueOf(foreign.get("id"));

        BusinessException ex = assertThrows(BusinessException.class, () -> taskTreeService.addFinding(
                mine.getTaskId(), null, "跨任务证据", "high", "confirmed", List.of(foreignId)));
        assertTrue(String.valueOf(ex.getMessage()).contains("evidence"), ex.getMessage());
    }

    @Test
    void sameHypothesisFindingIsIdempotentAndMergesEvidence() {
        TaskView task = newTask("https://finding-idempotent.example");
        String hypothesisId = String.valueOf(
                ((List<Map<String, Object>>) taskTreeService.get(task.getTaskId()).get("hypotheses"))
                        .get(0).get("id"));
        String ev1 = String.valueOf(taskTreeService.addEvidence(
                task.getTaskId(), "tool_result", "http_request", "a", Map.of()).get("id"));
        String ev2 = String.valueOf(taskTreeService.addEvidence(
                task.getTaskId(), "tool_result", "http_request", "b", Map.of()).get("id"));

        Map<String, Object> first = taskTreeService.addFinding(
                task.getTaskId(), hypothesisId, "越权访问", "high", "candidate", List.of(ev1));
        Map<String, Object> second = taskTreeService.addFinding(
                task.getTaskId(), hypothesisId, "越权访问", "high", "confirmed", List.of(ev2));

        assertEquals(first.get("id"), second.get("id"), "同一假设只能有一条 finding");
        assertEquals("confirmed", second.get("status"));
        assertEquals(List.of(ev1, ev2), second.get("evidence_ids"));
        assertEquals(1, taskTreeService.findings(task.getTaskId()).size());
    }

    @Test
    void hypothesisStatusUpdateIsPersisted() {
        TaskView task = newTask("https://hypothesis-status.example");
        String hypothesisId = String.valueOf(
                ((List<Map<String, Object>>) taskTreeService.get(task.getTaskId()).get("hypotheses"))
                        .get(0).get("id"));

        Map<String, Object> updated = taskTreeService.updateHypothesisStatus(
                task.getTaskId(), hypothesisId, "dead", List.of());
        assertEquals("dead", updated.get("status"));

        Map<String, Object> reread = (Map<String, Object>)
                ((List<Map<String, Object>>) taskTreeService.get(task.getTaskId()).get("hypotheses"))
                        .stream().filter(h -> hypothesisId.equals(String.valueOf(h.get("id"))))
                        .findFirst().orElseThrow();
        assertEquals("dead", reread.get("status"), "状态必须真的落库，不能只回显");
    }

    @Test
    void hypothesisStatusRejectsVerified() {
        TaskView task = newTask("https://hypothesis-verified.example");
        String hypothesisId = String.valueOf(
                ((List<Map<String, Object>>) taskTreeService.get(task.getTaskId()).get("hypotheses"))
                        .get(0).get("id"));
        BusinessException ex = assertThrows(BusinessException.class, () -> taskTreeService
                .updateHypothesisStatus(task.getTaskId(), hypothesisId, "verified", List.of()));
        assertTrue(String.valueOf(ex.getMessage()).contains("verified"), ex.getMessage());
    }
}
