package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.KnowledgeContributionRequest;
import com.sentinel.sentinel_x.entity.KnowledgeContribution;
import com.sentinel.sentinel_x.mapper.KnowledgeContributionMapper;
import com.sentinel.sentinel_x.utils.Anonymizer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * 知识贡献案例服务实现（模块五）。
 *
 * 入库流程（模块五设计）：
 * 用户提交案例 → 本地脱敏（Anonymizer，强制）→ 质量评分（自动，正文完整度）
 * → 落库待审核 → 管理员审核通过 → 异步上传 AI 中台 /api/v1/ingest-contribution → 入库 Qdrant。
 *
 * 全部查询走 MyBatis-Plus 条件构造器（参数绑定）；AI 上传 fail-open，
 * 失败仅记录日志，管理员可在审核列表看到未入库标记并重试（approve 可重复触发）。
 */
@Service
public class KnowledgeContributionServiceImpl implements KnowledgeContributionService {

    private static final Logger log = LoggerFactory.getLogger(KnowledgeContributionServiceImpl.class);

    /** 未脱敏残留检测：与 AI 中台 data_anonymizer 复检口径一致（双保险） */
    private static final Pattern PHONE_RE = Pattern.compile("(?<!\\d)1[3-9]\\d{9}(?!\\d)");
    private static final Pattern IDCARD_RE = Pattern.compile("(?<!\\d)\\d{17}[\\dXx](?!\\d)");
    private static final Pattern EMAIL_RE = Pattern.compile("[\\w.+-]+@[\\w-]+(?:\\.[\\w-]+)+");

    private final KnowledgeContributionMapper mapper;
    private final AiServiceClient aiServiceClient;
    private final Anonymizer anonymizer;
    private final BusinessMetrics businessMetrics;
    private final ObjectMapper objectMapper;
    private final ThreadPoolTaskExecutor ingestExecutor = createIngestExecutor();

    public KnowledgeContributionServiceImpl(KnowledgeContributionMapper mapper,
                                            AiServiceClient aiServiceClient,
                                            Anonymizer anonymizer,
                                            BusinessMetrics businessMetrics,
                                            ObjectMapper objectMapper) {
        this.mapper = mapper;
        this.aiServiceClient = aiServiceClient;
        this.anonymizer = anonymizer;
        this.businessMetrics = businessMetrics;
        this.objectMapper = objectMapper;
    }

    private static ThreadPoolTaskExecutor createIngestExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(1);
        executor.setMaxPoolSize(2);
        executor.setQueueCapacity(100);
        executor.setThreadNamePrefix("kb-ingest-");
        executor.initialize();
        return executor;
    }

    @Override
    public KnowledgeContribution submit(KnowledgeContributionRequest request, Long userId) {
        // 1) 序列化结构化字段
        String attackChain = toJson(request.getAttackChain());
        String keyParams = toJson(request.getKeyParams());
        // 2) 本地强制脱敏：所有文本字段逐一经 Anonymizer（幂等）
        KnowledgeContribution record = new KnowledgeContribution();
        record.setUserId(userId);
        record.setVulnType(anonymizer.anonymize(request.getVulnType()));
        record.setTargetType(anonymizer.anonymize(request.getTargetType() == null ? "" : request.getTargetType()));
        record.setAttackChain(anonymizer.anonymize(attackChain));
        record.setKeyParams(anonymizer.anonymize(keyParams));
        record.setSuccessEvidence(anonymizer.anonymize(request.getSuccessEvidence() == null ? "" : request.getSuccessEvidence()));
        record.setAiAnalysisResult(anonymizer.anonymize(request.getAiAnalysisResult() == null ? "" : request.getAiAnalysisResult()));
        record.setExpertConfirmation(Boolean.TRUE.equals(request.getExpertConfirmation()) ? 1 : 0);
        // 3) 质量预检（自动）：脱敏残留复查 + 完整度评分
        String fullText = String.join(" ", record.getAttackChain(), record.getKeyParams(),
                record.getSuccessEvidence(), record.getAiAnalysisResult());
        String residual = residualType(fullText);
        if (residual != null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "案例包含未脱敏的敏感信息（" + residual + "），请检查后重新提交");
        }
        double score = qualityScore(record);
        if (score <= 0.2) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "案例内容过于简单：请补充攻击链步骤与成功证据");
        }
        record.setQualityScore(Math.round(score * 1000d) / 1000d);
        record.setStatus(KnowledgeContribution.STATUS_PENDING);
        record.setQdrantIngested(0);
        mapper.insert(record);
        businessMetrics.countKnowledgeContribution();
        return record;
    }

    @Override
    public IPage<KnowledgeContribution> pageMine(long pageNum, long pageSize, Long userId) {
        QueryWrapper<KnowledgeContribution> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId).orderByDesc("create_time");
        return mapper.selectPage(new Page<>(pageNum, pageSize), wrapper);
    }

    @Override
    public IPage<KnowledgeContribution> pagePending(long pageNum, long pageSize) {
        QueryWrapper<KnowledgeContribution> wrapper = new QueryWrapper<>();
        wrapper.eq("status", KnowledgeContribution.STATUS_PENDING).orderByAsc("create_time");
        return mapper.selectPage(new Page<>(pageNum, pageSize), wrapper);
    }

    @Override
    public KnowledgeContribution approve(Long id, Long operatorId) {
        KnowledgeContribution record = requireExisting(id);
        record.setStatus(KnowledgeContribution.STATUS_APPROVED);
        record.setUpdateTime(LocalDateTime.now());
        mapper.updateById(record);
        // 异步上传 AI 中台入库知识库（fail-open：失败保留 approved 状态与未入库标记，可重复审核重试）
        uploadAsync(record.getId());
        return record;
    }

    @Override
    public void reject(Long id, String reason, Long operatorId) {
        KnowledgeContribution record = requireExisting(id);
        record.setStatus(KnowledgeContribution.STATUS_REJECTED);
        record.setRejectReason(reason == null || reason.isBlank() ? "不符合收录标准" : reason);
        record.setUpdateTime(LocalDateTime.now());
        mapper.updateById(record);
    }

    private KnowledgeContribution requireExisting(Long id) {
        KnowledgeContribution record = mapper.selectById(id);
        if (record == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "贡献案例不存在");
        }
        return record;
    }

    /** 异步上传脱敏案例到 AI 中台 ingest-contribution（幂等，可重复触发） */
    private void uploadAsync(Long recordId) {
        ingestExecutor.execute(() -> {
            try {
                KnowledgeContribution record = mapper.selectById(recordId);
                if (record == null || !KnowledgeContribution.STATUS_APPROVED.equals(record.getStatus())) {
                    return;
                }
                Map<String, Object> payload = new LinkedHashMap<>();
                payload.put("contribution_id", "kb-" + record.getId());
                payload.put("vuln_type", record.getVulnType());
                payload.put("target_type", record.getTargetType());
                payload.put("attack_chain", objectMapper.readValue(orEmpty(record.getAttackChain()), List.class));
                payload.put("key_params", objectMapper.readValue(orEmpty(record.getKeyParams()), List.class));
                payload.put("success_evidence", record.getSuccessEvidence());
                payload.put("ai_analysis_result", record.getAiAnalysisResult());
                payload.put("expert_confirmation", record.getExpertConfirmation() != null && record.getExpertConfirmation() == 1);
                JsonNode result = aiServiceClient.postForJson("/api/v1/ingest-contribution", payload);
                KnowledgeContribution patch = new KnowledgeContribution();
                patch.setId(recordId);
                patch.setQdrantIngested(1);
                patch.setIngestResult(objectMapper.writeValueAsString(result));
                patch.setUpdateTime(LocalDateTime.now());
                mapper.updateById(patch);
                log.info("知识贡献已入库 AI 知识库：recordId={}", recordId);
            } catch (Exception e) {
                log.warn("知识贡献上传 AI 知识库失败（保留未入库标记，可重新审核触发）：recordId={}, err={}", recordId, e.getMessage());
            }
        });
    }

    /** 自动质量评分 [0,1]：攻击链步骤数、参数标注、证据与 AI 结论完备性 */
    private double qualityScore(KnowledgeContribution record) {
        double score = 0.0;
        try {
            int steps = objectMapper.readValue(orEmpty(record.getAttackChain()), List.class).size();
            score += Math.min(steps, 3) * 0.2;
            score += objectMapper.readValue(orEmpty(record.getKeyParams()), List.class).isEmpty() ? 0 : 0.2;
        } catch (Exception ignored) {
            // 结构异常按 0 计
        }
        if (record.getSuccessEvidence() != null && record.getSuccessEvidence().length() >= 10) {
            score += 0.2;
        }
        if (record.getAiAnalysisResult() != null && record.getAiAnalysisResult().length() >= 10) {
            score += 0.2;
        }
        return score;
    }

    /** 残留敏感信息类型（null 表示通过） */
    private String residualType(String text) {
        if (text == null || text.isEmpty()) {
            return null;
        }
        if (PHONE_RE.matcher(text).find()) {
            return "手机号";
        }
        if (IDCARD_RE.matcher(text).find()) {
            return "身份证号";
        }
        if (EMAIL_RE.matcher(text).find()) {
            return "邮箱";
        }
        return null;
    }

    private String orEmpty(String json) {
        return json == null || json.isBlank() ? "[]" : json;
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
}
