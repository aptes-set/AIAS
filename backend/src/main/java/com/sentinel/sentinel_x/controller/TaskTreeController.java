package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskTreeController {

    private final TaskTreeService taskTreeService;
    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;

    @GetMapping("/{taskId}/tree")
    public Result<Map<String, Object>> tree(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskTreeService.getOrCreate(taskId));
    }

    @GetMapping("/{taskId}/frontier")
    public Result<List<Map<String, Object>>> frontier(@PathVariable String taskId,
                                                      @RequestParam(defaultValue = "5") int limit) {
        requireOwned(taskId);
        return Result.success(taskTreeService.frontier(taskId, limit));
    }

    @GetMapping("/{taskId}/attack-chain")
    public Result<Map<String, Object>> attackChain(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskTreeService.attackChain(taskId));
    }

    @GetMapping("/{taskId}/evidence")
    public Result<List<Map<String, Object>>> evidence(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskTreeService.evidence(taskId));
    }

    /**
     * P2 / P4-09 证据抽屉：先校验任务归属，再校验 evidence 属于该任务。
     * 他人任务或不存在的证据统一按 40401（TASK_NOT_FOUND）拒绝，不泄露是否存在。
     */
    @GetMapping("/{taskId}/evidence/{evidenceId}")
    public Result<Map<String, Object>> evidenceDetail(@PathVariable String taskId,
                                                      @PathVariable String evidenceId) {
        requireOwned(taskId);
        return Result.success(taskTreeService.evidenceDetail(taskId, evidenceId));
    }

    @GetMapping("/{taskId}/findings")
    public Result<List<Map<String, Object>>> findings(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskTreeService.findings(taskId));
    }

    private void requireOwned(String taskId) {
        taskRuntimeService.get(uid(), taskId);
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
