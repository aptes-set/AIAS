package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.entity.AiRuleTemplate;
import com.sentinel.sentinel_x.mapper.AiRuleTemplateMapper;
import com.sentinel.sentinel_x.service.AiRuleTemplateService;
import com.sentinel.sentinel_x.service.PermissionCacheService;
import com.sentinel.sentinel_x.service.UserAccountService;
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
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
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
 * AiRuleTemplateController 测试（模块九闭环）：保存/查询/启用/同步/删除。
 */
class AiRuleTemplateControllerTest {

    private AiRuleTemplateService templateService;
    private PermissionCacheService permissionCacheService;
    private MockMvc mockMvc;
    private final ObjectMapper objectMapper = new ObjectMapper();

    @BeforeEach
    void setUp() {
        templateService = mock(AiRuleTemplateService.class);
        permissionCacheService = mock(PermissionCacheService.class);
        UserAccountService userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);

        AiRuleTemplateController controller = new AiRuleTemplateController(
                templateService, userAccountService, permissionCacheService);
        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));
        // admin 拥有管理权限码 → 管理员
        when(permissionCacheService.getPermissions("admin")).thenReturn(List.of("system:user:manage", "vuln:list"));
    }

    private AiRuleTemplate template(long id, String status, long createdBy) {
        AiRuleTemplate t = new AiRuleTemplate();
        t.setId(id);
        t.setRuleName("unauth-redis-detect");
        t.setRuleType("regex");
        t.setRuleContent("{\"pattern\":\"redis_version\",\"target\":\"body\"}");
        t.setStatus(status);
        t.setCreatedBy(createdBy);
        return t;
    }

    @Test
    void savePersistsRuleTemplate() throws Exception {
        when(templateService.save(any())).thenAnswer(inv -> inv.getArgument(0));

        mockMvc.perform(post("/api/ai/rule-templates")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"ruleName\":\"unauth-redis-detect\",\"ruleType\":\"regex\","
                                + "\"ruleContent\":\"{\\\"pattern\\\":\\\"x\\\"}\",\"explanation\":\"说明\",\"targetType\":\"body\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.rule_name").doesNotExist())  // 实体字段 ruleName（驼峰）
                .andExpect(jsonPath("$.data.ruleName").value("unauth-redis-detect"));

        ArgumentCaptor<AiRuleTemplate> captor = ArgumentCaptor.forClass(AiRuleTemplate.class);
        verify(templateService).save(captor.capture());
        assertThat(captor.getValue().getCreatedBy()).isEqualTo(1L);
        assertThat(captor.getValue().getRuleType()).isEqualTo("regex");
    }

    @Test
    void saveRejectsDuplicateNameFromService() throws Exception {
        when(templateService.save(any()))
                .thenThrow(new com.sentinel.sentinel_x.common.BusinessException(40002, "规则名称已存在"));

        mockMvc.perform(post("/api/ai/rule-templates")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"ruleName\":\"dup\",\"ruleType\":\"regex\",\"ruleContent\":\"{}\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));
    }

    @Test
    void listReturnsPage() throws Exception {
        Page<AiRuleTemplate> page = new Page<>(1, 10);
        page.setRecords(List.of(template(1, "draft", 1L)));
        page.setTotal(1);
        when(templateService.page(eq(1L), eq(10L), isNull(), isNull(), eq(1L), eq(true))).thenReturn(page);

        mockMvc.perform(get("/api/ai/rule-templates"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.records.length()").value(1));
    }

    @Test
    void syncEnablesTemplateAndTouchesSyncTime() throws Exception {
        when(templateService.syncToEngine(eq(1L), eq(1L), eq(true))).thenReturn(template(1, "enabled", 1L));

        mockMvc.perform(post("/api/ai/rule-templates/1/sync"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.status").value("enabled"));

        verify(templateService).syncToEngine(eq(1L), eq(1L), eq(true));
    }

    @Test
    void updateStatusRejectsInvalidStatus() throws Exception {
        mockMvc.perform(put("/api/ai/rule-templates/1/status")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"magic\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));

        verify(templateService, never()).updateStatus(eq(1L), anyString(), eq(1L), eq(true));
    }

    @Test
    void deleteDelegatesToService() throws Exception {
        mockMvc.perform(delete("/api/ai/rule-templates/1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(templateService).delete(eq(1L), eq(1L), eq(true));
    }
}
