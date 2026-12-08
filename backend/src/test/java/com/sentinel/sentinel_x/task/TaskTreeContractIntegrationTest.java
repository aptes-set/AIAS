package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.testsupport.AiastestCleanup;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P4-08（stale tree version）与证据详情（P2 / P4-09 抽屉数据源）的集成测试。
 */
@SpringBootTest
class TaskTreeContractIntegrationTest {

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

    private TaskView newTask(String suffix) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(AiastestCleanup.testTarget(suffix));
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    @Test
    void staleTreeVersionIsRejectedWithReadableConflictAndNoSilentOverwrite() {
        String taskId = newTask("tree-conflict").getTaskId();
        Map<String, Object> tree = taskTreeService.get(taskId);
        int version = ((Number) tree.get("version")).intValue();

        // 第一次提交成功，版本 +1。
        taskTreeService.saveWithExpectedVersion(taskId, tree, version);
        Integer afterFirst = jdbc.queryForObject(
                "SELECT version FROM task_tree WHERE task_id = ?", Integer.class, taskId);
        assertEquals(version + 1, afterFirst);

        // 拿旧版本再提交：必须 409/TASK_CONFLICT，且错误可读（含版本号）。
        BusinessException conflict = assertThrows(BusinessException.class,
                () -> taskTreeService.saveWithExpectedVersion(taskId, tree, version));
        assertEquals(ErrorCode.TASK_CONFLICT, conflict.getCode());
        assertNotNull(conflict.getMessage());
        assertTrue(conflict.getMessage().contains(String.valueOf(version)),
                "冲突信息必须包含客户端提交的期望版本: " + conflict.getMessage());
        assertTrue(conflict.getMessage().contains("版本"),
                "冲突信息必须说明是版本冲突: " + conflict.getMessage());

        // 不静默覆盖：版本仍是第一次提交后的值。
        Integer afterConflict = jdbc.queryForObject(
                "SELECT version FROM task_tree WHERE task_id = ?", Integer.class, taskId);
        assertEquals(version + 1, afterConflict);
    }

    @Test
    void evidenceDetailReturnsCamelCaseContractAndRejectsCrossTaskEvidence() {
        TaskView owner = newTask("evidence-owner");
        String ownerTaskId = owner.getTaskId();
        taskTreeService.getOrCreate(ownerTaskId);
        Map<String, Object> evidence = taskTreeService.addEvidence(
                ownerTaskId, "http_exchange", "http_request", "HTTP 200 OK",
                Map.of("status", 200, "url", "/login"));
        String evidenceId = String.valueOf(evidence.get("id"));

        Map<String, Object> detail = taskTreeService.evidenceDetail(ownerTaskId, evidenceId);
        assertEquals(evidenceId, detail.get("evidenceId"));
        assertEquals(ownerTaskId, detail.get("taskId"));
        assertEquals("http_exchange", detail.get("type"));
        assertEquals("http_request", detail.get("source"));
        assertEquals("HTTP 200 OK", detail.get("summary"));
        assertTrue(detail.get("payload") instanceof Map);
        assertEquals(200, ((Map<?, ?>) detail.get("payload")).get("status"));
        assertNotNull(detail.get("createdAt"));
        assertTrue(detail.get("createdAt") instanceof LocalDateTime);

        // 同一条 evidence 挂到别人的 task 名下 -> 拒绝（不泄露存在性）。
        TaskView other = newTask("evidence-other");
        BusinessException crossTask = assertThrows(BusinessException.class,
                () -> taskTreeService.evidenceDetail(other.getTaskId(), evidenceId));
        assertEquals(ErrorCode.TASK_NOT_FOUND, crossTask.getCode());

        BusinessException missing = assertThrows(BusinessException.class,
                () -> taskTreeService.evidenceDetail(ownerTaskId, "does-not-exist"));
        assertEquals(ErrorCode.TASK_NOT_FOUND, missing.getCode());
    }
}
