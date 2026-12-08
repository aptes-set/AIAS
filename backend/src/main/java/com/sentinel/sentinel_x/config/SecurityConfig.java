package com.sentinel.sentinel_x.config;

import com.sentinel.sentinel_x.filter.JwtAuthenticationFilter;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.CorsConfigurationSource;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;

import java.util.Arrays;
import java.util.List;

@Configuration
@EnableWebSecurity
public class SecurityConfig {

    private final JwtAuthenticationFilter jwtAuthenticationFilter;

    // 生产环境必须配置为实际前端域名列表（逗号分隔）；开发环境可用 "*" 放开全部来源
    @Value("${cors.allowed-origins:http://localhost:5173,http://localhost:3000,http://localhost:8081,https://localhost,http://localhost,https://127.0.0.1,http://127.0.0.1}")
    private String allowedOrigins;

    public SecurityConfig(JwtAuthenticationFilter jwtAuthenticationFilter) {
        this.jwtAuthenticationFilter = jwtAuthenticationFilter;
    }

    @Bean
    public SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
        http
                .csrf(csrf -> csrf.disable())
                .cors(cors -> cors.configurationSource(corsConfigurationSource()))
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .headers(headers -> headers
                        .frameOptions(frame -> frame.deny())
                        .contentTypeOptions(contentType -> {})
                        .xssProtection(xss -> {})
                )
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers("/api/auth/**", "/api/captcha/**").permitAll()
                        .requestMatchers("/auth-lab/**").permitAll()
                        // 健康检查供容器 healthcheck 使用；指标端点仅供内网 Prometheus 抓取
                        //（backend 在 compose 中仅绑定 127.0.0.1:8080，不暴露公网）
                        .requestMatchers("/actuator/health", "/actuator/prometheus").permitAll()
                        // 内部服务间接口：ai-platform 调用，通过 X-Internal-Token 头认证
                        // 由 InternalTokenFilter 校验；此处 permitAll 交由 filter 处理
                        .requestMatchers("/api/crawler/sync-crawl", "/api/crawler/fetch-js").permitAll()
                        .requestMatchers("/api/internal/**").permitAll()
                        // SSE uses async dispatch after the controller returns; permit
                        // the endpoint at the security layer and keep the ownership
                        // check in TaskRuntimeController.stream().
                        .requestMatchers(HttpMethod.GET, "/api/v1/tasks/*/events/stream").permitAll()
                        .requestMatchers(HttpMethod.OPTIONS, "/**").permitAll()
                        .anyRequest().authenticated()
                )
                .exceptionHandling(ex -> ex
                        .authenticationEntryPoint((req, res, e) -> {
                            res.setStatus(401);
                            res.setContentType("application/json;charset=UTF-8");
                            res.getWriter().write("{\"code\":401,\"message\":\"未登录或token无效\"}");
                        })
                        .accessDeniedHandler((req, res, e) -> {
                            res.setStatus(403);
                            res.setContentType("application/json;charset=UTF-8");
                            res.getWriter().write("{\"code\":403,\"message\":\"无权限访问\"}");
                        })
                )
                .addFilterBefore(jwtAuthenticationFilter, UsernamePasswordAuthenticationFilter.class);
        return http.build();
    }

    @Bean
    public CorsConfigurationSource corsConfigurationSource() {
        CorsConfiguration configuration = new CorsConfiguration();
        List<String> origins = Arrays.asList(allowedOrigins.split(","));
        boolean hasWildcard = origins.stream().anyMatch(o -> o.contains("*"));
        if (hasWildcard) {
            // 通配符模式：单独 "*" 放开全部来源（开发/内网穿透演示用），
            // 或形如 https://*.tunnel.example.com 的子域通配（隧道域名不固定的场景）。
            // Spring 5.3+ 中 origin pattern 与 allowCredentials 兼容。
            configuration.setAllowedOriginPatterns(origins.stream().map(String::trim).toList());
        } else {
            // 精确来源模式：仅允许配置中的具体来源（与 allowCredentials 完全兼容）
            configuration.setAllowedOrigins(origins.stream().map(String::trim).toList());
        }
        configuration.setAllowedMethods(Arrays.asList("GET", "POST", "PUT", "DELETE", "OPTIONS"));
        configuration.setAllowedHeaders(Arrays.asList("*"));
        configuration.setAllowCredentials(true);
        UrlBasedCorsConfigurationSource source = new UrlBasedCorsConfigurationSource();
        source.registerCorsConfiguration("/**", configuration);
        return source;
    }
}