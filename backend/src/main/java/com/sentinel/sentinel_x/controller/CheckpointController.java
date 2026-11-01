package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.common.TaskIdAlias;
import com.sentinel.sentinel_x.service.CheckpointService;
import com.sentinel.sentinel_x.service.UserAccountService;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/scan-tasks")
public class CheckpointController {

    private final CheckpointService checkpointService;
    private final UserAccountService userAccountService;

    public CheckpointController(CheckpointService checkpointService,
                                UserAccountService userAccountService) {
        this.checkpointService = checkpointService;
        this.userAccountService = userAccountService;
    }

    /**
     * 查询任务的检查点信息
     */
    @GetMapping("/{taskId}/checkpoints")
    public Result<Map<String, Object>> getTaskCheckpoints(@PathVariable String taskId) {
        Long tid = TaskIdAlias.toLong(taskId);
        if (tid == null) return Result.success(Map.of());
        Long userId = getCurrentUserId();
        try {
            return Result.success(checkpointService.getTaskCheckpoints(tid, userId));
        } catch (com.sentinel.sentinel_x.common.BusinessException e) {
            // LLM-Core UUID 任务没有旧 scan_task 行：返回空检查点，不报 500/不存在。
            return Result.success(Map.of());
        }
    }

    /**
     * 重试某个分片
     */
    @PostMapping("/{taskId}/retry-shard")
    public Result<String> retryShard(@PathVariable String taskId,
                                     @RequestParam String shardKey) {
        Long tid = TaskIdAlias.toLong(taskId);
        if (tid == null) return Result.error(400, "invalid taskId");
        Long userId = getCurrentUserId();
        try {
            checkpointService.retryShard(tid, userId, shardKey);
        } catch (com.sentinel.sentinel_x.common.BusinessException e) {
            return Result.success("LLM-Core 任务无分片检查点，忽略重试");
        }
        return Result.success("重试指令已发送");
    }

    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        String username = authentication.getName();
        Long userId = userAccountService.getUserIdByUsername(username);
        if (userId == null) {
            throw new com.sentinel.sentinel_x.common.BusinessException(
                    com.sentinel.sentinel_x.common.ErrorCode.USER_NOT_FOUND, "当前用户不存在");
        }
        return userId;
    }
}