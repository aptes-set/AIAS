package com.sentinel.sentinel_x.config;

import com.sentinel.sentinel_x.utils.RedisUtils;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * AI 接口限流拦截器（生产化）：按用户固定窗口计数，防止 AI 接口被滥用
 * （LLM Token 消耗与上游配额保护）。窗口 60 秒，阈值可配置
 * （ai.rate-limit.per-minute，环境变量 AI_RATE_LIMIT_PER_MINUTE，默认 30 次/分钟/用户）。
 *
 * 容错策略：Redis 故障时放行（fail-open），由 AI 服务侧并发限制兜底，不阻断业务。
 */
@Component
public class AiRateLimitInterceptor implements HandlerInterceptor {

    private static final Logger log = LoggerFactory.getLogger(AiRateLimitInterceptor.class);
    private static final String KEY_PREFIX = "ai:ratelimit:";
    private static final long WINDOW_SECONDS = 60;

    private final RedisUtils redisUtils;
    private final int limitPerMinute;

    public AiRateLimitInterceptor(RedisUtils redisUtils,
                                  @Value("${ai.rate-limit.per-minute:240}") int limitPerMinute) {
        this.redisUtils = redisUtils;
        this.limitPerMinute = limitPerMinute;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) throws Exception {
        // 只对“会触发 LLM/扫描”的非 GET 请求限流；前端 1.2s 轮询任务状态是 GET，
        // 绝对不能计入（否则 30/min 必然 429，用户看到连续“请求过于频繁”）。
        String method = request.getMethod();
        if ("GET".equalsIgnoreCase(method) || "HEAD".equalsIgnoreCase(method)
                || "OPTIONS".equalsIgnoreCase(method)) {
            return true;
        }
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth == null || auth.getName() == null) {
            // 未认证请求由 Spring Security 处理，此处直接放行
            return true;
        }
        long window = System.currentTimeMillis() / 1000 / WINDOW_SECONDS;
        String key = KEY_PREFIX + auth.getName() + ":" + window;
        try {
            Long count = redisUtils.increment(key);
            if (count != null && count == 1L) {
                redisUtils.expire(key, WINDOW_SECONDS * 2);
            }
            if (count != null && count > limitPerMinute) {
                log.warn("AI 接口限流触发：user={}, count={}, limit={}/分钟", auth.getName(), count, limitPerMinute);
                response.setStatus(429);
                response.setContentType("application/json;charset=UTF-8");
                response.getWriter().write("{\"code\":42900,\"message\":\"AI 请求过于频繁，请稍后重试\"}");
                return false;
            }
        } catch (Exception e) {
            // fail-open：Redis 故障不阻断 AI 功能
            log.warn("AI 限流检查异常，放行请求：{}", e.getMessage());
        }
        return true;
    }
}
