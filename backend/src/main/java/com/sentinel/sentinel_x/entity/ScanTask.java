package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("scan_task")
public class ScanTask {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String taskName;
    private String target;
    private String scanType;
    private String status;
    private Integer progress;
    private Long userId;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    private String errorMsg;
    private String options;
    private String resultJson;
    private Boolean autoReport;
    private String assetType;
    private String authorizationRef;
    /** P1：所属交战（授权边界）；NULL=历史任务 */
    private Long engagementId;
    private Integer tokenBudget;
    private Integer tokenUsed;
    private Integer maxDurationSeconds;
    private String stopReason;
}