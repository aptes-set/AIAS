package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskView;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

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
}
