package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskMessagePostRequest;
import com.sentinel.sentinel_x.dto.TaskMessageView;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskMessageService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 公共任务对话框 API：必须登录，且只能访问自己的任务（归属校验在 TaskMessageService）。
 */
@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskMessageController {

    private final TaskMessageService taskMessageService;
    private final UserAccountService userAccountService;

    @GetMapping("/{taskId}/messages")
    public Result<Map<String, Object>> messages(@PathVariable String taskId,
                                                @RequestParam(defaultValue = "0") long since,
                                                @RequestParam(defaultValue = "100") int limit) {
        return Result.success(taskMessageService.listForUser(uid(), taskId, since, limit));
    }

    @PostMapping("/{taskId}/messages")
    public Result<TaskMessageView> post(@PathVariable String taskId,
                                        @Valid @RequestBody TaskMessagePostRequest request) {
        return Result.success(taskMessageService.postUser(
                uid(), taskId, request == null ? null : request.getContent()));
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
