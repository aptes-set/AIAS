package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.TaskScopeRecord;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskScopeRecordMapper;
import com.sentinel.sentinel_x.service.AssetGraphService;
import com.sentinel.sentinel_x.service.EngagementGate;
import com.sentinel.sentinel_x.task.TaskEventAppender;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * P7-2/P7-3 内部端点：任务 scope 快照 + 内网资产图**只读兼容**。
 *
 * <p>为什么 scope 也要一个端点：pivot 的"越界拒绝"必须是**产品路径**的判定
 * （task_scope 里真实登记的 allow_hosts），不能靠 AI 侧自报或环境变量开关。
 * AI runtime 在 pivot_open / pivot_exec 前调这里拿范围，查不到就 fail-closed。</p>
 *
 * <p>鉴权：`X-Internal-Token`（{@code InternalTokenFilter}，default-deny）。</p>
 */
@Deprecated
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalPivotController {

    /** ROE 拒绝的审计去重键（taskId|code）；进程内即可，重启后重复记一条也无害。 */
    private static final Set<String> ROE_AUDITED = ConcurrentHashMap.newKeySet();

    private final TaskRecordMapper taskRecordMapper;
    private final TaskScopeRecordMapper scopeMapper;
    private final AssetGraphService assetGraphService;
    private final EngagementGate engagementGate;
    private final TaskEventAppender taskEventAppender;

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
        // P13 ROE（C6）：把授权状态一并交给 runtime，调用方必须 fail-closed。
        // 没有 engagement / 非 active / 出窗口 → active=false，runtime 拒绝一切目标。
        Map<String, Object> roe = engagementGate.snapshot(taskId);
        if (!Boolean.TRUE.equals(roe.get("active"))) {
            // 审计：越界/越权尝试必须留痕（P13-CONTRACT I2），但同一任务同一 code 只记一次，
            // 避免模型反复重试把事件表刷爆。
            if (ROE_AUDITED.add(taskId + "|" + roe.get("code"))) {
                taskEventAppender.append(taskId, "roe_denied", new LinkedHashMap<>(roe));
            }
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("task_id", taskId);
        body.put("scope", scope);
        body.put("roe", roe);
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
        throw new ContractException(410, "ASSET_GRAPH_WRITE_RETIRED",
                "task_tree.asset_graph 写路径已退役：唯一资产真源是 runtime AssetGraph");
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
