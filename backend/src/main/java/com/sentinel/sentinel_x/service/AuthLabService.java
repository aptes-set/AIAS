package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskState;
import com.sentinel.sentinel_x.task.TaskStateMachine;
import com.sentinel.sentinel_x.task.TaskTreeService;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * AUTH 域服务（P2-07）。
 *
 * 两部分职责：
 * 1. Auth Lab 靶场：真实校验邮箱/密码/邮箱验证码/图形验证码/安全问题/邀请码，
 *    支持两步骤登录；纯内存 + Redis 验证码，不写数据库、不写任务；
 * 2. 任务绑定登录编排：把 Adapter 登录的 challenge/submit 结果落到任务状态机、
 *    事件与 session 证据上（waiting_login / blocked_biometric / auth_completed /
 *    login_failed / browser_required）。
 *
 * 凭据约束：密码只在内存里比较，绝不写事件、证据、日志，也不回显给客户端。
 */
@Slf4j
@Service
public class AuthLabService {

    /** Auth Lab 唯一测试账号。 */
    public static final String LAB_EMAIL = "lab@aias.local";
    /** Auth Lab 唯一测试口令。 */
    public static final String LAB_PASSWORD = "Lab@12345";
    /** Auth Lab 邀请码。 */
    public static final String LAB_INVITE = "LAB-INVITE";
    /** 允许的安全问题集合（与 ai-platform 的 lab-login adapter options 对齐）。 */
    public static final List<String> ALLOWED_QUESTIONS =
            List.of("母亲的名字", "第一所学校", "最喜欢的城市");

    /** 敏感字段 key 规则：命中即不落事件/证据，也不回显。 */
    private static final Pattern SENSITIVE_KEY = Pattern.compile(
            "(?i).*(pass(word|wd)?|pwd|secret|token|credential|otp|sms_?code|email_?code|captcha).*");
    /** 值脱敏占位符。 */
    private static final String MASK = "***";
    /**
     * 响应脱敏用的 key 规则：只抹真正的凭据字段。
     *
     * 与 {@link #SENSITIVE_KEY} 的区别：响应里必须保留 `session_token`（前端后续步骤要用）
     * 和 `captcha` 对象（含 id/image，用户要看着图输入）。这两个是服务端/靶场下发的句柄，
     * 不是用户凭据；把它们也抹成 *** 会让登录面板直接不可用。
     */
    private static final Pattern RESPONSE_SENSITIVE_KEY = Pattern.compile(
            "(?i).*(pass(word|wd)?|pwd|secret|credential|otp|sms_?code|email_?code|captcha_?code).*");
    /** “消息类”字段：允许截断到 200 字符；其余字符串保持原长度。 */
    private static final Pattern MESSAGE_KEY = Pattern.compile(
            "(?i).*(message|detail|error|reason|summary|hint|notice).*");
    private static final int MESSAGE_LIMIT = 200;

    private final AuthLabMailbox mailbox;
    private final AuthLabSessionStore sessionStore;
    private final CaptchaService captchaService;
    private final TaskRuntimeService taskRuntimeService;
    private final TaskTreeService taskTreeService;
    private final boolean debug;

    public AuthLabService(AuthLabMailbox mailbox,
                          AuthLabSessionStore sessionStore,
                          CaptchaService captchaService,
                          TaskRuntimeService taskRuntimeService,
                          TaskTreeService taskTreeService,
                          @Value("${auth.lab.debug:${AUTH_LAB_DEBUG:false}}") boolean debug) {
        this.mailbox = mailbox;
        this.sessionStore = sessionStore;
        this.captchaService = captchaService;
        this.taskRuntimeService = taskRuntimeService;
        this.taskTreeService = taskTreeService;
        this.debug = debug;
    }

    // ==================================================================
    // 一、Auth Lab 靶场
    // ==================================================================

    /** 发邮箱验证码；冷却期内重复申请返回限流结果（控制器映射为 429）。 */
    public SendCodeOutcome sendCode(String email) {
        String normalized = normalizeEmail(email);
        if (normalized == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "email 必填");
        }
        AuthLabMailbox.SendResult sent = mailbox.send(normalized);
        Map<String, Object> body = new LinkedHashMap<>();
        if (sent.rateLimited()) {
            body.put("ok", false);
            body.put("message", "验证码发送过于频繁，请稍后再试");
            body.put("cooldown_seconds", sent.cooldownSeconds());
            return new SendCodeOutcome(true, body);
        }
        body.put("ok", true);
        body.put("cooldown_seconds", sent.cooldownSeconds());
        if (debug) {
            // 仅靶场调试开关打开时返回，便于自动化验收；生产链路不返回
            body.put("debug_code", sent.code());
        }
        return new SendCodeOutcome(false, body);
    }

    /**
     * Log in。step=credentials 校验邮箱/密码并给出下一步；
     * step=verify 校验邮箱码/图形码/安全问题/邀请码并签发 token；
     * 无 step 走兼容路径：带了邮箱码即全字段校验，否则只校验账号密码。
     *
     * @param captchaCookieId 页面通过 &lt;img src="/auth-lab/captcha"&gt; 拿到的验证码 id（Cookie 兜底）
     */
    public Map<String, Object> login(Map<String, Object> body, String captchaCookieId) {
        Map<String, Object> safeBody = body == null ? Map.of() : body;
        String step = text(safeBody.get("step"));
        String session = text(safeBody.get("auth_session"));
        if (step == null) {
            // 旧单步调用：没有邮箱码就是只校验账号密码，带了邮箱码就全字段校验（含密码）
            if (text(safeBody.get("email_code")) == null) {
                return credentialsStep(safeBody);
            }
            return verifyStep(safeBody, captchaCookieId, session, true);
        }
        return switch (step.toLowerCase(Locale.ROOT)) {
            case "credentials" -> credentialsStep(safeBody);
            case "verify" -> verifyStep(safeBody, captchaCookieId, session, false);
            default -> failure("未知的登录步骤: " + step);
        };
    }

    /** 第一步：邮箱 + 密码。 */
    private Map<String, Object> credentialsStep(Map<String, Object> body) {
        String email = normalizeEmail(body.get("email"));
        String password = text(body.get("password"));
        if (email == null || password == null) {
            return failure("邮箱和密码必填");
        }
        if (!LAB_EMAIL.equals(email) || !LAB_PASSWORD.equals(password)) {
            return failure("邮箱或密码错误");
        }
        String session = sessionStore.createPending(email);
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("ok", true);
        result.put("next", "verify");
        result.put("auth_session", session);
        return result;
    }

    /** 第二步：邮箱验证码 + 图形验证码 + 安全问题 + 邀请码。 */
    private Map<String, Object> verifyStep(Map<String, Object> body, String captchaCookieId,
                                           String session, boolean requireCredentials) {
        String email = normalizeEmail(body.get("email"));
        if (email == null && session != null) {
            email = sessionStore.pendingEmail(session);
        }
        if (email == null) {
            return failure("邮箱必填");
        }
        if (requireCredentials) {
            // 单步全字段调用：密码也必须校验
            if (!LAB_EMAIL.equals(email) || !LAB_PASSWORD.equals(text(body.get("password")))) {
                return failure("邮箱或密码错误");
            }
        }

        // 先校验图形验证码：它是一次性的，失败后客户端需要刷新图片
        String captchaId = firstNonBlank(text(body.get("captchaId")),
                text(body.get("captcha_id")), captchaCookieId);
        String captchaCode = firstNonBlank(text(body.get("captchaCode")),
                text(body.get("captcha_code")));
        if (captchaId == null || captchaCode == null) {
            return failure("图形验证码必填");
        }
        try {
            captchaService.verifyCaptcha(captchaId, captchaCode);
        } catch (BusinessException e) {
            return failure("图形验证码错误或已失效，请刷新后重试");
        }

        // 邮箱码未命中时不消费，允许用户在有效期内重试
        if (!mailbox.verify(email, text(body.get("email_code")))) {
            return failure("邮箱验证码错误或已过期");
        }

        String question = text(body.get("question"));
        if (question == null || !ALLOWED_QUESTIONS.contains(question)) {
            return failure("安全问题的答案不正确");
        }

        if (!LAB_INVITE.equals(text(body.get("invite")))) {
            return failure("邀请码错误");
        }

        String token = sessionStore.completePending(session, email);
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("ok", true);
        result.put("token", token);
        result.put("email", email);
        log.info("auth-lab login ok email={} nickname={}", email, text(body.get("nickname")));
        return result;
    }

    /** Auth Lab 登录页（真实 HTML，供浏览器模式与自动化验收使用）。 */
    public String loginPage() {
        return LOGIN_PAGE;
    }

    /** 发码结果包装：rateLimited=true 时控制器返回 429。 */
    public record SendCodeOutcome(boolean rateLimited, Map<String, Object> body) {
    }

    // ==================================================================
    // 二、任务绑定登录编排
    // ==================================================================

    /**
     * challenge 成功后：任务进入 waiting_login，并写 state_changed（状态机内）
     * 与 waiting_login 语义事件（含 login_url）。返回最终状态。
     */
    public String onChallenge(String taskId, String adapterId, String loginUrl) {
        String state = currentState(taskId);
        sessionStore.rememberLoginUrl(taskId, adapterId, loginUrl);
        String next = state;
        if (!TaskState.WAITING_LOGIN.value().equals(state)) {
            next = transition(taskId, state, TaskState.WAITING_LOGIN, "auth",
                    "auth adapter: " + adapterId,
                    Map.of("adapter_id", adapterId, "login_url", nullToEmpty(loginUrl)));
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("login_url", nullToEmpty(loginUrl));
        payload.put("state", next);
        taskRuntimeService.appendExternalEvent(taskId, "waiting_login", payload);
        return next;
    }

    /**
     * submit 结果落库。返回最终任务状态。
     *
     * 判定优先级：blocked_biometric &gt; needs_browser &gt; ok（有/无 next_step）&gt; 失败。
     */
    public String onSubmitResult(String taskId, String adapterId, String step,
                                 Map<String, Object> values, Map<String, Object> data) {
        Map<String, Object> safeTrace = safeValues(values);
        String state = currentState(taskId);
        boolean ok = bool(data.get("ok")) || bool(data.get("success"));
        String nextStep = text(data.get("next_step"));
        String loginUrl = firstNonBlank(text(data.get("login_url")), sessionStore.lastLoginUrl(taskId));
        String message = maskMessage(text(data.get("message")), values);

        if (bool(data.get("blocked_biometric"))) {
            return blockedBiometric(taskId, state, adapterId, message);
        }
        if (bool(data.get("needs_browser"))) {
            return needsBrowser(taskId, state, adapterId, loginUrl, message);
        }
        if (ok && nextStep == null) {
            return completed(taskId, state, adapterId, step, safeTrace);
        }
        if (ok) {
            // 还有下一步：保持 waiting，只记录进度
            String next = ensureWaiting(taskId, state, adapterId, loginUrl);
            Map<String, Object> payload = new LinkedHashMap<>();
            payload.put("adapter_id", adapterId);
            payload.put("step", step);
            payload.put("next_step", nextStep);
            taskRuntimeService.appendExternalEvent(taskId, "auth_step", payload);
            return next;
        }
        // 失败：保持 waiting，事件可重试，message 已脱敏
        String next = captchaFailure(data)
                ? transition(taskId, state, TaskState.WAITING_CAPTCHA, "auth",
                        "captcha required", Map.of("adapter_id", adapterId))
                : ensureWaiting(taskId, state, adapterId, loginUrl);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("step", step);
        payload.put("retryable", true);
        payload.put("message", message == null ? "登录未通过" : message);
        payload.put("state", next);
        taskRuntimeService.appendExternalEvent(taskId, "login_failed", payload);
        log.info("auth submit failed taskId={} adapter={} step={} state={}",
                taskId, adapterId, step, next);
        return next;
    }

    /** 登录完成：写 session 证据 + auth_completed/local_login 事件 + waiting_*→running。 */
    private String completed(String taskId, String state, String adapterId, String step,
                             Map<String, Object> safeTrace) {
        Map<String, Object> evidencePayload = new LinkedHashMap<>();
        evidencePayload.put("adapter_id", adapterId);
        evidencePayload.put("step", step);
        evidencePayload.putAll(safeTrace);
        taskTreeService.addEvidence(taskId, "session", "auth:" + adapterId,
                "auth completed: " + adapterId, evidencePayload);

        taskRuntimeService.appendExternalEvent(taskId, "auth_completed", evidencePayload);
        Map<String, Object> local = new LinkedHashMap<>();
        local.put("adapter_id", adapterId);
        local.put("source", "auth:" + adapterId);
        local.put("step", step);
        taskRuntimeService.appendExternalEvent(taskId, "local_login", local);

        String next = transition(taskId, state, TaskState.RUNNING, "auth",
                "auth completed: " + adapterId, Map.of("adapter_id", adapterId));
        log.info("auth completed taskId={} adapter={} state={}", taskId, adapterId, next);
        return next;
    }

    /** 刷脸/活体：转 blocked_biometric，等人工切换浏览器。 */
    private String blockedBiometric(String taskId, String state, String adapterId, String message) {
        String next = transition(taskId, state, TaskState.BLOCKED_BIOMETRIC, "auth",
                "biometric verification required",
                Map.of("adapter_id", adapterId));
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("reason", "biometric");
        payload.put("message", message == null ? "需要人脸/活体验证，请切换到浏览器窗口人工完成" : message);
        taskRuntimeService.appendExternalEvent(taskId, "blocked_biometric", payload);
        return next;
    }

    /** 站点无法用 Adapter 完成：回 waiting_login 并提示浏览器交接。 */
    private String needsBrowser(String taskId, String state, String adapterId,
                                String loginUrl, String message) {
        String next = ensureWaiting(taskId, state, adapterId, loginUrl);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("login_url", nullToEmpty(loginUrl));
        payload.put("mode", "browser");
        payload.put("message", message == null ? "该站点需要浏览器人工完成登录" : message);
        taskRuntimeService.appendExternalEvent(taskId, "browser_required", payload);
        return next;
    }

    /** 保证任务处于 waiting_login（非 waiting 时可进入则转换）。 */
    private String ensureWaiting(String taskId, String state, String adapterId, String loginUrl) {        if (state != null && TaskState.from(state).waiting()) {
            return state;
        }
        return transition(taskId, state, TaskState.WAITING_LOGIN, "auth",
                "auth adapter: " + adapterId,
                Map.of("adapter_id", adapterId, "login_url", nullToEmpty(loginUrl)));
    }

    private String transition(String taskId, String state, TaskState target,
                              String actor, String reason, Map<String, Object> metadata) {
        if (state == null) {
            return target.value();
        }
        TaskState from = TaskState.from(state);
        if (from == target || !TaskStateMachine.canTransition(from, target)) {
            return from.value();
        }
        return taskRuntimeService
                .transitionExternal(taskId, target.value(), actor, reason, metadata)
                .getState();
    }

    private String currentState(String taskId) {
        return taskRuntimeService.getExternal(taskId).getState();
    }

    /**
     * 失败是否由图形验证码引起（用于把 waiting_login 细化成 waiting_captcha）。
     * 只看“图形验证码/captcha”，避免把邮箱验证码误判成图形验证码。
     */
    private boolean captchaFailure(Map<String, Object> data) {
        String probe = firstNonBlank(text(data.get("field")), text(data.get("next_step")),
                text(data.get("error")), text(data.get("message")));
        String body = String.valueOf(data.get("body") == null ? "" : data.get("body"));
        String combined = (probe == null ? "" : probe.toLowerCase(Locale.ROOT)) + " "
                + body.toLowerCase(Locale.ROOT);
        return combined.contains("captcha") || combined.contains("图形验证码");
    }

    // ==================================================================
    // 三、脱敏工具
    // ==================================================================

    /** 深度脱敏：敏感 key 的值统一替换为 ***，用于对外响应。 */
    public static Map<String, Object> redact(Object raw) {
        Object masked = maskByPattern(raw, Map.of(), SENSITIVE_KEY);
        Map<String, Object> result = new LinkedHashMap<>();
        if (masked instanceof Map<?, ?> map) {
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
        }
        return result;
    }

    /** 只保留非敏感字段（用于事件/证据 payload），敏感 key 直接丢弃。 */
    public static Map<String, Object> safeValues(Map<String, Object> values) {
        Map<String, Object> result = new LinkedHashMap<>();
        if (values == null) {
            return result;
        }
        for (Map.Entry<String, Object> entry : values.entrySet()) {
            String key = entry.getKey();
            if (key == null || SENSITIVE_KEY.matcher(key).matches()) {
                continue;
            }
            Object value = entry.getValue();
            if (value instanceof Map<?, ?> nested) {
                result.put(key, safeValues(toMap(nested)));
            } else if (value instanceof String text) {
                if (!text.isBlank()) {
                    result.put(key, text.length() > 120 ? text.substring(0, 120) + "…" : text);
                }
            } else if (value != null) {
                result.put(key, value);
            }
        }
        return result;
    }

    /**
     * 响应深度脱敏：先按 key 脱敏，再把字符串里出现的敏感明文（如密码）替换为 ***。
     * 用于把 AI 侧返回体转成对前端的安全响应。
     */
    public static Object maskSecrets(Object raw, Map<String, Object> values) {
        return maskByPattern(raw, values, RESPONSE_SENSITIVE_KEY);
    }

    /** 按给定 key 规则做深度脱敏 + 明文回抹。 */
    private static Object maskByPattern(Object raw, Map<String, Object> values, Pattern pattern) {
        if (raw instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                String key = String.valueOf(entry.getKey());
                if (pattern.matcher(key).matches()) {
                    result.put(key, MASK);
                } else if (entry.getValue() instanceof String text) {
                    // 只有“消息类”字段做长度截断；图片/cooike/载荷等长字符串必须原样返回，
                    // 否则 base64 验证码图片会被截成 200 字符直接显示不出来。
                    result.put(key, MESSAGE_KEY.matcher(key).matches()
                            ? maskMessage(text, values) : replaceSecrets(text, values));
                } else {
                    result.put(key, maskByPattern(entry.getValue(), values, pattern));
                }
            }
            return result;
        }
        if (raw instanceof List<?> list) {
            List<Object> result = new ArrayList<>();
            for (Object item : list) {
                result.add(maskByPattern(item, values, pattern));
            }
            return result;
        }
        if (raw instanceof String text) {
            return replaceSecrets(text, values);
        }
        return raw;
    }

    /** 只抹明文，不改长度。 */
    private static String replaceSecrets(String text, Map<String, Object> values) {
        if (text == null) {
            return null;
        }
        String masked = text;
        if (values != null) {
            for (Map.Entry<String, Object> entry : values.entrySet()) {
                if (!SENSITIVE_KEY.matcher(String.valueOf(entry.getKey())).matches()) {
                    continue;
                }
                if (entry.getValue() instanceof String secret && !secret.isBlank()) {
                    masked = masked.replace(secret, MASK);
                }
            }
        }
        return masked;
    }

    /** 消息脱敏：抹掉提交值里出现的敏感明文，并截断长度。 */
    public static String maskMessage(String message, Map<String, Object> values) {
        if (message == null) {
            return null;
        }
        String masked = message;
        if (values != null) {
            for (Map.Entry<String, Object> entry : values.entrySet()) {
                if (!SENSITIVE_KEY.matcher(String.valueOf(entry.getKey())).matches()) {
                    continue;
                }
                if (entry.getValue() instanceof String secret && !secret.isBlank()) {
                    masked = masked.replace(secret, MASK);
                }
            }
        }
        return masked.length() > MESSAGE_LIMIT ? masked.substring(0, MESSAGE_LIMIT) + "…" : masked;
    }

    private static Map<String, Object> toMap(Map<?, ?> raw) {
        Map<String, Object> result = new LinkedHashMap<>();
        raw.forEach((key, value) -> result.put(String.valueOf(key), value));
        return result;
    }

    private static Map<String, Object> failure(String message) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("ok", false);
        result.put("message", message);
        return result;
    }

    private static String normalizeEmail(Object value) {
        String text = text(value);
        return text == null ? null : text.toLowerCase(Locale.ROOT);
    }

    private static String text(Object value) {
        if (value == null) {
            return null;
        }
        String text = String.valueOf(value).trim();
        return text.isEmpty() ? null : text;
    }

    private static String firstNonBlank(String... values) {
        for (String value : values) {
            if (value != null && !value.isBlank()) {
                return value;
            }
        }
        return null;
    }

    private static boolean bool(Object value) {
        return Boolean.TRUE.equals(value) || "true".equalsIgnoreCase(String.valueOf(value));
    }

    private static String nullToEmpty(String value) {
        return value == null ? "" : value;
    }

    // ==================================================================
    // 四、Auth Lab 页面
    // ==================================================================

    private static final String LOGIN_PAGE = """
            <!doctype html>
            <html lang="zh-CN">
            <head>
              <meta charset="utf-8">
              <meta name="viewport" content="width=device-width, initial-scale=1">
              <title>AIAS Auth Lab 登录</title>
              <style>
                :root { color-scheme: light; }
                * { box-sizing: border-box; }
                body { margin: 0; min-height: 100vh; display: grid; place-items: center;
                       background: #f5f5f7; color: #1d1d1f;
                       font: 15px/1.5 -apple-system, "Segoe UI", "PingFang SC", sans-serif; }
                .lab { width: 380px; padding: 28px; background: #fff; border-radius: 14px;
                       box-shadow: 0 12px 40px rgba(0, 0, 0, .08); }
                h1 { margin: 0 0 4px; font-size: 20px; letter-spacing: -.01em; }
                .sub { margin: 0 0 20px; color: #6e6e73; font-size: 12px; }
                label { display: block; margin-bottom: 14px; font-size: 12px; color: #6e6e73; }
                label span.en { color: #a1a1a6; }
                input, select { width: 100%; margin-top: 5px; padding: 9px 11px; font: inherit;
                                border: 1px solid #d2d2d7; border-radius: 8px; background: #fff; }
                input:focus, select:focus { outline: 2px solid #0071e3; outline-offset: -1px; }
                .row { display: flex; gap: 8px; margin-top: 5px; align-items: center; }
                .row input { margin-top: 0; }
                .row img { width: 96px; height: 36px; border: 1px solid #d2d2d7;
                           border-radius: 6px; background: #fafafa; }
                button { padding: 9px 14px; font: inherit; border: 1px solid #d2d2d7; border-radius: 8px;
                         background: #fff; color: #1d1d1f; cursor: pointer; white-space: nowrap; }
                button:hover { background: #f5f5f7; }
                button.primary { width: 100%; margin-top: 6px; border-color: #0071e3;
                                 background: #0071e3; color: #fff; }
                button.primary:hover { background: #0063c8; }
                button:disabled { opacity: .45; cursor: default; }
                .hint { color: #6e6e73; font-size: 12px; margin: 12px 0 0; }
                .out { margin-top: 14px; padding: 10px; min-height: 20px; font-size: 12px;
                       white-space: pre-wrap; word-break: break-all; border-radius: 8px;
                       background: #f5f5f7; color: #1d1d1f; }
                .out.ok { background: #e8f7ee; color: #0a6c33; }
                .out.err { background: #fdecec; color: #a1181f; }
              </style>
            </head>
            <body>
            <main class="lab">
              <h1>AIAS Auth Lab</h1>
              <p class="sub">P2-07 两步骤登录靶场 · 真实校验，不写数据库</p>
              <form id="lab-form" autocomplete="off">
                <section id="step-credentials">
                  <label>邮箱 <span class="en">Email</span>
                    <input id="email" type="email" value="lab@aias.local" autocomplete="email" required>
                  </label>
                  <label>密码 <span class="en">Password</span>
                    <input id="password" type="password" autocomplete="current-password" required>
                  </label>
                  <button class="primary" id="btn-credentials" type="button">下一步</button>
                  <p class="hint">靶场凭据：lab@aias.local / Lab@12345</p>
                </section>
                <section id="step-verify" hidden>
                  <label>邮箱验证码 <span class="en">Email code</span>
                    <span class="row">
                      <input id="email_code" inputmode="numeric" maxlength="6" placeholder="6 位数字">
                      <button id="btn-send" type="button">发送验证码</button>
                    </span>
                  </label>
                  <label>图形验证码 <span class="en">Image captcha</span>
                    <span class="row">
                      <input id="captchaCode" placeholder="图片验证码">
                      <img id="captcha-img" src="/auth-lab/captcha?ts=0" alt="captcha">
                      <button id="btn-refresh" type="button">刷新</button>
                    </span>
                  </label>
                  <label>安全问题 <span class="en">Security question</span>
                    <select id="question">
                      <option>母亲的名字</option>
                      <option>第一所学校</option>
                      <option>最喜欢的城市</option>
                    </select>
                  </label>
                  <label>邀请码 <span class="en">Invite</span>
                    <input id="invite" value="LAB-INVITE">
                  </label>
                  <label>昵称（可选）<span class="en">Nickname</span>
                    <input id="nickname">
                  </label>
                  <button class="primary" id="btn-verify" type="button">登录</button>
                </section>
              </form>
              <div class="out" id="out"></div>
            </main>
            <script>
              const state = { session: '', cooldown: 0, timer: null };
              const out = document.getElementById('out');
              const email = document.getElementById('email');
              const password = document.getElementById('password');

              function show(text, kind) {
                out.textContent = text;
                out.className = 'out' + (kind ? ' ' + kind : '');
              }
              function post(path, body) {
                return fetch(path, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify(body)
                }).then(async (res) => {
                  const data = await res.json().catch(() => ({}));
                  return { status: res.status, data };
                });
              }
              function refreshCaptcha() {
                document.getElementById('captcha-img').src = '/auth-lab/captcha?ts=' + Date.now();
              }
              document.getElementById('btn-refresh').onclick = refreshCaptcha;

              document.getElementById('btn-credentials').onclick = async () => {
                const { status, data } = await post('/auth-lab/login',
                  { step: 'credentials', email: email.value, password: password.value });
                if (status === 200 && data.ok) {
                  state.session = data.auth_session || '';
                  document.getElementById('step-credentials').hidden = true;
                  document.getElementById('step-verify').hidden = false;
                  refreshCaptcha();
                  show('第一步通过，请继续完成验证码/安全问题/邀请码', 'ok');
                } else {
                  show(data.message || '邮箱或密码错误', 'err');
                }
              };

              document.getElementById('btn-send').onclick = async () => {
                if (state.cooldown > 0) return;
                const { status, data } = await post('/auth-lab/send-code', { email: email.value });
                if (status === 429) {
                  show('发送过于频繁，请 ' + (data.cooldown_seconds || 30) + ' 秒后再试', 'err');
                  return;
                }
                const seconds = Number(data.cooldown_seconds || 30);
                state.cooldown = seconds;
                const button = document.getElementById('btn-send');
                button.disabled = true;
                button.textContent = seconds + 's';
                state.timer = setInterval(() => {
                  state.cooldown -= 1;
                  if (state.cooldown <= 0) {
                    clearInterval(state.timer);
                    button.disabled = false;
                    button.textContent = '发送验证码';
                  } else {
                    button.textContent = state.cooldown + 's';
                  }
                }, 1000);
                show(data.debug_code ? ('验证码已发送（调试码：' + data.debug_code + '）') : '验证码已发送', 'ok');
              };

              document.getElementById('btn-verify').onclick = async () => {
                const { status, data } = await post('/auth-lab/login', {
                  step: 'verify',
                  email: email.value,
                  auth_session: state.session,
                  email_code: document.getElementById('email_code').value,
                  captchaCode: document.getElementById('captchaCode').value,
                  question: document.getElementById('question').value,
                  invite: document.getElementById('invite').value,
                  nickname: document.getElementById('nickname').value
                });
                if (status === 200 && data.ok) {
                  show('登录成功，token：' + data.token, 'ok');
                } else {
                  show(data.message || '登录失败', 'err');
                  refreshCaptcha();
                }
              };
            </script>
            </body>
            </html>
            """;
}
