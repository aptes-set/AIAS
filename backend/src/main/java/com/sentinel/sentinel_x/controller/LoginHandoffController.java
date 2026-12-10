package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.AuthSessionService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 验证码/登录人工接管的公开入口（自由 URL 模式）。
 *
 * <p>与 {@link AuthLoginController}（adapter 模式）并列，不复用它的路：
 * adapter 模式要求预先声明字段；这里只需要一个 URL，由 AI 侧用浏览器渲染后
 * 返回登录面清单（角色/提交按钮/CSRF/验证码状态）。</p>
 *
 * <p>前端不直连 AI（AI 只认内部 token），所以这一层只做两件事：
 * 归属校验 + 转发；状态与事件由 AI 侧写（复用既有的 waiting_captcha /
 * waiting_login + auth_step 事件，不新增状态机状态）。</p>
 *
 * <p>敏感信息：账号密码只随请求转发，不写事件、不写日志、不在响应里回显。</p>
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/tasks/{taskId}/login-handoff")
@RequiredArgsConstructor
public class LoginHandoffController {

    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;
    private final AiServiceClient aiServiceClient;
    private final AuthSessionService authSessionService;
    private final ObjectMapper objectMapper;

    /** 给一个 URL：渲染并列出登录面，任务进入"等人"。 */
    @PostMapping
    public Result<Map<String, Object>> handoff(@PathVariable String taskId,
                                               @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String url = text(safe.get("url"));
        if (url == null || url.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "url 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", url);
        Object settle = safe.get("settle_ms");
        payload.put("settle_ms", settle instanceof Number n ? n.intValue() : 2500);
        payload.put("label", text(safe.get("label")) == null ? "" : text(safe.get("label")));
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff", payload);
        Map<String, Object> data = dataMap(node);
        // 不把 session_id 之外的探测细节原样回显给浏览器是无意义的（前端要用它渲染表单），
        // 但账号密码永远不会出现在这里（探测阶段还没有任何凭据）。
        return Result.success(data);
    }

    /** 人在画面里登录完成后：抓 cookie 落 auth_session 并把任务放回 running。 */
    @PostMapping("/finish")
    public Result<Map<String, Object>> finish(@PathVariable String taskId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", text(safe.get("url")) == null ? "" : text(safe.get("url")));
        payload.put("resume", !Boolean.FALSE.equals(safe.get("resume")));
        payload.put("user_id", uid());
        // 2A/T4：多会话 label 透传（sessionId = screen-login-<label>）
        payload.put("label", text(safe.get("label")) == null ? "" : text(safe.get("label")));
        String sessionId = text(safe.get("session_id"));
        if (sessionId != null && !sessionId.isBlank()) {
            payload.put("session_id", sessionId);
        }
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff/finish", payload);
        return Result.success(dataMap(node));
    }

    /** 一句话触发移交：识别"需要登录/移交"这类人工指令，自动探测并把任务转 waiting。 */
    @PostMapping("/auto")
    public Result<Map<String, Object>> auto(@PathVariable String taskId,
                                            @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String url = text(safe.get("url"));
        if (url == null || url.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "url 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", url);
        payload.put("settle_ms", 2500);
        payload.put("label", "user-requested");
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff", payload);
        return Result.success(dataMap(node));
    }

    /** 在有头浏览器里打开真实页面，让 noVNC 能看到并可操作。 */
    @PostMapping("/screen")
    public Result<Map<String, Object>> screen(@PathVariable String taskId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String url = text(safe.get("url"));
        if (url == null || url.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "url 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("url", url);
        // 2A/T4：label 决定用哪一套浏览器 context（同站多账号互不覆盖）
        payload.put("label", text(safe.get("label")) == null ? "" : text(safe.get("label")));
        payload.put("create", Boolean.TRUE.equals(safe.get("create")));
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff/screen", payload);
        return Result.success(dataMap(node));
    }

    /**
     * 2A/T4：删除一个画面会话（释放 context + 删除该 label 的 storage_state）。
     *
     * <p>B4 / N-33：新增 {@code revoke} 参数（默认 false，保持兼容）。{@code revoke=true}
     * 时同时把该 label 的 {@code auth_session} 置失效（{@code revoked_at}，无 DDL），
     * 并落一条 {@code session_revoked} 事件（payload 含 label 与 actor）。</p>
     */
    @PostMapping("/screen/close")
    public Result<Map<String, Object>> screenClose(@PathVariable String taskId,
                                                   @RequestParam(value = "revoke", required = false) Boolean revoke,
                                                   @RequestBody(required = false) Map<String, Object> body) {
        Long userId = uid();
        taskRuntimeService.get(userId, taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String label = text(safe.get("label"));
        if (label == null || label.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "label 必填");
        }
        boolean revokeSession = Boolean.TRUE.equals(revoke) || Boolean.TRUE.equals(safe.get("revoke"));
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("label", label);
        Map<String, Object> data = new LinkedHashMap<>();
        boolean aiClosed = true;
        try {
            JsonNode node = aiServiceClient.postForJson(
                    "/api/v1/runtime/tasks/" + taskId + "/login-handoff/screen/close", payload);
            data.putAll(dataMap(node));
        } catch (RuntimeException e) {
            // 释放浏览器 context 失败不能阻塞"吊销会话"：吊销是安全语义，必须落地。
            // 不带 revoke 时保持原行为（失败照旧抛出）。
            if (!revokeSession) {
                throw e;
            }
            aiClosed = false;
            log.warn("screen/close 释放浏览器上下文失败，继续吊销会话 task={} label={}: {}",
                    taskId, label, e.toString());
        }
        if (!revokeSession) {
            return Result.success(data);
        }

        List<Map<String, Object>> revoked = authSessionService.revokeByLabel(taskId, userId, label);
        String actor = com.sentinel.sentinel_x.util.ActorResolver.currentActorOr("user");
        data.put("closed", aiClosed);
        data.put("revoked", true);
        data.put("revoked_sessions", revoked.size());
        data.put("revoked_session_ids", revoked.stream().map(row -> row.get("id")).toList());

        Map<String, Object> event = new LinkedHashMap<>();
        event.put("label", label);
        event.put("actor", actor);
        event.put("session_ids", revoked.stream().map(row -> row.get("id")).toList());
        event.put("task_id", taskId);
        taskRuntimeService.appendExternalEvent(taskId, "session_revoked", event);
        log.info("login-handoff close revoke: task={} label={} sessions={} actor={}",
                taskId, label, revoked.size(), actor);
        return Result.success(data);
    }

    /** 抓真实画面里的 cookie（人已在 noVNC 里登录完成时用）。 */
    @PostMapping("/screen/cookies")
    public Result<Map<String, Object>> screenCookies(@PathVariable String taskId,
                                                     @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("full", Boolean.TRUE.equals(safe.get("full")));
        // 2A/T4：按 label 取 cookie（alice 与 bob 各自一套 screen-login-<label>）
        payload.put("label", text(safe.get("label")) == null ? "" : text(safe.get("label")));
        payload.put("url", text(safe.get("url")) == null ? "" : text(safe.get("url")));
        // auth_session 落库需要 X-User-Id；Java 这层已经知道当前登录用户，直接带过去
        payload.put("user_id", uid());
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff/screen/cookies", payload);
        return Result.success(dataMap(node));
    }

    /** 自由 URL 模式取验证码图（对应 helper /captcha/grab，不需要 adapter）。 */
    @PostMapping("/captcha")
    public Result<Map<String, Object>> captcha(@PathVariable String taskId,
                                               @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String sessionId = text(safe.get("session_id"));
        if (sessionId == null || sessionId.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "session_id 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("session_id", sessionId);
        payload.put("selector", text(safe.get("selector")) == null ? "" : text(safe.get("selector")));
        payload.put("reload", Boolean.TRUE.equals(safe.get("reload")));
        payload.put("url", text(safe.get("url")) == null ? "" : text(safe.get("url")));
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff/captcha", payload);
        return Result.success(dataMap(node));
    }

    /** 同一会话重新加载（失败后站点才下发验证码/多步字段，必须靠它看到新表单）。 */
    @PostMapping("/refresh")
    public Result<Map<String, Object>> refresh(@PathVariable String taskId,
                                               @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String sessionId = text(safe.get("session_id"));
        if (sessionId == null || sessionId.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "session_id 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("session_id", sessionId);
        payload.put("url", text(safe.get("url")) == null ? "" : text(safe.get("url")));
        Object settle = safe.get("settle_ms");
        payload.put("settle_ms", settle instanceof Number n ? n.intValue() : 1500);
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff/refresh", payload);
        return Result.success(dataMap(node));
    }

    /** 人填完后回填：验证码值 + 账号密码等角色字段，可选提交。 */
    @PostMapping("/answer")
    public Result<Map<String, Object>> answer(@PathVariable String taskId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String sessionId = text(safe.get("session_id"));
        if (sessionId == null || sessionId.isBlank()) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.PARAM_ERROR, "session_id 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("session_id", sessionId);
        payload.put("value", text(safe.get("value")) == null ? "" : text(safe.get("value")));
        payload.put("selector", text(safe.get("selector")) == null ? "" : text(safe.get("selector")));
        payload.put("submit", Boolean.TRUE.equals(safe.get("submit")));
        String submitSelector = text(safe.get("submit_selector"));
        payload.put("submit_selector", submitSelector == null ? "" : submitSelector);
        Object fields = safe.get("fields");
        if (fields instanceof Map<?, ?> map && !map.isEmpty()) {
            payload.put("fields", objectMapper.convertValue(map, Map.class));
        }
        JsonNode node = aiServiceClient.postForJson(
                "/api/v1/runtime/tasks/" + taskId + "/login-handoff/answer", payload);
        Map<String, Object> data = dataMap(node);
        // 回填响应里可能带 body_text_head（页面文案），但不含输入值本身；仍做一次兜底裁剪
        data.remove("value");
        return Result.success(data);
    }

    private Map<String, Object> dataMap(JsonNode node) {
        JsonNode data = node == null ? null : node.get("data");
        if (data == null || data.isNull()) {
            return new LinkedHashMap<>();
        }
        Map<String, Object> out = new LinkedHashMap<>();
        objectMapper.convertValue(data, Map.class).forEach((k, v) -> out.put(String.valueOf(k), v));
        return out;
    }

    private String text(Object value) {
        return value == null ? null : String.valueOf(value).trim();
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
