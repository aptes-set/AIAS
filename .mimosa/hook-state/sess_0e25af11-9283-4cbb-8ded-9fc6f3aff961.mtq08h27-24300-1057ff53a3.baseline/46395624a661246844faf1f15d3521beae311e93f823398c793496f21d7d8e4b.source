package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

public class VulnerabilityStatusDTO {
    @NotNull(message = "漏洞ID不能为空")
    private Long id;

    @NotBlank(message = "状态不能为空")
    private String status;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }
}