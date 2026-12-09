package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AuthSessionService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * P7-1 公开端点：某任务的登录态（auth_session）。
 *
 * <p>鉴权 = JWT + 归属；他人任务 / 不存在统一 **HTTP 404**（与 P5 端点口径一致，
 * 不用 403 泄漏"这个 taskId 存在但你没权限"）。响应里**不含** cookies/headers 明文。</p>
 */
@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskSessionController {

    private final TaskRuntimeService taskRuntimeService;
    private final AuthSessionService authSessionService;
    private final UserAccountService userAccountService;

    @PostMapping("/{taskId}/sessions")
    public Result<Map<String, Object>> create(@PathVariable String taskId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        Long userId = requireOwned(taskId);
        return Result.success(authSessionService.create(taskId, userId, body == null ? Map.of() : body));
    }

    @GetMapping("/{taskId}/sessions")
    public Result<List<Map<String, Object>>> list(@PathVariable String taskId) {
        Long userId = requireOwned(taskId);
        return Result.success(authSessionService.list(taskId, userId));
    }

    @DeleteMapping("/{taskId}/sessions/{sessionId}")
    public Result<Map<String, Object>> revoke(@PathVariable String taskId,
                                              @PathVariable String sessionId) {
        Long userId = requireOwned(taskId);
        return Result.success(authSessionService.revoke(taskId, userId, sessionId));
    }

    /** 返回当前用户 id；任务不属于当前 user 或不存在 → 404。 */
    private Long requireOwned(String taskId) {
        Long userId = uid();
        try {
            taskRuntimeService.get(userId, taskId);
        } catch (BusinessException e) {
            throw ContractException.notFound(taskId);
        }
        return userId;
    }

    private Long uid() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || authentication instanceof AnonymousAuthenticationToken
                || !authentication.isAuthenticated()) {
            throw ContractException.unauthorized();
        }
        Long userId = userAccountService.getUserIdByUsername(authentication.getName());
        if (userId == null || userId <= 0) {
            throw ContractException.unauthorized();
        }
        return userId;
    }
}
