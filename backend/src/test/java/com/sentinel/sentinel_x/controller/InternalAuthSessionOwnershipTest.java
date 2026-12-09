package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.AuthSession;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * N-23 验收：内部 session 端点不再信任调用方声明的 X-User-Id。
 *
 * <p>负向用例是重点：伪造 user_id 必须 400 **且零写入**（用行数证明），
 * 不存在的 task 必须 404（不是 500），不传 X-User-Id 走 task 真实归属。</p>
 */
@SpringBootTest
@Transactional
class InternalAuthSessionOwnershipTest {

    private static final long OWNER_ID = 1L;
    private static final long OTHER_ID = 2L;

    @Autowired
    private InternalAuthSessionController controller;

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private AuthSessionMapper authSessionMapper;

    private String newTask() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://n23-" + UUID.randomUUID().toString().substring(0, 8) + ".example");
        TaskView view = taskRuntimeService.create(OWNER_ID, request);
        return view.getTaskId();
    }

    private long sessionRows(String taskId) {
        QueryWrapper<AuthSession> wrapper = new QueryWrapper<>();
        wrapper.eq("task_id", taskId);
        Long count = authSessionMapper.selectCount(wrapper);
        return count == null ? 0L : count;
    }

    private Map<String, Object> body(String label) {
        return Map.of(
                "label", label,
                "roleTag", "user",
                "cookies", Map.of("sid", "n23-" + UUID.randomUUID()),
                "headers", Map.of("X-Lab-Role", "user"),
                "ttlSeconds", 600);
    }

    @Test
    void correctUserIdWritesSessionUnderTaskOwner() {
        String taskId = newTask();
        Result<Map<String, Object>> result = controller.create(taskId, OWNER_ID, body("alice"));
        assertNotNull(result.getData(), "session must be created");
        assertNotNull(result.getData().get("id"));
        assertEquals(1L, sessionRows(taskId), "one row must be written");
    }

    @Test
    void forgedUserIdIsRejectedAndWritesNothing() {
        String taskId = newTask();
        long before = sessionRows(taskId);
        ContractException ex = assertThrows(ContractException.class,
                () -> controller.create(taskId, OTHER_ID, body("forged")),
                "forged X-User-Id must be rejected");
        assertEquals(400, ex.getStatus(), "forged owner must be a 400, got " + ex.getStatus());
        assertTrue(ex.getMessage().contains("X-User-Id"), "message must name the header");
        assertEquals(before, sessionRows(taskId), "no row may be written on a rejected create");
        assertEquals(0L, before, "the task must start with no sessions");
    }

    @Test
    void missingUserIdFallsBackToTaskOwner() {
        String taskId = newTask();
        Result<Map<String, Object>> result = controller.create(taskId, null, body("primary"));
        assertNotNull(result.getData().get("id"), "backward compatible create without header");
        assertEquals(1L, sessionRows(taskId));
    }

    @Test
    void readEndpointChecksOwnershipToo() {
        String taskId = newTask();
        String sessionId = String.valueOf(controller.create(taskId, OWNER_ID, body("reader")).getData().get("id"));

        ContractException denied = assertThrows(ContractException.class,
                () -> controller.get(taskId, sessionId, OTHER_ID),
                "reading with a foreign user id must be rejected");
        assertEquals(400, denied.getStatus());

        Result<Map<String, Object>> ok = controller.get(taskId, sessionId, OWNER_ID);
        assertNotNull(ok.getData().get("cookies"), "owner reads decrypted cookies");
    }

    @Test
    void unknownTaskIs404Not500() {
        ContractException ex = assertThrows(ContractException.class,
                () -> controller.create("does-not-exist-" + UUID.randomUUID(), OWNER_ID, body("ghost")));
        assertEquals(404, ex.getStatus(), "unknown task must be 404");
        ContractException readEx = assertThrows(ContractException.class,
                () -> controller.get("does-not-exist-" + UUID.randomUUID(), "s1", OWNER_ID));
        assertEquals(404, readEx.getStatus());
    }
}
