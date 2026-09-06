package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.ScanTaskCreateDTO;
import com.sentinel.sentinel_x.dto.ScanTaskQueryDTO;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.service.ScanTaskService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/scan-tasks")
@RequiredArgsConstructor
public class ScanTaskController {

    private final ScanTaskService scanTaskService;
    private final UserAccountService userAccountService;

    @PostMapping
    public Result<Long> createTask(@Valid @RequestBody ScanTaskCreateDTO dto) {
        Long userId = getCurrentUserId();
        Long taskId = scanTaskService.createTask(dto, userId);
        return Result.success(taskId);
    }

    @GetMapping
    public Result<IPage<ScanTask>> list(ScanTaskQueryDTO dto) {
        Long userId = getCurrentUserId();
        return Result.success(scanTaskService.getTaskPage(dto, userId));
    }

    @GetMapping("/{id}")
    public Result<ScanTask> detail(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        return Result.success(scanTaskService.getTaskDetail(id, userId));
    }

    /**
     * 最近扫描任务的 AI 五维分析摘要（模块六）：供 AI 助手"扫描任务分析历史"展示，
     * 点击可跳转到对应漏洞详情。放在 /{id} 之前声明，字面量路径优先于模板匹配。
     */
    @GetMapping("/ai-analysis/recent")
    public Result<java.util.List<java.util.Map<String, Object>>> recentAiAnalysis(
            @RequestParam(defaultValue = "10") int limit) {
        Long userId = getCurrentUserId();
        return Result.success(scanTaskService.recentAiAnalysis(userId, limit));
    }

    @DeleteMapping("/{id}")
    public Result<String> deleteTask(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        scanTaskService.deleteTask(id, userId);
        return Result.success("删除成功");
    }

    @PostMapping("/{id}/stop")
    public Result<String> stopTask(@PathVariable Long id) {
        Long userId = getCurrentUserId();
        scanTaskService.stopTask(id, userId);
        return Result.success("任务已停止");
    }

    private Long getCurrentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        String username = authentication.getName();
        return userAccountService.getUserIdByUsername(username);
    }

}