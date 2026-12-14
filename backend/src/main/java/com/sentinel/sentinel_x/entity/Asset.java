package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.LocalDateTime;

@TableName("asset")
public class Asset {

    @TableId
    private Long id;
    private String assetName;
    private String target;
    private String assetType;
    private Long groupId;
    private String owner;
    private Long userId;
    private Integer status;
    /**
     * 归属公司（V38 新增列，对 ARTEX {@code assets.company_id}）。null = 未归属。
     */
    private Long companyId;
    /**
     * 归属来源：{@code explicit}（人工指定）/ {@code scope}（由 company_scope 规则推导）。
     *
     * <p>重算归属时 {@code explicit} 一律跳过——人工核过的归属不能被下一次重算抹掉。</p>
     */
    private String companySource;
    @TableLogic
    private Integer deleted;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;

    // getter/setter 手写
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

    public Long getUserId() { return userId; }
    public void setUserId(Long userId) { this.userId = userId; }

    public Integer getStatus() { return status; }
    public void setStatus(Integer status) { this.status = status; }

    public Long getCompanyId() { return companyId; }
    public void setCompanyId(Long companyId) { this.companyId = companyId; }

    public String getCompanySource() { return companySource; }
    public void setCompanySource(String companySource) { this.companySource = companySource; }

    public Integer getDeleted() { return deleted; }
    public void setDeleted(Integer deleted) { this.deleted = deleted; }

    public LocalDateTime getCreateTime() { return createTime; }
    public void setCreateTime(LocalDateTime createTime) { this.createTime = createTime; }

    public LocalDateTime getUpdateTime() { return updateTime; }
    public void setUpdateTime(LocalDateTime updateTime) { this.updateTime = updateTime; }
}