package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * AIAS 8.0 task row. UUID is the only task id exposed to clients.
 */
@Data
@TableName("task")
public class TaskRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private Long userId;
    /**
     * 任务所属交战（授权边界）。NULL = 无交战的公共任务。
     *
     * <p>检索侧租户名由本列派生：{@code tenant = engagement:<id>}，无交战则 {@code public}。
     * 见 {@code com.sentinel.sentinel_x.tenant.TenantContext#tenantOf}。</p>
     */
    private Long engagementId;
    private String targetUrl;
    private String mode;
    private String state;
    private Integer stopRequested;
    private String finalizeReason;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
    private LocalDateTime heartbeatAt;
    private String workerId;
    private LocalDateTime startedAt;
    private LocalDateTime finishedAt;
    private Integer version;
}
