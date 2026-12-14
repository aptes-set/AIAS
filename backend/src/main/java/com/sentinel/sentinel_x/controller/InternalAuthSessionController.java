package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AuthSessionService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.List;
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
 *
 * <p>B1 补齐（2026-12-14）：会话不只要"建"和"取"，还要能**列**（排查
 * "这个任务有几条登录态"）、**吊销**（登出/交接结束立刻失效，不必等 TTL）、
 * **按 label 批吊销**（同一 label 历史数据可能多行）与**清理**（表不能无限长）。
 * 前三条落在本类的 {@code /{taskId}/sessions...}，全部先过 {@link #resolveOwner}
 * 再进服务层——归属校验只有一份，不给新端点留后门。</p>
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

    /**
     * 列本任务本用户的会话**元信息**（无明文）。
     *
     * <p>只回 {@code cookies_count} / {@code headers_count} / {@code cookie_names}
     * 与时间戳：模型据此判断"有没有 sid"，但拿不到值——列表是最容易被顺手
     * 打进日志/事件的出口，明文不该出现在这里。</p>
     */
    @GetMapping("/{taskId}/sessions")
    public Result<List<Map<String, Object>>> list(@PathVariable String taskId,
                                                  @RequestHeader(value = "X-User-Id", required = false) Long userId) {
        Long ownerId = resolveOwner(taskId, userId);
        return Result.success(authSessionService.list(taskId, ownerId));
    }

    /**
     * 吊销一条会话（幂等：已吊销的不改 {@code revoked_at}，保留第一次时间便于审计）。
     *
     * <p>归属不符 → 404 {@code SESSION_NOT_FOUND}，不区分"不存在"和"不是你的"。</p>
     */
    @PostMapping("/{taskId}/sessions/{sessionId}/revoke")
    public Result<Map<String, Object>> revoke(@PathVariable String taskId,
                                              @PathVariable String sessionId,
                                              @RequestHeader(value = "X-User-Id", required = false) Long userId) {
        Long ownerId = resolveOwner(taskId, userId);
        return Result.success(authSessionService.revoke(taskId, ownerId, sessionId));
    }

    /**
     * 按 label 批量吊销（{@code login-handoff close?revoke=true} 用）。
     *
     * <p>label 从 body 取（{@code {"label": "alice"}}）；缺省空串由服务层判 400，
     * 避免"空 label 匹配到所有行"这种最坏情况。</p>
     */
    @PostMapping("/{taskId}/sessions/revoke-by-label")
    public Result<List<Map<String, Object>>> revokeByLabel(
            @PathVariable String taskId,
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @RequestBody(required = false) Map<String, Object> body) {
        Long ownerId = resolveOwner(taskId, userId);
        Object label = body == null ? null : body.get("label");
        return Result.success(authSessionService.revokeByLabel(
                taskId, ownerId, label == null ? "" : String.valueOf(label)));
    }
}

/**
 * auth_session 的全表维护端点：{@code POST /api/internal/v1/auth-sessions/purge}。
 *
 * <p>为什么单开一个类而不是塞进上面的控制器：清理是**跨任务**动作，放在
 * {@code /tasks/...} 下会把"全表删除"包装成"某个任务的操作"，语义是错的，
 * 也容易被误读成"只清这个任务"。Spring 的 {@code @RequestMapping} 只能有一个
 * 类级基路径，所以这里用同文件内的第二个顶层组件（组件扫描照样能发现它），
 * 从而**不必动其它 Java 文件**。</p>
 *
 * <p>鉴权：路径在 {@code /api/internal/**} 下，{@code InternalTokenFilter}
 * 默认拒绝外部调用（缺 {@code X-Internal-Token} → 401/503）；删除的是
 * "过期/吊销超过宽限期"的行，不碰活跃会话。</p>
 */
@RestController
@RequestMapping("/api/internal/v1/auth-sessions")
@RequiredArgsConstructor
class InternalAuthSessionPurgeController {

    private final AuthSessionService authSessionService;

    @PostMapping("/purge")
    public Result<Map<String, Object>> purge() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("removed", authSessionService.purgeExpired());
        return Result.success(data);
    }
}
