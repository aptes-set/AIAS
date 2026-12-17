package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.dto.TaskMessageView;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskMessageService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * W3 HTTP contract tests: public ownership delegation + internal role/payload aliases and
 * camelCase TaskMessageView JSON. Persistence is covered by TaskMessageIntegrationTest.
 */
class TaskMessageControllerTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private TaskMessageService messageService;
    private MockMvc mvc;

    @BeforeEach
    void setUp() {
        messageService = mock(TaskMessageService.class);
        UserAccountService userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);
        mvc = MockMvcBuilders.standaloneSetup(
                        new TaskMessageController(messageService, userAccountService),
                        new InternalTaskMessageController(messageService))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private TaskMessageView sampleView(String sender, String content) {
        TaskMessageView view = new TaskMessageView();
        view.setId(12L);
        view.setTaskId("task-1");
        view.setSender(sender);
        view.setContent(content);
        view.setKind("message");
        view.setPayload(Map.of("status", 200, "text", "证据"));
        view.setCreatedAt(LocalDateTime.of(2026, 12, 15, 20, 0, 0));
        return view;
    }

    @Test
    void publicGetReturnsPageShapeAndDelegatesOwnedTask() throws Exception {
        TaskMessageView view = sampleView("assistant", "证据是 ev-1");
        view.setToolName("evidence_query");
        view.setToolCallId("call-1");
        when(messageService.listForUser(1L, "task-1", 7L, 50)).thenReturn(Map.of(
                "items", List.of(view), "nextSince", 12L, "total", 20L));

        mvc.perform(get("/api/v1/tasks/task-1/messages").param("since", "7").param("limit", "50"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.items[0].id").value(12))
                .andExpect(jsonPath("$.data.items[0].taskId").value("task-1"))
                .andExpect(jsonPath("$.data.items[0].sender").value("assistant"))
                .andExpect(jsonPath("$.data.items[0].content").value("证据是 ev-1"))
                .andExpect(jsonPath("$.data.items[0].kind").value("message"))
                .andExpect(jsonPath("$.data.items[0].toolName").value("evidence_query"))
                .andExpect(jsonPath("$.data.items[0].toolCallId").value("call-1"))
                .andExpect(jsonPath("$.data.items[0].payload.status").value(200))
                .andExpect(jsonPath("$.data.items[0].payload.text").value("证据"))
                .andExpect(jsonPath("$.data.items[0].createdAt").exists())
                .andExpect(jsonPath("$.data.nextSince").value(12))
                .andExpect(jsonPath("$.data.total").value(20));
        verify(messageService).listForUser(1L, "task-1", 7L, 50);
    }

    @Test
    void publicGetUsesDefaultCursorAndLimit() throws Exception {
        when(messageService.listForUser(1L, "task-1", 0L, 100)).thenReturn(Map.of(
                "items", List.of(), "nextSince", 0L, "total", 0L));

        mvc.perform(get("/api/v1/tasks/task-1/messages"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.items").isArray())
                .andExpect(jsonPath("$.data.nextSince").value(0))
                .andExpect(jsonPath("$.data.total").value(0));
        verify(messageService).listForUser(1L, "task-1", 0L, 100);
    }

    @Test
    void publicPostForcesUserMessageThroughServiceAndReturnsView() throws Exception {
        String content = "现在证据是什么？\n请引用 id";
        TaskMessageView saved = sampleView("user", content);
        saved.setPayload(null);
        saved.setToolName(null);
        saved.setToolCallId(null);
        when(messageService.postUser(1L, "task-1", content)).thenReturn(saved);

        mvc.perform(post("/api/v1/tasks/task-1/messages")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(Map.of(
                                "content", content, "sender", "assistant", "kind", "tool_call"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.id").value(12))
                .andExpect(jsonPath("$.data.sender").value("user"))
                .andExpect(jsonPath("$.data.kind").value("message"))
                .andExpect(jsonPath("$.data.content").value(content));
        verify(messageService).postUser(1L, "task-1", content);
    }

    @Test
    void publicEndpointDoesNotLeakForeignTaskErrors() throws Exception {
        when(messageService.listForUser(1L, "task-other", 0L, 100))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));
        when(messageService.postUser(1L, "task-other", "hi"))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));

        mvc.perform(get("/api/v1/tasks/task-other/messages"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40401));
        mvc.perform(post("/api/v1/tasks/task-other/messages")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"content\":\"hi\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40401));
    }

    @Test
    void internalGetUsesSamePageContract() throws Exception {
        TaskMessageView view = sampleView("assistant", "内部消息");
        when(messageService.listInternal("task-1", 3L, 10)).thenReturn(Map.of(
                "items", List.of(view), "nextSince", 12L, "total", 1L));

        mvc.perform(get("/api/internal/v1/tasks/task-1/messages").param("since", "3").param("limit", "10"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.items[0].sender").value("assistant"))
                .andExpect(jsonPath("$.data.items[0].payload.status").value(200))
                .andExpect(jsonPath("$.data.nextSince").value(12))
                .andExpect(jsonPath("$.data.total").value(1));
        verify(messageService).listInternal("task-1", 3L, 10);
    }

    @Test
    void internalPostAcceptsRoleAndSnakeOrCamelToolAliases() throws Exception {
        TaskMessageView saved = sampleView("assistant", "调用工具");
        saved.setKind("tool_call");
        saved.setToolName("evidence_get");
        saved.setToolCallId("call-9");
        saved.setPayload(Map.of("evidenceId", "ev-1"));
        when(messageService.postInternal(eq("task-1"), anyMap())).thenReturn(saved);

        String body = JSON.writeValueAsString(Map.of(
                "role", "assistant", "content", "调用工具", "kind", "tool_call",
                "tool_name", "evidence_get", "toolCallId", "call-9",
                "payload", Map.of("evidenceId", "ev-1")));
        mvc.perform(post("/api/internal/v1/tasks/task-1/messages")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.sender").value("assistant"))
                .andExpect(jsonPath("$.data.kind").value("tool_call"))
                .andExpect(jsonPath("$.data.toolName").value("evidence_get"))
                .andExpect(jsonPath("$.data.toolCallId").value("call-9"))
                .andExpect(jsonPath("$.data.payload.evidenceId").value("ev-1"));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(messageService).postInternal(eq("task-1"), captor.capture());
        assertEquals("assistant", captor.getValue().get("role"));
        assertEquals("evidence_get", captor.getValue().get("tool_name"));
        assertEquals("call-9", captor.getValue().get("toolCallId"));
        assertEquals(Map.of("evidenceId", "ev-1"), captor.getValue().get("payload"));
    }
}
