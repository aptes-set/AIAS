package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.dto.KnowledgeContributionRequest;
import com.sentinel.sentinel_x.entity.KnowledgeContribution;
import com.sentinel.sentinel_x.service.KnowledgeContributionService;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.service.UserAccountService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;

/**
 * KnowledgeContributionController 单元测试（模块五，MockMvc standalone + Mockito）：
 * 覆盖提交、我的贡献分页、待审核列表与管理员审核动作的权限校验。
 */
class KnowledgeContributionControllerTest {

    private static final String ADMIN_PERM = "system:user:manage";

    private KnowledgeContributionService contributionService;
    private UserAccountService userAccountService;
    private PermissionCacheService permissionCacheService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        contributionService = mock(KnowledgeContributionService.class);
        userAccountService = mock(UserAccountService.class);
        permissionCacheService = mock(PermissionCacheService.class);
        mockMvc = MockMvcBuilders.standaloneSetup(
                        new KnowledgeContributionController(contributionService, userAccountService, permissionCacheService))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        loginAs("alice");
        when(userAccountService.getUserIdByUsername("alice")).thenReturn(1L);
        when(permissionCacheService.getPermissions("alice")).thenReturn(List.of("vuln:list"));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private void loginAs(String username) {
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken(username, "N/A", List.of()));
    }

    private KnowledgeContribution sampleRecord() {
        KnowledgeContribution record = new KnowledgeContribution();
        record.setId(1L);
        record.setUserId(1L);
        record.setVulnType("idor");
        record.setStatus(KnowledgeContribution.STATUS_PENDING);
        return record;
    }

    private String validBody() {
        return """
                {
                  "vulnType": "idor",
                  "targetType": "电商系统",
                  "attackChain": [
                    {"step": 1, "action": "登录低权限用户", "result": "获取会话"},
                    {"step": 2, "action": "替换订单 ID", "result": "返回他人订单"}
                  ],
                  "keyParams": [{"name": "order_id", "type": "resource_id", "risk": "idor"}],
                  "successEvidence": "替换 ID 后响应包含他人手机号",
                  "aiAnalysisResult": "AI 判定 IDOR 置信度 0.85",
                  "expertConfirmation": true
                }
                """;
    }

    @Test
    void submitShouldReturnRecordAndBindToCurrentUser() throws Exception {
        when(contributionService.submit(any(KnowledgeContributionRequest.class), eq(1L))).thenReturn(sampleRecord());

        mockMvc.perform(post("/api/knowledge-contributions")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(validBody()))
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.status").value("pending"));

        ArgumentCaptor<KnowledgeContributionRequest> captor =
                ArgumentCaptor.forClass(KnowledgeContributionRequest.class);
        verify(contributionService).submit(captor.capture(), eq(1L));
        assertThat(captor.getValue().getAttackChain()).hasSize(2);
        assertThat(captor.getValue().getExpertConfirmation()).isTrue();
    }

    @Test
    void submitShouldRejectBlankVulnType() throws Exception {
        String invalid = """
                {"vulnType": "", "attackChain": [{"step": 1, "action": "x"}]}
                """;
        mockMvc.perform(post("/api/knowledge-contributions")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(invalid))
                .andExpect(jsonPath("$.code").value(40002));
        verify(contributionService, never()).submit(any(), anyLong());
    }

    @Test
    void mineShouldPageWithCurrentUserId() throws Exception {
        when(contributionService.pageMine(2L, 5L, 1L)).thenReturn(new Page<>());

        mockMvc.perform(get("/api/knowledge-contributions")
                        .param("pageNum", "2").param("pageSize", "5"))
                .andExpect(jsonPath("$.code").value(200));

        verify(contributionService).pageMine(2L, 5L, 1L);
    }

    @Test
    void pendingShouldBeRejectedForNonAdmin() throws Exception {
        mockMvc.perform(get("/api/knowledge-contributions/pending"))
                .andExpect(jsonPath("$.code").value(30001));

        verify(contributionService, never()).pagePending(anyLong(), anyLong());
    }

    @Test
    void pendingShouldBeAllowedForAdmin() throws Exception {
        when(permissionCacheService.getPermissions("alice")).thenReturn(List.of(ADMIN_PERM));
        when(contributionService.pagePending(1L, 10L)).thenReturn(new Page<>());

        mockMvc.perform(get("/api/knowledge-contributions/pending"))
                .andExpect(jsonPath("$.code").value(200));

        verify(contributionService).pagePending(1L, 10L);
    }

    @Test
    void approveShouldBeAdminOnly() throws Exception {
        mockMvc.perform(put("/api/knowledge-contributions/5/approve"))
                .andExpect(jsonPath("$.code").value(30001));

        verify(contributionService, never()).approve(anyLong(), anyLong());
    }

    @Test
    void approveByAdminShouldDelegate() throws Exception {
        when(permissionCacheService.getPermissions("alice")).thenReturn(List.of(ADMIN_PERM));
        when(contributionService.approve(5L, 1L)).thenReturn(sampleRecord());

        mockMvc.perform(put("/api/knowledge-contributions/5/approve"))
                .andExpect(jsonPath("$.code").value(200));

        verify(contributionService).approve(5L, 1L);
    }

    @Test
    void rejectByAdminShouldPassReason() throws Exception {
        when(permissionCacheService.getPermissions("alice")).thenReturn(List.of(ADMIN_PERM));

        mockMvc.perform(put("/api/knowledge-contributions/5/reject")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"reason\": \"证据不足\"}"))
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data").value("已拒绝"));

        verify(contributionService).reject(5L, "证据不足", 1L);
    }

    @Test
    void rejectWithoutBodyShouldPassNullReason() throws Exception {
        when(permissionCacheService.getPermissions("alice")).thenReturn(List.of(ADMIN_PERM));

        mockMvc.perform(put("/api/knowledge-contributions/5/reject"))
                .andExpect(jsonPath("$.code").value(200));

        verify(contributionService).reject(eq(5L), isNull(), eq(1L));
    }
}
