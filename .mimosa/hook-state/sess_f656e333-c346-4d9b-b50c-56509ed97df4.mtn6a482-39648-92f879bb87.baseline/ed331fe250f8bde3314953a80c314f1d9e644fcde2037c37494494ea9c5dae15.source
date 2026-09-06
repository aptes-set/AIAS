package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;

public class ReportTemplateDTO {
    private Long id; // 修改时必填，新增时为空
    @NotBlank(message = "模板名称不能为空")
    private String templateName;
    @NotBlank(message = "CSS 样式不能为空")
    private String cssStyle;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getTemplateName() { return templateName; }
    public void setTemplateName(String templateName) { this.templateName = templateName; }

    public String getCssStyle() { return cssStyle; }
    public void setCssStyle(String cssStyle) { this.cssStyle = cssStyle; }
}
