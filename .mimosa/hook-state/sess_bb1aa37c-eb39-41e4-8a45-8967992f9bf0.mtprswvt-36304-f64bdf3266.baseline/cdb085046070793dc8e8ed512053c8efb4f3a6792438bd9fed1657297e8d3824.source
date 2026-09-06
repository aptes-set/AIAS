package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.LocalDateTime;

@TableName("vulnerability")
public class Vulnerability {

    @TableId
    private Long id;
    private String vulnName;
    private String level;
    private String status;
    private Long assetId;
    /** 来源扫描任务 ID（引擎结果自动入库时回填，供任务→漏洞/分析历史反查） */
    private Long taskId;
    private String description;
    private String evidence;
    private String fixSuggestion;
    private Long userId;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;

    // getter/setter 手写
    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getVulnName() { return vulnName; }
    public void setVulnName(String vulnName) { this.vulnName = vulnName; }

    public String getLevel() { return level; }
    public void setLevel(String level) { this.level = level; }

    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }

    public Long getAssetId() { return assetId; }
    public void setAssetId(Long assetId) { this.assetId = assetId; }

    public Long getTaskId() { return taskId; }
    public void setTaskId(Long taskId) { this.taskId = taskId; }

    public String getDescription() { return description; }
    public void setDescription(String description) { this.description = description; }

    public String getEvidence() { return evidence; }
    public void setEvidence(String evidence) { this.evidence = evidence; }

    public String getFixSuggestion() { return fixSuggestion; }
    public void setFixSuggestion(String fixSuggestion) { this.fixSuggestion = fixSuggestion; }

    public Long getUserId() { return userId; }
    public void setUserId(Long userId) { this.userId = userId; }

    public LocalDateTime getCreateTime() { return createTime; }
    public void setCreateTime(LocalDateTime createTime) { this.createTime = createTime; }

    public LocalDateTime getUpdateTime() { return updateTime; }
    public void setUpdateTime(LocalDateTime updateTime) { this.updateTime = updateTime; }
}