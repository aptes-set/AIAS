package com.sentinel.sentinel_x.config;

import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * Web MVC 配置：注册强制改密拦截器与 AI 接口限流拦截器。
 * 强制改密拦截所有 /api/** 业务请求，白名单见 MustChangePasswordInterceptor；
 * AI 限流仅拦截 /api/ai/**（按用户 60 秒窗口计数）。
 */
@Configuration
@RequiredArgsConstructor
public class WebMvcConfig implements WebMvcConfigurer {

    private final MustChangePasswordInterceptor mustChangePasswordInterceptor;
    private final AiRateLimitInterceptor aiRateLimitInterceptor;

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(mustChangePasswordInterceptor)
                .addPathPatterns("/api/**");
        // AI 限流：/api/ai/** 代理接口 + 五维研判新接口（人工研判/知识贡献，均涉 AI 调用）
        registry.addInterceptor(aiRateLimitInterceptor)
                .addPathPatterns("/api/ai/**", "/api/expert-analysis/**", "/api/knowledge-contributions/**");
    }
}
