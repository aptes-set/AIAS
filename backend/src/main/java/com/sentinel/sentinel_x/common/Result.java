package com.sentinel.sentinel_x.common;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.Map;

/**
 * 统一响应体。P2-11 契约：
 * <ul>
 *     <li>保留旧字段 {@code code / message / data}，老前端不需要改动。</li>
 *     <li>错误响应追加 {@code trace_id}（UUID，同一份值写入日志/MDC）与 {@code details}
 *         （字段级明细，参数校验失败时为 {@code 字段名 -> 错误信息}）。</li>
 *     <li>成功响应不输出 trace_id/details，避免把成功包撑大。</li>
 * </ul>
 */
public class Result<T> {

    private Integer code;
    private String message;
    private T data;
    private final String traceId;
    private final Map<String, Object> details;

    public Result(Integer code, String message, T data) {
        this(code, message, data, null, null);
    }

    public Result(Integer code, String message, T data, String traceId, Map<String, Object> details) {
        this.code = code;
        this.message = message;
        this.data = data;
        this.traceId = traceId;
        this.details = details;
    }

    public static <T> Result<T> success(T data) {
        return new Result<>(200, "success", data);
    }

    public static <T> Result<T> error(Integer code, String message) {
        return new Result<>(code, message, null);
    }

    public static <T> Result<T> error(Integer code, String message, String traceId) {
        return new Result<>(code, message, null, traceId, Map.of());
    }

    public static <T> Result<T> error(Integer code, String message, String traceId,
                                      Map<String, Object> details) {
        return new Result<>(code, message, null, traceId, details == null ? Map.of() : details);
    }

    public Integer getCode() {
        return code;
    }

    public String getMessage() {
        return message;
    }

    public T getData() {
        return data;
    }

    @JsonProperty("trace_id")
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public String getTraceId() {
        return traceId;
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public Map<String, Object> getDetails() {
        return details;
    }
}
