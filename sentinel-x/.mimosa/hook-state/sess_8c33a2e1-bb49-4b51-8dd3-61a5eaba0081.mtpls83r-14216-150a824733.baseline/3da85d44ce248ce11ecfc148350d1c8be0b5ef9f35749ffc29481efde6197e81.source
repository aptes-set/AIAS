package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.KnowledgeContributionRequest;
import com.sentinel.sentinel_x.entity.KnowledgeContribution;

/**
 * 知识贡献案例服务（模块五）。
 */
public interface KnowledgeContributionService {

    /** 提交案例：本地强制脱敏 → 质量预检 → 落库为待审核 */
    KnowledgeContribution submit(KnowledgeContributionRequest request, Long userId);

    /** 查看我的贡献（分页） */
    IPage<KnowledgeContribution> pageMine(long pageNum, long pageSize, Long userId);

    /** 管理员查看待审核（分页） */
    IPage<KnowledgeContribution> pagePending(long pageNum, long pageSize);

    /** 审核通过：置 approved 并异步上传 AI 中台入库 Qdrant */
    KnowledgeContribution approve(Long id, Long operatorId);

    /** 审核拒绝 */
    void reject(Long id, String reason, Long operatorId);
}
