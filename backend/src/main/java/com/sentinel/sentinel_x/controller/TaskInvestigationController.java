package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.RuntimeLedgerService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskInvestigationController {
    private final RuntimeLedgerService ledger;
    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;

    @GetMapping("/{taskId}/investigation")
    public Result<Map<String, Object>> investigation(@PathVariable String taskId) {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        Long userId = userAccountService.getUserIdByUsername(username);
        taskRuntimeService.get(userId, taskId); // ownership check
        return Result.success(ledger.investigation(taskId));
    }

    @GetMapping("/{taskId}/graph")
    public Result<Map<String, Object>> graph(@PathVariable String taskId) {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        Long userId = userAccountService.getUserIdByUsername(username);
        taskRuntimeService.get(userId, taskId);
        return Result.success(ledger.graph(taskId));
    }
}
