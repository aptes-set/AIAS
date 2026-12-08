package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Internal task runtime API for the AI ExecutionRuntime.
 * Protected by InternalTokenFilter (default-deny under /api/internal/**).
 */
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalTaskRuntimeController {

    private final TaskRuntimeService taskRuntimeService;
    private final com.sentinel.sentinel_x.task.TaskContextService taskContextService;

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
}
