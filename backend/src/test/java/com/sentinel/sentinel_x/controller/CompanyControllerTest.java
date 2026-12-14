package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.dto.CompanyDTO;
import com.sentinel.sentinel_x.service.CompanyService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.validation.beanvalidation.LocalValidatorFactoryBean;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * {@link CompanyController} 的 8 条路由（对 ARTEX 6 条 + 2 条加强）。
 *
 * <p>重点是两件容易写错的事：① {@code /reattribute} 必须走在 {@code /{id}} 之前，
 * 不能被当成 id 解析；② {@code delete_assets} 的默认值必须是 false（默认删资产是灾难性的
 * 默认值）。</p>
 */
class CompanyControllerTest {

    private CompanyService companyService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        companyService = mock(CompanyService.class);
        // standaloneSetup 默认**不校验** @Valid，必须显式挂一个 validator，
        // 否则「空名字被拒」这类用例会假绿（200 直接进 service）。
        LocalValidatorFactoryBean validator = new LocalValidatorFactoryBean();
        validator.afterPropertiesSet();
        mockMvc = MockMvcBuilders
                .standaloneSetup(new CompanyController(companyService))
                .setValidator(validator)
                .setControllerAdvice(new com.sentinel.sentinel_x.common.GlobalExceptionHandler())
                .build();
    }

    private Map<String, Object> companyView(long id, String name) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", id);
        out.put("name", name);
        out.put("nkey", name.toLowerCase());
        out.put("scope", List.of());
        return out;
    }

    @Test
    void listReturnsCompanies() throws Exception {
        when(companyService.listCompanies()).thenReturn(List.of(companyView(1L, "Acme")));
        mockMvc.perform(get("/api/companies"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[0].name").value("Acme"))
                .andExpect(jsonPath("$.data.length()").value(1));
    }

    @Test
    void createPassesInputsToService() throws Exception {
        when(companyService.createCompany(any(CompanyDTO.class)))
                .thenReturn(Map.of("id", 7L, "created", true));
        String body = """
                {"name":"Acme","logo":"","reason":"投标",
                 "inputs":[{"value":"a.example.com"},{"kind":"icp","value":"京ICP备12345号-1"}]}
                """;
        mockMvc.perform(post("/api/companies")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.created").value(true));

        ArgumentCaptor<CompanyDTO> captor = ArgumentCaptor.forClass(CompanyDTO.class);
        verify(companyService).createCompany(captor.capture());
        assertThat(captor.getValue().getName()).isEqualTo("Acme");
        assertThat(captor.getValue().getInputs()).hasSize(2);
        assertThat(captor.getValue().getInputs().get(1).getKind()).isEqualTo("icp");
    }

    @Test
    void createRejectsBlankName() throws Exception {
        // 本仓的 GlobalExceptionHandler 对参数校验失败**返回 HTTP 200 + 业务码**（errorOf
        // 不设 ResponseEntity 状态），所以这里断言的是 code/details 而不是 4xx。
        mockMvc.perform(post("/api/companies")
                        .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002))
                .andExpect(jsonPath("$.details.name").exists());
        verify(companyService, never()).createCompany(any());
    }

    /** 路由顺序：/reattribute 不能被 /{id} 吃掉（否则这里会 400 而不是 200）。 */
    @Test
    void reattributeIsNotSwallowedByPathVariable() throws Exception {
        when(companyService.recomputeAttribution())
                .thenReturn(Map.of("scanned", 3, "attributed", 2, "skippedExplicit", 1));
        mockMvc.perform(post("/api/companies/reattribute"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.attributed").value(2));
        verify(companyService).recomputeAttribution();
        verify(companyService, never()).getCompany(anyLong());
    }

    @Test
    void deleteDefaultsToKeepingAssets() throws Exception {
        when(companyService.deleteCompany(eq(5L), anyBoolean())).thenReturn(0);
        mockMvc.perform(delete("/api/companies/5"))
                .andExpect(status().isOk());
        // 不传 delete_assets 时必须是 false：默认删资产是灾难性默认值
        verify(companyService).deleteCompany(5L, false);
    }

    @Test
    void deleteWithExplicitFlagDeletesAssets() throws Exception {
        when(companyService.deleteCompany(eq(5L), eq(true))).thenReturn(9);
        mockMvc.perform(delete("/api/companies/5").param("delete_assets", "true"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data").value(9));
    }

    @Test
    void addScopeAcceptsBatchBody() throws Exception {
        when(companyService.addScope(eq(2L), any(), eq("投标")))
                .thenReturn(Map.of("added", List.of(), "skipped", List.of(),
                        "invalid", List.of(), "version", 4));
        String body = """
                {"reason":"投标","inputs":[{"value":"10.0.0.0/16"},{"value":"999.1.1.1"}]}
                """;
        mockMvc.perform(post("/api/companies/2/scope")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.version").value(4));
        verify(companyService).addScope(eq(2L), any(), eq("投标"));
    }

    @Test
    void getScopeReturnsCompanyWithRules() throws Exception {
        when(companyService.getCompany(3L)).thenReturn(companyView(3L, "Beta"));
        mockMvc.perform(get("/api/companies/3/scope"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.name").value("Beta"));
    }
}
