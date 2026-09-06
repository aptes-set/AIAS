package com.sentinel.sentinel_x.dto;

import lombok.Data;
import jakarta.validation.constraints.NotNull;
import java.util.List;

@Data
public class VulnImportDTO {
    @NotNull(message = "任务ID不能为空")
    private Long taskId;

    @NotNull(message = "漏洞列表不能为空")
    private List<VulnItem> vulns;

    @Data
    public static class VulnItem {
        private String vulnName;
        private String level;
        private String status;
        private Long assetId;
        private String description;
        private String evidence;
        private String fixSuggestion;
    }
}