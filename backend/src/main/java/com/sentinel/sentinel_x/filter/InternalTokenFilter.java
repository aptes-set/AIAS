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
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * 内部服务认证过滤器。
 *
 * 对所有 /api/internal/** 以及两个 crawler 内部接口强制校验 X-Internal-Token。
 * 采用 **default-deny**：新增 /api/internal/* 路径无需再维护白名单，避免
 * “忘记加白名单 = 零鉴权暴露”。路径先解码/去矩阵参数/归一化再判断，
 * 防止 %2F、;param、.. 等变体绕过。
 */
@Slf4j
@Component
public class InternalTokenFilter extends OncePerRequestFilter {

    private static final String HEADER = "X-Internal-Token";
    private static final String[] EXTRA_PROTECTED = {
            "/api/crawler/sync-crawl",
            "/api/crawler/fetch-js",
    };

    @Value("${ai.service.internal-token:}")
    private String expectedToken;

    private static String normalizePath(String requestUri) {
        String path = requestUri == null ? "" : requestUri;
        try {
            path = URLDecoder.decode(path, StandardCharsets.UTF_8);
        } catch (IllegalArgumentException ignored) {
            // keep raw path; it will not match the protected prefixes
        }
        path = path.replaceAll(";[^/]*", "");
        path = path.replaceAll("/{2,}", "/");
        try {
            path = new URI(path).normalize().getPath();
        } catch (Exception ignored) {
            // fall back to the cleaned string
        }
        return path == null ? "" : path;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req,
                                    HttpServletResponse resp,
                                    FilterChain chain) throws ServletException, IOException {
        String path = normalizePath(req.getRequestURI());
        boolean isProtected = path.equals("/api/internal") || path.startsWith("/api/internal/");
        if (!isProtected) {
            for (String p : EXTRA_PROTECTED) {
                if (path.equals(p) || path.startsWith(p + "/")) {
                    isProtected = true;
                    break;
                }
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
