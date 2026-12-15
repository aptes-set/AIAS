package com.sentinel.sentinel_x.common;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * P5 契约错误：HTTP 状态码 + 契约里约定的**字符串**错误码。
 *
 * <p>为什么单独一个异常：历史 {@link BusinessException} 的 code 是整数，且
 * {@code GlobalExceptionHandler} 把它渲染成 HTTP 200 + {@code code=xxxxx}。
 * P5 契约（P5-P6-P12A-CONTRACT §2）要求的是 HTTP 409 {@code code=POC_REQUIRED}、
 * HTTP 409 {@code code=SCOPE_DENIED}、HTTP 503 {@code code=PDF_UNAVAILABLE}，
 * 语义是传输层的，不能塞进 200 里，否则验收脚本和前端都没法区分。</p>
 */
public class ContractException extends RuntimeException {

    /** 契约错误码（字符串，直接作为响应 body 的 code）。 */
    public static final String POC_REQUIRED = "POC_REQUIRED";
    public static final String SCOPE_DENIED = "SCOPE_DENIED";
    public static final String PDF_UNAVAILABLE = "PDF_UNAVAILABLE";
    public static final String TASK_NOT_FOUND = "TASK_NOT_FOUND";
    public static final String UNAUTHORIZED = "UNAUTHORIZED";
    public static final String PARAM_ERROR = "PARAM_ERROR";
    public static final String VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED";

    private final int status;
    private final String code;
    private final Map<String, Object> details;

    public ContractException(int status, String code, String message) {
        this(status, code, message, Map.of());
    }

    public ContractException(int status, String code, String message, Map<String, Object> details) {
        super(message);
        this.status = status;
        this.code = code;
        this.details = details == null ? Map.of() : new LinkedHashMap<>(details);
    }

    public static ContractException notFound(String taskId) {
        return new ContractException(404, TASK_NOT_FOUND, "任务不存在", Map.of("task_id", taskId));
    }

    public static ContractException unauthorized() {
        return new ContractException(401, UNAUTHORIZED, "未登录或 token 无效");
    }

    public static ContractException verificationRequired(String taskId, String why) {
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("task_id", taskId);
        details.put("reason", why == null ? "" : why);
        return new ContractException(409, VERIFICATION_REQUIRED,
                "高风险 confirmed finding 缺少有效独立验证：" + (why == null ? "" : why), details);
    }

    public static ContractException pocRequired(String taskId, String pocId, String why) {
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("task_id", taskId);
        details.put("poc_id", pocId == null ? "" : pocId);
        details.put("reason", why);
        return new ContractException(409, POC_REQUIRED,
                "confirmed finding 必须关联 verified=1 的 PoC：" + why, details);
    }

    public static ContractException scopeDenied(String taskId, String host) {
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("task_id", taskId);
        details.put("host", host == null ? "" : host);
        return new ContractException(409, SCOPE_DENIED,
                "replay 目标不在 task_scope 允许列表内：" + host, details);
    }

    public static ContractException pdfUnavailable(String reason) {
        return new ContractException(503, PDF_UNAVAILABLE,
                "PDF 渲染服务不可用：" + reason);
    }

    public int getStatus() {
        return status;
    }

    public String getCode() {
        return code;
    }

    public Map<String, Object> getDetails() {
        return details;
    }
}
