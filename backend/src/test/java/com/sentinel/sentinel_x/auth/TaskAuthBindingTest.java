package com.sentinel.sentinel_x.auth;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.controller.AuthLoginController;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.AuthLabMailbox;
import com.sentinel.sentinel_x.service.AuthLabService;
import com.sentinel.sentinel_x.service.AuthLabSessionStore;
import com.sentinel.sentinel_x.service.CaptchaService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskState;
import com.sentinel.sentinel_x.task.TaskStateMachine;
import com.sentinel.sentinel_x.task.TaskTreeService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P2-07 任务绑定登录接口：challenge 进入 waiting_login、submit 成功写 session 证据 +
 * auth_completed/local_login 并回到 running、失败保持 waiting、blocked_biometric、
 * needs_browser、跨用户 taskId 拒绝。
 *
 * AI 侧用接口层 Mockito 桩（AiServiceClient），任务运行时用真实状态机规则校验转换合法性，
 * 状态用 AtomicReference 模拟，避免依赖数据库。
 */
class TaskAuthBindingTest {

    private static final String TASK_ID = "task-1";
    private static final Long USER_ID = 1L;
    private static final String ADAPTER = "lab-login";
    private static final String JSON = "application/json";
    private static final String SECRET = "Sup3rSecret!";

    private final ObjectMapper mapper = new ObjectMapper();
    private final AtomicReference<String> state = new AtomicReference<>("running");
    private final List<String> transitions = new ArrayList<>();
    private final List<String> eventTypes = new ArrayList<>();
    private final List<Map<String, Object>> eventPayloads = new ArrayList<>();
    private final List<Map<String, Object>> evidenceCalls = new ArrayList<>();

    private TaskRuntimeService runtimeService;
    private MockMvc mvc;
    private JsonNode challengeData;
    private JsonNode submitData;

    @BeforeEach
    void setUp() throws Exception {
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("alice", "n/a", List.of()));
        state.set("running");
        transitions.clear();
        eventTypes.clear();
        eventPayloads.clear();
        evidenceCalls.clear();

        runtimeService = mock(TaskRuntimeService.class);
        when(runtimeService.get(eq(USER_ID), eq(TASK_ID)))
                .thenAnswer(invocation -> taskView(state.get()));
        when(runtimeService.get(eq(2L), anyString()))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));
        when(runtimeService.getExternal(eq(TASK_ID)))
                .thenAnswer(invocation -> taskView(state.get()));
        when(runtimeService.transitionExternal(eq(TASK_ID), anyString(), anyString(), anyString(), anyMap()))
                .thenAnswer(invocation -> {
                    String to = invocation.getArgument(1);
                    TaskState from = TaskState.from(state.get());
                    // 用真实状态机校验：非法转换直接抛 BusinessException
                    TaskStateMachine.assertTransition(from, TaskState.from(to));
                    transitions.add(from.value() + "->" + to);
                    state.set(to);
                    return taskView(to);
                });
        when(runtimeService.appendExternalEvent(eq(TASK_ID), anyString(), any()))
                .thenAnswer(invocation -> {
                    eventTypes.add(invocation.getArgument(1));
                    eventPayloads.add(asMap(invocation.getArgument(2)));
                    return null;
                });

        TaskTreeService treeService = mock(TaskTreeService.class);
        when(treeService.addEvidence(anyString(), anyString(), anyString(), anyString(), any()))
                .thenAnswer(invocation -> {
                    Map<String, Object> call = new LinkedHashMap<>();
                    call.put("type", invocation.getArgument(1));
                    call.put("source", invocation.getArgument(2));
                    call.put("summary", invocation.getArgument(3));
                    call.put("payload", invocation.getArgument(4));
                    evidenceCalls.add(call);
                    return Map.of("id", "ev-1");
                });

        UserAccountService userService = mock(UserAccountService.class);
        when(userService.getUserIdByUsername("alice")).thenReturn(USER_ID);
        when(userService.getUserIdByUsername("bob")).thenReturn(2L);

        AiServiceClient aiClient = mock(AiServiceClient.class);
        challengeData = mapper.createObjectNode();
        submitData = mapper.createObjectNode();
        when(aiClient.postForJson(eq("/api/v1/auth/challenge"), anyMap()))
                .thenAnswer(invocation -> envelope(challengeData));
        when(aiClient.postForJson(eq("/api/v1/auth/submit"), anyMap()))
                .thenAnswer(invocation -> envelope(submitData));

        AuthLabService authService = new AuthLabService(new AuthLabMailbox(),
                new AuthLabSessionStore(), mock(CaptchaService.class),
                runtimeService, treeService, false);
        mvc = MockMvcBuilders.standaloneSetup(
                        new AuthLoginController(runtimeService, userService, aiClient, authService, mapper))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    @Test
    void challengeEntersWaitingLoginAndWritesEvent() throws Exception {
        ObjectNode data = (ObjectNode) challengeData;
        data.put("adapter_id", ADAPTER);
        data.put("label", "Auth Lab 登录");
        data.put("login_url", "/auth-lab/login");

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/challenge")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.login_url").value("/auth-lab/login"))
                .andExpect(jsonPath("$.data.task_state").value("waiting_login"));

        assertEquals("waiting_login", state.get());
        assertTrue(transitions.contains("running->waiting_login"), "必须走状态机 running→waiting_login");
        assertTrue(eventTypes.contains("waiting_login"), "进入 waiting 必须写语义事件");
        Map<String, Object> payload = eventPayloads.get(eventTypes.indexOf("waiting_login"));
        assertEquals("/auth-lab/login", payload.get("login_url"));
        assertEquals(ADAPTER, payload.get("adapter_id"));
    }

    @Test
    void submitSuccessWritesEvidenceAndAuthCompletedEvents() throws Exception {
        state.set("waiting_login");
        ObjectNode data = (ObjectNode) submitData;
        data.put("ok", true);

        MvcResult result = mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\"," +
                                "\"values\":{\"email\":\"lab@aias.local\",\"password\":\"" + SECRET + "\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.ok").value(true))
                .andExpect(jsonPath("$.data.task_state").value("running"))
                .andReturn();

        assertEquals("running", state.get());
        assertTrue(transitions.contains("waiting_login->running"));

        assertEquals(1, evidenceCalls.size(), "成功必须写一条 session 证据");
        Map<String, Object> evidence = evidenceCalls.get(0);
        assertEquals("session", evidence.get("type"));
        assertEquals("auth:" + ADAPTER, evidence.get("source"));
        assertEquals("auth completed: " + ADAPTER, evidence.get("summary"));
        Map<String, Object> payload = asMap(evidence.get("payload"));
        assertEquals("lab@aias.local", payload.get("email"));
        assertFalse(payload.containsKey("password"), "证据 payload 不得包含 password 字段");
        assertFalse(String.valueOf(payload).contains(SECRET), "证据 payload 不得包含密码明文");

        assertTrue(eventTypes.contains("auth_completed"));
        assertTrue(eventTypes.contains("local_login"));
        assertFalse(new String(result.getResponse().getContentAsByteArray(), StandardCharsets.UTF_8)
                .contains(SECRET), "响应不得回显密码");
    }

    @Test
    void submitWithNextStepKeepsWaiting() throws Exception {
        state.set("waiting_login");
        ObjectNode data = (ObjectNode) submitData;
        data.put("ok", true);
        data.put("next_step", "verify");

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\",\"step\":\"credentials\"," +
                                "\"values\":{\"email\":\"lab@aias.local\",\"password\":\"" + SECRET + "\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.task_state").value("waiting_login"));

        assertEquals("waiting_login", state.get(), "还有下一步时必须保持 waiting");
        assertTrue(eventTypes.contains("auth_step"));
        Map<String, Object> stepPayload = eventPayloads.get(eventTypes.indexOf("auth_step"));
        assertEquals("verify", stepPayload.get("next_step"));
        assertEquals("credentials", stepPayload.get("step"));
        assertTrue(evidenceCalls.isEmpty(), "多步骤中间态不写 session 证据");
    }

    @Test
    void submitFailureKeepsWaitingAndWritesRetryableEvent() throws Exception {
        state.set("waiting_login");
        ObjectNode data = (ObjectNode) submitData;
        data.put("ok", false);
        data.put("message", "邮箱或密码错误：" + SECRET);

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\",\"step\":\"credentials\"," +
                                "\"values\":{\"email\":\"lab@aias.local\",\"password\":\"" + SECRET + "\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.ok").value(false))
                .andExpect(jsonPath("$.data.task_state").value("waiting_login"));

        assertEquals("waiting_login", state.get());
        assertTrue(eventTypes.contains("login_failed"));
        Map<String, Object> payload = eventPayloads.get(eventTypes.indexOf("login_failed"));
        assertEquals(true, payload.get("retryable"));
        assertFalse(String.valueOf(payload).contains(SECRET), "失败事件 message 必须脱敏");
        assertFalse(payload.containsKey("password"));
        assertTrue(transitions.isEmpty(), "失败不得改变 waiting 状态");
    }

    @Test
    void captchaFailureRefinesWaitingToWaitingCaptcha() throws Exception {
        state.set("waiting_login");
        ObjectNode data = (ObjectNode) submitData;
        data.put("ok", false);
        data.put("field", "captcha");
        data.put("message", "图形验证码错误，请刷新后重试");

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\",\"values\":{\"email\":\"lab@aias.local\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.task_state").value("waiting_captcha"));

        assertEquals("waiting_captcha", state.get(), "图形验证码错误应细化到 waiting_captcha");
        assertTrue(transitions.contains("waiting_login->waiting_captcha"));
        assertTrue(eventTypes.contains("login_failed"));
        assertTrue(evidenceCalls.isEmpty(), "失败不写 session 证据");
    }

    @Test
    void blockedBiometricSwitchesState() throws Exception {
        state.set("waiting_login");
        ObjectNode data = (ObjectNode) submitData;
        data.put("ok", false);
        data.put("blocked_biometric", true);

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\",\"values\":{\"email\":\"lab@aias.local\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.task_state").value("blocked_biometric"));

        assertEquals("blocked_biometric", state.get());
        assertTrue(transitions.contains("waiting_login->blocked_biometric"));
        assertTrue(eventTypes.contains("blocked_biometric"));
    }

    @Test
    void needsBrowserReturnsToWaitingLoginWithLoginUrl() throws Exception {
        state.set("waiting_login");
        ObjectNode data = (ObjectNode) submitData;
        data.put("ok", false);
        data.put("needs_browser", true);
        data.put("login_url", "/auth-lab/login");

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\",\"values\":{\"email\":\"lab@aias.local\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.task_state").value("waiting_login"));

        assertEquals("waiting_login", state.get());
        assertTrue(eventTypes.contains("browser_required"));
        Map<String, Object> payload = eventPayloads.get(eventTypes.indexOf("browser_required"));
        assertEquals("/auth-lab/login", payload.get("login_url"));
    }

    @Test
    void crossUserTaskIsRejected() throws Exception {
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("bob", "n/a", List.of()));

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/challenge")
                        .contentType(JSON)
                        .content("{\"adapter_id\":\"" + ADAPTER + "\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(ErrorCode.TASK_NOT_FOUND));

        assertTrue(transitions.isEmpty());
        assertTrue(eventTypes.isEmpty());
    }

    @Test
    void missingAdapterIsParamError() throws Exception {
        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/challenge")
                        .contentType(JSON)
                        .content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(ErrorCode.PARAM_ERROR));
    }

    // ------------------------------------------------------------------

    private TaskView taskView(String currentState) {
        TaskView view = new TaskView();
        view.setTaskId(TASK_ID);
        view.setState(currentState);
        view.setTarget("http://sx-lab-web:8080");
        view.setMode("login");
        return view;
    }

    private JsonNode envelope(JsonNode data) {
        ObjectNode root = mapper.createObjectNode();
        root.put("code", 200);
        root.set("data", data);
        return root;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> asMap(Object raw) {
        if (raw instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
            return result;
        }
        return new LinkedHashMap<>();
    }
}
