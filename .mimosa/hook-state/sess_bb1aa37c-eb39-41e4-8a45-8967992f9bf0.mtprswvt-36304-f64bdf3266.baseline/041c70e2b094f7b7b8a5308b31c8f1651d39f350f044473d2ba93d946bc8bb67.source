package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

import java.util.List;

/**
 * 首次登录强制修改密码拦截器（服务端硬拦截，防止绕过前端直调业务接口）。
 *
 * must_change_password=1 的用户仅允许访问白名单接口（改密/登出/刷新/个人信息/权限），
 * 其余 /api/** 请求一律返回 403 业务错误码 40301，提示"请先修改密码"。
 * 修改密码成功后 UserCenterController 会将标志清零，拦截自动解除。
 */
@Component
public class MustChangePasswordInterceptor implements HandlerInterceptor {

    /** 强制改密期间仍可访问的接口（相对 /api 前缀的路径，支持 GET/POST/PUT 原方法） */
    private static final List<String> WHITELIST = List.of(
            "/api/user/password",     // 修改密码（核心目的）
            "/api/user/profile",      // 用户中心页面信息（含强制改密提示）
            "/api/user/permissions",  // 权限拉取（前端初始化需要）
            "/api/auth/logout",       // 登出
            "/api/auth/refresh",      // 刷新 token（维持会话）
            "/api/auth/login",        // 重新登录（换账号）
            "/api/auth/register",     // 注册（未认证用户，此拦截器本就不生效，防御性放行）
            "/api/captcha"            // 验证码（登录/改密均可能需要）
    );

    /** 强制改密期间返回的业务错误码 */
    public static final int MUST_CHANGE_PASSWORD_CODE = 40301;

    private final UserAccountMapper userAccountMapper;
    private final ObjectMapper objectMapper;

    public MustChangePasswordInterceptor(UserAccountMapper userAccountMapper, ObjectMapper objectMapper) {
        this.userAccountMapper = userAccountMapper;
        this.objectMapper = objectMapper;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler)
            throws Exception {
        // 预检请求与未认证请求放行（后者由 Security 过滤器链处理 401）
        if ("OPTIONS".equalsIgnoreCase(request.getMethod())) {
            return true;
        }
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || !authentication.isAuthenticated()
                || "anonymousUser".equals(authentication.getPrincipal())) {
            return true;
        }

        String uri = request.getRequestURI();
        if (isWhitelisted(uri)) {
            return true;
        }

        UserAccount user = userAccountMapper.selectOne(
                new QueryWrapper<UserAccount>().eq("username", authentication.getName()));
        // 用户不存在/已删除交给后续业务逻辑处理，这里只关心强制改密标志
        if (user == null || user.getMustChangePassword() == null || user.getMustChangePassword() != 1) {
            return true;
        }

        response.setStatus(HttpServletResponse.SC_FORBIDDEN);
        response.setContentType("application/json;charset=UTF-8");
        response.getWriter().write(objectMapper.writeValueAsString(
                Result.error(MUST_CHANGE_PASSWORD_CODE, "首次登录（或密码被重置），请先修改密码")));
        return false;
    }

    private boolean isWhitelisted(String uri) {
        for (String path : WHITELIST) {
            if (uri.equals(path) || uri.startsWith(path + "/")
                    || (path.equals("/api/captcha") && uri.startsWith("/api/captcha/"))) {
                return true;
            }
        }
        return false;
    }
}
