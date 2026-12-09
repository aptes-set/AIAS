package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.TaskScopeRecord;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskScopeRecordMapper;
import com.sentinel.sentinel_x.service.AssetGraphService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * P7-2/P7-3 内部端点：任务 scope 快照 + 内网资产图读写。
 *
 * <p>为什么 scope 也要一个端点：pivot 的"越界拒绝"必须是**产品路径**的判定
 * （task_scope 里真实登记的 allow_hosts），不能靠 AI 侧自报或环境变量开关。
 * AI runtime 在 pivot_open / pivot_exec 前调这里拿范围，查不到就 fail-closed。</p>
 *
 * <p>鉴权：`X-Internal-Token`（{@code InternalTokenFilter}，default-deny）。</p>
 */
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalPivotController {

    private final TaskRecordMapper taskRecordMapper;
    private final TaskScopeRecordMapper scopeMapper;
    private final AssetGraphService assetGraphService;

    // ------------------------------------------------------------------ scope

    @GetMapping("/{taskId}/scope")
    public Result<Map<String, Object>> scope(@PathVariable String taskId) {
        if (taskRecordMapper.selectById(taskId) == null) {
            throw ContractException.notFound(taskId);
        }
        TaskScopeRecord record = scopeMapper.selectById(taskId);
        Map<String, Object> scope = new LinkedHashMap<>();
        if (record != null && record.getScope() != null && !record.getScope().isBlank()) {
            try {
                com.fasterxml.jackson.databind.ObjectMapper mapper =
                        new com.fasterxml.jackson.databind.ObjectMapper();
                Object parsed = mapper.readValue(record.getScope(), Object.class);
                if (parsed instanceof Map<?, ?> map) {
                    for (Map.Entry<?, ?> entry : map.entrySet()) {
                        scope.put(String.valueOf(entry.getKey()), entry.getValue());
                    }
                }
            } catch (Exception ignored) {
                // scope 存的是坏 JSON 时按"空范围"处理（fail-closed，不放行任何目标）
                scope.clear();
            }
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("task_id", taskId);
        body.put("scope", scope);
        body.put("read_only", record != null && Integer.valueOf(1).equals(record.getReadOnly()));
        body.put("allow_hosts", listOf(scope.get("allow_hosts")));
        body.put("deny_hosts", listOf(scope.get("deny_hosts")));
        body.put("allow_ports", listOf(scope.get("allow_ports")));
        return Result.success(body);
    }

    // ------------------------------------------------------------------ 资产图

    @PostMapping("/{taskId}/asset-graph")
    public Result<Map<String, Object>> upsert(@PathVariable String taskId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(assetGraphService.upsertNode(taskId, body == null ? Map.of() : body));
    }

    @GetMapping("/{taskId}/asset-graph")
    public Result<Map<String, Object>> graph(@PathVariable String taskId) {
        return Result.success(assetGraphService.getGraph(taskId));
    }

    private static List<String> listOf(Object value) {
        List<String> out = new ArrayList<>();
        if (value instanceof List<?> list) {
            for (Object item : list) {
                if (item != null && !String.valueOf(item).isBlank()) {
                    out.add(String.valueOf(item));
                }
            }
        } else if (value instanceof String text && !text.isBlank()) {
            for (String part : text.split(",")) {
                if (!part.isBlank()) {
                    out.add(part.trim());
                }
            }
        }
        return out;
    }
}
