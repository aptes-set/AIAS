package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.ExpertAnalysisRequest;
import com.sentinel.sentinel_x.entity.ExpertAnalysis;

/**
 * 人工研判记录服务（模块二）。
 */
public interface ExpertAnalysisService {

    /** 新增研判记录（落库后异步调用 AI 中台生成训练信号） */
    ExpertAnalysis save(ExpertAnalysisRequest request, Long userId);

    /** 分页查询：普通用户仅见自己的记录，管理员可见全部 */
    IPage<ExpertAnalysis> page(long pageNum, long pageSize, String vulnType, String conclusion,
                               String beginTime, String endTime, Long vulnId,
                               Long operatorId, boolean isAdmin);

    /** 详情（归属校验：非管理员仅可查看自己的记录） */
    ExpertAnalysis getById(Long id, Long operatorId, boolean isAdmin);

    /** 修改研判记录（仅创建者可修改） */
    ExpertAnalysis update(Long id, ExpertAnalysisRequest request, Long operatorId);

    /** 删除研判记录（仅创建者或管理员可删除） */
    void delete(Long id, Long operatorId, boolean isAdmin);
}
