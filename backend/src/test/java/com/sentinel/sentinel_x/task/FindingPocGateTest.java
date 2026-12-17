package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.testsupport.AiastestCleanup;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

/**
 * AI-first 行为（取代旧 P5-05 {@code POC_REQUIRED} 硬门禁）：
 * {@code task_finding.status='confirmed'} 按 AI 输出落库，缺 PoC、PoC 未复现或
 * PoC 不属于本任务都不再以 409 拒绝或降级。真实落库与可选 poc_id 保留仍验证。
 *
 * <p>覆盖：</p>
 * <ul>
 *   <li>无 poc_id → confirmed + ai_verdict=confirmed + verification_level=ai_confirmed；</li>
 *   <li>PoC verified=0 → 仍 confirmed，poc_id 可空/可选落库；</li>
 *   <li>PoC 属于另一个任务 → 不再因 proof gate 拒绝 AI confirmed；</li>
 *   <li>verified=1 且属于本任务 → 放行并持久化 poc_id。</li>
 * </ul>
 */
@SpringBootTest
class FindingPocGateTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;

    @Autowired
    private TaskRuntimeService runtimeService;

    @Autowired
    private TaskTreeService taskTreeService;

    @Autowired
    private TaskPocService taskPocService;

    @Autowired
    private JdbcTemplate jdbc;

    private final List<String> createdTaskIds = new ArrayList<>();

    @BeforeEach
    void cleanBefore() {
        AiastestCleanup.deleteAllTestTasks(jdbc);
        createdTaskIds.clear();
    }

    @AfterEach
    void cleanAfter() {
        for (String taskId : createdTaskIds) {
            AiastestCleanup.deleteTask(jdbc, taskId);
        }
        createdTaskIds.clear();
    }

    private TaskView newTask(String suffix) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(AiastestCleanup.testTarget(suffix));
        request.setMode("auto");
        request.setScope(Map.of("allow_hosts", List.of("127.0.0.1")));
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    private String evidence(String taskId, String summary) {
        return String.valueOf(taskTreeService.addEvidence(
                taskId, "http_exchange", "p5-gate", summary, Map.of("status", 200)).get("id"));
    }

    private String poc(String taskId, int verified) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "gate-poc-" + verified);
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://127.0.0.1/gate\"}");
        body.put("verified", verified);
        return String.valueOf(taskPocService.addPoc(taskId, body).get("id"));
    }

    @Test
    void confirmedWithoutPocIsPersistedAsAiConfirmed() {
        TaskView task = newTask("gate-no-poc-" + UUID.randomUUID());
        String evidenceId = evidence(task.getTaskId(), "无 PoC 的证据");

        Map<String, Object> finding = taskTreeService.addFinding(
                task.getTaskId(), null, "没有 PoC 的confirmed", "high", "confirmed",
                List.of(evidenceId), null);

        assertEquals("confirmed", finding.get("status"));
        assertEquals("confirmed", finding.get("ai_verdict"));
        assertEquals("ai_confirmed", finding.get("verification_level"));
        assertEquals(1, taskTreeService.findings(task.getTaskId()).size(), "AI confirmed 必须真实入库");
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT status, ai_verdict, verification_level, poc_id FROM task_finding WHERE id = ?",
                finding.get("id"));
        assertEquals("confirmed", row.get("status"));
        assertEquals("confirmed", row.get("ai_verdict"));
        assertEquals("ai_confirmed", row.get("verification_level"));
    }

    @Test
    void confirmedWithUnverifiedPocIsStillAccepted() {
        TaskView task = newTask("gate-unverified-" + UUID.randomUUID());
        String evidenceId = evidence(task.getTaskId(), "未复现的证据");
        String pocId = poc(task.getTaskId(), 0);

        Map<String, Object> finding = taskTreeService.addFinding(
                task.getTaskId(), null, "PoC 未复现", "high", "confirmed",
                List.of(evidenceId), pocId);

        assertEquals("confirmed", finding.get("status"));
        assertEquals("confirmed", finding.get("ai_verdict"));
        assertEquals("ai_confirmed", finding.get("verification_level"));
        assertEquals(pocId, finding.get("poc_id"));
    }

    @Test
    void confirmedWithForeignPocIsNotBlockedByProofGate() {
        TaskView mine = newTask("gate-mine-" + UUID.randomUUID());
        TaskView other = newTask("gate-other-" + UUID.randomUUID());
        String evidenceId = evidence(mine.getTaskId(), "跨任务 PoC 的证据");
        String foreignPocId = poc(other.getTaskId(), 1);

        Map<String, Object> finding = taskTreeService.addFinding(
                mine.getTaskId(), null, "拿别人的 PoC", "high", "confirmed",
                List.of(evidenceId), foreignPocId);

        assertEquals("confirmed", finding.get("status"));
        assertEquals("ai_confirmed", finding.get("verification_level"));
    }

    @Test
    void confirmedWithVerifiedPocIsAcceptedAndPersistsPocId() {
        TaskView task = newTask("gate-ok-" + UUID.randomUUID());
        String evidenceId = evidence(task.getTaskId(), "已复现的证据");
        String pocId = poc(task.getTaskId(), 1);

        Map<String, Object> finding = taskTreeService.addFinding(
                task.getTaskId(), null, "已复现的越权", "high", "confirmed",
                List.of(evidenceId), pocId);

        assertEquals("confirmed", finding.get("status"));
        assertEquals("confirmed", finding.get("ai_verdict"));
        assertEquals("ai_confirmed", finding.get("verification_level"));
        assertEquals(pocId, finding.get("poc_id"));

        String storedPocId = jdbc.queryForObject(
                "SELECT poc_id FROM task_finding WHERE id = ?", String.class, finding.get("id"));
        assertEquals(pocId, storedPocId, "poc_id 必须真的落库，而不是只回显");
    }

    @Test
    void candidateFindingDoesNotNeedPoc() {
        TaskView task = newTask("gate-candidate-" + UUID.randomUUID());
        String evidenceId = evidence(task.getTaskId(), "候选证据");

        Map<String, Object> finding = taskTreeService.addFinding(
                task.getTaskId(), null, "候选发现", "medium", "candidate",
                List.of(evidenceId), null);

        assertNotNull(finding.get("id"));
        assertEquals("candidate", finding.get("status"));
    }
}
