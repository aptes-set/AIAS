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

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P2-07 凭据脱敏：响应、事件、证据 payload 都不得出现 password 明文。
 *
 * 覆盖两层：
 * 1. AuthLabService 的静态脱敏工具（safeValues / maskSecrets / redact）；
 * 2. 任务绑定 submit 链路：即使 AI 侧把密码原样塞进 message/body，
 *    响应与事件/证据里也只能看到 ***。
 */
class AuthRedactionTest {

    private static final String SECRET = "Sup3rSecret!";
    private static final String TASK_ID = "task-redact";
    private static final String ADAPTER = "lab-login";
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private final AtomicReference<String> state = new AtomicReference<>("waiting_login");
    private final List<Map<String, Object>> eventPayloads = new ArrayList<>();
    private final List<Map<String, Object>> evidencePayloads = new ArrayList<>();
    private MockMvc mvc;
    private JsonNode submitData;

    @BeforeEach
    void setUp() throws Exception {
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("alice", "n/a", List.of()));

        TaskRuntimeService runtimeService = mock(TaskRuntimeService.class);
        when(runtimeService.get(eq(1L), anyString())).thenAnswer(invocation -> taskView(state.get()));
        when(runtimeService.getExternal(anyString())).thenAnswer(invocation -> taskView(state.get()));
        when(runtimeService.transitionExternal(anyString(), anyString(), anyString(), anyString(), anyMap()))
                .thenAnswer(invocation -> {
                    state.set(invocation.getArgument(1));
                    return taskView(state.get());
                });
        when(runtimeService.appendExternalEvent(anyString(), anyString(), any()))
                .thenAnswer(invocation -> {
                    eventPayloads.add(asMap(invocation.getArgument(2)));
                    return null;
                });

        TaskTreeService treeService = mock(TaskTreeService.class);
        when(treeService.addEvidence(anyString(), anyString(), anyString(), anyString(), any()))
                .thenAnswer(invocation -> {
                    evidencePayloads.add(asMap(invocation.getArgument(4)));
                    return Map.of("id", "ev-1");
                });

        UserAccountService userService = mock(UserAccountService.class);
        when(userService.getUserIdByUsername("alice")).thenReturn(1L);

        submitData = MAPPER.createObjectNode();
        AiServiceClient aiClient = mock(AiServiceClient.class);
        when(aiClient.postForJson(eq("/api/v1/auth/submit"), anyMap()))
                .thenAnswer(invocation -> {
                    ObjectNode root = MAPPER.createObjectNode();
                    root.put("code", 200);
                    root.set("data", submitData);
                    return root;
                });

        AuthLabService authService = new AuthLabService(new AuthLabMailbox(),
                new AuthLabSessionStore(), mock(CaptchaService.class),
                runtimeService, treeService, false);
        mvc = MockMvcBuilders.standaloneSetup(
                        new AuthLoginController(runtimeService, userService, aiClient, authService, MAPPER))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    @Test
    void safeValuesDropsSensitiveKeys() {
        Map<String, Object> values = new LinkedHashMap<>();
        values.put("email", "lab@aias.local");
        values.put("username", "lab");
        values.put("password", SECRET);
        values.put("email_code", "123456");
        values.put("captchaCode", "AB12");
        values.put("session_token", "tok");

        Map<String, Object> safe = AuthLabService.safeValues(values);

        assertTrue(safe.containsKey("email"));
        assertTrue(safe.containsKey("username"));
        assertFalse(safe.containsKey("password"));
        assertFalse(safe.containsKey("email_code"));
        assertFalse(safe.containsKey("captchaCode"));
        assertFalse(safe.containsKey("session_token"));
        assertFalse(String.valueOf(safe).contains(SECRET));
    }

    @Test
    void maskSecretsScrubsEchoedPlaintext() {
        Map<String, Object> values = Map.of("password", SECRET);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("message", "invalid password: " + SECRET);
        data.put("detail", "form password=" + SECRET);
        data.put("password", SECRET);

        Object masked = AuthLabService.maskSecrets(data, values);
        String text = String.valueOf(masked);
        assertFalse(text.contains(SECRET), "任何位置都不能出现密码明文");
        assertTrue(text.contains("***"));
    }

    @Test
    void redactMasksSensitiveKeys() {
        Map<String, Object> raw = new LinkedHashMap<>();
        raw.put("adapter_id", ADAPTER);
        raw.put("password", SECRET);
        raw.put("token", "tok-1");

        Map<String, Object> redacted = AuthLabService.redact(raw);
        assertTrue("***".equals(redacted.get("password")));
        assertTrue("***".equals(redacted.get("token")));
        assertTrue(ADAPTER.equals(redacted.get("adapter_id")));
    }

    @Test
    void failedSubmitResponseAndEventNeverEchoPassword() throws Exception {
        ((ObjectNode) submitData).put("ok", false);
        ((ObjectNode) submitData).put("message", "bad credentials: " + SECRET);
        ObjectNode body = MAPPER.createObjectNode();
        body.put("raw", "password=" + SECRET);

        MvcResult result = mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(submitBody()))
                .andExpect(status().isOk())
                .andReturn();
        String response = new String(result.getResponse().getContentAsByteArray(), StandardCharsets.UTF_8);
        assertFalse(response.contains(SECRET), "响应不得回显密码");

        for (Map<String, Object> payload : eventPayloads) {
            assertFalse(String.valueOf(payload).contains(SECRET), "事件 payload 不得出现密码");
            assertFalse(payload.containsKey("password"));
        }
    }

    @Test
    void successfulSubmitEvidenceNeverEchoesPassword() throws Exception {
        ((ObjectNode) submitData).put("ok", true);

        mvc.perform(post("/api/v1/tasks/" + TASK_ID + "/auth/submit")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(submitBody()))
                .andExpect(status().isOk());

        assertTrue(evidencePayloads.size() == 1);
        Map<String, Object> evidence = evidencePayloads.get(0);
        assertFalse(evidence.containsKey("password"));
        assertFalse(String.valueOf(evidence).contains(SECRET));
        assertTrue(evidence.containsKey("email"));
        for (Map<String, Object> payload : eventPayloads) {
            assertFalse(String.valueOf(payload).contains(SECRET));
        }
    }

    // ------------------------------------------------------------------

    private String submitBody() throws Exception {
        Map<String, Object> values = new LinkedHashMap<>();
        values.put("email", "lab@aias.local");
        values.put("password", SECRET);
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("adapter_id", ADAPTER);
        body.put("step", "credentials");
        body.put("values", values);
        return MAPPER.writeValueAsString(body);
    }

    private TaskView taskView(String currentState) {
        TaskView view = new TaskView();
        view.setTaskId(TASK_ID);
        view.setState(currentState);
        return view;
    }

    private Map<String, Object> asMap(Object raw) {
        Map<String, Object> result = new LinkedHashMap<>();
        if (raw instanceof Map<?, ?> map) {
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
        }
        return result;
    }
}
