package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.AssetGraphService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * P7-3 公开只读端点：任务的内网资产图（主机 → 服务 → 凭据引用）。
 *
 * <p><b>Deprecated / read-only 兼容</b>：唯一资产真源是 runtime AssetGraph。本接口只
 * 用于旧 UI 读取历史 task_tree.asset_graph 镜像，不再接受写入；旧节点由 AI 首次读取
 * 时一次性导入 runtime 图。归属校验口径与 {@link TaskSessionController} 一致：
 * 他人任务 / 不存在 → HTTP 404。</p>
 */
@Deprecated
@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskAssetGraphController {

    private final TaskRuntimeService taskRuntimeService;
    private final AssetGraphService assetGraphService;
    private final UserAccountService userAccountService;

    @GetMapping("/{taskId}/asset-graph")
    public Result<Map<String, Object>> graph(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(assetGraphService.getGraph(taskId));
    }

    private void requireOwned(String taskId) {
        Long userId = uid();
        try {
            taskRuntimeService.get(userId, taskId);
        } catch (BusinessException e) {
            throw ContractException.notFound(taskId);
        }
    }

    private Long uid() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || authentication instanceof AnonymousAuthenticationToken
                || !authentication.isAuthenticated()) {
            throw ContractException.unauthorized();
        }
        Long userId = userAccountService.getUserIdByUsername(authentication.getName());
        if (userId == null || userId <= 0) {
            throw ContractException.unauthorized();
        }
        return userId;
    }
}
