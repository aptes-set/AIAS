package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import java.time.LocalDateTime;

/**
 * 任务迁移事实（V39 {@code task_transition}，append-only）。
 *
 * <p>一次成功迁移一行；只 INSERT，库上 BEFORE UPDATE / BEFORE DELETE 触发器
 * 以 SQLSTATE 45000 拒绝改删。重放顺序 = {@code ORDER BY id ASC}（索引
 * {@code idx_task_transition_task (task_id, id)}）。</p>
 */
@TableName("task_transition")
public class TaskTransition {

    @TableId(value = "id", type = IdType.AUTO)
    private Long id;

    private String taskId;

    private String fromState;

    private String toState;

    private String actor;

    private String reason;

    private LocalDateTime createdAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getTaskId() { return taskId; }
    public void setTaskId(String taskId) { this.taskId = taskId; }

    public String getFromState() { return fromState; }
    public void setFromState(String fromState) { this.fromState = fromState; }

    public String getToState() { return toState; }
    public void setToState(String toState) { this.toState = toState; }

    public String getActor() { return actor; }
    public void setActor(String actor) { this.actor = actor; }

    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }

    public LocalDateTime getCreatedAt() { return createdAt; }
    public void setCreatedAt(LocalDateTime createdAt) { this.createdAt = createdAt; }
}
