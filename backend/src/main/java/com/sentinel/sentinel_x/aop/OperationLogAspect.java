package com.sentinel.sentinel_x.aop;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.annotation.AuditLog;
import com.sentinel.sentinel_x.dto.LoginDTO;
import com.sentinel.sentinel_x.dto.RegisterDTO;
import com.sentinel.sentinel_x.entity.OperationLog;
import com.sentinel.sentinel_x.mapper.OperationLogMapper;
import com.sentinel.sentinel_x.utils.IpUtils;
import jakarta.servlet.http.HttpServletRequest;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.aspectj.lang.ProceedingJoinPoint;
import org.aspectj.lang.annotation.Around;
import org.aspectj.lang.annotation.Aspect;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import java.time.LocalDateTime;

@Aspect
@Component
@RequiredArgsConstructor
@Slf4j
public class OperationLogAspect {

    private final OperationLogMapper operationLogMapper;
    private final ObjectMapper objectMapper = new ObjectMapper();

    @Around("@annotation(auditLog)")
    public Object around(ProceedingJoinPoint joinPoint, AuditLog auditLog) throws Throwable {
        long start = System.currentTimeMillis();
        Object result = null;
        Throwable error = null;
        try {
            result = joinPoint.proceed();
            return result;
        } catch (Throwable e) {
            error = e;
            throw e;
        } finally {
            try {
                saveLog(joinPoint, auditLog, result, error, start);
            } catch (Exception e) {
                log.error("操作日志保存失败: {}", e.getMessage(), e);
            }
        }
    }

    private void saveLog(ProceedingJoinPoint joinPoint, AuditLog auditLog,
                         Object result, Throwable error, long start) {
        ServletRequestAttributes attributes = (ServletRequestAttributes) RequestContextHolder.getRequestAttributes();
        if (attributes == null) return;
        HttpServletRequest request = attributes.getRequest();

        OperationLog log = new OperationLog();
        log.setIp(IpUtils.getClientIp(request));
        log.setMethod(request.getMethod());
        log.setPath(request.getRequestURI());

        // 参数序列化并脱敏
        try {
            String params = objectMapper.writeValueAsString(joinPoint.getArgs());
            log.setParams(maskSensitive(params));
        } catch (Exception e) {
            log.setParams("[无法序列化的参数]");
        }

        log.setOperation(auditLog.value());
        log.setCreateTime(LocalDateTime.now());

        String username = getUsername(joinPoint);
        log.setUsername(username);

        if (error != null) {
            log.setResult("异常: " + error.getMessage());
        } else if (result != null) {
            try {
                String resultJson = objectMapper.writeValueAsString(result);
                resultJson = maskSensitive(resultJson);
                log.setResult(resultJson);
            } catch (Exception e) {
                log.setResult(result.toString());
            }
        }
        operationLogMapper.insert(log);
    }

    private String getUsername(ProceedingJoinPoint joinPoint) {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication != null && authentication.isAuthenticated()
                && !"anonymousUser".equals(authentication.getName())) {
            return authentication.getName();
        }
        return extractUsernameFromArgs(joinPoint.getArgs());
    }

    private String extractUsernameFromArgs(Object[] args) {
        if (args == null) return "anonymousUser";
        for (Object arg : args) {
            if (arg instanceof LoginDTO) {
                return ((LoginDTO) arg).getUsername();
            }
            if (arg instanceof RegisterDTO) {
                return ((RegisterDTO) arg).getUsername();
            }
        }
        return "anonymousUser";
    }

    /**
     * 脱敏规则：匹配所有包含 password、token、secret 等敏感字段的 JSON 键
     * 同时兼容嵌套对象和数组
     */
    private String maskSensitive(String input) {
        if (input == null) return null;
        // 匹配 "key":"value" 形式，key 包含敏感词
        return input
                .replaceAll("(?i)(\"[^\"]*(?:password|token|secret|authorization)[^\"]*\"\\s*:\\s*\")([^\"]*)(\")", "$1***$3");
    }


}