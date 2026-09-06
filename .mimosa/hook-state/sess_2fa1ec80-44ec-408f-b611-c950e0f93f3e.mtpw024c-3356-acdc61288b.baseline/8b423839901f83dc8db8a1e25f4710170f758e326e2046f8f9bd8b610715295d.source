package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.entity.AiRuleTemplate;

/**
 * AI 规则模板服务（模块九闭环）：保存 / 查询 / 启用停用 / 同步。
 */
public interface AiRuleTemplateService {

    /**
     * 保存规则模板；规则名唯一，重名时抛业务异常。
     */
    AiRuleTemplate save(AiRuleTemplate template);

    /**
     * 分页查询：status/keyword 可选；非管理员仅可见自己创建的模板。
     */
    IPage<AiRuleTemplate> page(long pageNum, long pageSize, String status, String keyword, Long creatorId, boolean isAdmin);

    /**
     * 启用/停用：仅创建人或管理员可操作；启用时记录 sync_time（引擎同步通道时间戳）。
     */
    AiRuleTemplate updateStatus(Long id, String status, Long operatorId, boolean isAdmin);

    /**
     * 同步到扫描引擎（预留通道落地标记）：将模板置为 enabled 并刷新 sync_time。
     * 引擎侧通过 status=enabled + sync_time 增量拉取（core/db_manager 读库通道）。
     */
    AiRuleTemplate syncToEngine(Long id, Long operatorId, boolean isAdmin);

    /**
     * 删除模板：仅创建人或管理员可操作。
     */
    void delete(Long id, Long operatorId, boolean isAdmin);
}
