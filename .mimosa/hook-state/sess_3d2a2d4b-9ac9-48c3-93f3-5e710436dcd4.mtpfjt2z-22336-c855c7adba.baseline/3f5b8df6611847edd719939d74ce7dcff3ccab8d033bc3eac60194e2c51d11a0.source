package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

public class AssetDTO {

    private Long id;

    @NotBlank(message = "资产名称不能为空")
    private String assetName;

    @NotBlank(message = "目标地址不能为空")
    private String target;

    @NotBlank(message = "资产类型不能为空")
    private String assetType;

    private Long groupId;

    private String owner;

    @NotNull(message = "状态不能为空")
    private Integer status;

    // getter/setter
    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getAssetName() { return assetName; }
    public void setAssetName(String assetName) { this.assetName = assetName; }

    public String getTarget() { return target; }
    public void setTarget(String target) { this.target = target; }

    public String getAssetType() { return assetType; }
    public void setAssetType(String assetType) { this.assetType = assetType; }

    public Long getGroupId() { return groupId; }
    public void setGroupId(Long groupId) { this.groupId = groupId; }

    public String getOwner() { return owner; }
    public void setOwner(String owner) { this.owner = owner; }

    public Integer getStatus() { return status; }
    public void setStatus(Integer status) { this.status = status; }
}