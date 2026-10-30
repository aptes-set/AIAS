package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.mapper.VulnEvidenceMapper;
import com.sentinel.sentinel_x.service.VulnEvidenceService;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.List;

@Service
public class VulnEvidenceServiceImpl implements VulnEvidenceService {

    private static final ObjectMapper OBJECT_MAPPER = new ObjectMapper();

    /** AI 分析子类型：content.sub_type 字段值（历史记录缺失时视为 js_deep） */
    public static final String SUB_TYPE_JS_DEEP = "js_deep";
    public static final String SUB_TYPE_CRYPTO_AUDIT = "crypto_audit";

    private final VulnEvidenceMapper vulnEvidenceMapper;

    public VulnEvidenceServiceImpl(VulnEvidenceMapper vulnEvidenceMapper) {
        this.vulnEvidenceMapper = vulnEvidenceMapper;
    }

    @Override
    public List<VulnEvidence> getEvidenceByVulnId(Long vulnId) {
        QueryWrapper<VulnEvidence> wrapper = new QueryWrapper<>();
        wrapper.eq("vuln_id", vulnId).orderByAsc("create_time");
        return vulnEvidenceMapper.selectList(wrapper);
    }

    @Override
    public List<VulnEvidence> getEvidencePage(Long vulnId, int offset, int limit) {
        int safeOffset = Math.max(0, offset);
        int safeLimit = Math.min(Math.max(1, limit), 500);
        QueryWrapper<VulnEvidence> wrapper = new QueryWrapper<>();
        wrapper.eq("vuln_id", vulnId)
                .orderByAsc("create_time")
                .orderByAsc("id")
                .last("LIMIT " + safeOffset + "," + safeLimit);
        return vulnEvidenceMapper.selectList(wrapper);
    }

    @Override
    public long countByVulnId(Long vulnId) {
        QueryWrapper<VulnEvidence> wrapper = new QueryWrapper<>();
        wrapper.eq("vuln_id", vulnId);
        Long count = vulnEvidenceMapper.selectCount(wrapper);
        return count == null ? 0L : count;
    }

    @Override
    public List<VulnEvidence> getJsAnalysisEvidence(Long vulnId) {
        QueryWrapper<VulnEvidence> wrapper = new QueryWrapper<>();
        wrapper.eq("vuln_id", vulnId)
                .eq("evidence_type", "JS_ANALYSIS")
                .orderByAsc("create_time");
        return vulnEvidenceMapper.selectList(wrapper);
    }

    @Override
    public void saveEvidence(Long vulnId, String type, String content) {
        if (content == null || content.isBlank()) return;
        VulnEvidence evidence = new VulnEvidence();
        evidence.setVulnId(vulnId);
        evidence.setEvidenceType(type);
        evidence.setContent(content);
        evidence.setCreateTime(LocalDateTime.now());
        vulnEvidenceMapper.insert(evidence);
    }

    @Override
    public int deleteByVulnId(Long vulnId) {
        QueryWrapper<VulnEvidence> wrapper = new QueryWrapper<>();
        wrapper.eq("vuln_id", vulnId);
        return vulnEvidenceMapper.delete(wrapper);
    }

    @Override
    public int replaceAiAnalysisEvidence(Long vulnId, Long sourceEvidenceId, String content) {
        return replaceAiAnalysisEvidence(vulnId, sourceEvidenceId, content, SUB_TYPE_JS_DEEP);
    }

    @Override
    public int replaceAiAnalysisEvidence(Long vulnId, Long sourceEvidenceId, String content, String subType) {
        if (content == null || content.isBlank()) return 0;
        String normalizedSubType = (subType == null || subType.isBlank()) ? SUB_TYPE_JS_DEEP : subType;
        // 找到同一来源证据、同一子类型的旧 AI 分析记录并删除（重新分析 = 更新证据）
        QueryWrapper<VulnEvidence> oldWrapper = new QueryWrapper<>();
        oldWrapper.eq("vuln_id", vulnId).eq("evidence_type", "AI_ANALYSIS");
        List<VulnEvidence> olds = vulnEvidenceMapper.selectList(oldWrapper).stream()
                .filter(ev -> contentSourceIdMatches(ev.getContent(), sourceEvidenceId))
                .filter(ev -> contentSubTypeMatches(ev.getContent(), normalizedSubType))
                .toList();
        for (VulnEvidence old : olds) {
            vulnEvidenceMapper.deleteById(old.getId());
        }
        saveEvidence(vulnId, "AI_ANALYSIS", content);
        return olds.size();
    }

    /** 解析旧 AI 证据 content 中的 source_evidence_id，解析失败视为不匹配（不误删） */
    private boolean contentSourceIdMatches(String content, Long sourceEvidenceId) {
        JsonNode node = parseAiContent(content);
        return node != null && node.has("source_evidence_id") && node.get("source_evidence_id").asLong() == sourceEvidenceId;
    }

    /** 解析旧 AI 证据 content 的 sub_type（历史记录缺省视为 js_deep 业务逻辑分析） */
    private boolean contentSubTypeMatches(String content, String subType) {
        JsonNode node = parseAiContent(content);
        String oldSubType = node != null && node.has("sub_type") && !node.get("sub_type").isNull()
                ? node.get("sub_type").asText() : SUB_TYPE_JS_DEEP;
        return oldSubType.equals(subType);
    }

    private JsonNode parseAiContent(String content) {
        if (content == null || content.isBlank()) return null;
        try {
            return OBJECT_MAPPER.readTree(content);
        } catch (JsonProcessingException e) {
            return null;
        }
    }
}