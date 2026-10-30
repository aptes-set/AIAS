package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.service.AiServiceClient;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 0day 漏洞研究 / 自然语言意图理解 的 AI 中台代理。
 *
 * 前端只访问 backend（/api/research/*），由 backend 带内网 token 转发到
 * ai-platform。真正的安全闸门（allowlist / authorizationConfirmed / 预算）
 * 在 AI 侧 Campaign 内强制执行，后端不重复实现但也不放宽。
 */
@RestController
@RequestMapping("/api/research")
@RequiredArgsConstructor
public class ResearchController {

    private final AiServiceClient aiServiceClient;

    @GetMapping("/capabilities")
    @RequirePermission("task:read")
    public JsonNode capabilities() {
        return aiServiceClient.getForJson("/api/v1/research/capabilities");
    }

    @PostMapping("/surface")
    @RequirePermission("task:read")
    public JsonNode surface(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/surface", body);
    }

    @PostMapping("/taint")
    @RequirePermission("task:read")
    public JsonNode taint(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/taint", body);
    }

    @PostMapping("/patch-diff")
    @RequirePermission("task:read")
    public JsonNode patchDiff(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/patch-diff", body);
    }

    @PostMapping("/plan")
    @RequirePermission("task:read")
    public JsonNode plan(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/plan", body);
    }

    @PostMapping("/probes")
    @RequirePermission("task:read")
    public JsonNode probes(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/probes", body);
    }

    @PostMapping("/campaign")
    @RequirePermission("task:write")
    public JsonNode campaign(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/campaign", body);
    }

    @PostMapping("/chain")
    @RequirePermission("task:read")
    public JsonNode chain(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/research/chain", body);
    }

    @PostMapping("/intent/analyze")
    @RequirePermission("task:read")
    public JsonNode intent(@RequestBody Map<String, Object> body) {
        return aiServiceClient.postForJson("/api/v1/intent/analyze", body);
    }
}
