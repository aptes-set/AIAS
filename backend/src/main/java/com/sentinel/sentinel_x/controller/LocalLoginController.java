package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.tenant.TenantContext;
import com.sentinel.sentinel_x.tenant.TenantContextHolder;
import com.sentinel.sentinel_x.tenant.TenantResolver;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Human-in-the-loop local login (AIAS's own /api/captcha + /api/auth/login).
 *
 * The frontend talks to this controller; the AI runtime stays on the internal
 * network. No scan/reasoner step is required for this handoff.
 */
@RestController
@RequestMapping("/api/v1/tasks/{taskId}/local-login")
@RequiredArgsConstructor
public class LocalLoginController {

    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;
    private final AiServiceClient aiServiceClient;
    private final ObjectMapper objectMapper;
    /** P14：把任务的交战折算成租户，随内部调用透传给 AI。 */
    private final TenantResolver tenantResolver;

    @PostMapping("/captcha")
    public Result<Map<String, Object>> captcha(@PathVariable String taskId) {
        taskRuntimeService.get(uid(), taskId);
        TenantContext tenant = tenantResolver.forTask(taskId);
        TenantContextHolder.set(tenant);
        try {
            JsonNode response = aiServiceClient.postForJson(
                    "/api/v1/runtime/tasks/" + taskId + "/captcha", Map.of());
            return Result.success(dataMap(response));
        } finally {
            TenantContextHolder.clear();
        }
    }

    @PostMapping("/submit")
    public Result<Map<String, Object>> submit(@PathVariable String taskId,
                                              @RequestBody Map<String, Object> body) {
        taskRuntimeService.get(uid(), taskId);
        if (body == null || body.get("username") == null || body.get("password") == null
                || body.get("captcha_id") == null || body.get("captcha_code") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "username/password/captcha_id/captcha_code 必填");
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("username", String.valueOf(body.get("username")));
        payload.put("password", String.valueOf(body.get("password")));
        payload.put("captcha_id", String.valueOf(body.get("captcha_id")));
        payload.put("captcha_code", String.valueOf(body.get("captcha_code")));
        TenantContext tenant = tenantResolver.forTask(taskId);
        TenantContextHolder.set(tenant);
        try {
            JsonNode response = aiServiceClient.postForJson(
                    "/api/v1/runtime/tasks/" + taskId + "/login", payload);
            return Result.success(dataMap(response));
        } finally {
            TenantContextHolder.clear();
        }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> dataMap(JsonNode response) {
        JsonNode data = response == null ? null : response.get("data");
        if (data == null || data.isNull()) {
            return Map.of();
        }
        return objectMapper.convertValue(data, Map.class);
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
