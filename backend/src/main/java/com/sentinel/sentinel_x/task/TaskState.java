package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;

import java.util.Locale;

/**
 * AIAS 8.0 task states. The JSON value is always lower-case; DB stores the same value.
 */
public enum TaskState {
    CREATED("created"),
    PLANNING("planning"),
    RUNNING("running"),
    WAITING_USER("waiting_user"),
    WAITING_CAPTCHA("waiting_captcha"),
    WAITING_CREDENTIAL("waiting_credential"),
    WAITING_APPROVAL("waiting_approval"),
    /** 登录靶场/Adapter 登录：等待人工填写登录字段（P2-07）。 */
    WAITING_LOGIN("waiting_login"),
    /** 刷脸/活体等人脸验证场景：后端不支持，只能人工切换浏览器（P2-07）。 */
    BLOCKED_BIOMETRIC("blocked_biometric"),
    FINALIZING("finalizing"),
    DONE("done"),
    STOPPED("stopped"),
    FAILED("failed");

    private final String value;

    TaskState(String value) {
        this.value = value;
    }

    @JsonValue
    public String value() {
        return value;
    }

    public boolean terminal() {
        return this == DONE || this == STOPPED || this == FAILED;
    }

    /**
     * waiting 类状态：可通过 resume 回到 running。
     * blocked_biometric 也归入 waiting 类（人工切换浏览器后 resume）。
     */
    public boolean waiting() {
        return this == WAITING_USER
                || this == WAITING_CAPTCHA
                || this == WAITING_CREDENTIAL
                || this == WAITING_APPROVAL
                || this == WAITING_LOGIN
                || this == BLOCKED_BIOMETRIC;
    }

    @JsonCreator
    public static TaskState from(String raw) {
        if (raw == null) {
            throw new IllegalArgumentException("task state is null");
        }
        String normalized = raw.trim().toLowerCase(Locale.ROOT);
        for (TaskState state : values()) {
            if (state.value.equals(normalized)) {
                return state;
            }
        }
        throw new IllegalArgumentException("unknown task state: " + raw);
    }
}
