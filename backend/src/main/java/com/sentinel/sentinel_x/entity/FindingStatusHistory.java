package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import java.time.LocalDateTime;

/**
 * finding 状态变更事实（V39 {@code finding_status_history}，append-only）。
 *
 * <p>语义对齐 sqlite 侧 {@code app/db/state_machine.py::transition_finding}：
 * 每次真正改变状态写一行，from_status / to_status 取九档白名单值
 * （见 {@code TaskStateMachineService.FINDING_STATUSES}）。同状态重复提交不写历史。</p>
 */
@TableName("finding_status_history")
public class FindingStatusHistory {

    @TableId(value = "id", type = IdType.AUTO)
    private Long id;

    private Long findingId;

    private String fromStatus;

    private String toStatus;

    private String actor;

    private LocalDateTime createdAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public Long getFindingId() { return findingId; }
    public void setFindingId(Long findingId) { this.findingId = findingId; }

    public String getFromStatus() { return fromStatus; }
    public void setFromStatus(String fromStatus) { this.fromStatus = fromStatus; }

    public String getToStatus() { return toStatus; }
    public void setToStatus(String toStatus) { this.toStatus = toStatus; }

    public String getActor() { return actor; }
    public void setActor(String actor) { this.actor = actor; }

    public LocalDateTime getCreatedAt() { return createdAt; }
    public void setCreatedAt(LocalDateTime createdAt) { this.createdAt = createdAt; }
}
