package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AuthSessionService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * P7-1 内部端点：AI runtime 建/取会话（`X-Internal-Token` 由
 * {@code InternalTokenFilter} 统一校验，default-deny）。
 *
 * <p>为什么不复用公开端点：公开端点要求**用户 JWT + 归属**，而 AI runtime 是服务身份；
 * 它拿到的是"这个任务里模型刚登录成功的会话"，写库时用 {@code X-User-Id} 标明归属。
 * 两条路最终落到同一张 auth_session 表和同一套加密逻辑。</p>
 *
 * <p>会话不属于该 task、已吊销、已过期 → **HTTP 404** {@code SESSION_NOT_FOUND}。</p>
 */
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalAuthSessionController {

    private final AuthSessionService authSessionService;

    @PostMapping("/{taskId}/sessions")
    public Result<Map<String, Object>> create(@PathVariable String taskId,
                                              @RequestHeader(value = "X-User-Id", required = false) Long userId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        if (userId == null || userId <= 0) {
            throw new ContractException(400, ContractException.PARAM_ERROR,
                    "X-User-Id 必填", Map.of("task_id", taskId));
        }
        return Result.success(authSessionService.create(taskId, userId, body == null ? Map.of() : body));
    }

    @GetMapping("/{taskId}/sessions/{sessionId}")
    public Result<Map<String, Object>> get(@PathVariable String taskId,
                                           @PathVariable String sessionId,
                                           @RequestHeader(value = "X-User-Id", required = false) Long userId) {
        Map<String, Object> session = authSessionService.getDecrypted(taskId, sessionId);
        if (userId != null && userId > 0) {
            Object owner = session.get("user_id");
            long ownerId = owner instanceof Number number ? number.longValue() : 0L;
            if (ownerId > 0 && ownerId != userId) {
                throw new ContractException(404, "SESSION_NOT_FOUND",
                        "会话不属于该用户", Map.of("task_id", taskId, "session_id", sessionId));
            }
        }
        return Result.success(session);
    }
}
