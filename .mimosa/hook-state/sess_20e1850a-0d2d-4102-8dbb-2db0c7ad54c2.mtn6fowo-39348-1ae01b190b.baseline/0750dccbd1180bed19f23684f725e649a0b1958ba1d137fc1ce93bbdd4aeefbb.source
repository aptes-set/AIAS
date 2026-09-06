package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.ReportTemplateDTO;
import com.sentinel.sentinel_x.entity.ReportTemplate;

import java.util.List;

public interface ReportTemplateService {

    List<ReportTemplate> listTemplates();

    void addTemplate(ReportTemplateDTO dto);

    void updateTemplate(ReportTemplateDTO dto);

    void deleteTemplate(Long id);

    void setDefaultTemplate(Long id);

    /**
     * 取默认模板的自定义 CSS；不存在默认模板时返回 null（调用方回退到内置样式）
     */
    String getDefaultCss();
}
