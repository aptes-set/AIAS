package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.time.LocalDateTime;

/**
 * 任务级消息视图（camelCase）：对话框、内部 AI runtime 与 message 事件共用同一形状。
 */
@Data
public class TaskMessageView {
    private Long id;
    private String taskId;
    private String sender;
    private String content;
    private String kind;
    private String toolName;
    private String toolCallId;
    private String agentId;
    /** Jackson 解析后的 JSON 对象/数组/标量；无 payload 时为 null。 */
    private Object payload;
    private LocalDateTime createdAt;
}
