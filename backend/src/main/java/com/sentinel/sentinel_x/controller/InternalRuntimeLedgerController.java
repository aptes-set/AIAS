package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.task.RuntimeLedgerService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalRuntimeLedgerController {
    private final RuntimeLedgerService ledger;

    @PostMapping("/{taskId}/observations")
    public Result<Map<String, Object>> observation(@PathVariable String taskId,
                                                    @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(ledger.recordObservation(taskId, body));
    }

    @PostMapping("/{taskId}/agents")
    public Result<Map<String, Object>> upsertAgent(@PathVariable String taskId,
                                                    @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(ledger.upsertAgent(taskId, body));
    }

    @GetMapping("/{taskId}/agents")
    public Result<List<Map<String, Object>>> agents(@PathVariable String taskId) {
        return Result.success(ledger.listAgents(taskId));
    }
}
