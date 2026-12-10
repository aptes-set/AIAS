package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * N-36 后半：**跨任务**枚举登录会话的 label。
 *
 * <p>为什么需要单独一层：{@link LoginHandoffController} 挂在
 * {@code /api/v1/tasks/{taskId}/...} 下，前端只能看到"当前任务"的会话；用户在多任务里
 * 各开过 alice/bob，想在会话列表里"选上次那个 label"就无从下手。这里按**当前登录用户**
 * 汇总，返回 task_id + label + role_tag + 是否可用（不含任何 cookie 明文）。</p>
 *
 * <p>安全：只按 {@code SecurityContext} 里的当前用户查，不接受调用方传 user_id；
 * 返回值里没有密文字段，只有 cookie 名数量（复用 service 的 view(withSecrets=false)）。</p>
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/login-handoff")
@RequiredArgsConstructor
public class LoginHandoffScreensController {

    private static final int MAX_LIMIT = 200;

    private final AuthSessionMapper authSessionMapper;
    private final UserAccountService userAccountService;

    /** 跨任务列出我的登录会话（默认 50 条，最新在前）。 */
    @GetMapping("/screens")
    public Result<List<Map<String, Object>>> screens(
            @RequestParam(value = "limit", required = false) Integer limit) {
        Long userId = currentUserId();
        int size = limit == null || limit <= 0 ? 50 : Math.min(limit, MAX_LIMIT);
        List<AuthSession> sessions = authSessionMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.QueryWrapper<AuthSession>()
                        .eq("user_id", userId)
                        .orderByDesc("created_at")
                        .last("LIMIT " + size));
        List<Map<String, Object>> rows = new ArrayList<>();
        for (AuthSession session : sessions) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("id", session.getId());
            row.put("task_id", session.getTaskId());
            row.put("label", session.getLabel());
            row.put("role_tag", session.getRoleTag());
            row.put("created_at", session.getCreatedAt());
            row.put("expires_at", session.getExpiresAt());
            row.put("revoked", session.getRevokedAt() != null);
            row.put("usable", session.getRevokedAt() == null
                    && (session.getExpiresAt() == null
                        || session.getExpiresAt().isAfter(LocalDateTime.now())));
            rows.add(row);
        }
        return Result.success(rows);
    }

    private Long currentUserId() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
