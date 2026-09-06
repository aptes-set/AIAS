package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.ReportTemplateDTO;
import com.sentinel.sentinel_x.entity.ReportTemplate;
import com.sentinel.sentinel_x.mapper.ReportTemplateMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataAccessException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;

@Service
@Slf4j
public class ReportTemplateServiceImpl implements ReportTemplateService {

    /** 模板表不可用时的提示（缺表属于部署问题，需要执行建表脚本修复） */
    private static final String TABLE_NOT_READY_MSG =
            "报告模板表不可用，请先执行 docs/sql/report_template.sql 完成初始化";

    private final ReportTemplateMapper reportTemplateMapper;

    public ReportTemplateServiceImpl(ReportTemplateMapper reportTemplateMapper) {
        this.reportTemplateMapper = reportTemplateMapper;
    }

    @Override
    public List<ReportTemplate> listTemplates() {
        try {
            QueryWrapper<ReportTemplate> wrapper = new QueryWrapper<>();
            wrapper.orderByDesc("is_default").orderByAsc("id");
            return reportTemplateMapper.selectList(wrapper);
        } catch (DataAccessException e) {
            log.error("查询报告模板列表失败（模板表可能未初始化）", e);
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, TABLE_NOT_READY_MSG);
        }
    }

    @Override
    public void addTemplate(ReportTemplateDTO dto) {
        ReportTemplate template = new ReportTemplate();
        template.setTemplateName(dto.getTemplateName());
        template.setCssStyle(dto.getCssStyle());
        template.setIsDefault(0);
        template.setCreateTime(LocalDateTime.now());
        template.setUpdateTime(LocalDateTime.now());
        try {
            reportTemplateMapper.insert(template);
        } catch (DataAccessException e) {
            log.error("新增报告模板失败（模板表可能未初始化）", e);
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, TABLE_NOT_READY_MSG);
        }
    }

    @Override
    public void updateTemplate(ReportTemplateDTO dto) {
        if (dto.getId() == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "模板ID不能为空");
        }
        ReportTemplate template = requireTemplate(dto.getId());
        template.setTemplateName(dto.getTemplateName());
        template.setCssStyle(dto.getCssStyle());
        template.setUpdateTime(LocalDateTime.now());
        reportTemplateMapper.updateById(template);
    }

    @Override
    public void deleteTemplate(Long id) {
        ReportTemplate template = requireTemplate(id);
        reportTemplateMapper.deleteById(template.getId());
    }

    @Override
    @Transactional
    public void setDefaultTemplate(Long id) {
        ReportTemplate template = requireTemplate(id);
        // 同一时间只允许一个默认模板
        reportTemplateMapper.update(null, new UpdateWrapper<ReportTemplate>().eq("is_default", 1).set("is_default", 0));
        template.setIsDefault(1);
        template.setUpdateTime(LocalDateTime.now());
        reportTemplateMapper.updateById(template);
    }

    @Override
    public String getDefaultCss() {
        // 报告生成强依赖此方法：模板表缺失/损坏时降级返回 null，
        // 由 ScanReportServiceImpl 回退到内置样式，保证报告生成永不因模板问题 500
        try {
            ReportTemplate template = reportTemplateMapper.selectOne(
                    new QueryWrapper<ReportTemplate>().eq("is_default", 1).last("LIMIT 1"));
            if (template != null && template.getCssStyle() != null && !template.getCssStyle().isBlank()) {
                return template.getCssStyle();
            }
            return null;
        } catch (DataAccessException e) {
            log.warn("读取默认报告模板失败，报告将使用内置样式: {}", e.getMessage());
            return null;
        }
    }

    /** 按 ID 查模板，不存在或查询失败均给出可理解的业务异常 */
    private ReportTemplate requireTemplate(Long id) {
        ReportTemplate template;
        try {
            template = reportTemplateMapper.selectById(id);
        } catch (DataAccessException e) {
            log.error("查询报告模板失败（模板表可能未初始化）", e);
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, TABLE_NOT_READY_MSG);
        }
        if (template == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "模板不存在");
        }
        return template;
    }
}
