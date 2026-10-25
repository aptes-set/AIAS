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

    @PostMapping("/{taskId}/heartbeat")
    public Result<Map<String, Object>> heartbeat(@PathVariable Long taskId) {
        Map<String, Object> resp = new HashMap<>();
        resp.put("refreshed", agentTaskService.heartbeat(taskId));
        return Result.success(resp);
    }

    /** 6.0 0.6：AI 侧拉取状态与预算 */
    @GetMapping("/{taskId}/status")
    public Result<Map<String, Object>> status(@PathVariable Long taskId) {
        return Result.success(agentTaskService.getStatusForCall(taskId));
    }

    /** 6.0 0.6：AI 侧主动停止，落库 stop_reason */
    @PostMapping("/{taskId}/stop")
    public Result<Map<String, Object>> stop(@PathVariable Long taskId,
                                             @RequestBody(required = false) Map<String, Object> body) {
        String reason = body != null && body.get("reason") != null
                ? String.valueOf(body.get("reason")) : "user_stop";
        boolean stopped = agentTaskService.stopByAi(taskId, reason);
        Map<String, Object> resp = new HashMap<>();
        resp.put("stopped", stopped);
        resp.put("reason", reason);
        return Result.success(resp);
    }

    /** 6.0 0.6：token 增量上报（软着陆用） */
    @PostMapping("/{taskId}/token-usage")
    public Result<Map<String, Object>> tokenUsage(@PathVariable Long taskId,
                                                   @RequestParam(name = "delta") int delta) {
        long used = agentTaskService.addTokenUsage(taskId, delta);
        Map<String, Object> resp = new HashMap<>();
        resp.put("tokenUsed", used);
        return Result.success(resp);
    }
}