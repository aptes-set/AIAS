package com.sentinel.sentinel_x.dto;

import lombok.Data;
import jakarta.validation.constraints.NotNull;
import java.util.List;

@Data
public class AssetImportDTO {
    @NotNull(message = "任务ID不能为空")
    private Long taskId;

    @NotNull(message = "资产列表不能为空")
    private List<AssetItem> assets;

    @Data
    public static class AssetItem {
        private String assetName;
        private String target;
        private String assetType;
    }
}