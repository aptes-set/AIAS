package com.sentinel.sentinel_x.auth;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.AuthLabService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P2-06/P2-07 状态机集成验收（真实 MySQL + 真实状态机/事件/证据表）：
 *
 * - running → waiting_login → running；
 * - running → blocked_biometric → running（人工切换浏览器后）；
 * - 每次进入 waiting 都有 state_changed + 语义事件；
 * - 登录成功写 session 证据，且证据里没有密码明文。
 *
 * 事务回滚，不污染任务表。
 */
@SpringBootTest
@Transactional(isolation = Isolation.READ_COMMITTED)
class AuthWaitingStateIntegrationTest {

    private static final String SECRET = "Sup3rSecret!";

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private TaskTreeService taskTreeService;

    @Autowired
    private AuthLabService authLabService;

    @Test
    void waitingLoginRoundTripWritesEventsEvidenceAndState() {
        String taskId = createRunningTask();

        // ---- running → waiting_login（challenge）----
        String state = authLabService.onChallenge(taskId, "lab-login", "/auth-lab/login");
        assertEquals("waiting_login", state);

        List<TaskEventView> events = taskRuntimeService.events(1L, taskId, 0).getEvents();
        assertTrue(hasType(events, "waiting_login"), "进入 waiting_login 必须有语义事件");
        assertTrue(events.stream().anyMatch(event -> "state_changed".equals(event.getType())
                && event.getPayload().contains("waiting_login")), "进入 waiting_login 必须有 state_changed");

        // ---- waiting_login → running（submit 成功）----
        String afterSubmit = authLabService.onSubmitResult(taskId, "lab-login", "verify",
                Map.of("email", "lab@aias.local", "password", SECRET),
                Map.of("ok", true));
        assertEquals("running", afterSubmit);

        List<Map<String, Object>> evidence = taskTreeService.evidence(taskId);
        assertTrue(evidence.stream().anyMatch(item -> "session".equals(item.get("type"))
                        && "auth:lab-login".equals(item.get("source"))),
                "登录成功必须写 session 证据");
        for (Map<String, Object> item : evidence) {
            assertFalse(String.valueOf(item.get("payload")).contains(SECRET), "证据不得包含密码明文");
            assertFalse(String.valueOf(item.get("summary")).contains(SECRET), "证据摘要不得包含密码明文");
        }

        events = taskRuntimeService.events(1L, taskId, 0).getEvents();
        assertTrue(hasType(events, "auth_completed"));
        assertTrue(hasType(events, "local_login"));

        // ---- running → blocked_biometric → running ----
        String blocked = taskRuntimeService
                .transitionExternal(taskId, "blocked_biometric", "auth", "biometric required", Map.of())
                .getState();
        assertEquals("blocked_biometric", blocked);
        String resumed = taskRuntimeService
                .transitionExternal(taskId, "running", "user", "browser switched by human", Map.of())
                .getState();
        assertEquals("running", resumed);

        events = taskRuntimeService.events(1L, taskId, 0).getEvents();
        assertTrue(hasType(events, "state_changed"));
        assertEquals("running", taskRuntimeService.get(1L, taskId).getState());
    }

    @Test
    void failedLoginKeepsWaitingState() {
        String taskId = createRunningTask();
        authLabService.onChallenge(taskId, "lab-login", "/auth-lab/login");

        String state = authLabService.onSubmitResult(taskId, "lab-login", "verify",
                Map.of("email", "lab@aias.local", "password", SECRET),
                Map.of("ok", false, "message", "邮箱或密码错误: " + SECRET));

        assertEquals("waiting_login", state);
        List<TaskEventView> events = taskRuntimeService.events(1L, taskId, 0).getEvents();
        assertTrue(hasType(events, "login_failed"));
        for (TaskEventView event : events) {
            assertFalse(event.getPayload().contains(SECRET), "事件 payload 不得包含密码明文");
        }
    }

    @Test
    void challengeFromPlanningEntersWaitingLogin() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("http://sx-lab-web:8080");
        request.setMode("login");
        TaskView created = taskRuntimeService.create(1L, request);
        assertEquals("planning", created.getState());

        String state = authLabService.onChallenge(created.getTaskId(), "lab-login", "/auth-lab/login");
        assertEquals("waiting_login", state, "仅登录测试允许 planning 直接进入 waiting_login");
        assertTrue(hasType(taskRuntimeService.events(1L, created.getTaskId(), 0).getEvents(),
                "waiting_login"));
    }

    // ------------------------------------------------------------------

    private String createRunningTask() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("http://sx-lab-web:8080");
        request.setMode("login");
        TaskView created = taskRuntimeService.create(1L, request);
        assertEquals("planning", created.getState());
        taskRuntimeService.transitionExternal(created.getTaskId(), "running", "system",
                "worker start", Map.of());
        return created.getTaskId();
    }

    private boolean hasType(List<TaskEventView> events, String type) {
        return events.stream().anyMatch(event -> type.equals(event.getType()));
    }
}
