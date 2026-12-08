package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AuthLabSessionStore;
import com.sentinel.sentinel_x.service.BrowserHelperClient;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/**
 * 浏览器交接（P2-07 的 A/B 两种模式）。
 *
 * - open：配置了 browser.novnc.url（env BROWSER_NOVNC_URL）时返回 B 模式
 *   {mode:"novnc", url}；否则走 Windows 宿主机 browser-helper，返回 A 模式
 *   {mode:"window", ...helper 返回}。两者都会把 session_id 绑定到 taskId（TTL 30 分钟）。
 * - status / close：session 不属于当前任务 → 403（浏览器 session 仅当前任务使用）。
 * - status 返回 cookie_count &gt; 0 时补写 session 证据 + browser_session 事件
 *   （summary 不含任何凭据；浏览器模式密码不经过后端）。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/tasks/{taskId}/browser")
@RequiredArgsConstructor
public class BrowserHandoffController {

    private final TaskRuntimeService taskRuntimeService;
    private final TaskTreeService taskTreeService;
    private final UserAccountService userAccountService;
    private final BrowserHelperClient helper;
    private final AuthLabSessionStore sessionStore;

    /** B 模式（服务器 noVNC）；为空表示只有 A 模式。 */
    @Value("${browser.novnc.url:${BROWSER_NOVNC_URL:}}")
    private String novncUrl;

    @PostMapping("/open")
    public ResponseEntity<Result<Map<String, Object>>> open(
            @PathVariable String taskId,
            @RequestBody(required = false) Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String url = body == null || body.get("url") == null
                ? "about:blank" : String.valueOf(body.get("url"));
        String adapter = text(body == null ? null : body.get("adapter"));

        Map<String, Object> result = new LinkedHashMap<>();
        String sessionId;
        if (novncConfigured()) {
            // B 模式：浏览器跑在服务器侧，前端直接开 noVNC 页面
            sessionId = "novnc-" + UUID.randomUUID();
            result.put("mode", "novnc");
            result.put("url", novncUrl);
            result.put("session_id", sessionId);
            result.put("target_url", url);
        } else {
            // A 模式：宿主机 Playwright 窗口（helper 强校验 task_id 归属）
            JsonNode node = helper.open(url, taskId);
            result.put("mode", "window");
            result.putAll(asMap(node));
            sessionId = text(result.get("session_id"));
            if (sessionId == null) {
                sessionId = "window-" + UUID.randomUUID();
                result.put("session_id", sessionId);
            }
        }
        sessionStore.bindBrowserSession(taskId, sessionId,
                adapter == null ? "browser" : adapter, String.valueOf(result.get("mode")));
        return ResponseEntity.ok(Result.success(result));
    }

    @PostMapping("/status")
    public ResponseEntity<Result<Map<String, Object>>> status(
            @PathVariable String taskId,
            @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String sessionId = requireSession(body);
        AuthLabSessionStore.BrowserSession binding = sessionStore.browserSession(sessionId);
        ResponseEntity<Result<Map<String, Object>>> rejected = rejectCrossTask(taskId, binding);
        if (rejected != null) {
            return rejected;
        }

        Map<String, Object> result;
        if ("novnc".equals(binding.mode())) {
            result = new LinkedHashMap<>();
            result.put("mode", "novnc");
            result.put("url", novncUrl);
            result.put("session_id", sessionId);
            result.put("cookie_count", 0);
        } else {
            result = asMap(helper.status(sessionId, taskId));
            result.putIfAbsent("mode", "window");
            result.putIfAbsent("session_id", sessionId);
        }
        recordSessionEvidence(taskId, sessionId, binding, result);
        return ResponseEntity.ok(Result.success(result));
    }

    @PostMapping("/close")
    public ResponseEntity<Result<Map<String, Object>>> close(
            @PathVariable String taskId,
            @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        String sessionId = requireSession(body);
        AuthLabSessionStore.BrowserSession binding = sessionStore.browserSession(sessionId);
        ResponseEntity<Result<Map<String, Object>>> rejected = rejectCrossTask(taskId, binding);
        if (rejected != null) {
            return rejected;
        }

        Map<String, Object> result;
        if ("novnc".equals(binding.mode())) {
            result = new LinkedHashMap<>();
            result.put("mode", "novnc");
            result.put("session_id", sessionId);
            result.put("closed", true);
        } else {
            result = asMap(helper.close(sessionId, taskId));
        }
        sessionStore.releaseBrowserSession(sessionId);
        return ResponseEntity.ok(Result.success(result));
    }

    // ------------------------------------------------------------------

    /** 会话存在但属于其他任务（或已失效）→ 403。 */
    private ResponseEntity<Result<Map<String, Object>>> rejectCrossTask(
            String taskId, AuthLabSessionStore.BrowserSession binding) {
        if (binding == null) {
            return forbidden("浏览器会话不存在或已过期，请重新打开");
        }
        if (!taskId.equals(binding.taskId())) {
            log.warn("拒绝跨任务使用浏览器会话：taskId={} owner={}", taskId, binding.taskId());
            return forbidden("浏览器会话不属于当前任务");
        }
        return null;
    }

    private ResponseEntity<Result<Map<String, Object>>> forbidden(String message) {
        return ResponseEntity.status(HttpStatus.FORBIDDEN)
                .body(Result.error(ErrorCode.NO_PERMISSION, message));
    }

    /**
     * 浏览器侧已经拿到 cookie（cookie_count &gt; 0）时补写 session 证据与事件。
     * 每个会话只写一次；payload 只有 adapter/mode/cookie_count，没有任何凭据。
     */
    private void recordSessionEvidence(String taskId, String sessionId,
                                       AuthLabSessionStore.BrowserSession binding,
                                       Map<String, Object> statusData) {
        long cookieCount = longValue(statusData.get("cookie_count"));
        if (cookieCount <= 0) {
            return;
        }
        if (!sessionStore.markBrowserEvidenceRecorded(sessionId)) {
            return;
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("adapter", binding.adapter());
        payload.put("mode", binding.mode());
        payload.put("cookie_count", cookieCount);
        taskTreeService.addEvidence(taskId, "session", "browser:" + binding.adapter(),
                "browser session established: " + binding.adapter(), payload);
        taskRuntimeService.appendExternalEvent(taskId, "browser_session", payload);
        log.info("browser session evidence taskId={} adapter={} mode={} cookies={}",
                taskId, binding.adapter(), binding.mode(), cookieCount);
    }

    private boolean novncConfigured() {
        return novncUrl != null && !novncUrl.isBlank();
    }

    private String requireSession(Map<String, Object> body) {
        String sessionId = text(body == null ? null : body.get("session_id"));
        if (sessionId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "session_id 必填");
        }
        return sessionId;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> asMap(JsonNode node) {
        Map<String, Object> result = new LinkedHashMap<>();
        if (node == null || !node.isObject()) {
            return result;
        }
        node.fields().forEachRemaining(entry -> result.put(entry.getKey(), nodeValue(entry.getValue())));
        return result;
    }

    /** 保留 JSON 原生类型（数字/布尔），避免 cookie_count 变成字符串。 */
    private Object nodeValue(JsonNode value) {
        if (value == null || value.isNull()) {
            return null;
        }
        if (value.isNumber()) {
            return value.numberValue();
        }
        if (value.isBoolean()) {
            return value.booleanValue();
        }
        if (value.isValueNode()) {
            return value.asText();
        }
        return value;
    }

    private long longValue(Object value) {
        if (value == null) {
            return 0L;
        }
        if (value instanceof Number number) {
            return number.longValue();
        }
        try {
            return Long.parseLong(String.valueOf(value).trim());
        } catch (NumberFormatException ignored) {
            return 0L;
        }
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
