package com.sentinel.sentinel_x.testsupport;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P2-02：按 task_id 精确清理 + 不波及业务表的证明。
 *
 * <p>这是"清理后行数为 0"的验收测试，也是后续集成测试 {@code @AfterEach} 清理模式的示范。</p>
 */
@SpringBootTest
class AiastestCleanupTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;

    @Autowired
    private TaskRuntimeService runtimeService;

    @Autowired
    private TaskTreeService taskTreeService;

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

    private TaskView newTask(String target) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(target);
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    /** 让任务在 9 张任务域表里都留下数据（树/attempt/evidence/finding/report/transition/scope/event）。 */
    private void fillTaskDomain(String taskId) {
        taskTreeService.getOrCreate(taskId);
        taskTreeService.addHypothesis(taskId, "business", "cleanup fixture", "", 0.5);
        List<Map<String, Object>> frontier = taskTreeService.frontier(taskId, 5);
        String hypothesisId = String.valueOf(frontier.get(0).get("id"));
        taskTreeService.recordAttempt(taskId, hypothesisId, "http_request",
                "fp-" + taskId, "success", List.of());
        Map<String, Object> evidence = taskTreeService.addEvidence(
                taskId, "http_exchange", "http_request", "HTTP 200", Map.of("status", 200));
        taskTreeService.verifyHypothesis(taskId, hypothesisId,
                List.of(String.valueOf(evidence.get("id"))), "Auth boundary", "high");
        runtimeService.stop(USER_ID, taskId, "cleanup fixture");
    }

    @Test
    void deleteTaskZeroesEveryTaskScopedTableAndLeavesBusinessTablesAlone() {
        long assetsBefore = AiastestCleanup.tableCount(jdbc, "asset");
        long vulnerabilitiesBefore = AiastestCleanup.tableCount(jdbc, "vulnerability");
        long scanReportsBefore = AiastestCleanup.tableCount(jdbc, "scan_report");

        TaskView task = newTask(AiastestCleanup.testTarget("cleanup-" + UUID.randomUUID()));
        String taskId = task.getTaskId();
        fillTaskDomain(taskId);

        Map<String, Integer> before = AiastestCleanup.rowCounts(jdbc, taskId);
        assertEquals(1, before.get("task"));
        assertEquals(1, before.get("task_scope"));
        assertEquals(1, before.get("task_tree"));
        assertEquals(1, before.get("task_attempt"));
        assertEquals(1, before.get("task_evidence"));
        assertEquals(1, before.get("task_finding"));
        assertEquals(1, before.get("task_report"));
        assertTrue(before.get("task_event") > 0, "事件表应有数据");
        assertTrue(before.get("task_transition") > 0, "状态流转表应有数据");

        Map<String, Integer> deleted = AiastestCleanup.deleteTask(jdbc, taskId);
        for (String table : AiastestCleanup.taskTables()) {
            assertTrue(deleted.get(table) > 0, table + " 应删除到行");
            assertEquals(0, AiastestCleanup.rowCount(jdbc, table,
                    "task".equals(table) ? "id" : "task_id", taskId),
                    table + " 清理后行数必须为 0");
        }

        // 业务表一行都不能动。
        assertEquals(assetsBefore, AiastestCleanup.tableCount(jdbc, "asset"));
        assertEquals(vulnerabilitiesBefore, AiastestCleanup.tableCount(jdbc, "vulnerability"));
        assertEquals(scanReportsBefore, AiastestCleanup.tableCount(jdbc, "scan_report"));
    }

    @Test
    void cleanupRefusesTaskWithoutTestPrefix() {
        String taskId = UUID.randomUUID().toString();
        jdbc.update("INSERT INTO task (id, user_id, target_url, mode, state, stop_requested,"
                        + " created_at, updated_at, version) VALUES (?, ?, ?, 'auto', 'created', 0,"
                        + " NOW(3), NOW(3), 0)",
                taskId, USER_ID, "https://prod-looking.example.com");

        IllegalStateException refused = assertThrows(IllegalStateException.class,
                () -> AiastestCleanup.deleteTask(jdbc, taskId));
        assertTrue(refused.getMessage().contains(AiastestCleanup.TARGET_PREFIX));
        assertEquals(1, AiastestCleanup.rowCount(jdbc, "task", "id", taskId),
                "非测试任务必须保持原样");

        // 测试自己造的这条 fixture 由测试自己删除（不走清理工具，验证工具确实没删）。
        jdbc.update("DELETE FROM task WHERE id = ?", taskId);
    }
}
