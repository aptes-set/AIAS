package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskMessageView;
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

import static org.junit.jupiter.api.Assertions.*;

/**
 * W3 real MySQL/Flyway integration: task_message persistence + message task_event + cursor.
 */
@SpringBootTest
class TaskMessageIntegrationTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;
    private static final ObjectMapper JSON = new ObjectMapper();

    @Autowired
    private TaskMessageService messageService;

    @Autowired
    private TaskRuntimeService runtimeService;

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

    @SuppressWarnings("unchecked")
    private List<TaskMessageView> items(Map<String, Object> page) {
        return (List<TaskMessageView>) page.get("items");
    }

    @Test
    void messagesPersistPaginateAndEmitSameMessageEvent() throws Exception {
        TaskView taskA = newTask("messages-a-" + UUID.randomUUID());
        TaskView taskB = newTask("messages-b-" + UUID.randomUUID());

        TaskMessageView m1 = messageService.postUser(USER_ID, taskA.getTaskId(), "现在证据是什么？");
        assertEquals("user", m1.getSender());
        assertEquals("message", m1.getKind());
        assertNull(m1.getToolName());
        assertNull(m1.getToolCallId());
        assertNull(m1.getPayload());
        assertEquals(taskA.getTaskId(), m1.getTaskId());
        assertTrue(m1.getId() > 0);
        assertNotNull(m1.getCreatedAt());

        Map<String, Object> internalBody = new LinkedHashMap<>();
        internalBody.put("role", "assistant");
        internalBody.put("content", "我先查一下原始证据。");
        internalBody.put("kind", "tool_call");
        internalBody.put("toolName", "evidence_query");
        internalBody.put("tool_call_id", "call_001");
        Map<String, Object> nested = new LinkedHashMap<>();
        nested.put("query", "evidence");
        nested.put("count", 2);
        internalBody.put("payload", nested);
        TaskMessageView m2 = messageService.postInternal(taskA.getTaskId(), internalBody);
        assertEquals("assistant", m2.getSender());
        assertEquals("tool_call", m2.getKind());
        assertEquals("evidence_query", m2.getToolName());
        assertEquals("call_001", m2.getToolCallId());
        assertEquals(nested, m2.getPayload());

        // Interleave another task's message so AUTO_INCREMENT ids have a gap inside task A.
        TaskMessageView other = messageService.postUser(USER_ID, taskB.getTaskId(), "B task only");
        assertTrue(other.getId() > m2.getId());

        TaskMessageView m3 = messageService.postInternal(taskA.getTaskId(), Map.of(
                "role", "tool", "content", "{\"evidenceId\":\"ev-1\"}", "kind", "tool_result",
                "tool_name", "evidence_get", "toolCallId", "call_001", "payload", "{\"ok\":true}"));
        assertEquals("tool", m3.getSender());
        assertEquals("evidence_get", m3.getToolName());
        assertEquals(true, ((Map<?, ?>) m3.getPayload()).get("ok"));
        assertTrue(m3.getId() > other.getId());

        // since is exclusive lower bound; nextSince is the last returned id (not id+1).
        Map<String, Object> first = messageService.listForUser(USER_ID, taskA.getTaskId(), 0, 2);
        List<TaskMessageView> page1 = items(first);
        assertEquals(List.of(m1.getId(), m2.getId()), page1.stream().map(TaskMessageView::getId).toList());
        assertEquals(m2.getId(), ((Number) first.get("nextSince")).longValue());
        assertEquals(3L, ((Number) first.get("total")).longValue());

        Map<String, Object> second = messageService.listForUser(
                USER_ID, taskA.getTaskId(), ((Number) first.get("nextSince")).longValue(), 2);
        List<TaskMessageView> page2 = items(second);
        assertEquals(List.of(m3.getId()), page2.stream().map(TaskMessageView::getId).toList(),
                "next page must not skip the message after lastId and must not include task B");
        assertEquals(m3.getId(), ((Number) second.get("nextSince")).longValue());
        assertEquals(3L, ((Number) second.get("total")).longValue());
        assertEquals("tool_result", page2.get(0).getKind());
        assertEquals("assistant", page1.get(1).getSender());
        assertEquals(nested, page1.get(1).getPayload());

        // Empty page keeps since unchanged; no duplicates and no future-id skip.
        Map<String, Object> empty = messageService.listForUser(USER_ID, taskA.getTaskId(), m3.getId(), 2);
        assertTrue(items(empty).isEmpty());
        assertEquals(m3.getId(), ((Number) empty.get("nextSince")).longValue());
        assertEquals(3L, ((Number) empty.get("total")).longValue());
        assertTrue(messageService.listInternal(taskB.getTaskId(), 0, 100).get("items") instanceof List<?> bItems
                && bItems.size() == 1);

        // Internal read uses the same cursor semantics.
        Map<String, Object> internalPage = messageService.listInternal(taskA.getTaskId(), m1.getId(), 1);
        assertEquals(List.of(m2.getId()), items(internalPage).stream().map(TaskMessageView::getId).toList());
        assertEquals(3L, ((Number) internalPage.get("total")).longValue());

        // Every saved message atomically appended one task_event(type=message, payload=view).
        TaskEventPage events = runtimeService.events(USER_ID, taskA.getTaskId(), 0);
        List<Map<String, Object>> messageEvents = new ArrayList<>();
        for (TaskEventView event : events.getEvents()) {
            if ("message".equals(event.getType())) {
                @SuppressWarnings("unchecked")
                Map<String, Object> payload = JSON.readValue(event.getPayload(), Map.class);
                messageEvents.add(payload);
            }
        }
        assertEquals(3, messageEvents.size());
        Map<String, Object> eventView2 = messageEvents.get(1);
        assertEquals(m2.getId(), ((Number) eventView2.get("id")).longValue());
        assertEquals(taskA.getTaskId(), eventView2.get("taskId"));
        assertEquals("assistant", eventView2.get("sender"));
        assertEquals("我先查一下原始证据。", eventView2.get("content"));
        assertEquals("tool_call", eventView2.get("kind"));
        assertEquals("evidence_query", eventView2.get("toolName"));
        assertEquals("call_001", eventView2.get("toolCallId"));
        assertEquals(nested, eventView2.get("payload"));
        assertNotNull(eventView2.get("createdAt"));
    }

    @Test
    void internalDefaultsAliasesPayloadAndSenderMapping() {
        TaskView task = newTask("messages-internal-" + UUID.randomUUID());
        String taskId = task.getTaskId();

        TaskMessageView defaultSender = messageService.postInternal(taskId, Map.of("content", "default role"));
        assertEquals("assistant", defaultSender.getSender());
        assertEquals("message", defaultSender.getKind());

        TaskMessageView userRole = messageService.postInternal(taskId, Map.of("role", "user", "content", "u"));
        assertEquals("user", userRole.getSender());

        TaskMessageView system = messageService.postInternal(taskId, Map.of("sender", "system", "content", "s"));
        assertEquals("system", system.getSender());

        TaskMessageView snakeAliases = messageService.postInternal(taskId, Map.of(
                "sender", "tool", "content", "snake", "tool_name", "http_request",
                "tool_call_id", "call-snake", "payload", "{\"status\":200,\"lines\":[\"a\",\"b\"]}"));
        assertEquals("http_request", snakeAliases.getToolName());
        assertEquals("call-snake", snakeAliases.getToolCallId());
        assertEquals(200, ((Map<?, ?>) snakeAliases.getPayload()).get("status"));

        TaskMessageView camelAliases = messageService.postInternal(taskId, Map.of(
                "role", "assistant", "content", "camel", "toolName", "say_to_user",
                "toolCallId", "call-camel", "payload", List.of("x", "y")));
        assertEquals("say_to_user", camelAliases.getToolName());
        assertEquals("call-camel", camelAliases.getToolCallId());
        assertEquals(List.of("x", "y"), camelAliases.getPayload());

        TaskMessageView plainPayload = messageService.postInternal(taskId, Map.of(
                "role", "tool", "content", "plain", "payload", "not-json text"));
        assertEquals("not-json text", plainPayload.getPayload(),
                "non-JSON payload string is stored as a JSON string and read back unchanged");

        TaskMessageView fromDb = items(messageService.listInternal(taskId, 0, 100)).stream()
                .filter(m -> m.getId().equals(snakeAliases.getId())).findFirst().orElseThrow();
        assertEquals(200, ((Map<?, ?>) fromDb.getPayload()).get("status"));
        assertEquals("call-snake", fromDb.getToolCallId());
    }

    @Test
    void publicAccessRequiresOwnershipAndInternalRequiresExistingTask() {
        TaskView task = newTask("messages-owner-" + UUID.randomUUID());
        messageService.postUser(USER_ID, task.getTaskId(), "owner message");

        BusinessException foreignList = assertThrows(BusinessException.class,
                () -> messageService.listForUser(USER_ID + 7, task.getTaskId(), 0, 100));
        assertEquals(ErrorCode.TASK_NOT_FOUND, foreignList.getCode());
        BusinessException foreignPost = assertThrows(BusinessException.class,
                () -> messageService.postUser(USER_ID + 7, task.getTaskId(), "intrusion"));
        assertEquals(ErrorCode.TASK_NOT_FOUND, foreignPost.getCode());
        BusinessException missingInternal = assertThrows(BusinessException.class,
                () -> messageService.postInternal("00000000-0000-0000-0000-000000000000", Map.of("content", "x")));
        assertEquals(ErrorCode.TASK_NOT_FOUND, missingInternal.getCode());
        BusinessException missingList = assertThrows(BusinessException.class,
                () -> messageService.listInternal("does-not-exist", 0, 100));
        assertEquals(ErrorCode.TASK_NOT_FOUND, missingList.getCode());

        assertEquals(1L, ((Number) messageService.listForUser(
                USER_ID, task.getTaskId(), 0, 100).get("total")).longValue(),
                "foreign posts must not be persisted");

        BusinessException blank = assertThrows(BusinessException.class,
                () -> messageService.postUser(USER_ID, task.getTaskId(), "   "));
        assertEquals(ErrorCode.PARAM_ERROR, blank.getCode());
        BusinessException badRole = assertThrows(BusinessException.class,
                () -> messageService.postInternal(task.getTaskId(), Map.of("role", "critic", "content", "x")));
        assertEquals(ErrorCode.PARAM_ERROR, badRole.getCode());
    }
}
