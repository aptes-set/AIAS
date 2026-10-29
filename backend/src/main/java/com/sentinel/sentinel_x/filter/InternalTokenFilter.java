package com.sentinel.sentinel_x.filter;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * 内部服务认证过滤器。
 *
 * 对 /api/crawler/sync-crawl 和 /api/crawler/fetch-js 两个接口，
 * 校验请求头 X-Internal-Token 是否等于配置的 INTERNAL_API_TOKEN。
 *
 * 这两个接口在 SecurityConfig 中 permitAll（免 JWT），由本过滤器做内部认证。
 * 其它接口不受影响（走 JwtAuthenticationFilter）。
 *
 * 使用 constant-time 比较防止 timing attack。
 */
@Slf4j
@Component
public class InternalTokenFilter extends OncePerRequestFilter {

    private static final String HEADER = "X-Internal-Token";
    private static final String[] PROTECTED_PATHS = {
            "/api/crawler/sync-crawl",
            "/api/crawler/fetch-js",
            "/api/internal/evidence",
            "/api/internal/ai-session",
            // 6.0 新增：AI 任务分配。**新增 /api/internal/* 路径必须加到这里**，
            // 否则 SecurityConfig 的 permitAll 会让它无鉴权暴露。
            "/api/internal/scan-task",
                "/api/internal/target-profile",
                "/api/internal/attack-state",
                "/api/internal/finding",
                "/api/internal/archive",
                "/api/internal/attack-experience",
    };

    @Value("${ai.service.internal-token:}")
    private String expectedToken;

    @Override
    protected void doFilterInternal(HttpServletRequest req,
                                    HttpServletResponse resp,
                                    FilterChain chain) throws ServletException, IOException {
        String path = req.getRequestURI();
        boolean isProtected = false;
        for (String p : PROTECTED_PATHS) {
            if (path.equals(p) || path.startsWith(p + "/") || path.startsWith(p + "?")) {
                isProtected = true;
                break;
            }
        }
        if (!isProtected) {
            chain.doFilter(req, resp);
            return;
        }

        // fail-closed：token 未配置时拒绝内部接口，避免默认部署零鉴权
        if (expectedToken == null || expectedToken.isBlank()) {
            log.error("INTERNAL_API_TOKEN 未配置，内部接口 {} 拒绝访问（fail-closed）", path);
            resp.setStatus(503);
            resp.setContentType("application/json;charset=UTF-8");
            resp.getWriter().write("{\"code\":503,\"message\":\"INTERNAL_TOKEN_NOT_CONFIGURED\"}");
            return;
        }

        String got = req.getHeader(HEADER);
        if (got != null && MessageDigest.isEqual(
                got.getBytes(StandardCharsets.UTF_8),
                expectedToken.getBytes(StandardCharsets.UTF_8))) {
            chain.doFilter(req, resp);
            return;
        }

        log.warn("内部接口鉴权失败 path={} got_token_present={}", path, got != null);
        resp.setStatus(401);
        resp.setContentType("application/json;charset=UTF-8");
        resp.getWriter().write("{\"code\":401,\"message\":\"内部服务鉴权失败\"}");
    }
}
