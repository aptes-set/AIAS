package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.VulnEvidenceService;
import com.sentinel.sentinel_x.service.UserAiConfigService;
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
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * AiProxyController 单元测试（MockMvc standalone + Mockito）：
 * 验证鉴权归属校验、证据类型校验、AI 服务转发载荷与结果落库（AI_ANALYSIS）。
 */
class AiProxyControllerTest {

    private AiServiceClient aiServiceClient;
    private VulnEvidenceService vulnEvidenceService;
    private VulnerabilityMapper vulnerabilityMapper;
    private UserAccountService userAccountService;
    private com.sentinel.sentinel_x.mapper.ScanTaskMapper scanTaskMapper;
    private com.sentinel.sentinel_x.mapper.AssetMapper assetMapper;
    private UserAiConfigService userAiConfigService;
    private MockMvc mockMvc;
    private final ObjectMapper objectMapper = new ObjectMapper();

    @BeforeEach
    void setUp() {
        aiServiceClient = mock(AiServiceClient.class);
        vulnEvidenceService = mock(VulnEvidenceService.class);
        vulnerabilityMapper = mock(VulnerabilityMapper.class);
        userAccountService = mock(UserAccountService.class);
        scanTaskMapper = mock(com.sentinel.sentinel_x.mapper.ScanTaskMapper.class);
        assetMapper = mock(com.sentinel.sentinel_x.mapper.AssetMapper.class);
        userAiConfigService = mock(UserAiConfigService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);

        com.sentinel.sentinel_x.entity.UserAiConfig aiCfg = new com.sentinel.sentinel_x.entity.UserAiConfig();
        aiCfg.setProvider("deepseek");
        aiCfg.setApiKeyEnc("sk-test");
        aiCfg.setModel("deepseek-chat");
        when(userAiConfigService.getDefaultForCall(org.mockito.ArgumentMatchers.anyLong())).thenReturn(aiCfg);

        AiProxyController controller = new AiProxyController(
                aiServiceClient, vulnEvidenceService, vulnerabilityMapper, userAccountService,
                objectMapper, scanTaskMapper, assetMapper, userAiConfigService);
        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));

        Vulnerability vuln = new Vulnerability();
        vuln.setId(10L);
        vuln.setUserId(1L);
        vuln.setVulnName("订单接口越权");
        vuln.setDescription("JS 中发现可疑 IDOR 调用");
        when(vulnerabilityMapper.selectById(10L)).thenReturn(vuln);

        VulnEvidence jsEvidence = new VulnEvidence();
        jsEvidence.setId(100L);
        jsEvidence.setVulnId(10L);
        jsEvidence.setEvidenceType("JS_ANALYSIS");
        jsEvidence.setContent("{\"file\":\"src/order.js\",\"line\":42,\"snippet\":\"fetch('/api/orders/'+orderId)\",\"call_chain\":[\"load()\",\"fetch()\"],\"summary\":\"可疑越权\"}");
        when(vulnEvidenceService.getEvidenceByVulnId(10L)).thenReturn(List.of(jsEvidence));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private String aiResponseJson() {
        ObjectNode node = objectMapper.createObjectNode();
        node.put("risk_type", "idor");
        node.put("confidence", 0.86);
        node.put("explanation", "按订单 ID 拉取数据且缺少归属校验");
        node.put("fix_suggestion", "服务端校验资源所有者");
        node.put("model", "gpt-4o-mini");
        return node.toString();
    }

    @Test
    void analyzeJsSuccessForwardsPayloadAndSavesEvidence() throws Exception {
        when(aiServiceClient.postForJson(eq("/api/v1/analyze-js"), any(), any())).thenReturn(objectMapper.readTree(aiResponseJson()));
        when(vulnEvidenceService.replaceAiAnalysisEvidence(eq(10L), eq(100L), anyString())).thenReturn(1);

        mockMvc.perform(post("/api/ai/analyze-js")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"evidenceId\":100}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.risk_type").value("idor"))
                .andExpect(jsonPath("$.data.evidenceId").value(100));

        // 转发载荷必须由后端从证据解析：包含代码片段/文件路径/行号/上下文
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/analyze-js"), captor.capture(), any());
        Map<String, Object> payload = captor.getValue();
        assertThat(payload.get("code_snippet")).isEqualTo("fetch('/api/orders/'+orderId)");
        assertThat(payload.get("file_path")).isEqualTo("src/order.js");
        assertThat(payload.get("line_number")).isEqualTo(42);
        String context = String.valueOf(payload.get("context"));
        assertThat(context).contains("订单接口越权").contains("可疑越权");

        // 结果必须落库为 AI_ANALYSIS 证据，且带 source_evidence_id 溯源与 js_deep 子类型
        ArgumentCaptor<String> contentCaptor = ArgumentCaptor.forClass(String.class);
        verify(vulnEvidenceService).replaceAiAnalysisEvidence(eq(10L), eq(100L), contentCaptor.capture(), eq("js_deep"));
        assertThat(contentCaptor.getValue()).contains("\"source_evidence_id\":100").contains("idor").contains("\"sub_type\":\"js_deep\"");
    }

    @Test
    void analyzeJsRejectsForeignEvidence() throws Exception {
        mockMvc.perform(post("/api/ai/analyze-js")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"evidenceId\":999}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
        verify(vulnEvidenceService, never()).replaceAiAnalysisEvidence(any(), any(), anyString(), anyString());
    }

    @Test
    void analyzeJsRejectsNonOwner() throws Exception {
        Vulnerability foreign = new Vulnerability();
        foreign.setId(11L);
        foreign.setUserId(2L); // 他人漏洞
        when(vulnerabilityMapper.selectById(11L)).thenReturn(foreign);

        mockMvc.perform(post("/api/ai/analyze-js")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":11,\"evidenceId\":100}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(30001));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    @Test
    void analyzeJsRejectsNonJsEvidence() throws Exception {
        VulnEvidence requestEvidence = new VulnEvidence();
        requestEvidence.setId(101L);
        requestEvidence.setVulnId(10L);
        requestEvidence.setEvidenceType("REQUEST");
        requestEvidence.setContent("GET /api/orders/1");
        when(vulnEvidenceService.getEvidenceByVulnId(10L)).thenReturn(List.of(requestEvidence));

        mockMvc.perform(post("/api/ai/analyze-js")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"evidenceId\":101}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    @Test
    void analyzeJsNullLineNumberForwardedAsNull() throws Exception {
        VulnEvidence noLine = new VulnEvidence();
        noLine.setId(102L);
        noLine.setVulnId(10L);
        noLine.setEvidenceType("JS_ANALYSIS");
        noLine.setContent("纯文本证据片段");
        when(vulnEvidenceService.getEvidenceByVulnId(10L)).thenReturn(List.of(noLine));
        when(aiServiceClient.postForJson(eq("/api/v1/analyze-js"), any(), any())).thenReturn(objectMapper.readTree(aiResponseJson()));

        mockMvc.perform(post("/api/ai/analyze-js")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"evidenceId\":102}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/analyze-js"), captor.capture(), any());
        // 纯文本证据：行号为 null，snippet 原样作为片段
        assertThat(captor.getValue().get("line_number")).isNull();
        assertThat(captor.getValue().get("code_snippet")).isEqualTo("纯文本证据片段");
    }

    // ---------------- 模块六：/api/ai/chat 与 /api/ai/analyze-vuln ----------------

    @Test
    void chatForwardsQuestionAndHistory() throws Exception {
        ObjectNode chatResp = objectMapper.createObjectNode();
        chatResp.put("answer", "SQL 注入应使用参数绑定防御。");
        chatResp.putArray("sources").addObject().put("title", "SQL 注入漏洞原理与修复").put("source", "sql-injection.md");
        when(aiServiceClient.postForJson(eq("/api/v1/chat"), any(), any())).thenReturn(chatResp);

        mockMvc.perform(post("/api/ai/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"question\":\"SQL 注入怎么防？\",\"history\":[{\"role\":\"user\",\"content\":\"之前的问题\"}]}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.answer").value("SQL 注入应使用参数绑定防御。"))
                .andExpect(jsonPath("$.data.sources[0].source").value("sql-injection.md"));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/chat"), captor.capture(), any());
        assertThat(captor.getValue().get("question")).isEqualTo("SQL 注入怎么防？");
        assertThat((java.util.List<?>) captor.getValue().get("history")).hasSize(1);
    }

    @Test
    void chatTruncatesHistoryToLast10() throws Exception {
        when(aiServiceClient.postForJson(eq("/api/v1/chat"), any(), any())).thenReturn(objectMapper.createObjectNode());
        StringBuilder history = new StringBuilder("[");
        for (int i = 0; i < 15; i++) {
            history.append(i > 0 ? "," : "").append("{\"role\":\"user\",\"content\":\"q").append(i).append("\"}");
        }
        history.append("]");
        mockMvc.perform(post("/api/ai/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"question\":\"最新问题\",\"history\":" + history + "}"))
                .andExpect(status().isOk());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/chat"), captor.capture(), any());
        assertThat((java.util.List<?>) captor.getValue().get("history")).hasSize(10);
    }

    @Test
    void analyzeVulnByVulnIdLoadsFromDb() throws Exception {
        ObjectNode vulnResp = objectMapper.createObjectNode();
        vulnResp.put("principle", "输入拼接改变 SQL 语义");
        vulnResp.put("risk_level", "高危");
        vulnResp.put("attack_scenario", "拖库");
        vulnResp.put("fix_suggestion", "参数绑定");
        when(aiServiceClient.postForJson(eq("/api/v1/analyze-vuln"), any(), any())).thenReturn(vulnResp);

        mockMvc.perform(post("/api/ai/analyze-vuln")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"assetContext\":\"订单中台\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.risk_level").value("高危"));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/analyze-vuln"), captor.capture(), any());
        Map<String, Object> payload = captor.getValue();
        // 漏洞名称/描述必须来自数据库，而非客户端提交
        assertThat(payload.get("vuln_name")).isEqualTo("订单接口越权");
        assertThat(payload.get("asset_context")).isEqualTo("订单中台");
    }

    @Test
    void analyzeVulnRejectsForeignVuln() throws Exception {
        Vulnerability foreign = new Vulnerability();
        foreign.setId(11L);
        foreign.setUserId(2L);
        when(vulnerabilityMapper.selectById(11L)).thenReturn(foreign);

        mockMvc.perform(post("/api/ai/analyze-vuln")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":11}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(30001));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    @Test
    void analyzeVulnRequiresNameWhenNoVulnId() throws Exception {
        mockMvc.perform(post("/api/ai/analyze-vuln")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"description\":\"只有描述\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    // ---------------- 模块四/六扩展：analyze-crypto 与 search ----------------

    @Test
    void analyzeCryptoByEvidenceLoadsSnippetFromDb() throws Exception {
        ObjectNode cryptoResp = objectMapper.createObjectNode();
        cryptoResp.put("algorithm", "AES");
        cryptoResp.put("key_found", true);
        cryptoResp.put("key_hardcoded", true);
        cryptoResp.put("iv_fixed", true);
        cryptoResp.put("risk_level", "high");
        cryptoResp.put("explanation", "密钥硬编码");
        cryptoResp.put("fix_suggestion", "密钥移至服务端");
        when(aiServiceClient.postForJson(eq("/api/v1/analyze-crypto"), any(), any())).thenReturn(cryptoResp);

        mockMvc.perform(post("/api/ai/analyze-crypto")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"evidenceId\":100}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.risk_level").value("high"))
                .andExpect(jsonPath("$.data.evidenceId").value(100));

        // 片段必须来自证据库，路径取证据 file 字段
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/analyze-crypto"), captor.capture(), any());
        assertThat(captor.getValue().get("code_snippet")).isEqualTo("fetch('/api/orders/'+orderId)");
        assertThat(captor.getValue().get("file_path")).isEqualTo("src/order.js");

        // 密码学审计持久化：以 crypto_audit 子类型落库（与 js_deep 互不影响）
        ArgumentCaptor<String> contentCaptor = ArgumentCaptor.forClass(String.class);
        verify(vulnEvidenceService).replaceAiAnalysisEvidence(eq(10L), eq(100L), contentCaptor.capture(), eq("crypto_audit"));
        assertThat(contentCaptor.getValue()).contains("\"sub_type\":\"crypto_audit\"").contains("\"risk_level\":\"high\"");
    }

    @Test
    void analyzeCryptoDirectSnippetDoesNotPersist() throws Exception {
        // 直传片段模式（无 vulnId/evidenceId）：仅分析不落库
        ObjectNode cryptoResp = objectMapper.createObjectNode();
        cryptoResp.put("risk_level", "low");
        when(aiServiceClient.postForJson(eq("/api/v1/analyze-crypto"), any(), any())).thenReturn(cryptoResp);

        mockMvc.perform(post("/api/ai/analyze-crypto")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"codeSnippet\":\"const x = 1;\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(vulnEvidenceService, never()).replaceAiAnalysisEvidence(any(), any(), anyString(), anyString());
    }

    @Test
    void analyzeCryptoRejectsForeignVuln() throws Exception {
        Vulnerability foreign = new Vulnerability();
        foreign.setId(11L);
        foreign.setUserId(2L);
        when(vulnerabilityMapper.selectById(11L)).thenReturn(foreign);

        mockMvc.perform(post("/api/ai/analyze-crypto")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":11,\"evidenceId\":100}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(30001));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    @Test
    void analyzeCryptoRequiresSnippetOrEvidence() throws Exception {
        mockMvc.perform(post("/api/ai/analyze-crypto")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    @Test
    void searchForwardsQueryAndTopK() throws Exception {
        ObjectNode searchResp = objectMapper.createObjectNode();
        searchResp.put("total", 1);
        searchResp.putArray("results").addObject().put("text", "片段").put("score", 0.9);
        when(aiServiceClient.postForJson(eq("/api/v1/search"), any(), any())).thenReturn(searchResp);

        mockMvc.perform(post("/api/ai/search")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"query\":\"什么是SQL注入\",\"topK\":3}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.total").value(1));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/search"), captor.capture(), any());
        assertThat(captor.getValue().get("query")).isEqualTo("什么是SQL注入");
        assertThat(captor.getValue().get("top_k")).isEqualTo(3); // 契约为 snake_case
    }

    @Test
    void analyzeVulnPayloadIncludesTypeAndEvidenceSummary() throws Exception {
        Vulnerability vulnWithEvidence = new Vulnerability();
        vulnWithEvidence.setId(10L);
        vulnWithEvidence.setUserId(1L);
        vulnWithEvidence.setVulnName("订单接口越权");
        vulnWithEvidence.setDescription("JS 中发现可疑 IDOR 调用");
        vulnWithEvidence.setEvidence("GET /api/orders/1 HTTP/1.1\n200 OK ...");
        when(vulnerabilityMapper.selectById(10L)).thenReturn(vulnWithEvidence);
        when(aiServiceClient.postForJson(eq("/api/v1/analyze-vuln"), any(), any())).thenReturn(objectMapper.createObjectNode());

        mockMvc.perform(post("/api/ai/analyze-vuln")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnId\":10,\"vulnType\":\"IDOR\"}"))
                .andExpect(status().isOk());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/analyze-vuln"), captor.capture(), any());
        Map<String, Object> payload = captor.getValue();
        assertThat(payload.get("vuln_type")).isEqualTo("IDOR");
        // 证据摘要缺省时自动取漏洞 evidence 字段
        assertThat(String.valueOf(payload.get("evidence_summary"))).contains("GET /api/orders/1");
    }

    // ---------------- 模块九：generate-rule（规则模板持久化见 AiRuleTemplateControllerTest） ----------------

    @Test
    void generateRuleForwardsDescriptionAndTargetType() throws Exception {
        ObjectNode ruleResp = objectMapper.createObjectNode();
        ruleResp.put("rule_name", "unauth-redis-detect");
        ruleResp.put("rule_type", "regex");
        ruleResp.put("rule_content", "{\"pattern\":\"redis_version\",\"target\":\"body\"}");
        ruleResp.put("explanation", "匹配 Redis 未授权响应特征");
        when(aiServiceClient.postForJson(eq("/api/v1/generate-rule"), any(), any())).thenReturn(ruleResp);

        mockMvc.perform(post("/api/ai/generate-rule")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"vulnDescription\":\"检测未授权访问 Redis\",\"targetType\":\"response\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.rule_name").value("unauth-redis-detect"));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/generate-rule"), captor.capture(), any());
        assertThat(captor.getValue().get("vuln_description")).isEqualTo("检测未授权访问 Redis");
        assertThat(captor.getValue().get("target_type")).isEqualTo("response");
    }

    // ---------------- 模块十/十一扩展：summarize-scan、assess-authz、fuse-evidence ----------------

    @Test
    void summarizeScanExtractsVulnsFromResultJson() throws Exception {
        com.sentinel.sentinel_x.entity.ScanTask task = new com.sentinel.sentinel_x.entity.ScanTask();
        task.setId(77L);
        task.setUserId(1L);
        task.setResultJson("{\"vulns\":[{\"vuln_name\":\"SQL注入\",\"level\":\"高危\",\"description\":\"拼接注入\"},{\"vuln_name\":\"XSS\",\"severity\":\"中危\"}]}");
        when(scanTaskMapper.selectById(77L)).thenReturn(task);
        ObjectNode scanResp = objectMapper.createObjectNode();
        scanResp.put("summary", "以注入类为主");
        scanResp.putObject("risk_distribution").put("高危", 1).put("中危", 1);
        when(aiServiceClient.postForJson(eq("/api/v1/summarize-scan"), any(), any())).thenReturn(scanResp);

        mockMvc.perform(post("/api/ai/summarize-scan")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"scanTaskId\":77}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.summary").value("以注入类为主"));

        // resultJson 应被提取为 2 条漏洞条目
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/summarize-scan"), captor.capture(), any());
        assertThat((java.util.List<?>) captor.getValue().get("vulnerabilities")).hasSize(2);
    }

    @Test
    void summarizeScanRejectsForeignTask() throws Exception {
        com.sentinel.sentinel_x.entity.ScanTask foreign = new com.sentinel.sentinel_x.entity.ScanTask();
        foreign.setId(78L);
        foreign.setUserId(2L);
        when(scanTaskMapper.selectById(78L)).thenReturn(foreign);

        mockMvc.perform(post("/api/ai/summarize-scan")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"scanTaskId\":78}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(30001));

        verify(aiServiceClient, never()).postForJson(anyString(), any(), any());
    }

    @Test
    void summarizeScanRejectsEmptyExtraction() throws Exception {
        com.sentinel.sentinel_x.entity.ScanTask empty = new com.sentinel.sentinel_x.entity.ScanTask();
        empty.setId(79L);
        empty.setUserId(1L);
        empty.setResultJson("{\"ports\":[{\"port\":80}]}"); // 无漏洞名称字段
        when(scanTaskMapper.selectById(79L)).thenReturn(empty);

        mockMvc.perform(post("/api/ai/summarize-scan")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"scanTaskId\":79}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));
    }

    @Test
    void assessAuthzForwardsCaptures() throws Exception {
        ObjectNode authzResp = objectMapper.createObjectNode();
        authzResp.put("risk_type", "unauthorized_access");
        authzResp.put("confidence", 0.9);
        authzResp.put("explanation", "匿名可读取同一数据");
        when(aiServiceClient.postForJson(eq("/api/v1/assess-authz"), any(), any())).thenReturn(authzResp);

        mockMvc.perform(post("/api/ai/assess-authz")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"url\":\"https://t.example.com/api/orders/1\",\"method\":\"GET\","
                                + "\"authzResponse\":{\"status_code\":200,\"body\":\"{}\"},"
                                + "\"anonResponse\":{\"status_code\":200,\"body\":\"{}\"}}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.risk_type").value("unauthorized_access"));
    }

    @Test
    void fuseEvidenceForwardsEvidenceList() throws Exception {
        ObjectNode fuseResp = objectMapper.createObjectNode();
        fuseResp.put("fused_score", 0.87);
        fuseResp.put("risk_level", "high");
        fuseResp.put("reasoning", "多源证据印证");
        when(aiServiceClient.postForJson(eq("/api/v1/fuse-evidence"), any(), any())).thenReturn(fuseResp);

        mockMvc.perform(post("/api/ai/fuse-evidence")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"evidenceList\":[{\"type\":\"response\",\"data\":\"含他人数据\",\"confidence\":0.9}]}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.fused_score").value(0.87));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> captor = ArgumentCaptor.forClass(Map.class);
        verify(aiServiceClient).postForJson(eq("/api/v1/fuse-evidence"), captor.capture(), any());
        assertThat((java.util.List<?>) captor.getValue().get("evidence_list")).hasSize(1);
    }
}
