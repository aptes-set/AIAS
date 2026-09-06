package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.ExpertAnalysisRequest;
import com.sentinel.sentinel_x.dto.KnowledgeContributionRequest;
import com.sentinel.sentinel_x.entity.ExpertAnalysis;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.ExpertAnalysisMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.utils.Anonymizer;
import com.sentinel.sentinel_x.utils.RedisUtils;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 人工研判记录服务实现（模块二）。
 *
 * - 全部查询走 MyBatis-Plus 条件构造器（参数绑定，无拼接 SQL）；
 * - 归属校验：查看/修改仅限创建者（管理员可查看全部），删除放宽到管理员；
 * - vulnId 关联时校验漏洞归属当前用户（防跨用户挂载研判记录）；
 * - 提交后异步调用 AI 中台 /api/v1/convert-expert-signal 生成训练信号回写 aiSignal
 *   （自建线程池模式与 ScanReportServiceImpl 保持一致，fail-open）；
 * - 分页查询接入 Redis 短缓存（60s），写操作后按前缀失效（模块七性能优化）。
 */
@Service
public class ExpertAnalysisServiceImpl implements ExpertAnalysisService {

    private static final Logger log = LoggerFactory.getLogger(ExpertAnalysisServiceImpl.class);

    private static final String CACHE_KEY_PREFIX = "expert:page:";
    private static final long CACHE_TTL_SECONDS = 60;

    private final ExpertAnalysisMapper mapper;
    private final VulnerabilityMapper vulnerabilityMapper;
    private final AiServiceClient aiServiceClient;
    private final ObjectMapper objectMapper;
    private final RedisUtils redisUtils;
    private final Anonymizer anonymizer;
    private final BusinessMetrics businessMetrics;
    private final KnowledgeContributionService knowledgeContributionService;
    private final ThreadPoolTaskExecutor signalExecutor = createSignalExecutor();

    public ExpertAnalysisServiceImpl(ExpertAnalysisMapper mapper,
                                     VulnerabilityMapper vulnerabilityMapper,
                                     AiServiceClient aiServiceClient,
                                     ObjectMapper objectMapper,
                                     RedisUtils redisUtils,
                                     Anonymizer anonymizer,
                                     BusinessMetrics businessMetrics,
                                     KnowledgeContributionService knowledgeContributionService) {
        this.mapper = mapper;
        this.vulnerabilityMapper = vulnerabilityMapper;
        this.aiServiceClient = aiServiceClient;
        this.objectMapper = objectMapper;
        this.redisUtils = redisUtils;
        this.anonymizer = anonymizer;
        this.businessMetrics = businessMetrics;
        this.knowledgeContributionService = knowledgeContributionService;
    }

    private static ThreadPoolTaskExecutor createSignalExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(1);
        executor.setMaxPoolSize(2);
        executor.setQueueCapacity(200);
        executor.setThreadNamePrefix("expert-signal-");
        executor.initialize();
        return executor;
    }

    @Override
    public ExpertAnalysis save(ExpertAnalysisRequest request, Long userId) {
        checkVulnOwnership(request.getVulnId(), userId);
        ExpertAnalysis record = new ExpertAnalysis();
        record.setUserId(userId);
        record.setVulnId(request.getVulnId());
        record.setVulnType(request.getVulnType());
        record.setTargetUrl(anonymizer.anonymize(request.getTargetUrl() == null ? "" : request.getTargetUrl()));
        record.setAttackChain(toJson(request.getAttackChain()));
        record.setKeyParams(toJson(request.getKeyParams()));
        record.setKeyEvidence(toJson(request.getKeyEvidence()));
        record.setConclusion(request.getConclusion());
        record.setExpertNotes(request.getExpertNotes());
        applyAiReference(record, request);
        mapper.insert(record);
        businessMetrics.countExpertSignal();
        // 异步生成训练信号（AI 服务不可用时仅记录日志，不影响保存结果）
        convertSignalAsync(record.getId());
        // 人工确认的漏洞自动进入知识贡献流程（模块五衔接，fail-open）
        if (ExpertAnalysis.CONCLUSION_CONFIRMED.equals(record.getConclusion()) && record.getVulnId() != null) {
            submitKnowledgeContributionAsync(record);
        }
        invalidateCache();
        return record;
    }

    @Override
    public IPage<ExpertAnalysis> page(long pageNum, long pageSize, String vulnType, String conclusion,
                                      String beginTime, String endTime, Long vulnId,
                                      Long operatorId, boolean isAdmin) {
        String cacheKey = cacheKey(pageNum, pageSize, vulnType, conclusion, beginTime, endTime, vulnId, operatorId, isAdmin);
        String cached = readCache(cacheKey);
        if (cached != null) {
            IPage<ExpertAnalysis> hit = fromCache(cached);
            if (hit != null) {
                return hit;
            }
        }
        QueryWrapper<ExpertAnalysis> wrapper = new QueryWrapper<>();
        if (vulnType != null && !vulnType.isBlank()) {
            wrapper.eq("vuln_type", vulnType);
        }
        if (conclusion != null && !conclusion.isBlank()) {
            wrapper.eq("conclusion", conclusion);
        }
        if (vulnId != null) {
            wrapper.eq("vuln_id", vulnId);
        }
        DateTimeFormatter fmt = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
        try {
            if (beginTime != null && !beginTime.isBlank()) {
                wrapper.ge("create_time", LocalDateTime.parse(beginTime, fmt));
            }
            if (endTime != null && !endTime.isBlank()) {
                wrapper.le("create_time", LocalDateTime.parse(endTime, fmt));
            }
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "时间范围格式应为 yyyy-MM-dd HH:mm:ss");
        }
        if (!isAdmin && operatorId != null) {
            wrapper.eq("user_id", operatorId);
        }
        wrapper.orderByDesc("create_time");
        IPage<ExpertAnalysis> page = mapper.selectPage(new Page<>(pageNum, pageSize), wrapper);
        writeCache(cacheKey, page);
        return page;
    }

    @Override
    public ExpertAnalysis getById(Long id, Long operatorId, boolean isAdmin) {
        ExpertAnalysis record = mapper.selectById(id);
        if (record == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "研判记录不存在");
        }
        if (!isAdmin && !record.getUserId().equals(operatorId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "仅创建者或管理员可查看该研判记录");
        }
        return record;
    }

    @Override
    public ExpertAnalysis update(Long id, ExpertAnalysisRequest request, Long operatorId) {
        ExpertAnalysis record = mapper.selectById(id);
        if (record == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "研判记录不存在");
        }
        // 仅创建者可修改（模块二接口约定）
        if (!record.getUserId().equals(operatorId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "仅创建者可修改该研判记录");
        }
        checkVulnOwnership(request.getVulnId(), operatorId);
        record.setVulnType(request.getVulnType());
        record.setVulnId(request.getVulnId());
        record.setTargetUrl(anonymizer.anonymize(request.getTargetUrl() == null ? "" : request.getTargetUrl()));
        record.setAttackChain(toJson(request.getAttackChain()));
        record.setKeyParams(toJson(request.getKeyParams()));
        record.setKeyEvidence(toJson(request.getKeyEvidence()));
        record.setConclusion(request.getConclusion());
        record.setExpertNotes(request.getExpertNotes());
        applyAiReference(record, request);
        record.setUpdateTime(LocalDateTime.now());
        mapper.updateById(record);
        // 内容已变化，重新生成训练信号
        convertSignalAsync(record.getId());
        invalidateCache();
        return record;
    }

    @Override
    public void delete(Long id, Long operatorId, boolean isAdmin) {
        ExpertAnalysis record = mapper.selectById(id);
        if (record == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "研判记录不存在");
        }
        // 仅创建者或管理员可删除（模块二接口约定）
        if (!isAdmin && !record.getUserId().equals(operatorId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "仅创建者或管理员可删除该研判记录");
        }
        mapper.deleteById(id);
        invalidateCache();
    }

    /** vulnId 关联校验：漏洞必须存在且归属当前用户（与 AiProxyController 归属口径一致） */
    private void checkVulnOwnership(Long vulnId, Long userId) {
        if (vulnId == null) {
            return;
        }
        Vulnerability vuln = vulnerabilityMapper.selectById(vulnId);
        if (vuln == null || !vuln.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "关联漏洞不存在或无权限操作");
        }
    }

    // ---------------- 人工与 AI 协同闭环（引用 AI 结果 + 差异记录） ----------------

    /** AI_FUSION risk_level → 人工结论的期望映射（用于差异判定） */
    private static final Map<String, String> AI_RISK_TO_EXPECTED_CONCLUSION = Map.of(
            "high", ExpertAnalysis.CONCLUSION_CONFIRMED,
            "medium", ExpertAnalysis.CONCLUSION_CONFIRMED,
            "low", ExpertAnalysis.CONCLUSION_SUSPECTED,
            "info", ExpertAnalysis.CONCLUSION_SUSPECTED,
            "none", ExpertAnalysis.CONCLUSION_FALSE_POSITIVE
    );

    /** 引用快照与结论标注的长度上限（防止把完整 AI 证据原文塞进研判记录） */
    private static final int AI_REFERENCE_MAX_LENGTH = 8000;

    /** 写入引用的 AI 结果快照，并按 AI 风险等级与人工结论计算差异标记（模块六协同闭环） */
    private void applyAiReference(ExpertAnalysis record, ExpertAnalysisRequest request) {
        String reference = request.getAiReference();
        if (reference != null && reference.length() > AI_REFERENCE_MAX_LENGTH) {
            reference = reference.substring(0, AI_REFERENCE_MAX_LENGTH);
        }
        record.setAiReference(reference);
        record.setAiDiff(computeAiDiff(request.getAiConclusion(), request.getConclusion()) ? 1 : 0);
    }

    /**
     * 人工结论与 AI 结论不一致时记录差异（ai_diff=1），作为 AI 中台后续优化依据。
     * 映射规则：AI 风险 high/medium → 期望"确认"；low/info → 期望"疑似"；
     * none/无风险 → 期望"误报"；AI 结论缺失或不可识别时不标记差异。
     */
    private boolean computeAiDiff(String aiConclusion, String expertConclusion) {
        if (aiConclusion == null || aiConclusion.isBlank() || expertConclusion == null) {
            return false;
        }
        String ai = aiConclusion.trim().toLowerCase();
        String expected = AI_RISK_TO_EXPECTED_CONCLUSION.get(ai);
        if (expected == null) {
            // 容错：允许"高风险/中风险/低风险"等中文标注与复合表述
            if (ai.contains("high") || ai.contains("medium") || ai.contains("高危") || ai.contains("中风险") || ai.contains("中危")) {
                expected = ExpertAnalysis.CONCLUSION_CONFIRMED;
            } else if (ai.contains("low") || ai.contains("info") || ai.contains("低风险") || ai.contains("低危") || ai.contains("信息")) {
                expected = ExpertAnalysis.CONCLUSION_SUSPECTED;
            } else if (ai.contains("none") || ai.contains("无风险") || ai.contains("误报")) {
                expected = ExpertAnalysis.CONCLUSION_FALSE_POSITIVE;
            } else {
                return false;
            }
        }
        return !expected.equals(expertConclusion);
    }

    /**
     * 人工确认（confirmed）的研判自动进入知识贡献流程（模块五衔接）。
     * 复用 KnowledgeContributionService 的脱敏 + 质量预检链路，fail-open：
     * 贡献提交失败（如案例内容过简被判低质量）仅记录日志，不影响研判保存。
     */
    private void submitKnowledgeContributionAsync(ExpertAnalysis record) {
        signalExecutor.execute(() -> {
            try {
                KnowledgeContributionRequest request = new KnowledgeContributionRequest();
                request.setVulnType(record.getVulnType());
                request.setTargetType("授权渗透测试");
                request.setAttackChain(parseList(record.getAttackChain()).stream()
                        .map(step -> {
                            KnowledgeContributionRequest.AttackStep s = new KnowledgeContributionRequest.AttackStep();
                            s.setStep(step.get("step") instanceof Number n ? n.intValue() : null);
                            s.setAction(String.valueOf(step.getOrDefault("action", "")));
                            s.setResult(String.valueOf(step.getOrDefault("result", "")));
                            return s;
                        }).toList());
                request.setKeyParams(parseList(record.getKeyParams()).stream()
                        .map(p -> {
                            KnowledgeContributionRequest.KeyParam k = new KnowledgeContributionRequest.KeyParam();
                            k.setName(String.valueOf(p.getOrDefault("name", "")));
                            k.setType(String.valueOf(p.getOrDefault("type", "")));
                            k.setRisk(String.valueOf(p.getOrDefault("risk", "")));
                            return k;
                        }).toList());
                request.setSuccessEvidence(truncate(record.getExpertNotes(), 4000));
                request.setAiAnalysisResult(truncate(record.getAiReference(), 4000));
                request.setExpertConfirmation(true);
                request.setExpertNotes("由人工研判（confirmed）自动转入知识贡献流程");
                knowledgeContributionService.submit(request, record.getUserId());
                log.info("人工确认的研判已自动转入知识贡献流程：recordId={}", record.getId());
            } catch (Exception e) {
                log.warn("研判自动转入知识贡献失败（不影响研判记录）：recordId={}, err={}",
                        record.getId(), e.getMessage());
            }
        });
    }

    private String truncate(String text, int maxLength) {
        if (text == null || text.length() <= maxLength) {
            return text;
        }
        return text.substring(0, maxLength);
    }

    /** 异步调用 AI 中台转化训练信号并回写 aiSignal 列（fail-open，不阻塞保存主流程） */
    private void convertSignalAsync(Long recordId) {
        signalExecutor.execute(() -> {
            try {
                ExpertAnalysis record = mapper.selectById(recordId);
                if (record == null) {
                    return;
                }
                Map<String, Object> payload = new LinkedHashMap<>();
                payload.put("expert_analysis_id", String.valueOf(record.getId()));
                payload.put("target_url", record.getTargetUrl());
                payload.put("vuln_type", record.getVulnType());
                payload.put("attack_chain", parseList(record.getAttackChain()));
                payload.put("key_params", parseList(record.getKeyParams()));
                // 人工引用了 AI 结论时，把"AI 原始结论 + 人工差异标记"一并注入训练信号，
                // 使 AI 中台能感知人工修正方向（差异样本是后续优化的关键依据）
                List<Map<String, Object>> keyEvidence = new java.util.ArrayList<>(parseList(record.getKeyEvidence()));
                if (record.getAiReference() != null && !record.getAiReference().isBlank()) {
                    Map<String, Object> aiRef = new LinkedHashMap<>();
                    aiRef.put("type", "ai_reference");
                    aiRef.put("description", truncate(record.getAiReference(), 1000));
                    keyEvidence.add(aiRef);
                }
                payload.put("key_evidence", keyEvidence);
                payload.put("conclusion", record.getConclusion());
                payload.put("expert_notes", record.getExpertNotes() == null ? "" : record.getExpertNotes());
                payload.put("ai_diff", record.getAiDiff() != null && record.getAiDiff() == 1);
                JsonNode signal = aiServiceClient.postForJson("/api/v1/convert-expert-signal", payload);
                ExpertAnalysis patch = new ExpertAnalysis();
                patch.setId(recordId);
                patch.setAiSignal(objectMapper.writeValueAsString(signal));
                patch.setUpdateTime(LocalDateTime.now());
                mapper.updateById(patch);
                log.info("人工研判训练信号已生成并回写：recordId={}", recordId);
            } catch (Exception e) {
                log.warn("研判训练信号生成失败（不影响记录保存）：recordId={}, err={}", recordId, e.getMessage());
            }
        });
    }

    private List<Map<String, Object>> parseList(String json) {
        try {
            return objectMapper.readValue(json == null || json.isBlank() ? "[]" : json,
                    new TypeReference<List<Map<String, Object>>>() {});
        } catch (Exception e) {
            return List.of();
        }
    }

    private String toJson(Object value) {
        if (value == null) {
            return "[]";
        }
        try {
            return objectMapper.writeValueAsString(value);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "结构化字段序列化失败");
        }
    }

    // ---------------- Redis 分页缓存（模块七） ----------------

    private String readCache(String key) {
        try {
            return redisUtils.get(key);
        } catch (Exception e) {
            log.warn("研判分页缓存读取失败，回源数据库：{}", e.getMessage());
            return null;
        }
    }

    private IPage<ExpertAnalysis> fromCache(String cached) {
        try {
            return objectMapper.readValue(cached, new TypeReference<Page<ExpertAnalysis>>() {});
        } catch (Exception e) {
            log.warn("研判分页缓存反序列化失败，回源数据库：{}", e.getMessage());
            return null;
        }
    }

    private void writeCache(String key, IPage<ExpertAnalysis> page) {
        try {
            redisUtils.set(key, objectMapper.writeValueAsString(page), CACHE_TTL_SECONDS);
        } catch (Exception e) {
            log.warn("研判分页缓存写入失败：{}", e.getMessage());
        }
    }

    /** 写操作后失效全部分页缓存（管理员视角可见全部，粗粒度失效保证一致性） */
    private void invalidateCache() {
        try {
            redisUtils.deleteByPattern(CACHE_KEY_PREFIX + "*");
        } catch (Exception e) {
            log.warn("研判分页缓存失效失败：{}", e.getMessage());
        }
    }

    private String cacheKey(long pageNum, long pageSize, String vulnType, String conclusion,
                            String beginTime, String endTime, Long vulnId, Long operatorId, boolean isAdmin) {
        String raw = pageNum + "|" + pageSize + "|" + nv(vulnType) + "|" + nv(conclusion) + "|" + nv(beginTime)
                + "|" + nv(endTime) + "|" + nv(vulnId == null ? null : String.valueOf(vulnId))
                + "|" + nv(operatorId == null ? null : String.valueOf(operatorId)) + "|" + isAdmin;
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(raw.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            for (byte b : hash) {
                sb.append(String.format("%02x", b));
            }
            return CACHE_KEY_PREFIX + sb;
        } catch (Exception e) {
            return CACHE_KEY_PREFIX + raw.hashCode();
        }
    }

    private String nv(String v) {
        return v == null ? "" : v;
    }
}
