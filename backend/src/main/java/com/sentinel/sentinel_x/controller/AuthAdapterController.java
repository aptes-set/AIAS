package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AiServiceClient;
import com.sentinel.sentinel_x.service.AuthLabService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Frontend proxy for declarative auth adapters. The AI service stays internal;
 * no credential is persisted here.
 *
 * 这是全局（不绑定任务）的 Adapter 入口；任务绑定的版本见 AuthLoginController。
 * 响应统一脱敏：password/验证码类字段不会原样回显。
 */
@RestController
@RequestMapping("/api/v1/auth")
@RequiredArgsConstructor
public class AuthAdapterController {

    private final AiServiceClient aiServiceClient;
    private final ObjectMapper objectMapper;

    @GetMapping("/adapters")
    public Result<Object> adapters() {
        return Result.success(data(aiServiceClient.getForJson("/api/v1/auth/adapters")));
    }

    @PostMapping("/challenge")
    public Result<Object> challenge(@RequestBody Map<String, Object> body) {
        Map<String, Object> data = dataMap(aiServiceClient.postForJson("/api/v1/auth/challenge", body));
        return Result.success(masked(data, Map.of()));
    }

    @PostMapping("/send-code")
    public Result<Object> sendCode(@RequestBody Map<String, Object> body) {
        Map<String, Object> values = values(body);
        Map<String, Object> data = dataMap(aiServiceClient.postForJson("/api/v1/auth/send-code", body));
        return Result.success(masked(data, values));
    }

    @PostMapping("/submit")
    public Result<Object> submit(@RequestBody Map<String, Object> body) {
        Map<String, Object> values = values(body);
        Map<String, Object> data = dataMap(aiServiceClient.postForJson("/api/v1/auth/submit", body));
        return Result.success(masked(data, values));
    }

    private Object data(JsonNode node) {
        JsonNode data = node == null ? null : node.get("data");
        return data == null ? Map.of() : objectMapper.convertValue(data, Object.class);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> dataMap(JsonNode node) {
        JsonNode data = node == null ? null : node.get("data");
        if (data == null || data.isNull() || !data.isObject()) {
            return new LinkedHashMap<>();
        }
        return objectMapper.convertValue(data, Map.class);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> values(Map<String, Object> body) {
        Object raw = body == null ? null : body.get("values");
        if (raw instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
            return result;
        }
        return Map.of();
    }

    private Map<String, Object> masked(Map<String, Object> data, Map<String, Object> values) {
        Object masked = AuthLabService.maskSecrets(data, values);
        if (masked instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
            return result;
        }
        return new LinkedHashMap<>();
    }
}
