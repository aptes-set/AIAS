package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.AiRuleTemplate;
import com.sentinel.sentinel_x.mapper.AiRuleTemplateMapper;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;

/**
 * AI 规则模板服务实现：全部查询走 MyBatis-Plus 条件构造器（参数绑定，无拼接 SQL）。
 */
@Service
public class AiRuleTemplateServiceImpl implements AiRuleTemplateService {

    private final AiRuleTemplateMapper mapper;

    public AiRuleTemplateServiceImpl(AiRuleTemplateMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    public AiRuleTemplate save(AiRuleTemplate template) {
        Long count = mapper.selectCount(new QueryWrapper<AiRuleTemplate>().eq("rule_name", template.getRuleName()));
        if (count != null && count > 0) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "规则名称已存在：" + template.getRuleName());
        }
        if (template.getStatus() == null || template.getStatus().isBlank()) {
            template.setStatus(AiRuleTemplate.STATUS_DRAFT);
        }
        if (template.getSource() == null || template.getSource().isBlank()) {
            template.setSource("ai");
        }
        mapper.insert(template);
        return template;
    }

    @Override
    public IPage<AiRuleTemplate> page(long pageNum, long pageSize, String status, String keyword, Long creatorId, boolean isAdmin) {
        QueryWrapper<AiRuleTemplate> wrapper = new QueryWrapper<>();
        if (status != null && !status.isBlank()) {
            wrapper.eq("status", status);
        }
        if (keyword != null && !keyword.isBlank()) {
            wrapper.like("rule_name", keyword);
        }
        if (!isAdmin && creatorId != null) {
            wrapper.eq("created_by", creatorId);
        }
        wrapper.orderByDesc("create_time");
        return mapper.selectPage(new Page<>(pageNum, pageSize), wrapper);
    }

    @Override
    public AiRuleTemplate updateStatus(Long id, String status, Long operatorId, boolean isAdmin) {
        AiRuleTemplate template = requireOwned(id, operatorId, isAdmin);
        template.setStatus(status);
        if (AiRuleTemplate.STATUS_ENABLED.equals(status)) {
            template.setSyncTime(LocalDateTime.now());
        }
        mapper.updateById(template);
        return template;
    }

    @Override
    public AiRuleTemplate syncToEngine(Long id, Long operatorId, boolean isAdmin) {
        AiRuleTemplate template = requireOwned(id, operatorId, isAdmin);
        // 同步通道：置 enabled + 刷新 sync_time，引擎侧按 status/sync_time 增量拉取
        template.setStatus(AiRuleTemplate.STATUS_ENABLED);
        template.setSyncTime(LocalDateTime.now());
        mapper.updateById(template);
        return template;
    }

    @Override
    public void delete(Long id, Long operatorId, boolean isAdmin) {
        requireOwned(id, operatorId, isAdmin);
        mapper.deleteById(id);
    }

    /** 归属校验：仅创建人或管理员可修改/删除 */
    private AiRuleTemplate requireOwned(Long id, Long operatorId, boolean isAdmin) {
        AiRuleTemplate template = mapper.selectById(id);
        if (template == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "规则模板不存在");
        }
        if (!isAdmin && !template.getCreatedBy().equals(operatorId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "仅创建人或管理员可操作该模板");
        }
        return template;
    }
}
