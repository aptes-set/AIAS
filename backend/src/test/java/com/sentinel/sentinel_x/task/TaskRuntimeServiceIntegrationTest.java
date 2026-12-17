package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskAuthorizationUpdateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskView;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertThrows;

/**
 * Requires the local MySQL schema (aias) and V18 migration. It is a P2 smoke test
 * for the real MyBatis path, not a replacement for the P11 E2E suite.
 */
@SpringBootTest
@Transactional(isolation = Isolation.READ_COMMITTED)
class TaskRuntimeServiceIntegrationTest {

    @Autowired
    private TaskRuntimeService service;

    @Test
    void createThenStopWritesTaskTransitionAndEvent() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("http://sx-lab-web:8080");
        request.setMode("auto");
        request.setHint("p2 smoke");
        request.setScope(Map.of("allow_hosts", new String[]{"sx-lab-web"}));

        TaskView created = service.create(1L, request);
        assertNotNull(created.getTaskId());
        assertEquals("planning", created.getState());
        assertEquals("p2 smoke", created.getUserIntent(),
                "create hint must be persisted and exposed for the AI worker");

        TaskEventPage first = service.events(1L, created.getTaskId(), 0);
        assertFalse(first.getEvents().isEmpty());
        assertEquals("state_changed", first.getEvents().get(0).getType());
        assertTrue(first.getEvents().get(0).getPayload().contains("created"));

        TaskView stopped = service.stop(1L, created.getTaskId(), "p2 test stop");
        assertEquals("stopped", stopped.getState());
        assertTrue(stopped.getStopRequested());
        assertNotNull(service.report(1L, created.getTaskId()));
        assertTrue(service.report(1L, created.getTaskId()).getContent().contains("渗透测试报告"));

        // finalize/stop is idempotent and must not create a second report
        var firstReport = service.report(1L, created.getTaskId());
        service.stop(1L, created.getTaskId(), "second stop");
        var secondReport = service.report(1L, created.getTaskId());
        assertEquals(firstReport.getCreatedAt(), secondReport.getCreatedAt());
        assertEquals(firstReport.getContent(), secondReport.getContent());
        assertFalse(service.timeline(1L, created.getTaskId()).isEmpty());
        assertNotNull(service.intervene(1L, created.getTaskId(), "prioritize auth"));
        assertTrue(service.timeline(1L, created.getTaskId()).stream()
                .anyMatch(item -> "intervention_note".equals(item.get("type"))));

        TaskEventPage after = service.events(1L, created.getTaskId(), 0);
        assertTrue(after.getEvents().size() > first.getEvents().size());
    }

    @Test
    void supplementAuthorizationPersistsExplicitScopeAndNotifiesTrace() {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget("https://www.example.com/");
        request.setMode("auto");
        request.setHint("检查登录页只读响应");
        TaskView created = service.create(1L, request);
        assertEquals(null, created.getAuthorizationRef());

        TaskAuthorizationUpdateRequest update = new TaskAuthorizationUpdateRequest();
        update.setAuthorizationRef("SRC-2026-00123");
        update.setScope(Map.of(
                "allow_hosts", List.of("www.example.com", "api.example.com"),
                "exclude_hosts", List.of("pay.example.com"),
                "authorizer", "Example SRC",
                "authorizer_contact", "security@example.com",
                "authorization_url", "https://src.example.com/project/1",
                "authorization_window_start", "2026-12-16T09:00",
                "authorization_window_end", "2026-12-16T18:00",
                "authorization_notes", "仅只读验证"));

        TaskView updated = service.updateAuthorization(1L, created.getTaskId(), update);
        assertEquals("SRC-2026-00123", updated.getAuthorizationRef());
        assertEquals("检查登录页只读响应", updated.getUserIntent());
        assertEquals(List.of("www.example.com", "api.example.com"),
                updated.getScope().get("allow_hosts"));
        assertEquals(List.of("pay.example.com"), updated.getScope().get("exclude_hosts"));
        assertEquals("Example SRC", updated.getScope().get("authorizer"));
        assertEquals("2026-12-16T18:00", updated.getScope().get("authorization_window_end"));
        assertTrue(service.events(1L, created.getTaskId(), 0).getEvents().stream()
                .anyMatch(event -> "authorization_updated".equals(event.getType())
                        && event.getPayload().contains("SRC-2026-00123")));

        TaskAuthorizationUpdateRequest blank = new TaskAuthorizationUpdateRequest();
        blank.setAuthorizationRef("  ");
        assertThrows(com.sentinel.sentinel_x.common.BusinessException.class,
                () -> service.updateAuthorization(1L, created.getTaskId(), blank));
    }
}
