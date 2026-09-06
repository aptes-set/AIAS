package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;
import java.util.Map;

@Data
public class ScanTaskCreateDTO {
    @NotBlank(message = "任务名称不能为空")
    private String taskName;

    @NotBlank(message = "扫描目标不能为空")
    private String target;

    @NotBlank(message = "扫描类型不能为空")
    private String scanType;

    private Map<String, Object> options;
    private Boolean autoReport;  // 是否自动生成报告
}