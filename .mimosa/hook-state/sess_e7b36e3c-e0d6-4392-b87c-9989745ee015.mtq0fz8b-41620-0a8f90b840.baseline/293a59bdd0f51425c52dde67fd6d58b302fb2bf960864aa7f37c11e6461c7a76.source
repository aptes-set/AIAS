package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.dto.ExpertAnalysisRequest;
import com.sentinel.sentinel_x.entity.ExpertAnalysis;
import com.sentinel.sentinel_x.service.ExpertAnalysisService;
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

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * ExpertAnalysisController 单元测试（模块二，MockMvc standalone + Mockito）：
 * 覆盖保存、分页过滤、详情归属、更新、删除（创建者/管理员）与未登录拒绝。
 */
class ExpertAnalysisControllerTest {

    private static final String ADMIN_PERM = "system:user:manage";

    private ExpertAnalysisService expertAnalysisService;
    private UserAccountService userAccountService;
    private PermissionCacheService permissionCacheService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        expertAnalysisService = mock(ExpertAnalysisService.class);
        userAccountService = mock(UserAccountService.class);
        permissionCacheService = mock(PermissionCacheService.class);
        mockMvc = MockMvcBuilders.standaloneSetup(
                        new ExpertAnalysisController(expertAnalysisService, userAccountService, permissionCacheService))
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

    private ExpertAnalysis sampleRecord() {
        ExpertAnalysis record = new ExpertAnalysis();
        record.setId(1L);
        record.setUserId(1L);
        record.setVulnType("idor");
        record.setConclusion("confirmed");
        return record;
    }

    private String validBody() {
        return """
                {
                  "vulnType": "idor",
                  "targetUrl": "https://example.com/api/order/detail",
                  "attackChain": [
                    {"step": 1, "action": "登录普通用户 A", "result": "获取 session"},
                    {"step": 2, "action": "替换 id=123 为 id=124", "result": "返回 B 的订单，越权确认"}
                  ],
                  "keyParams": [{"name": "order_id", "type": "resource_id", "risk": "idor"}],
                  "keyEvidence": [{"type": "response_diff", "description": "响应包含其他用户手机号"}],
                  "conclusion": "confirmed",
                  "expertNotes": "服务端未做归属校验"
                }
                """;
    }

    @Test
    void saveShouldReturnRecordAndBindToCurrentUser() throws Exception {
        when(expertAnalysisService.save(any(ExpertAnalysisRequest.class), eq(1L))).thenReturn(sampleRecord());

        mockMvc.perform(post("/api/expert-analysis")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(validBody()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.vulnType").value("idor"));

        ArgumentCaptor<ExpertAnalysisRequest> captor = ArgumentCaptor.forClass(ExpertAnalysisRequest.class);
        verify(expertAnalysisService).save(captor.capture(), eq(1L));
        assertThat(captor.getValue().getAttackChain()).hasSize(2);
        assertThat(captor.getValue().getConclusion()).isEqualTo("confirmed");
    }

    @Test
    void saveShouldRejectBlankAttackChain() throws Exception {
        String invalid = """
                {"vulnType": "idor", "attackChain": [], "conclusion": "confirmed"}
                """;
        mockMvc.perform(post("/api/expert-analysis")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(invalid))
                .andExpect(jsonPath("$.code").value(40002));
        verify(expertAnalysisService, never()).save(any(), anyLong());
    }

    @Test
    void listShouldPassFiltersAndNonAdminFlag() throws Exception {
        when(expertAnalysisService.page(eq(1L), eq(10L), eq("idor"), eq("confirmed"),
                any(), any(), any(), eq(1L), eq(false))).thenReturn(new com.baomidou.mybatisplus.extension.plugins.pagination.Page<>());

        mockMvc.perform(get("/api/expert-analysis")
                        .param("vulnType", "idor")
                        .param("conclusion", "confirmed"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(expertAnalysisService).page(eq(1L), eq(10L), eq("idor"), eq("confirmed"),
                eq(null), eq(null), eq(null), eq(1L), eq(false));
    }

    @Test
    void detailShouldDelegateWithOwnerAndAdminFlag() throws Exception {
        when(expertAnalysisService.getById(5L, 1L, false)).thenReturn(sampleRecord());

        mockMvc.perform(get("/api/expert-analysis/5"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.id").value(1));

        verify(expertAnalysisService).getById(5L, 1L, false);
    }

    @Test
    void updateShouldUseCurrentUserId() throws Exception {
        when(expertAnalysisService.update(eq(5L), any(ExpertAnalysisRequest.class), eq(1L)))
                .thenReturn(sampleRecord());

        mockMvc.perform(put("/api/expert-analysis/5")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(validBody()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(expertAnalysisService).update(eq(5L), any(ExpertAnalysisRequest.class), eq(1L));
    }

    @Test
    void deleteByOwnerShouldCallServiceAsNonAdmin() throws Exception {
        mockMvc.perform(delete("/api/expert-analysis/5"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data").value("删除成功"));

        verify(expertAnalysisService).delete(5L, 1L, false);
    }

    @Test
    void deleteByAdminShouldPassAdminFlag() throws Exception {
        when(permissionCacheService.getPermissions("alice")).thenReturn(List.of(ADMIN_PERM));
        mockMvc.perform(delete("/api/expert-analysis/5"))
                .andExpect(status().isOk());

        verify(expertAnalysisService).delete(5L, 1L, true);
    }

    @Test
    void unauthenticatedRequestShouldBeRejected() throws Exception {
        SecurityContextHolder.clearContext();
        // GlobalExceptionHandler 将 TOKEN_INVALID 转为 HTTP 200 + 业务码 40001
        mockMvc.perform(get("/api/expert-analysis/5"))
                .andExpect(jsonPath("$.code").value(40001));
        verify(expertAnalysisService, never()).getById(anyLong(), anyLong(), anyBoolean());
    }
}
