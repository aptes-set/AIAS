package com.sentinel.sentinel_x.common;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.ConstraintViolation;
import jakarta.validation.ConstraintViolationException;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.validation.BindException;
import org.springframework.validation.FieldError;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;
import org.springframework.web.servlet.NoHandlerFoundException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/**
 * P2-11 统一错误格式：{@code code / message / data} + {@code trace_id} + {@code details}。
 *
 * <p>trace_id 规则：每次错误生成一个 UUID，放入 MDC（供日志采集按 trace_id 串联），
 * 同一份值进入响应体与日志行。未知异常只返回固定文案，堆栈只进服务端日志。</p>
 */
@RestControllerAdvice
@Slf4j
public class GlobalExceptionHandler {

    private static final String TRACE_ID_KEY = "traceId";
    private static final String GENERIC_ERROR_MESSAGE = "服务器内部错误";

    /**
     * P0-2：不存在的路径（含已删除的旧控制面 /api/ai/orchestrator/**、/api/ai/pentest/**、
     * /api/v1/agent/**）以前会落到 {@link #handleOther(Exception)}，变成 HTTP 200 + code 50000，
     * 前端与监控无法把“接口不存在”和“服务故障”区分开。
     *
     * <p>现在统一：HTTP 404 + {@code code=40400} + {@code details.path}。
     * Spring 6.1+ 对无映射路径抛 {@link NoResourceFoundException}（静态资源处理器兜底），
     * 保留 {@link NoHandlerFoundException} 分支以兼容显式开启 throwExceptionIfNoHandlerFound 的场景。</p>
     */
    @ExceptionHandler({NoResourceFoundException.class, NoHandlerFoundException.class})
    public ResponseEntity<Result<Object>> handleNotFound(Exception e, HttpServletRequest request) {
        String path = requestPath(e, request);
        String traceId = newTraceId();
        MDC.put(TRACE_ID_KEY, traceId);
        try {
            log.warn("接口不存在 trace_id={} method={} path={}",
                    traceId, request == null ? "" : request.getMethod(), path);
        } finally {
            MDC.remove(TRACE_ID_KEY);
        }
        return ResponseEntity.status(HttpStatus.NOT_FOUND)
                .body(Result.error(ErrorCode.API_NOT_FOUND, "接口不存在：" + path, traceId,
                        Map.of("path", path)));
    }

    /**
     * P0-2：路径存在但方法不支持时返回 HTTP 405（同样不再伪装成 200/50000）。
     */
    @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
    public ResponseEntity<Result<Object>> handleMethodNotAllowed(HttpRequestMethodNotSupportedException e,
                                                                 HttpServletRequest request) {
        String path = requestPath(e, request);
        String traceId = newTraceId();
        MDC.put(TRACE_ID_KEY, traceId);
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("path", path);
        details.put("method", request == null ? "" : request.getMethod());
        try {
            log.warn("方法不支持 trace_id={} method={} path={}",
                    traceId, request == null ? "" : request.getMethod(), path);
        } finally {
            MDC.remove(TRACE_ID_KEY);
        }
        ResponseEntity.BodyBuilder builder = ResponseEntity.status(HttpStatus.METHOD_NOT_ALLOWED);
        if (e.getSupportedHttpMethods() != null) {
            builder.allow(e.getSupportedHttpMethods().toArray(new org.springframework.http.HttpMethod[0]));
        }
        return builder.body(Result.error(ErrorCode.METHOD_NOT_ALLOWED,
                "请求方法不支持：" + (request == null ? "" : request.getMethod()), traceId, details));
    }

    /**
     * P5 契约错误：HTTP 状态码 + **字符串**错误码。
     *
     * <p>契约（P5-P6-P12A-CONTRACT §2）要求 {@code HTTP 409 code=POC_REQUIRED}、
     * {@code HTTP 409 code=SCOPE_DENIED}、{@code HTTP 503 code=PDF_UNAVAILABLE}；
     * 这些是传输层语义，不能像 {@link BusinessException} 那样包成 200。
     * 响应体保持既有 {@code code / message / data} 形状（code 为字符串），
     * 便于验收脚本直接匹配，而不是从 message 里猜。</p>
     */
    @ExceptionHandler(ContractException.class)
    public ResponseEntity<Map<String, Object>> handleContract(ContractException e) {
        String traceId = newTraceId();
        MDC.put(TRACE_ID_KEY, traceId);
        try {
            log.warn("契约错误 trace_id={} status={} code={} message={}",
                    traceId, e.getStatus(), e.getCode(), e.getMessage());
        } finally {
            MDC.remove(TRACE_ID_KEY);
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("code", e.getCode());
        body.put("message", e.getMessage());
        body.put("data", null);
        body.put("trace_id", traceId);
        body.put("details", e.getDetails());
        return ResponseEntity.status(e.getStatus()).body(body);
    }

    @ExceptionHandler(BusinessException.class)
    public Result<Object> handleBusiness(BusinessException e) {
        String traceId = newTraceId();
        MDC.put(TRACE_ID_KEY, traceId);
        try {
            log.warn("业务异常 trace_id={} code={} message={}", traceId, e.getCode(), e.getMessage());
        } finally {
            MDC.remove(TRACE_ID_KEY);
        }
        return Result.error(e.getCode(), e.getMessage(), traceId, Map.of());
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    public Result<Object> handleValidation(MethodArgumentNotValidException e) {
        return validationError(e.getBindingResult().getFieldErrors(), "参数校验失败");
    }

    @ExceptionHandler(BindException.class)
    public Result<Object> handleBind(BindException e) {
        return validationError(e.getBindingResult().getFieldErrors(), "参数绑定失败");
    }

    @ExceptionHandler(ConstraintViolationException.class)
    public Result<Object> handleConstraintViolation(ConstraintViolationException e) {
        Map<String, Object> details = new LinkedHashMap<>();
        String first = null;
        if (e.getConstraintViolations() != null) {
            for (ConstraintViolation<?> violation : e.getConstraintViolations()) {
                String field = violation.getPropertyPath() == null
                        ? "param" : lastNode(violation.getPropertyPath().toString());
                String message = violation.getMessage();
                details.putIfAbsent(field, message);
                if (first == null) {
                    first = message;
                }
            }
        }
        return errorOf(ErrorCode.PARAM_ERROR, first == null ? "参数校验失败" : first, details);
    }

    @ExceptionHandler({MissingServletRequestParameterException.class,
            MethodArgumentTypeMismatchException.class,
            HttpMessageNotReadableException.class})
    public Result<Object> handleBadRequest(Exception e) {
        Map<String, Object> details = new LinkedHashMap<>();
        String message;
        if (e instanceof MissingServletRequestParameterException missing) {
            details.put(missing.getParameterName(), "缺少必填参数");
            message = "缺少必填参数：" + missing.getParameterName();
        } else if (e instanceof MethodArgumentTypeMismatchException mismatch) {
            details.put(String.valueOf(mismatch.getName()), "参数类型不正确");
            message = "参数类型不正确：" + mismatch.getName();
        } else {
            details.put("body", "请求体不是合法 JSON");
            message = "请求体不是合法 JSON";
        }
        return errorOf(ErrorCode.PARAM_ERROR, message, details);
    }

    @ExceptionHandler(Exception.class)
    public Result<Object> handleOther(Exception e) {
        String traceId = newTraceId();
        MDC.put(TRACE_ID_KEY, traceId);
        try {
            log.error("系统异常 trace_id={}", traceId, e);
        } finally {
            MDC.remove(TRACE_ID_KEY);
        }
        // 未知异常不回显任何异常细节/堆栈，只给出可关联日志的 trace_id。
        return Result.error(ErrorCode.SYSTEM_ERROR, GENERIC_ERROR_MESSAGE, traceId, Map.of());
    }

    private Result<Object> validationError(java.util.List<FieldError> fieldErrors, String fallback) {
        Map<String, Object> details = new LinkedHashMap<>();
        String first = null;
        if (fieldErrors != null) {
            for (FieldError fieldError : fieldErrors) {
                details.putIfAbsent(fieldError.getField(), fieldError.getDefaultMessage());
                if (first == null) {
                    first = fieldError.getDefaultMessage();
                }
            }
        }
        return errorOf(ErrorCode.PARAM_ERROR, first == null ? fallback : first, details);
    }

    private Result<Object> errorOf(Integer code, String message, Map<String, Object> details) {
        String traceId = newTraceId();
        MDC.put(TRACE_ID_KEY, traceId);
        try {
            log.warn("请求参数异常 trace_id={} code={} message={} details={}",
                    traceId, code, message, details);
        } finally {
            MDC.remove(TRACE_ID_KEY);
        }
        return Result.error(code, message, traceId, details);
    }

    private String lastNode(String path) {
        int dot = path.lastIndexOf('.');
        return dot < 0 ? path : path.substring(dot + 1);
    }

    /** 取请求路径：优先 URI（不含查询串），拿不到时退化为异常自带的路径。 */
    private String requestPath(Exception e, HttpServletRequest request) {
        if (request != null && request.getRequestURI() != null && !request.getRequestURI().isBlank()) {
            return request.getRequestURI();
        }
        if (e instanceof NoHandlerFoundException noHandler) {
            return noHandler.getRequestURL();
        }
        if (e instanceof NoResourceFoundException noResource) {
            return "/" + noResource.getResourcePath();
        }
        return "";
    }

    private String newTraceId() {
        return UUID.randomUUID().toString();
    }
}
