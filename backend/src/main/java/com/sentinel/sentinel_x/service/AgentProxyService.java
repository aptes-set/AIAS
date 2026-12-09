package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.UserAiConfig;
import jakarta.servlet.ServletOutputStream;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;

/**
 * AI Agent SSE 代理：后端 → ai-platform /api/v1/agent/run
 *
 * 采用原生 HttpServletResponse 手写 SSE（不走 SseEmitter/async）：
 *   - 同步方法正常 return 时，Spring/Tomcat 走"响应正常完成"路径 → 发 chunked end chunk
 *   - Nginx 收到完整结束标记 → 给 HTTP/2 客户端发 END_STREAM（而非 RST_STREAM）
 *   - 浏览器 fetch 收到 END_STREAM 正常退出，不抛 ERR_HTTP2_PROTOCOL_ERROR
 *
 * 代价：每个 SSE 连接占用一个 Tomcat worker 线程（同步阻塞）。
 *       并发数 < server.tomcat.threads.max 时无问题；预期并发高时调大该配置。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AgentProxyService {

    @Value("${ai.service.url}")
    private String aiServiceUrl;

    /** CP-7 加固：ai-platform 内网鉴权 token（未配置时为空，AI 侧按未启用处理） */
    @Value("${INTERNAL_API_TOKEN:}")
    private String internalToken;

    private final UserAiConfigService userAiConfigService;

    /** 复用连接池：原实现每个请求 new HttpClient，SSE/心跳场景会耗尽线程与连接。 */
    private final HttpClient httpClient = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(10))
            .build();

    /**
     * 流式代理 Agent SSE（阻塞直到 Python 流结束或异常）。
     *
     * @param body 请求体 {"url": "...", "hint": "...", "mode": "auto"}
     * @param userId 当前用户（取 BYOK 配置）
     * @param resp 直接写入的响应
     */
    public void streamAgent(Map<String, Object> body, Long userId, HttpServletResponse resp) throws IOException {
        // 1. 设置 SSE 响应头
        resp.setStatus(200);
        resp.setContentType("text/event-stream; charset=UTF-8");
        resp.setCharacterEncoding("UTF-8");
        resp.setHeader("Cache-Control", "no-cache, no-transform");
        resp.setHeader("X-Accel-Buffering", "no");
        resp.setHeader("Connection", "keep-alive");

        ServletOutputStream out = resp.getOutputStream();

        // 2. 构造请求
        HttpClient client = httpClient;

        String json = new com.fasterxml.jackson.databind.ObjectMapper().writeValueAsString(body);
        log.info("Agent request body JSON: {}", json);

        HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                .uri(URI.create(aiServiceUrl.replaceAll("/+$", "") + "/api/v1/agent/run"))
                .timeout(Duration.ofMinutes(30))
                .header("Content-Type", "application/json")
                .header("X-Internal-Token", internalToken == null ? "" : internalToken)
                .header("Accept", "text/event-stream")
                .POST(HttpRequest.BodyPublishers.ofString(json, StandardCharsets.UTF_8));

        // BYOK：透传用户 AI 配置（已解密的 apiKey）
        // 严格模式：用户未配置 Key 时直接报错，禁止 fallback 到平台 env 全局 Key
        UserAiConfig cfg = userAiConfigService.getDefaultForCall(userId);
        if (cfg == null) {
            log.warn("用户 {} 未配置 AI 模型，拒绝执行 Agent", userId);
            writeSseError(out, "未配置 AI 模型，请到「AI 设置」添加你的 API Key（BYOK）");
            return;
        }
        reqBuilder.header("X-User-Provider", nullToEmpty(cfg.getProvider()));
        reqBuilder.header("X-User-Api-Key", nullToEmpty(cfg.getApiKeyEnc()));
        reqBuilder.header("X-User-Model", nullToEmpty(cfg.getModel()));
        if (cfg.getBaseUrl() != null && !cfg.getBaseUrl().isBlank()) {
            reqBuilder.header("X-User-Base-Url", cfg.getBaseUrl());
        }

        // 3. 发请求
        HttpResponse<InputStream> pyResp;
        try {
            pyResp = client.send(reqBuilder.build(), HttpResponse.BodyHandlers.ofInputStream());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("Agent 请求被中断");
            writeSseError(out, "Agent 请求中断");
            return;
        } catch (Exception e) {
            log.error("调用 ai-platform 失败", e);
            writeSseError(out, "无法连接 AI 中台：" + e.getMessage());
            return;
        }

        // 4. 非 200 → 转发错误并结束
        if (pyResp.statusCode() != 200) {
            String errBody = "";
            try (InputStream in = pyResp.body()) {
                errBody = new String(in.readAllBytes(), StandardCharsets.UTF_8);
            } catch (Exception ignore) {}
            log.warn("ai-platform non-200: {} body={}", pyResp.statusCode(), errBody);
            writeSseError(out, "AI 中台 HTTP " + pyResp.statusCode() + " body=" + errBody.replace("\"", "'"));
            return;
        }

        // 5. 逐行读取 Python SSE 并转发
        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(pyResp.body(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.isBlank()) continue;
                // Python 端格式：data: {...}
                String payload = line.startsWith("data:") ? line.substring(5).trim() : line;
                if (log.isDebugEnabled()) {
                    log.debug("SSE fwd: {}", payload.length() > 120 ? payload.substring(0, 120) + "..." : payload);
                }
                out.write(("data: " + payload + "\n\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
            }
        } catch (IOException e) {
            // 客户端断开或 Python 流异常：记录但不抛（已经写了部分数据）
            log.warn("转发 SSE 中断: {}", e.getMessage());
        }

        // 6. ★ 关键：显式发终止标记，然后正常 return
        //    让 Spring/Tomcat 走"同步方法正常完成"路径 → 发 chunked end chunk
        try {
            out.write("data: [DONE]\n\n".getBytes(StandardCharsets.UTF_8));
            out.flush();
        } catch (IOException ignore) {}
        log.info("Agent SSE 转发完成");
    }

    /**
     * 写一条 error 事件 + 终止标记（用于无法流式转发时的兜底）。
     */
    private void writeSseError(ServletOutputStream out, String msg) throws IOException {
        String escaped = msg == null ? "" : msg.replace("\\", "\\\\").replace("\"", "\\\"");
        try {
            out.write(("data: {\"type\":\"error\",\"content\":\"" + escaped + "\"}\n\n")
                    .getBytes(StandardCharsets.UTF_8));
            out.write("data: [DONE]\n\n".getBytes(StandardCharsets.UTF_8));
            out.flush();
        } catch (IOException ignore) {}
    }

    /**
     * 用户中途干预：转发到 ai-platform /api/v1/agent/{id}/intervene
     * 同步接口，立即返回。
     */
    public Map<String, Object> intervene(String agentId, String message, Long userId) {
        try {
            HttpClient client = httpClient;

            String json = new com.fasterxml.jackson.databind.ObjectMapper()
                    .writeValueAsString(Map.of("message", message == null ? "" : message));

            HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                    .uri(URI.create(aiServiceUrl.replaceAll("/+$", "")
                            + "/api/v1/agent/" + agentId + "/intervene"))
                    .timeout(Duration.ofSeconds(30))
                    .header("Content-Type", "application/json")
                .header("X-Internal-Token", internalToken == null ? "" : internalToken)
                    .POST(HttpRequest.BodyPublishers.ofString(json, StandardCharsets.UTF_8));

            UserAiConfig cfg = userAiConfigService.getDefaultForCall(userId);
            if (cfg == null) {
                return Map.of("code", 400, "message",
                    "未配置 AI 模型，请到「AI 设置」添加你的 API Key", "data", Map.of());
            }
            reqBuilder.header("X-User-Provider", nullToEmpty(cfg.getProvider()));
            reqBuilder.header("X-User-Api-Key", nullToEmpty(cfg.getApiKeyEnc()));
            reqBuilder.header("X-User-Model", nullToEmpty(cfg.getModel()));
            if (cfg.getBaseUrl() != null && !cfg.getBaseUrl().isBlank()) {
                reqBuilder.header("X-User-Base-Url", cfg.getBaseUrl());
            }

            HttpResponse<String> resp = client.send(
                    reqBuilder.build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));

            return Map.of(
                    "code", resp.statusCode() == 200 ? 200 : resp.statusCode(),
                    "message", resp.statusCode() == 200 ? "ok" : resp.body(),
                    "data", Map.of("agentId", agentId)
            );
        } catch (Exception e) {
            log.error("intervene 转发失败", e);
            return Map.of("code", 500, "message", e.getMessage(), "data", Map.of());
        }
    }

    // =====================================================
    // Phase 5：后台任务化 —— 6 个转发方法
    // =====================================================

    private static final com.fasterxml.jackson.databind.ObjectMapper MAPPER =
            new com.fasterxml.jackson.databind.ObjectMapper();

    /** 通用：转发 JSON 请求并返回 Map */
    private Map<String, Object> proxyJson(String method, String path, Map<String, Object> body,
                                           Long userId) {
        try {
            HttpClient client = httpClient;

            HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                    .uri(URI.create(aiServiceUrl.replaceAll("/+$", "") + path))
                    .timeout(Duration.ofSeconds(120));
            applyTenant(reqBuilder);

            // BYOK 透传
            UserAiConfig cfg = userAiConfigService.getDefaultForCall(userId);
            if (cfg != null) {
                reqBuilder.header("X-User-Provider", nullToEmpty(cfg.getProvider()));
                reqBuilder.header("X-User-Api-Key", nullToEmpty(cfg.getApiKeyEnc()));
                reqBuilder.header("X-User-Model", nullToEmpty(cfg.getModel()));
                if (cfg.getBaseUrl() != null && !cfg.getBaseUrl().isBlank()) {
                    reqBuilder.header("X-User-Base-Url", cfg.getBaseUrl());
                }
            }

            if ("POST".equals(method)) {
                String json = body == null ? "{}" : MAPPER.writeValueAsString(body);
                reqBuilder.header("Content-Type", "application/json")
                .header("X-Internal-Token", internalToken == null ? "" : internalToken);
                reqBuilder.POST(HttpRequest.BodyPublishers.ofString(json, StandardCharsets.UTF_8));
            } else if ("DELETE".equals(method)) {
                reqBuilder.DELETE();
            } else {
                reqBuilder.header("X-Internal-Token", internalToken == null ? "" : internalToken);
                reqBuilder.GET();
            }

            HttpResponse<String> resp = client.send(
                    reqBuilder.build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));

            try {
                return MAPPER.readValue(resp.body(), Map.class);
            } catch (Exception e) {
                return Map.of("code", resp.statusCode(),
                        "message", "AI 中台响应解析失败: " + resp.body(),
                        "data", Map.of());
            }
        } catch (Exception e) {
            log.error("proxyJson 失败 path={}", path, e);
            return Map.of("code", 500, "message", e.getMessage(), "data", Map.of());
        }
    }

    /** 创建任务 */
    public Map<String, Object> startTask(Map<String, Object> body, Long userId) {
        return proxyJson("POST", "/api/v1/agent/users/" + userId + "/start", body, userId);
    }

    /** 列任务 */
    public Map<String, Object> listTasks(Long userId) {
        return proxyJson("GET", "/api/v1/agent/users/" + userId + "/tasks", null, userId);
    }

    /** 任务详情 */
    public Map<String, Object> getTask(String taskId, Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId, null, userId);
    }

    /** 拉事件（since=N） */
    public Map<String, Object> getEvents(String taskId, int since, Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId + "/events?since=" + since,
                null, userId);
    }

    /** LLM-Core 控制树 */
    public Map<String, Object> getTree(String taskId, Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId + "/tree",
                null, userId);
    }

    /** 证据 artifact 原文件；只代理 AI 侧 task-scoped artifact 接口。 */
    public ResponseEntity<byte[]> getArtifact(String taskId, String path, Long userId) {
        try {
            String encoded = URLEncoder.encode(path == null ? "" : path, StandardCharsets.UTF_8);
            HttpRequest req = HttpRequest.newBuilder()
                    .uri(URI.create(aiServiceUrl + "/api/v1/agent/users/" + userId
                            + "/tasks/" + taskId + "/artifact?path=" + encoded))
                    .header("X-Internal-Token", internalToken == null ? "" : internalToken)
                    .header("X-User-Id", String.valueOf(userId))
                    .timeout(Duration.ofSeconds(60))
                    .GET().build();
            HttpResponse<byte[]> resp = httpClient.send(req, HttpResponse.BodyHandlers.ofByteArray());
            String contentType = resp.headers().firstValue("content-type").orElse("application/octet-stream");
            return ResponseEntity.status(resp.statusCode())
                    .contentType(MediaType.parseMediaType(contentType))
                    .body(resp.body());
        } catch (Exception e) {
            log.error("getArtifact 失败 task={} path={}", taskId, path, e);
            return ResponseEntity.status(502).body(("artifact proxy failed: " + e.getMessage()).getBytes(StandardCharsets.UTF_8));
        }
    }

    /** 删任务 */
    public Map<String, Object> deleteTask(String taskId, Long userId) {
        return proxyJson("DELETE",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId, null, userId);
    }

    /** 主动停止任务（调 Python asyncio.Task.cancel） */
    public Map<String, Object> stopTask(String taskId, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId + "/stop",
                Map.of(), userId);
    }

    // =====================================================
    // 6.0 四 Agent 闭环（Orchestrator / 分支化验证）
    // =====================================================

    public Map<String, Object> startOrchestrator(Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/start", body, userId);
    }

    public Map<String, Object> listOrchestrator(Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/pentest", null, userId);
    }

    public Map<String, Object> getOrchestrator(Long taskId, Long userId, int since) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/pentest/" + taskId + "?since=" + Math.max(0, since),
                null, userId);
    }

    public Map<String, Object> stopOrchestrator(Long taskId, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/" + taskId + "/stop",
                Map.of(), userId);
    }

    // =====================================================
    // CP-4：认证授权验证 + CP-9 DAG
    // =====================================================

    /** 分支规划预览（纯本地，不访问目标）。 */
    public Map<String, Object> planBranches(Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/plan", body, userId);
    }

    /** CP-9.3 专家策略元数据（只读）。 */
    public Map<String, Object> getStrategy(Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/pentest/strategy", null, userId);
    }

    /** JWT 静态分析。 */
    public Map<String, Object> analyzeJwt(Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/jwt/analyze", body, userId);
    }

    /** 确定性复盘。 */
    public Map<String, Object> reflect(Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/reflection", body, userId);
    }

    /** CP-5：confirmed finding → ATT&CK 攻击链。 */
    public Map<String, Object> buildAttackChain(Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/attack-chain", body, userId);
    }

    /** CP-6：业务状态空间 / TDG / 规则违反假设分析。 */
    public Map<String, Object> analyzeBusiness(Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/pentest/business/analyze", body, userId);
    }

    /** 任务 DAG（前端分支图）。 */
    public Map<String, Object> getOrchestratorDag(Long taskId, Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/pentest/" + taskId + "/dag", null, userId);
    }

    /**
     * SSE 订阅任务（与 streamAgent 同款手写 SSE，但路径不同）。
     */
    public void streamTask(String taskId, int since, Long userId, HttpServletResponse resp) throws IOException {
        resp.setStatus(200);
        resp.setContentType("text/event-stream; charset=UTF-8");
        resp.setCharacterEncoding("UTF-8");
        resp.setHeader("Cache-Control", "no-cache, no-transform");
        resp.setHeader("X-Accel-Buffering", "no");
        resp.setHeader("Connection", "keep-alive");

        ServletOutputStream out = resp.getOutputStream();

        HttpClient client = httpClient;

        String path = "/api/v1/agent/users/" + userId + "/tasks/" + taskId + "/stream?since=" + since;

        HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                .uri(URI.create(aiServiceUrl.replaceAll("/+$", "") + path))
                .timeout(Duration.ofMinutes(30))
                .header("Accept", "text/event-stream")
                .GET();

        UserAiConfig cfg = userAiConfigService.getDefaultForCall(userId);
        if (cfg != null) {
            reqBuilder.header("X-User-Provider", nullToEmpty(cfg.getProvider()));
            reqBuilder.header("X-User-Api-Key", nullToEmpty(cfg.getApiKeyEnc()));
            reqBuilder.header("X-User-Model", nullToEmpty(cfg.getModel()));
            if (cfg.getBaseUrl() != null && !cfg.getBaseUrl().isBlank()) {
                reqBuilder.header("X-User-Base-Url", cfg.getBaseUrl());
            }
        }

        HttpResponse<InputStream> pyResp;
        try {
            pyResp = client.send(reqBuilder.build(), HttpResponse.BodyHandlers.ofInputStream());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            writeSseError(out, "订阅被中断");
            return;
        } catch (Exception e) {
            log.error("streamTask 失败", e);
            writeSseError(out, "无法连接 AI 中台：" + e.getMessage());
            return;
        }

        if (pyResp.statusCode() != 200) {
            String errBody = "";
            try (InputStream in = pyResp.body()) {
                errBody = new String(in.readAllBytes(), StandardCharsets.UTF_8);
            } catch (Exception ignore) {}
            writeSseError(out, "AI 中台 HTTP " + pyResp.statusCode() + " body=" + errBody);
            return;
        }

        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(pyResp.body(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.isBlank()) continue;
                String payload = line.startsWith("data:") ? line.substring(5).trim() : line;
                out.write(("data: " + payload + "\n\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
            }
        } catch (IOException e) {
            log.warn("streamTask 转发中断: {}", e.getMessage());
        }

        try {
            out.write("data: [DONE]\n\n".getBytes(StandardCharsets.UTF_8));
            out.flush();
        } catch (IOException ignore) {}
    }

    /** 恢复暂停的任务（验证码/高风险） */
    public Map<String, Object> resumeTask(String taskId, Map<String, Object> body, Long userId) {
        return proxyJson("POST",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId + "/resume",
                body == null ? Map.of() : body, userId);
    }

    /** 查询任务暂停详情 */
    public Map<String, Object> getPauseInfo(String taskId, Long userId) {
        return proxyJson("GET",
                "/api/v1/agent/users/" + userId + "/tasks/" + taskId + "/pause-info",
                null, userId);
    }

    private String nullToEmpty(String s) { return s == null ? "" : s; }

    /**
     * P14：内部调用带租户身份（来源见 {@code TenantContextHolder}）。
     * 没设置就不带——AI 侧 fail-closed，不替调用方猜成 public。
     */
    private void applyTenant(HttpRequest.Builder builder) {
        com.sentinel.sentinel_x.tenant.TenantContext tenant =
                com.sentinel.sentinel_x.tenant.TenantContextHolder.get();
        if (tenant == null) {
            return;
        }
        builder.header("X-Tenant", tenant.tenant());
        builder.header("X-Roles", tenant.rolesHeader());
    }
}
