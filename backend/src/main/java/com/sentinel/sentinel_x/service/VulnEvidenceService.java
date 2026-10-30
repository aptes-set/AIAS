package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.VulnEvidence;

import java.util.List;

public interface VulnEvidenceService {
    List<VulnEvidence> getEvidenceByVulnId(Long vulnId);

    /** 数据库层证据分页（避免先全量加载再 subList）。 */
    List<VulnEvidence> getEvidencePage(Long vulnId, int offset, int limit);

    long countByVulnId(Long vulnId);

    /**
     * 查询漏洞关联的 JS 分析证据（evidence_type='JS_ANALYSIS'），用于业务逻辑分析展示
     */
    List<VulnEvidence> getJsAnalysisEvidence(Long vulnId);
    void saveEvidence(Long vulnId, String type, String content);
    /**
     * 删除指定漏洞的全部证据，返回删除数量
     */
    int deleteByVulnId(Long vulnId);

    /**
     * 保存 AI 深度分析结果（evidence_type='AI_ANALYSIS'）。
     * 若同一来源证据（content.source_evidence_id == sourceEvidenceId）已存在旧分析，
     * 先删除旧记录再写入（重新分析场景），返回被替换的旧记录数量。
     */
    int replaceAiAnalysisEvidence(Long vulnId, Long sourceEvidenceId, String content);

    /**
     * 保存带子类型的 AI 分析结果（evidence_type='AI_ANALYSIS'，content.sub_type 区分场景：
     * js_deep=业务逻辑深度分析、crypto_audit=密码学审计）。
     * 重新分析时仅替换同 source_evidence_id 且同 sub_type 的旧记录，互不影响。
     */
    int replaceAiAnalysisEvidence(Long vulnId, Long sourceEvidenceId, String content, String subType);
}