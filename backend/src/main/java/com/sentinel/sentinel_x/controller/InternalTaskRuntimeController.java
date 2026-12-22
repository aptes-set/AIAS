package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.entity.UserAiConfig;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.service.UserAiConfigService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Internal task runtime API for the AI ExecutionRuntime.
 * Protected by InternalTokenFilter (default-deny under /api/internal/**).
 */
@Slf4j
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalTaskRuntimeController {

    private final TaskRuntimeService taskRuntimeService;
    private final com.sentinel.sentinel_x.task.TaskContextService taskContextService;
    private final TaskRecordMapper taskRecordMapper;
    private final UserAiConfigService userAiConfigService;

    @GetMapping
    public Result<java.util.List<TaskView>> list(@RequestParam(required = false) String state,
                                                 @RequestParam(defaultValue = "50") int limit) {
        return Result.success(taskRuntimeService.listExternal(state, limit));
    }

    @GetMapping("/{taskId}")
    public Result<TaskView> get(@PathVariable String taskId) {
        return Result.success(taskRuntimeService.getExternal(taskId));
    }

    @GetMapping("/{taskId}/events")
    public Result<TaskEventPage> events(@PathVariable String taskId,
                                        @RequestParam(defaultValue = "0") long since) {
        return Result.success(taskRuntimeService.eventsExternal(taskId, since));
    }

    @GetMapping("/{taskId}/report")
    public Result<com.sentinel.sentinel_x.dto.TaskReportView> report(@PathVariable String taskId) {
        return Result.success(taskRuntimeService.reportExternal(taskId));
    }

    /**
     * S5 BYOK（契约 §6）：给 AI runtime 取任务所属用户的默认 AI 配置（api_key 已解密）。
     *
     * <p>返回 {@code {configured: true, provider, base_url, model, api_key}}；
     * 用户没有可用配置时返回 {@code {configured: false}}（不抛错，worker 会走 env 兜底）。</p>
     *
     * <p>日志只记 provider / model / userId，绝不打印 api_key。</p>
     */
    @GetMapping("/{taskId}/ai-config")
    public Result<Map<String, Object>> aiConfig(@PathVariable String taskId) {
        TaskRecord task = taskRecordMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在: " + taskId);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        UserAiConfig cfg = userAiConfigService.getDefaultForCall(task.getUserId());
        String apiKey = cfg == null ? null : cfg.getApiKeyEnc();
        if (apiKey == null || apiKey.isBlank()) {
            out.put("configured", false);
            log.info("ai-config task={} user={} configured=false", taskId, task.getUserId());
            return Result.success(out);
        }
        out.put("configured", true);
        out.put("provider", cfg.getProvider());
        out.put("base_url", cfg.getBaseUrl());
        out.put("model", cfg.getModel());
        out.put("api_key", apiKey);
        log.info("ai-config task={} user={} provider={} model={}",
                taskId, task.getUserId(), cfg.getProvider(), cfg.getModel());
        return Result.success(out);
    }

    /**
     * P4.5：读任务运行时状态（预算计数 + 上下文投影）。
     * worker 每步调用；不存在时自动初始化，避免“首步没有上下文”。
     */
    @GetMapping("/{taskId}/context")
    public Result<Map<String, Object>> getContext(@PathVariable String taskId) {
        return Result.success(taskContextService.getOrInit(taskId, Map.of()));
    }

    /**
     * P4.5：写任务运行时状态。预算耗尽由 worker 判定并 finalize，
     * 这里只负责持久化，不做策略。
     */
    @PutMapping("/{taskId}/context")
    public Result<Map<String, Object>> putContext(@PathVariable String taskId,
                                                  @RequestBody Map<String, Object> body) {
        if (body == null) {
            body = Map.of();
        }
        Map<String, Object> context = null;
        if (body.get("context") instanceof Map<?, ?> raw) {
            Map<String, Object> copy = new LinkedHashMap<>();
            raw.forEach((k, v) -> copy.put(String.valueOf(k), v));
            context = copy;
        }
        Integer steps = body.get("steps") == null ? null : Integer.valueOf(String.valueOf(body.get("steps")));
        Integer seconds = body.get("seconds_spent") == null
                ? null : Integer.valueOf(String.valueOf(body.get("seconds_spent")));
        Long tokens = body.get("tokens_spent") == null
                ? null : Long.valueOf(String.valueOf(body.get("tokens_spent")));
        return Result.success(taskContextService.save(taskId, context, steps, seconds, tokens));
    }

    @PostMapping("/{taskId}/events")
    public Result<TaskEventView> appendEvent(@PathVariable String taskId,
                                             @RequestBody Map<String, Object> body) {
        String type = body == null ? null : String.valueOf(body.getOrDefault("type", ""));
        Object payload = body == null ? Map.of() : body.get("payload");
        return Result.success(taskRuntimeService.appendExternalEvent(taskId, type, payload));
    }

    @PostMapping("/{taskId}/transition")
    public Result<TaskView> transition(@PathVariable String taskId,
                                       @RequestBody Map<String, Object> body) {
        if (body == null || body.get("to") == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "to 必填");
        }
        String to = String.valueOf(body.get("to"));
        String actor = body.get("actor") == null ? "runtime" : String.valueOf(body.get("actor"));
        String reason = body.get("reason") == null ? null : String.valueOf(body.get("reason"));
        Map<String, Object> metadata = new LinkedHashMap<>();
        Object raw = body.get("metadata");
        if (raw instanceof Map<?, ?> map) {
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                metadata.put(String.valueOf(entry.getKey()), entry.getValue());
            }
        }
        return Result.success(taskRuntimeService.transitionExternal(taskId, to, actor, reason, metadata));
    }

    @PostMapping("/{taskId}/finalize")
    public Result<TaskView> finalize(@PathVariable String taskId,
                                     @RequestBody(required = false) Map<String, Object> body) {
        String reason = body == null || body.get("reason") == null
                ? "runtime finalize" : String.valueOf(body.get("reason"));
        return Result.success(taskRuntimeService.finalizeExternal(taskId, reason));
    }

    @PostMapping("/{taskId}/complete")
    public Result<TaskView> complete(@PathVariable String taskId,
                                     @RequestBody(required = false) Map<String, Object> body) {
        String reason = body == null || body.get("reason") == null
                ? "task completed by AI" : String.valueOf(body.get("reason"));
        return Result.success(taskRuntimeService.completeExternal(taskId, reason));
    }

    @PostMapping("/{taskId}/heartbeat")
    public Result<TaskView> heartbeat(@PathVariable String taskId,
                                      @RequestBody(required = false) Map<String, Object> body) {
        String workerId = body == null || body.get("worker_id") == null
                ? "runtime" : String.valueOf(body.get("worker_id"));
        return Result.success(taskRuntimeService.heartbeatExternal(taskId, workerId));
    }
}
