package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import com.sentinel.sentinel_x.task.TaskVerificationService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/v1/tasks")
public class TaskTreeController {

    private final TaskTreeService taskTreeService;
    private final TaskVerificationService taskVerificationService;
    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;

    /** 兼容既有 controller 单测的三参构造；生产使用下面的四参注入。 */
    public TaskTreeController(TaskTreeService taskTreeService,
                              TaskRuntimeService taskRuntimeService,
                              UserAccountService userAccountService) {
        this(taskTreeService, null, taskRuntimeService, userAccountService);
    }

    @Autowired
    public TaskTreeController(TaskTreeService taskTreeService,
                              TaskVerificationService taskVerificationService,
                              TaskRuntimeService taskRuntimeService,
                              UserAccountService userAccountService) {
        this.taskTreeService = taskTreeService;
        this.taskVerificationService = taskVerificationService;
        this.taskRuntimeService = taskRuntimeService;
        this.userAccountService = userAccountService;
    }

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

    /**
     * 验证事实查询：返回 backend task_finding_verification 记录，包含
     * verification_level / verdict / evidence_ref。与 task_finding 的同一组
     * 投影字段一起构成 UI/报告的真相来源。
     */
    @GetMapping("/{taskId}/verifications")
    public Result<List<Map<String, Object>>> verifications(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskVerificationService.list(taskId));
    }

    private void requireOwned(String taskId) {
        taskRuntimeService.get(uid(), taskId);
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
