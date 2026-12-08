package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.ContractException;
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
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P5-05 负向硬校验：{@code task_finding.status='confirmed'} 必须挂在 verified=1 的 PoC 上。
 *
 * <p>覆盖拒绝与放行两侧：</p>
 * <ul>
 *   <li>无 poc_id → 409 POC_REQUIRED；</li>
 *   <li>PoC 存在但 verified=0 → 409 POC_REQUIRED；</li>
 *   <li>PoC 属于另一个任务 → 409 POC_REQUIRED；</li>
 *   <li>verified=1 且属于本任务 → 放行，并把 poc_id 落库。</li>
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
    void confirmedWithoutPocIsRejectedWithPocRequired() {
        TaskView task = newTask("gate-no-poc-" + UUID.randomUUID());
        String evidenceId = evidence(task.getTaskId(), "无 PoC 的证据");

        ContractException ex = assertThrows(ContractException.class, () -> taskTreeService.addFinding(
                task.getTaskId(), null, "没有 PoC 的confirmed", "high", "confirmed",
                List.of(evidenceId), null));

        assertEquals(409, ex.getStatus());
        assertEquals(ContractException.POC_REQUIRED, ex.getCode());
        assertTrue(ex.getMessage().contains("poc_id"), ex.getMessage());
        assertEquals(0, taskTreeService.findings(task.getTaskId()).size(), "拒绝后不能留下 finding");
    }

    @Test
    void confirmedWithUnverifiedPocIsRejected() {
        TaskView task = newTask("gate-unverified-" + UUID.randomUUID());
        String evidenceId = evidence(task.getTaskId(), "未复现的证据");
        String pocId = poc(task.getTaskId(), 0);

        ContractException ex = assertThrows(ContractException.class, () -> taskTreeService.addFinding(
                task.getTaskId(), null, "PoC 未复现", "high", "confirmed",
                List.of(evidenceId), pocId));

        assertEquals(409, ex.getStatus());
        assertEquals(ContractException.POC_REQUIRED, ex.getCode());
        assertTrue(ex.getMessage().contains("verified=0"), ex.getMessage());
    }

    @Test
    void confirmedWithForeignPocIsRejected() {
        TaskView mine = newTask("gate-mine-" + UUID.randomUUID());
        TaskView other = newTask("gate-other-" + UUID.randomUUID());
        String evidenceId = evidence(mine.getTaskId(), "跨任务 PoC 的证据");
        String foreignPocId = poc(other.getTaskId(), 1);

        ContractException ex = assertThrows(ContractException.class, () -> taskTreeService.addFinding(
                mine.getTaskId(), null, "拿别人的 PoC", "high", "confirmed",
                List.of(evidenceId), foreignPocId));

        assertEquals(409, ex.getStatus());
        assertEquals(ContractException.POC_REQUIRED, ex.getCode());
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
