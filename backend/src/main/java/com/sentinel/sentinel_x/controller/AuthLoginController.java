package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.AuthLabService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 任务绑定的通用登录接口（Adapter 模式，P2-07）。
 *
 * 所有接口都先做任务归属校验（跨用户 taskId 一律 TASK_NOT_FOUND），再把请求转发给
 * AI 中台的 /api/v1/auth/*（内部 token），并把结果落到任务状态机、事件与证据上：
 *
 * - challenge  → running/planning → waiting_login + 事件 waiting_login（含 login_url）
 * - submit ok  → task_evidence(type=session, source=auth:&lt;adapter&gt;) + 事件
 *                auth_completed / local_login，waiting_* → running
 * - submit 还有下一步 → 事件 auth_step，保持 waiting
 * - submit 失败 → 事件 login_failed（retryable），保持 waiting
 * - 刷脸       → blocked_biometric + 事件 blocked_biometric
 * - 需要浏览器 → waiting_login + 事件 browser_required（含 login_url）
 *
 * 密码等凭据只随请求转发给 AI，不写事件/证据/日志，也不在响应里回显。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/tasks/{taskId}/auth")
@RequiredArgsConstructor
public class AuthLoginController {

    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;
    private final AiServiceClient aiServiceClient;
    private final AuthLabService authLabService;
    private final ObjectMapper objectMapper;

    /** Adapter 清单：声明字段，不固定 username/password。 */
    @GetMapping("/adapters")
    public Result<Object> adapters(@PathVariable String taskId) {
        taskRuntimeService.get(uid(), taskId);
        JsonNode node = aiServiceClient.getForJson("/api/v1/auth/adapters");
        JsonNode data = node == null ? null : node.get("data");
        return Result.success(data == null ? Map.of()
                : objectMapper.convertValue(data, Object.class));
    }

    /** 创建登录挑战：返回动态字段 + 登录页 URL + 图形验证码，并进入 waiting_login。 */
    @PostMapping("/challenge")
    public Result<Map<String, Object>> challenge(@PathVariable String taskId,
                                                 @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String adapterId = requireAdapter(body);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("task_id", taskId);
        JsonNode node = aiServiceClient.postForJson("/api/v1/auth/challenge", payload);
        Map<String, Object> data = dataMap(node);
        String loginUrl = text(data.get("login_url"));
        String state = authLabService.onChallenge(taskId, adapterId, loginUrl);
        Map<String, Object> response = normalizeStep(masked(data, Map.of()));
        response.put("task_state", state);
        return Result.success(response);
    }

    /** 刷新图形验证码（一次性；AI 侧没有独立刷新接口时回落到 challenge）。 */
    @PostMapping("/captcha/refresh")
    public Result<Map<String, Object>> refreshCaptcha(@PathVariable String taskId,
                                                      @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String adapterId = requireAdapter(body);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("task_id", taskId);
        String sessionToken = text(body.get("session_token"));
        if (sessionToken != null) {
            payload.put("session_token", sessionToken);
        }
        Map<String, Object> data;
        try {
            data = dataMap(aiServiceClient.postForJson("/api/v1/auth/captcha/refresh", payload));
        } catch (BusinessException e) {
            // AI 侧未提供刷新接口：重新走 challenge，等价于换一张验证码
            log.debug("captcha refresh 回落 challenge: {}", e.getMessage());
            data = dataMap(aiServiceClient.postForJson("/api/v1/auth/challenge", payload));
            if (data.get("captcha") != null) {
                Map<String, Object> fallback = new LinkedHashMap<>();
                fallback.put("captcha", data.get("captcha"));
                fallback.put("adapter_id", adapterId);
                data = fallback;
            }
        }
        return Result.success(masked(data, Map.of()));
    }

    /** 手动点击“发送验证码”（后端不自动触发）。 */
    @PostMapping("/send-code")
    public Result<Map<String, Object>> sendCode(@PathVariable String taskId,
                                                @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String adapterId = requireAdapter(body);
        Map<String, Object> values = values(body);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("task_id", taskId);
        payload.put("values", values);
        String sessionToken = text(body.get("session_token"));
        if (sessionToken != null) {
            payload.put("session_token", sessionToken);
        }
        Map<String, Object> data = dataMap(aiServiceClient.postForJson("/api/v1/auth/send-code", payload));
        return Result.success(masked(data, values));
    }

    /** 提交登录（多步骤）。成功后写 session 证据与 local_login/auth_completed 事件。 */
    @PostMapping("/submit")
    public Result<Map<String, Object>> submit(@PathVariable String taskId,
                                              @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String adapterId = requireAdapter(body);
        String step = text(body.get("step"));
        String sessionToken = text(body.get("session_token"));
        Map<String, Object> values = values(body);

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter_id", adapterId);
        payload.put("task_id", taskId);
        payload.put("values", values);
        if (step != null) {
            payload.put("step", step);
        }
        if (sessionToken != null) {
            payload.put("session_token", sessionToken);
        }

        Map<String, Object> data = dataMap(aiServiceClient.postForJson("/api/v1/auth/submit", payload));
        String state = authLabService.onSubmitResult(taskId, adapterId, step, values, data);
        Map<String, Object> response = normalizeStep(masked(data, values));
        response.put("task_state", state);
        return Result.success(response);
    }

    // ------------------------------------------------------------------

    /**
     * 把 AI 侧的 `step` / `next_step`（字符串 id）规范成前端契约里的对象
     * `{id,title,fields}`，同时保留 `next_step_id` 便于审计。
     *
     * AI 中台以 id 为准，前端要按步骤渲染字段；在这里做一次收敛，避免两边各自解释。
     */
    private Map<String, Object> normalizeStep(Map<String, Object> data) {
        Object step = data.get("step");
        if (step instanceof String id) {
            Map<String, Object> node = new LinkedHashMap<>();
            node.put("id", id);
            node.put("title", data.getOrDefault("step_title", id));
            node.put("fields", data.getOrDefault("fields", java.util.List.of()));
            data.put("step", node);
        }
        Object next = data.get("next_step");
        if (next instanceof String id) {
            Map<String, Object> node = new LinkedHashMap<>();
            node.put("id", id);
            node.put("title", id);
            node.put("fields", data.getOrDefault("fields", java.util.List.of()));
            data.put("next_step", node);
            data.put("next_step_id", id);
        }
        return data;
    }

    /** 对外响应统一脱敏：按 key 脱敏 + 抹掉出现的敏感明文。 */
    @SuppressWarnings("unchecked")
    private Map<String, Object> masked(Map<String, Object> data, Map<String, Object> values) {
        Object masked = AuthLabService.maskSecrets(data, values);
        if (masked instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
            return result;
        }
        return new LinkedHashMap<>();
    }

    private String requireAdapter(Map<String, Object> body) {
        String adapterId = body == null ? null : text(body.get("adapter_id"));
        if (adapterId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "adapter_id 必填");
        }
        return adapterId;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> values(Map<String, Object> body) {
        Object raw = body == null ? null : body.get("values");
        if (raw instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
            return result;
        }
        return new LinkedHashMap<>();
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> dataMap(JsonNode node) {
        JsonNode data = node == null ? null : node.get("data");
        if (data == null || data.isNull()) {
            return new LinkedHashMap<>();
        }
        if (data.isObject()) {
            return objectMapper.convertValue(data, Map.class);
        }
        Map<String, Object> wrapped = new LinkedHashMap<>();
        wrapped.put("result", objectMapper.convertValue(data, Object.class));
        return wrapped;
    }

    private String text(Object value) {
        if (value == null) {
            return null;
        }
        String text = String.valueOf(value).trim();
        return text.isEmpty() ? null : text;
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
