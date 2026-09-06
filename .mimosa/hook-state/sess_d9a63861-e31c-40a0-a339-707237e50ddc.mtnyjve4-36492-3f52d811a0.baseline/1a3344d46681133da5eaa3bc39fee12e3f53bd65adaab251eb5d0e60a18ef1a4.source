package com.sentinel.sentinel_x.common;

/**
 * 扫描任务状态枚举
 */
public enum TaskStatus {
    WAITING("WAITING", "等待中"),
    RUNNING("RUNNING", "执行中"),
    FINISHED("FINISHED", "已完成"),
    FAILED("FAILED", "失败"),
    STOPPED("STOPPED", "已停止");

    private final String code;
    private final String desc;

    TaskStatus(String code, String desc) {
        this.code = code;
        this.desc = desc;
    }

    public String getCode() {
        return code;
    }

    public String getDesc() {
        return desc;
    }

    /**
     * 根据 code 获取枚举，若不存在返回 null
     */
    public static TaskStatus fromCode(String code) {
        for (TaskStatus status : values()) {
            if (status.code.equalsIgnoreCase(code)) {
                return status;
            }
        }
        return null;
    }
}