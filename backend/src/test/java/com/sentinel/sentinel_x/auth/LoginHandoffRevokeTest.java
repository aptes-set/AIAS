package com.sentinel.sentinel_x.auth;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.controller.LoginHandoffController;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.AuthSessionService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * B4 / N-33：{@code login-handoff/screen/close?revoke=true} 的吊销语义。
 *
 * <p>两条单测：</p>
 * <ol>
 *   <li>不带 revoke → 行为不变：不吊销 auth_session、不落事件；</li>
 *   <li>revoke=true → 按 label 吊销 + 落 session_revoked 事件，且该会话之后立刻不可用。</li>
 * </ol>
 */
class LoginHandoffRevokeTest {

    private TaskRuntimeService taskRuntimeService;
    private UserAccountService userAccountService;
    private AiServiceClient aiServiceClient;
    private AuthSessionService authSessionService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        taskRuntimeService = mock(TaskRuntimeService.class);
        userAccountService = mock(UserAccountService.class);
        aiServiceClient = mock(AiServiceClient.class);
        authSessionService = mock(AuthSessionService.class);
        when(userAccountService.getUserIdByUsername("alice")).thenReturn(7L);
        when(aiServiceClient.postForJson(anyString(), any()))
                .thenReturn(new ObjectMapper().createObjectNode()
                        .put("code", 200)
                        .set("data", new ObjectMapper().createObjectNode().put("closed", true)));
        mockMvc = MockMvcBuilders.standaloneSetup(new LoginHandoffController(
                        taskRuntimeService, userAccountService, aiServiceClient,
                        authSessionService, new ObjectMapper()))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("alice", "N/A", List.of()));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    @Test
    void closeWithoutRevokeKeepsSessionAndEmitsNoEvent() throws Exception {
        mockMvc.perform(post("/api/v1/tasks/t1/login-handoff/screen/close")
                        .contentType("application/json")
                        .content("{\"label\":\"alice\"}"))
                .andExpect(status().isOk());

        verify(authSessionService, never()).revokeByLabel(anyString(), any(), anyString());
        verify(taskRuntimeService, never()).appendExternalEvent(anyString(), eq("session_revoked"), any());
    }

    @Test
    void closeWithRevokeRevokesLabelAndEmitsSessionRevokedEvent() throws Exception {
        when(authSessionService.revokeByLabel("t1", 7L, "alice"))
                .thenReturn(List.of(Map.of("id", "s-1", "label", "alice", "revoked", true)));

        mockMvc.perform(post("/api/v1/tasks/t1/login-handoff/screen/close")
                        .param("revoke", "true")
                        .contentType("application/json")
                        .content("{\"label\":\"alice\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.revoked").value(true))
                .andExpect(jsonPath("$.data.revoked_sessions").value(1));

        verify(authSessionService).revokeByLabel("t1", 7L, "alice");
        verify(taskRuntimeService).appendExternalEvent(eq("t1"), eq("session_revoked"), any());
    }

    @Test
    void revokedSessionIsImmediatelyUnusable() {
        AuthSessionMapper mapper = mock(AuthSessionMapper.class);
        AuthSession session = new AuthSession();
        session.setId("s-1");
        session.setTaskId("t1");
        session.setUserId(7L);
        session.setLabel("alice");
        session.setCreatedAt(LocalDateTime.now().minusMinutes(5));
        session.setExpiresAt(LocalDateTime.now().plusHours(8));
        session.setRevokedAt(LocalDateTime.now());
        when(mapper.selectById("s-1")).thenReturn(session);

        AuthSessionService service = new AuthSessionService(mapper, mock(ApiKeyEncryptor.class));
        ContractException ex = assertThrows(ContractException.class,
                () -> service.getDecrypted("t1", "s-1"));
        assertEquals(404, ex.getStatus(), "已吊销会话立刻不可用（项目契约统一 404，不泄漏存在性）");
        assertEquals("SESSION_NOT_FOUND", ex.getCode());
    }
}
