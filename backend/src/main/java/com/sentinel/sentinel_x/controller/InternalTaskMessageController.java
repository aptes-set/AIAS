package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskMessageView;
import com.sentinel.sentinel_x.task.TaskMessageService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 内部任务消息入口（供同一任务会话的 AI runtime 使用）。
 * 鉴权由 InternalTokenFilter 对 /api/internal/** default-deny 统一负责。
 */
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalTaskMessageController {

    private final TaskMessageService taskMessageService;

    @GetMapping("/{taskId}/messages")
    public Result<Map<String, Object>> messages(@PathVariable String taskId,
                                                @RequestParam(defaultValue = "0") long since,
                                                @RequestParam(defaultValue = "100") int limit) {
        return Result.success(taskMessageService.listInternal(taskId, since, limit));
    }

    @PostMapping("/{taskId}/messages")
    public Result<TaskMessageView> post(@PathVariable String taskId,
                                        @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(taskMessageService.postInternal(taskId, body));
    }
}
