package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import tools.jackson.databind.json.JsonMapper;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P2-11 / P2-09 / P2-05 的 Web 契约测试（standalone MockMvc + Mockito，不连库）。
 *
 * <p>覆盖：错误格式 trace_id/details、分页统一外壳、干预请求体、证据详情契约、
 * 他人任务在所有任务入口都被拒绝。</p>
 */
class TaskApiContractTest {

    private static final String UUID_PATTERN =
            "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";

    private TaskRuntimeService runtimeService;
    private TaskTreeService treeService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        runtimeService = mock(TaskRuntimeService.class);
        treeService = mock(TaskTreeService.class);
        UserAccountService userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);

        mockMvc = MockMvcBuilders.standaloneSetup(
                        new TaskRuntimeController(runtimeService, userAccountService),
                        new TaskTreeController(treeService, runtimeService, userAccountService))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    // ---------------------------------------------------------------- 分页

    @Test
    void listUsesDefaultPageAndSizeWhenNoQueryParams() throws Exception {
        when(runtimeService.listPaged(1L, 1, 20)).thenReturn(Map.of(
                "items", List.of(), "total", 0, "page", 1, "size", 20));

        mockMvc.perform(get("/api/v1/tasks"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.items").isArray())
                .andExpect(jsonPath("$.data.total").value(0))
                .andExpect(jsonPath("$.data.page").value(1))
                .andExpect(jsonPath("$.data.size").value(20));

        verify(runtimeService).listPaged(1L, 1, 20);
    }

    @Test
    void listPassesExplicitPageAndSize() throws Exception {
        TaskView taskView = new TaskView();
        taskView.setTaskId("task-1");
        taskView.setState("running");
        when(runtimeService.listPaged(1L, 3, 100)).thenReturn(Map.of(
                "items", List.of(taskView), "total", 201, "page", 3, "size", 100));

        mockMvc.perform(get("/api/v1/tasks").param("page", "3").param("size", "100"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.items[0].taskId").value("task-1"))
                .andExpect(jsonPath("$.data.page").value(3))
                .andExpect(jsonPath("$.data.size").value(100));

        verify(runtimeService).listPaged(1L, 3, 100);
    }

    // ---------------------------------------------------------------- 干预

    @Test
    void interventionPassesActionAndMessageToService() throws Exception {
        TaskEventView event = new TaskEventView();
        event.setSeq(7L);
        event.setType("intervention_pause");
        event.setPayload("{\"action\":\"pause\"}");
        event.setCreatedAt(LocalDateTime.now());
        when(runtimeService.intervene(1L, "task-1", "pause", "operator hold")).thenReturn(event);

        mockMvc.perform(post("/api/v1/tasks/task-1/interventions")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"action\":\"pause\",\"message\":\"operator hold\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.type").value("intervention_pause"));

        verify(runtimeService).intervene(1L, "task-1", "pause", "operator hold");
    }

    @Test
    void illegalInterventionReturnsInvalidTransitionCode() throws Exception {
        when(runtimeService.intervene(1L, "task-1", "resume", "again"))
                .thenThrow(new BusinessException(ErrorCode.TASK_INVALID_TRANSITION,
                        "当前状态不可恢复: running"));

        mockMvc.perform(post("/api/v1/tasks/task-1/interventions")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"action\":\"resume\",\"message\":\"again\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40902))
                .andExpect(jsonPath("$.trace_id").value(org.hamcrest.Matchers.matchesPattern(UUID_PATTERN)));
    }

    // ---------------------------------------------------------------- 错误格式 P2-11

    @Test
    void businessExceptionKeepsLegacyFieldsAndAddsTraceId() throws Exception {
        when(runtimeService.get(1L, "task-x"))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));

        mockMvc.perform(get("/api/v1/tasks/task-x"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40401))
                .andExpect(jsonPath("$.message").value("任务不存在"))
                .andExpect(jsonPath("$.data").value(org.hamcrest.Matchers.nullValue()))
                .andExpect(jsonPath("$.details").isMap())
                .andExpect(jsonPath("$.trace_id").value(org.hamcrest.Matchers.matchesPattern(UUID_PATTERN)));
    }

    @Test
    void validationErrorCarriesFieldDetails() throws Exception {
        mockMvc.perform(post("/api/v1/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"target\":\"\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002))
                .andExpect(jsonPath("$.trace_id").value(org.hamcrest.Matchers.matchesPattern(UUID_PATTERN)))
                .andExpect(jsonPath("$.details.target").isString());
    }

    @Test
    void unknownExceptionDoesNotLeakStackOrMessage() throws Exception {
        when(runtimeService.get(1L, "task-boom"))
                .thenThrow(new IllegalStateException("secret-db-credentials-in-connection-string"));

        String body = mockMvc.perform(get("/api/v1/tasks/task-boom"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(50000))
                .andExpect(jsonPath("$.message").value("服务器内部错误"))
                .andExpect(jsonPath("$.trace_id").value(org.hamcrest.Matchers.matchesPattern(UUID_PATTERN)))
                .andReturn().getResponse().getContentAsString();

        assertFalse(body.contains("secret-db-credentials"), "未知异常不能回显异常消息");
        assertFalse(body.toLowerCase().contains("java.lang"), "未知异常不能回显异常类名");
        assertFalse(body.contains("at com.sentinel"), "未知异常不能回显堆栈");
    }

    @Test
    void resultSerializesTraceIdSnakeCaseOnTheWebJacksonMapper() {
        JsonMapper mapper = JsonMapper.builder().build();
        String error = mapper.writeValueAsString(
                Result.error(40901, "树版本冲突", "trace-abc", Map.of("field", "version")));
        assertTrue(error.contains("\"trace_id\":\"trace-abc\""), error);
        assertTrue(error.contains("\"details\":{\"field\":\"version\"}"), error);
        assertTrue(error.contains("\"code\":40901"), error);
        assertTrue(error.contains("\"message\":\"树版本冲突\""), error);

        String success = mapper.writeValueAsString(Result.success("ok"));
        assertTrue(success.contains("\"data\":\"ok\""), success);
        assertFalse(success.contains("trace_id"), "成功响应不应带 trace_id: " + success);
        assertFalse(success.contains("details"), "成功响应不应带 details: " + success);
    }

    // ---------------------------------------------------------------- P2-05 归属负例

    @Test
    void everyTaskEntryRejectsOtherUsersTask() throws Exception {
        when(runtimeService.get(1L, "task-other"))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));
        when(runtimeService.timeline(1L, "task-other"))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));
        when(runtimeService.report(1L, "task-other"))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));

        for (String path : List.of(
                "/api/v1/tasks/task-other",
                "/api/v1/tasks/task-other/tree",
                "/api/v1/tasks/task-other/frontier",
                "/api/v1/tasks/task-other/attack-chain",
                "/api/v1/tasks/task-other/evidence",
                "/api/v1/tasks/task-other/evidence/evidence-1",
                "/api/v1/tasks/task-other/findings",
                "/api/v1/tasks/task-other/timeline",
                "/api/v1/tasks/task-other/report")) {
            mockMvc.perform(get(path))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.code").value(40401));
        }

        verifyNoInteractions(treeService);
    }

    // ---------------------------------------------------------------- SSE done 帧（P2-11）

    @Test
    void sseDoneFrameCarriesFinalState() throws Exception {
        TaskEventPage page = new TaskEventPage();
        page.setEvents(List.of());
        page.setNextSince(0);
        page.setState("stopped");
        when(runtimeService.get(1L, "task-done")).thenReturn(new TaskView());
        when(runtimeService.events(1L, "task-done", 0)).thenReturn(page);

        org.springframework.test.web.servlet.MvcResult mvcResult = mockMvc
                .perform(get("/api/v1/tasks/task-done/events/stream")
                        .accept(MediaType.TEXT_EVENT_STREAM))
                .andExpect(request().asyncStarted())
                .andReturn();

        mockMvc.perform(asyncDispatch(mvcResult)).andExpect(status().isOk());

        String body = mvcResult.getResponse().getContentAsString();
        assertTrue(body.contains("\"type\":\"done\""), "SSE 结束帧必须带 done: " + body);
        assertTrue(body.contains("\"state\":\"stopped\""), "SSE done 必须带终态 state: " + body);
    }

    // ---------------------------------------------------------------- 证据详情契约

    @Test
    void evidenceDetailReturnsCamelCasePayload() throws Exception {
        when(runtimeService.get(1L, "task-1")).thenReturn(new TaskView());
        when(treeService.evidenceDetail("task-1", "evidence-1")).thenReturn(Map.of(
                "evidenceId", "evidence-1",
                "taskId", "task-1",
                "type", "http_exchange",
                "source", "http_request",
                "summary", "HTTP 200 OK",
                "payload", Map.of("status", 200),
                "createdAt", "2026-12-08T20:00:00"));

        mockMvc.perform(get("/api/v1/tasks/task-1/evidence/evidence-1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.evidenceId").value("evidence-1"))
                .andExpect(jsonPath("$.data.taskId").value("task-1"))
                .andExpect(jsonPath("$.data.type").value("http_exchange"))
                .andExpect(jsonPath("$.data.payload.status").value(200))
                .andExpect(jsonPath("$.data.createdAt").exists());
    }
}
