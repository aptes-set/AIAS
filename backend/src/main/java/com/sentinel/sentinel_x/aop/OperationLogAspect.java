package com.sentinel.sentinel_x.aop;

import com.fasterxml.jackson.databind.JsonNode;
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
import java.util.regex.Matcher;
import java.util.regex.Pattern;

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
        log.setTaskId(resolveTaskId(request, joinPoint.getArgs()));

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

    private static final Pattern TASK_IN_PATH =
            Pattern.compile("/(?:tasks?|scan-tasks?|pentest)/(\\d+)");

    /** 审计 task_id：优先 header，其次 URI/query，最后从参数 JSON 里找 taskId/task_id。 */
    private Long resolveTaskId(HttpServletRequest request, Object[] args) {
        JsonNode root = null;
        try {
            root = objectMapper.valueToTree(args);
        } catch (Exception ignored) {
            // 参数不可序列化时只用 header/URI/query
        }
        return resolveTaskId(request.getRequestURI(), request.getHeader("X-Task-Id"),
                request.getParameter("taskId"), root);
    }

    static Long resolveTaskId(String uri, String header, String query, JsonNode argsRoot) {
        Long id = parseLong(header);
        if (id != null) {
            return id;
        }
        if (uri != null) {
            Matcher matcher = TASK_IN_PATH.matcher(uri);
            if (matcher.find()) {
                return parseLong(matcher.group(1));
            }
        }
        id = parseLong(query);
        if (id != null) {
            return id;
        }
        return argsRoot == null ? null : findTaskId(argsRoot);
    }

    private static Long findTaskId(JsonNode node) {
        if (node == null) {
            return null;
        }
        if (node.isObject()) {
            var fields = node.fields();
            while (fields.hasNext()) {
                var entry = fields.next();
                String name = entry.getKey();
                JsonNode value = entry.getValue();
                if (("taskId".equals(name) || "task_id".equals(name))
                        && (value.isNumber() || value.isTextual())) {
                    Long id = parseLong(value.asText());
                    if (id != null) {
                        return id;
                    }
                }
                Long nested = findTaskId(value);
                if (nested != null) {
                    return nested;
                }
            }
        } else if (node.isArray()) {
            for (JsonNode item : node) {
                Long nested = findTaskId(item);
                if (nested != null) {
                    return nested;
                }
            }
        }
        return null;
    }

    private static Long parseLong(String value) {
        if (value == null || value.isBlank()) {
            return null;
        }
        try {
            long parsed = Long.parseLong(value.trim());
            return parsed > 0 ? parsed : null;
        } catch (NumberFormatException e) {
            return null;
        }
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