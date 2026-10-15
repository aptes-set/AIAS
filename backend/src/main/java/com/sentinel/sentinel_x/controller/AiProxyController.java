package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AiAnalyzeCryptoRequest;
import com.sentinel.sentinel_x.dto.AiAnalyzeDataflowRequest;
import com.sentinel.sentinel_x.dto.AiAnalyzeJsRequest;
import com.sentinel.sentinel_x.dto.AiAnalyzeVulnRequest;
import com.sentinel.sentinel_x.dto.AiAssessAuthzRequest;
import com.sentinel.sentinel_x.dto.AiChatRequest;
import com.sentinel.sentinel_x.dto.AiDevMindsetRequest;
import com.sentinel.sentinel_x.dto.AiDetectAiCodeRequest;
import com.sentinel.sentinel_x.dto.AiExtractKeywordsRequest;
import com.sentinel.sentinel_x.dto.AiGenerateRuleRequest;
import com.sentinel.sentinel_x.dto.AiPsychologyRequest;
import com.sentinel.sentinel_x.dto.AiSearchRequest;
import com.sentinel.sentinel_x.dto.AiSummarizeScanRequest;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.entity.UserAiConfig;
import com.sentinel.sentinel_x.service.UserAiConfigService;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.VulnEvidenceService;
import com.sentinel.sentinel_x.utils.JsAnalysisParser;
import jakarta.validation.Valid;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * AI 中台代理控制器（模块四）：前端 /api/ai/** → AI 服务 /api/v1/**。
 *
 * 鉴权与越权防护：
 * - /api/ai/** 未在 SecurityConfig 放行，仅已登录用户可访问；
 * - 分析前强制校验漏洞归属当前用户（requireOwnedVuln），且证据必须属于该漏洞，
 *   代码片段由后端从库中证据读取，不接受前端直接传入，防止伪造载荷。
 */
@RestController
@RequestMapping("/api/ai")
public class AiProxyController {

    private static final Logger log = LoggerFactory.getLogger(AiProxyController.class);

    private final AiServiceClient aiServiceClient;
    private final VulnEvidenceService vulnEvidenceService;
    private final VulnerabilityMapper vulnerabilityMapper;
    private final UserAccountService userAccountService;
    private final ObjectMapper objectMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final AssetMapper assetMapper;
    private final UserAiConfigService userAiConfigService;

    public AiProxyController(AiServiceClient aiServiceClient,
                             VulnEvidenceService vulnEvidenceService,
                             VulnerabilityMapper vulnerabilityMapper,
                             UserAccountService userAccountService,
                             ObjectMapper objectMapper,
                             ScanTaskMapper scanTaskMapper,
                             AssetMapper assetMapper,
                             UserAiConfigService userAiConfigService) {
        this.aiServiceClient = aiServiceClient;
        this.vulnEvidenceService = vulnEvidenceService;
        this.vulnerabilityMapper = vulnerabilityMapper;
        this.userAccountService = userAccountService;
        this.objectMapper = objectMapper;
        this.scanTaskMapper = scanTaskMapper;
        this.assetMapper = assetMapper;
        this.userAiConfigService = userAiConfigService;
    }

    /**
     * JS 证据 AI 深度分析：读取 JS_ANALYSIS 证据 → 转发 AI 服务 → 结果落库为
     * AI_ANALYSIS 证据。重复分析同一证据时替换旧结果（重新分析场景）。
     */
    @PostMapping("/analyze-js")
    @RequirePermission("vuln:list")
    public Result<Map<String, Object>> analyzeJs(@Valid @RequestBody AiAnalyzeJsRequest request) {
        Long userId = getCurrentUserId();
        Vulnerability vuln = requireOwnedVuln(request.getVulnId(), userId);

        // 证据必须属于该漏洞且为 JS_ANALYSIS 类型（防止跨漏洞伪造 evidenceId）
        VulnEvidence evidence = vulnEvidenceService.getEvidenceByVulnId(request.getVulnId()).stream()
                .filter(ev -> ev.getId().equals(request.getEvidenceId()))
                .findFirst()
                .orElseThrow(() -> new BusinessException(ErrorCode.PARAM_ERROR, "证据不存在或不属于该漏洞"));
        if (!"JS_ANALYSIS".equals(evidence.getEvidenceType())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "仅支持对 JS 分析证据执行 AI 深度分析");
        }

        // 由后端从证据解析载荷：前端只传 ID，不接受客户端直接提交代码内容
        Map<String, Object> parsed = JsAnalysisParser.parse(evidence);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("code_snippet", String.valueOf(parsed.getOrDefault("snippet", "")));
        payload.put("file_path", String.valueOf(parsed.getOrDefault("file", "")));
        Object line = parsed.get("line");
        payload.put("line_number", line instanceof Number ? ((Number) line).intValue() : null);
        // 拼装上下文：漏洞信息 + 调用链 + 引擎摘要，供 LLM 结合业务场景判断
        StringBuilder context = new StringBuilder();
        context.append("漏洞名称：").append(vuln.getVulnName());
        if (vuln.getDescription() != null && !vuln.getDescription().isBlank()) {
            context.append("；漏洞描述：").append(vuln.getDescription());
        }
        Object chain = parsed.get("callChain");
        if (chain instanceof List<?> callChain && !callChain.isEmpty()) {
            context.append("；调用链：").append(callChain);
        }
        Object summary = parsed.get("summary");
        if (summary != null && !String.valueOf(summary).isBlank()) {
            context.append("；引擎摘要：").append(summary);
        }
        payload.put("context", context.toString());

        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/analyze-js", payload, getCurrentUserAiConfig());

        // 结果附加溯源元数据后落库为 AI_ANALYSIS 证据；同一来源证据重复分析时替换旧记录
        ObjectNode content = ((ObjectNode) aiResult).deepCopy();
        content.put("source_evidence_id", request.getEvidenceId());
        content.put("vuln_id", request.getVulnId());
        content.put("sub_type", "js_deep");
        content.put("file_path", String.valueOf(parsed.getOrDefault("file", "")));
        Object lineNode = parsed.get("line");
        if (lineNode instanceof Number) {
            content.put("line_number", ((Number) lineNode).intValue());
        }
        String contentJson = content.toString();
        int replaced = vulnEvidenceService.replaceAiAnalysisEvidence(request.getVulnId(), request.getEvidenceId(), contentJson, "js_deep");
        if (replaced > 0) {
            log.info("AI 分析证据已更新：vulnId={}, evidenceId={}, 替换旧记录 {} 条", request.getVulnId(), request.getEvidenceId(), replaced);
        }

        Map<String, Object> data = objectMapper.convertValue(aiResult, Map.class);
        data.put("evidenceId", request.getEvidenceId());
        data.put("vulnId", request.getVulnId());
        return Result.success(data);
    }

    /** 校验漏洞归属当前用户（与 VulnerabilityController 保持一致），防止越权使用 AI 分析 */
    private Vulnerability requireOwnedVuln(Long vulnId, Long userId) {
        Vulnerability vuln = vulnerabilityMapper.selectById(vulnId);
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "漏洞不存在或无权限操作");
        }
        return vuln;
    }

    /**
     * 读当前用户的默认 AI 配置（BYOK）。
     *
     * 严格模式：未登录或未配置 AI Key 时抛异常，禁止 fallback 到平台 env 全局 Key。
     * 原因：BYOK 产品下，用户必须使用自己的 Key；静默 fallback 会掩盖配置缺失，
     *       并导致"用户以为自己没在用，实际扣的是平台/其他 Key"的越权与成本失控。
     */
    private UserAiConfig getCurrentUserAiConfig() {
        Long userId = getCurrentUserId();
        if (userId == null) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "未登录或登录已过期");
        }
        UserAiConfig cfg = userAiConfigService.getDefaultForCall(userId);
        if (cfg == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                "未配置 AI 模型，请到「AI 设置」添加你的 API Key（BYOK，费用由你自行承担）");
        }
        return cfg;
    }

    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        String username = authentication.getName();
        return userAccountService.getUserIdByUsername(username);
    }

    /**
     * AI 安全问答（模块六）：RAG 检索 + LLM 生成，登录用户可用。
     * 返回 {answer, sources, model, fallback}。
     */
    @PostMapping("/chat")
    public Result<Map<String, Object>> chat(@Valid @RequestBody AiChatRequest request) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("question", request.getQuestion());
        if (request.getHistory() != null && !request.getHistory().isEmpty()) {
            // 透传前裁剪为最近 10 轮，防止超长历史撑爆请求体
            List<AiChatRequest.HistoryItem> history = request.getHistory();
            payload.put("history", history.subList(Math.max(0, history.size() - 10), history.size()));
        }
        // 商业化模型选择透传（缺省为平台默认模型）；响应含 usage/billing 计费摘要
        if (request.getProvider() != null && !request.getProvider().isBlank()) {
            payload.put("provider", request.getProvider());
        }
        if (request.getModel() != null && !request.getModel().isBlank()) {
            payload.put("model", request.getModel());
        }
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/chat", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /**
     * AI 漏洞解读（模块五深度分析契约）：优先按 vulnId 从库中加载漏洞信息（校验归属），
     * 也支持直接传 vulnName/description；载荷含 vuln_type 与 evidence_summary。
     */
    @PostMapping("/analyze-vuln")
    public Result<Map<String, Object>> analyzeVuln(@Valid @RequestBody AiAnalyzeVulnRequest request) {
        String vulnName = request.getVulnName();
        String description = request.getDescription();
        String assetContext = request.getAssetContext();
        String vulnType = request.getVulnType();
        String evidenceSummary = request.getEvidenceSummary();

        if (request.getVulnId() != null) {
            Long userId = getCurrentUserId();
            Vulnerability vuln = requireOwnedVuln(request.getVulnId(), userId);
            vulnName = vuln.getVulnName();
            description = (description != null && !description.isBlank()) ? description : vuln.getDescription();
            // 资产上下文增强（影响范围分析）：关联资产名称/地址/类型一并提供给 AI
            if (assetContext == null || assetContext.isBlank()) {
                StringBuilder ctx = new StringBuilder();
                if (vuln.getAssetId() != null) {
                    ctx.append("关联资产 ID：").append(vuln.getAssetId());
                    Asset asset = assetMapper.selectById(vuln.getAssetId());
                    if (asset != null) {
                        ctx.append("，名称：").append(asset.getAssetName())
                           .append("，地址：").append(asset.getTarget() == null ? "未知" : asset.getTarget())
                           .append("，类型：").append(asset.getAssetType() == null ? "未知" : asset.getAssetType());
                    }
                }
                assetContext = ctx.toString();
            }
            // 证据摘要缺省时取漏洞 evidence 字段（请求/响应证据）截断填充
            if (evidenceSummary == null || evidenceSummary.isBlank()) {
                evidenceSummary = truncate(vuln.getEvidence(), 800);
            }
        }
        if (vulnName == null || vulnName.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "漏洞名称不能为空");
        }

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("vuln_name", vulnName);
        payload.put("vuln_type", vulnType == null ? "" : vulnType);
        payload.put("description", description == null ? "" : description);
        payload.put("asset_context", assetContext == null ? "" : assetContext);
        payload.put("evidence_summary", evidenceSummary == null ? "" : evidenceSummary);
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/analyze-vuln", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /**
     * JS 密码学审计（模块四）：vulnId+evidenceId 模式下后端从 JS_ANALYSIS 证据读取片段
     * （校验漏洞归属），也支持直接传 codeSnippet（仅登录用户，不落库）。
     */
    @PostMapping("/analyze-crypto")
    public Result<Map<String, Object>> analyzeCrypto(@Valid @RequestBody AiAnalyzeCryptoRequest request) {
        String codeSnippet = request.getCodeSnippet();
        String filePath = request.getFilePath() == null ? "" : request.getFilePath();

        if (request.getVulnId() != null && request.getEvidenceId() != null) {
            Long userId = getCurrentUserId();
            requireOwnedVuln(request.getVulnId(), userId);
            VulnEvidence evidence = vulnEvidenceService.getEvidenceByVulnId(request.getVulnId()).stream()
                    .filter(ev -> ev.getId().equals(request.getEvidenceId()))
                    .findFirst()
                    .orElseThrow(() -> new BusinessException(ErrorCode.PARAM_ERROR, "证据不存在或不属于该漏洞"));
            if (!"JS_ANALYSIS".equals(evidence.getEvidenceType())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "仅支持对 JS 分析证据执行密码学审计");
            }
            // 证据片段由后端解析，客户端不可指定内容（防伪造）
            Map<String, Object> parsed = JsAnalysisParser.parse(evidence);
            codeSnippet = String.valueOf(parsed.getOrDefault("snippet", ""));
            Object file = parsed.get("file");
            filePath = file != null ? String.valueOf(file) : filePath;
        }
        if (codeSnippet == null || codeSnippet.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "代码片段不能为空（传 vulnId+evidenceId 或 codeSnippet）");
        }

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("code_snippet", codeSnippet);
        payload.put("file_path", filePath);
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/analyze-crypto", payload, getCurrentUserAiConfig());
        Map<String, Object> data = objectMapper.convertValue(aiResult, Map.class);
        if (request.getVulnId() != null && request.getEvidenceId() != null) {
            data.put("evidenceId", request.getEvidenceId());
            // 密码学审计持久化：证据模式下结果落库为 AI_ANALYSIS（content.sub_type='crypto_audit'），
            // 与业务逻辑深度分析（js_deep）互不覆盖，漏洞详情可回溯历史审计
            ObjectNode content = ((ObjectNode) aiResult).deepCopy();
            content.put("source_evidence_id", request.getEvidenceId());
            content.put("vuln_id", request.getVulnId());
            content.put("sub_type", "crypto_audit");
            content.put("file_path", filePath);
            int replaced = vulnEvidenceService.replaceAiAnalysisEvidence(
                    request.getVulnId(), request.getEvidenceId(), content.toString(), "crypto_audit");
            if (replaced > 0) {
                log.info("密码学审计证据已更新：vulnId={}, evidenceId={}, 替换旧记录 {} 条",
                        request.getVulnId(), request.getEvidenceId(), replaced);
            }
            data.put("saved", true);
        }
        return Result.success(data);
    }

    /**
     * 知识库混合检索（模块二）：登录用户可用，结果为平台级公共知识，无归属约束。
     */
    @PostMapping("/search")
    public Result<Map<String, Object>> search(@Valid @RequestBody AiSearchRequest request) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("query", request.getQuery());
        payload.put("top_k", request.getTopK());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/search", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /**
     * 检测规则辅助生成（模块九）：转发 AI 服务规则草案生成结果。
     * 规则的持久化/查询/启用/同步见 AiRuleTemplateController（/api/ai/rule-templates）。
     */
    @PostMapping("/generate-rule")
    public Result<Map<String, Object>> generateRule(@Valid @RequestBody AiGenerateRuleRequest request) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("vuln_description", request.getVulnDescription());
        payload.put("target_type", request.getTargetType() == null ? "" : request.getTargetType());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/generate-rule", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /** 截断文本并去掉控制字符，避免超长/畸形内容进入 AI 请求 */
    private String truncate(String text, int maxLen) {
        if (text == null) {
            return "";
        }
        String clean = text.replaceAll("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f]", "");
        return clean.length() <= maxLen ? clean : clean.substring(0, maxLen);
    }

    // ---------------- 模块十：扫描任务归纳（服务端提取漏洞列表） ----------------

    /**
     * 扫描任务 AI 归纳：任务必须属于当前用户（归属校验）。
     * 前端未显式传漏洞列表时，从任务 resultJson 中按结构化字段自动提取
     * （兼容 vuln_name/name/path 等名称字段与 level/severity 等等级字段）。
     */
    @PostMapping("/summarize-scan")
    public Result<Map<String, Object>> summarizeScan(@Valid @RequestBody AiSummarizeScanRequest request) {
        Long userId = getCurrentUserId();
        com.sentinel.sentinel_x.entity.ScanTask task = scanTaskMapper.selectById(request.getScanTaskId());
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "扫描任务不存在或无权限操作");
        }

        List<Map<String, Object>> items = new ArrayList<>();
        if (request.getVulnerabilities() != null && !request.getVulnerabilities().isEmpty()) {
            for (AiSummarizeScanRequest.ScanVulnItem item : request.getVulnerabilities()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("vuln_name", item.getVulnName());
                m.put("level", item.getLevel() == null ? "" : item.getLevel());
                m.put("description", item.getDescription() == null ? "" : item.getDescription());
                items.add(m);
            }
        } else {
            items = extractVulnItemsFromResultJson(task.getResultJson());
        }
        if (items.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "扫描任务结果中未提取到可归纳的漏洞条目");
        }

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("scan_task_id", String.valueOf(request.getScanTaskId()));
        payload.put("vulnerabilities", items);
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/summarize-scan", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /**
     * 通用结构化结果提取：遍历 resultJson，收集同时具备"名称类"与"等级类"字段的对象，
     * 映射为 {vuln_name, level, description}；上限 500 条，防止 Token 超限。
     */
    private static final int MAX_EXTRACT_ITEMS = 500;

    private List<Map<String, Object>> extractVulnItemsFromResultJson(String resultJson) {
        List<Map<String, Object>> items = new ArrayList<>();
        if (resultJson == null || resultJson.isBlank()) {
            return items;
        }
        try {
            JsonNode root = objectMapper.readTree(resultJson);
            collectVulnItems(root, items);
        } catch (Exception e) {
            log.warn("扫描结果解析失败，返回空归纳条目：{}", e.getMessage());
        }
        return items;
    }

    private void collectVulnItems(JsonNode node, List<Map<String, Object>> items) {
        if (items.size() >= MAX_EXTRACT_ITEMS || node == null) {
            return;
        }
        if (node.isObject()) {
            String name = firstText(node, "vuln_name", "name", "path", "domain", "url", "target");
            String level = firstText(node, "level", "severity", "risk_level");
            if (name != null && !name.isBlank()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("vuln_name", truncate(name, 256));
                m.put("level", level == null ? "" : truncate(level, 16));
                String desc = firstText(node, "description", "detail", "evidence", "banner", "summary");
                m.put("description", desc == null ? "" : truncate(desc, 500));
                items.add(m);
                return; // 已命中的对象不再深入其子字段
            }
            node.fields().forEachRemaining(e -> collectVulnItems(e.getValue(), items));
        } else if (node.isArray()) {
            for (JsonNode child : node) {
                if (items.size() >= MAX_EXTRACT_ITEMS) {
                    break;
                }
                collectVulnItems(child, items);
            }
        }
    }

    /** 返回 node 中第一个存在且非空的文本字段 */
    private String firstText(JsonNode node, String... fields) {
        for (String f : fields) {
            JsonNode v = node.get(f);
            if (v != null && !v.isNull() && !v.asText().isBlank()) {
                return v.asText();
            }
        }
        return null;
    }

    // ---------------- 模块十一：越权研判与证据融合代理 ----------------

    /** 授权渗透 AI 增强：对比授权态/匿名态响应判定越权风险（数据来自用户自己的授权测试） */
    @PostMapping("/assess-authz")
    public Result<Map<String, Object>> assessAuthz(@Valid @RequestBody AiAssessAuthzRequest request) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", request.getUrl() == null ? "" : request.getUrl());
        payload.put("method", request.getMethod() == null ? "GET" : request.getMethod());
        payload.put("authz_response", request.getAuthzResponse());
        payload.put("anon_response", request.getAnonResponse());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/assess-authz", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /** 多源证据融合：加权规则 + LLM 推理输出综合置信度（HTTP 证据/JS 研判/密码审计等） */
    @PostMapping("/fuse-evidence")
    public Result<Map<String, Object>> fuseEvidence(@Valid @RequestBody AiAssessAuthzRequest request) {
        List<Map<String, Object>> evidenceList = new ArrayList<>();
        if (request.getEvidenceList() != null) {
            for (AiAssessAuthzRequest.EvidenceItem item : request.getEvidenceList()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("type", item.getType() == null ? "unknown" : item.getType());
                m.put("data", item.getData() == null ? "" : item.getData());
                m.put("confidence", item.getConfidence() == null ? 0.5 : item.getConfidence());
                evidenceList.add(m);
            }
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("evidence_list", evidenceList);
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/fuse-evidence", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    // ---------------- 五维一体研判体系（模块一/三/四 AI 代理） ----------------

    /**
     * 开发者思维匹配（模块一）：从开发者视角匹配思维模式并预判漏洞类型。
     * vulnId 提供时校验漏洞归属（防止越权使用 AI 分析）。
     */
    @PostMapping("/analyze-dev-mindset")
    public Result<Map<String, Object>> analyzeDevMindset(@Valid @RequestBody AiDevMindsetRequest request) {
        if (request.getVulnId() != null) {
            requireOwnedVuln(request.getVulnId(), getCurrentUserId());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("code_features", orEmptyList(request.getCodeFeatures()));
        payload.put("api_patterns", orEmptyList(request.getApiPatterns()));
        payload.put("framework_hints", orEmptyList(request.getFrameworkHints()));
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/analyze-dev-mindset", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /** 数据流关键词提取（模块三）：页面 HTML / JS 片段 / 捕获请求 → 关键参数语义标注 */
    @PostMapping("/extract-keywords")
    public Result<Map<String, Object>> extractKeywords(@Valid @RequestBody AiExtractKeywordsRequest request) {
        if (request.getVulnId() != null) {
            requireOwnedVuln(request.getVulnId(), getCurrentUserId());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("page_html", request.getPageHtml() == null ? "" : request.getPageHtml());
        payload.put("js_snippets", orEmptyList(request.getJsSnippets()));
        payload.put("requests", request.getRequests() == null ? List.of() : request.getRequests());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/extract-keywords", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /** 数据流推理（模块三）：数据流图 + 关键词 → 越权风险发现与测试建议 */
    @PostMapping("/analyze-dataflow")
    public Result<Map<String, Object>> analyzeDataflow(@Valid @RequestBody AiAnalyzeDataflowRequest request) {
        if (request.getVulnId() != null) {
            requireOwnedVuln(request.getVulnId(), getCurrentUserId());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("nodes", request.getNodes() == null ? List.of() : request.getNodes());
        payload.put("requests", request.getRequests() == null ? List.of() : request.getRequests());
        payload.put("keywords", request.getKeywords() == null ? List.of() : request.getKeywords());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/analyze-dataflow", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /** AI 生成代码检测（模块四）：五特征加权判定代码是否为 AI 生成 */
    @PostMapping("/detect-ai-code")
    public Result<Map<String, Object>> detectAiCode(@Valid @RequestBody AiDetectAiCodeRequest request) {
        if (request.getVulnId() != null) {
            requireOwnedVuln(request.getVulnId(), getCurrentUserId());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("code_snippet", request.getCodeSnippet());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/detect-ai-code", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    /** 开发者心理学画像（模块四）：先理论后代码的画像推测与缺陷预判（结果已做脱敏聚合，不含原始代码） */
    @PostMapping("/analyze-developer-psychology")
    public Result<Map<String, Object>> analyzeDeveloperPsychology(@Valid @RequestBody AiPsychologyRequest request) {
        if (request.getVulnId() != null) {
            requireOwnedVuln(request.getVulnId(), getCurrentUserId());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("code_snippets", request.getCodeSnippets());
        payload.put("repo_metadata", request.getRepoMetadata() == null ? Map.of() : request.getRepoMetadata());
        JsonNode aiResult = aiServiceClient.postForJson("/api/v1/analyze-developer-psychology", payload, getCurrentUserAiConfig());
        return Result.success(objectMapper.convertValue(aiResult, Map.class));
    }

    private List<String> orEmptyList(List<String> list) {
        return list == null ? List.of() : list;
    }
}
