package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AgentTaskCreateDTO;
import com.sentinel.sentinel_x.service.AgentTaskService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.Map;

/**
 * 内部接口：ai-platform 为自主渗透任务分配 scan_task.id。
 *
 * 鉴权：SecurityConfig 对 /api/internal/** 放行，由 InternalTokenFilter 校验
 * X-Internal-Token。**新路径必须同步加入 InternalTokenFilter.PROTECTED_PATHS**，
 * 否则该接口将无鉴权暴露。
 */
@RestController
@RequestMapping("/api/internal/scan-task")
@RequiredArgsConstructor
public class InternalScanTaskController {

    private final AgentTaskService agentTaskService;

    @PostMapping
    public Result<Map<String, Object>> create(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @Valid @RequestBody AgentTaskCreateDTO dto) {
        if (userId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        }
        Long taskId = agentTaskService.createAgentTask(dto, userId);
        Map<String, Object> resp = new HashMap<>();
        resp.put("taskId", taskId);
        return Result.success(resp);
    }

    /**
     * 心跳：AI 侧按固定间隔调用，刷新 update_time 以免被超时兜底任务误杀。
     */
    @PostMapping("/{taskId}/heartbeat")
    public Result<Map<String, Object>> heartbeat(@PathVariable Long taskId) {
        Map<String, Object> resp = new HashMap<>();
        resp.put("refreshed", agentTaskService.heartbeat(taskId));
        return Result.success(resp);
    }
}
