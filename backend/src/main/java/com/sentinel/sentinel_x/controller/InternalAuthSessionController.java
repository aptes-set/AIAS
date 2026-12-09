package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AuthSessionService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * P7-1 内部端点：AI runtime 建/取会话（`X-Internal-Token` 由
 * {@code InternalTokenFilter} 统一校验，default-deny）。
 *
 * <p>为什么不复用公开端点：公开端点要求**用户 JWT + 归属**，而 AI runtime 是服务身份；
 * 它拿到的是这个任务里模型刚登录成功的会话，写库时用 {@code X-User-Id} 标明归属。
 * 两条路最终落到同一张 auth_session 表和同一套加密逻辑。</p>
 *
 * <p>N-23（2026-12-10）：**不再信任调用方声明的 X-User-Id**。三层校验：
 * ① 查 task 真实归属，任务不存在 → 404；
 * ② 传了 X-User-Id 但和真实归属不一致 → 400，且不写任何行；
 * ③ 不传 X-User-Id → 用 task 真实归属（向后兼容）。
 * 读取端点同样校验，避免内部 token 泄露后读到别人的 cookie。</p>
 */
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalAuthSessionController {

    private final AuthSessionService authSessionService;
    private final TaskRuntimeService taskRuntimeService;

    /**
     * 解析并校验归属；返回写入/比对用的真实 userId。
     */
    private Long resolveOwner(String taskId, Long declaredUserId) {
        Long ownerId = taskRuntimeService.ownerOf(taskId);
        if (ownerId == null || ownerId <= 0) {
            throw new ContractException(404, ContractException.TASK_NOT_FOUND,
                    "任务不存在", Map.of("task_id", taskId));
        }
        if (declaredUserId != null && declaredUserId > 0 && !declaredUserId.equals(ownerId)) {
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("task_id", taskId);
            details.put("declared_user_id", declaredUserId);
            details.put("task_owner_id", ownerId);
            throw new ContractException(400, ContractException.PARAM_ERROR,
                    "X-User-Id 与任务归属不一致", details);
        }
        return ownerId;
    }

    @PostMapping("/{taskId}/sessions")
    public Result<Map<String, Object>> create(@PathVariable String taskId,
                                              @RequestHeader(value = "X-User-Id", required = false) Long userId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        Long ownerId = resolveOwner(taskId, userId);
        return Result.success(authSessionService.create(taskId, ownerId, body == null ? Map.of() : body));
    }

    @GetMapping("/{taskId}/sessions/{sessionId}")
    public Result<Map<String, Object>> get(@PathVariable String taskId,
                                           @PathVariable String sessionId,
                                           @RequestHeader(value = "X-User-Id", required = false) Long userId) {
        Long ownerId = resolveOwner(taskId, userId);
        Map<String, Object> session = authSessionService.getDecrypted(taskId, sessionId);
        Object sessionOwner = session.get("user_id");
        long sessionOwnerId = sessionOwner instanceof Number number ? number.longValue() : 0L;
        if (sessionOwnerId > 0 && sessionOwnerId != ownerId) {
            throw new ContractException(400, ContractException.PARAM_ERROR,
                    "会话归属与任务归属不一致",
                    Map.of("task_id", taskId, "session_id", sessionId,
                            "session_owner_id", sessionOwnerId, "task_owner_id", ownerId));
        }
        return Result.success(session);
    }
}
