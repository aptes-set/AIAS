package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.service.EvidenceGraphService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.VulnEvidenceService;
import com.sentinel.sentinel_x.service.VulnerabilityService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.List;
import java.util.Map;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * VulnerabilityController CRUD 主流程 + 证据接口单元测试（MockMvc standalone + Mockito）。
 */
class VulnerabilityControllerTest {

    private VulnerabilityService vulnerabilityService;
    private UserAccountService userAccountService;
    private VulnEvidenceService vulnEvidenceService;
    private EvidenceGraphService evidenceGraphService;
    private VulnerabilityMapper vulnerabilityMapper;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        vulnerabilityService = mock(VulnerabilityService.class);
        userAccountService = mock(UserAccountService.class);
        vulnEvidenceService = mock(VulnEvidenceService.class);
        evidenceGraphService = mock(EvidenceGraphService.class);
        vulnerabilityMapper = mock(VulnerabilityMapper.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);
        VulnerabilityController controller = new VulnerabilityController(
                vulnerabilityService, userAccountService, vulnEvidenceService,
                evidenceGraphService, vulnerabilityMapper);
        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new com.sentinel.sentinel_x.common.GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private Vulnerability sampleVuln(Long id) {
        Vulnerability vuln = new Vulnerability();
        vuln.setId(id);
        vuln.setVulnName("SQL注入");
        vuln.setLevel("高危");
        vuln.setStatus("待处理");
        vuln.setUserId(1L);
        return vuln;
    }

    @Test
    void listShouldReturnPagedVulns() throws Exception {
        Page<Vulnerability> page = new Page<>(1, 10);
        page.setRecords(List.of(sampleVuln(1L)));
        page.setTotal(1);
        when(vulnerabilityService.getVulnerabilityPage(any(), eq(1L))).thenReturn(page);

        mockMvc.perform(get("/api/vulns"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.records[0].vulnName").value("SQL注入"));
    }

    @Test
    void addShouldDelegateToService() throws Exception {
        mockMvc.perform(post("/api/vulns")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"vulnName":"SQL注入","level":"高危","status":"待处理"}
                                """))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data").value("新增成功"));
    }

    @Test
    void deleteShouldDelegateToService() throws Exception {
        mockMvc.perform(delete("/api/vulns/1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        org.mockito.Mockito.verify(vulnerabilityService).deleteVulnerability(eq(1L), eq(1L));
    }

    @Test
    void evidenceGraphShouldReturnGraphData() throws Exception {
        Vulnerability owned = sampleVuln(1L);
        when(vulnerabilityMapper.selectById(1L)).thenReturn(owned);
        when(evidenceGraphService.buildGraph(eq(1L), eq(1L), eq(200), eq(1), eq(60)))
                .thenReturn(Map.of(
                        "vulnId", 1L,
                        "nodes", List.of(Map.of("id", "vuln-1", "type", "vuln", "label", "SQL注入")),
                        "edges", List.of(),
                        "totalEvidence", 1,
                        "truncated", false
                ));

        mockMvc.perform(get("/api/vulns/1/evidence-graph")
                        .param("limit", "200").param("page", "1").param("pageSize", "60"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.totalEvidence").value(1))
                .andExpect(jsonPath("$.data.nodes[0].id").value("vuln-1"));
    }

    @Test
    void evidenceGraphOfOtherUsersVulnShouldReturnError() throws Exception {
        Vulnerability other = sampleVuln(1L);
        other.setUserId(2L);
        when(vulnerabilityMapper.selectById(1L)).thenReturn(other);

        mockMvc.perform(get("/api/vulns/1/evidence"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(30001));
    }

    @Test
    void businessLogicAnalysisShouldReturnItems() throws Exception {
        Vulnerability owned = sampleVuln(1L);
        when(vulnerabilityMapper.selectById(1L)).thenReturn(owned);

        VulnEvidence jsEvidence = new VulnEvidence();
        jsEvidence.setId(9L);
        jsEvidence.setVulnId(1L);
        jsEvidence.setEvidenceType("JS_ANALYSIS");
        jsEvidence.setContent("{\"file\":\"app.js\",\"line\":42,\"snippet\":\"eval(userInput)\",\"callChain\":[\"handler()\",\"eval()\"],\"summary\":\"动态执行用户输入\"}");
        when(vulnEvidenceService.getJsAnalysisEvidence(1L)).thenReturn(List.of(jsEvidence));

        mockMvc.perform(get("/api/vulns/1/business-logic-analysis"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.total").value(1))
                .andExpect(jsonPath("$.data.items[0].file").value("app.js"))
                .andExpect(jsonPath("$.data.items[0].line").value(42))
                .andExpect(jsonPath("$.data.items[0].callChain[0]").value("handler()"));
    }

    @Test
    void businessLogicAnalysisWithoutDataShouldReturnEmpty() throws Exception {
        Vulnerability owned = sampleVuln(1L);
        when(vulnerabilityMapper.selectById(1L)).thenReturn(owned);
        when(vulnEvidenceService.getJsAnalysisEvidence(1L)).thenReturn(List.of());

        mockMvc.perform(get("/api/vulns/1/business-logic-analysis"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.total").value(0))
                .andExpect(jsonPath("$.data.items").isEmpty());
    }
}
