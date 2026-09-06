package com.sentinel.sentinel_x.aop;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import org.aspectj.lang.annotation.Aspect;
import org.aspectj.lang.annotation.Before;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;

import java.util.Collection;

/**
 * 权限校验切面：拦截带有 @RequirePermission 注解的方法，
 * 检查当前登录用户是否具有指定的权限码。
 */
@Aspect
@Component
public class PermissionCheckAspect {

    @Before("@annotation(requirePermission)")
    public void checkPermission(RequirePermission requirePermission) {
        String required = requirePermission.value();
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();

        if (authentication == null || !authentication.isAuthenticated()
                || "anonymousUser".equals(authentication.getName())) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "未登录或token无效");
        }

        // 修复：显式声明为 GrantedAuthority 集合
        Collection<? extends GrantedAuthority> authorities = authentication.getAuthorities();
        boolean hasPermission = authorities.stream()
                .anyMatch(auth -> auth.getAuthority().equals(required));

        if (!hasPermission) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "无权限访问");
        }
    }
}