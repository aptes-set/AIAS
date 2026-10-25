package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.AttackStateClaimResult;
import com.sentinel.sentinel_x.dto.AttackStatePatchDTO;
import com.sentinel.sentinel_x.dto.AttackStateUpsertDTO;
import com.sentinel.sentinel_x.entity.AttackState;
import com.sentinel.sentinel_x.service.AttackStateService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/internal/attack-state")
@RequiredArgsConstructor
public class InternalAttackStateController {

    private final AttackStateService attackStateService;

    @PostMapping("/{taskId}")
    public Result<AttackState> create(@PathVariable Long taskId,
                                       @RequestHeader(value = "X-User-Id", required = false) Long userId,
                                       @RequestBody AttackStateUpsertDTO dto) {
        if (userId == null) throw new BusinessException(400, "X-User-Id 必填");
        return Result.success(attackStateService.create(taskId, dto));
    }

    @GetMapping("/{taskId}")
    public Result<List<AttackState>> list(@PathVariable Long taskId) {
        return Result.success(attackStateService.list(taskId));
    }

    @GetMapping("/{taskId}/next-claimable")
    public Result<AttackState> nextClaimable(@PathVariable Long taskId) {
        return Result.success(attackStateService.nextClaimable(taskId));
    }

    @GetMapping("/{taskId}/{nodeId}")
    public Result<AttackState> get(@PathVariable Long taskId, @PathVariable String nodeId) {
        return Result.success(attackStateService.get(taskId, nodeId));
    }

    @PatchMapping("/{taskId}/{nodeId}")
    public Result<AttackState> patch(@PathVariable Long taskId,
                                     @PathVariable String nodeId,
                                     @RequestBody AttackStatePatchDTO dto) {
        return Result.success(attackStateService.patch(taskId, nodeId, dto));
    }

    @PostMapping("/{taskId}/{nodeId}/claim")
    public Result<AttackStateClaimResult> claim(@PathVariable Long taskId,
                                                @PathVariable String nodeId) {
        return Result.success(attackStateService.claim(taskId, nodeId));
    }

    /** 6.0 0.12：手动触发僵死 intent 回收 */
    @PostMapping("/{taskId}/reap")
    public Result<Map<String, Object>> reap(
            @PathVariable Long taskId,
            @RequestParam(name = "staleMinutes", defaultValue = "10") int staleMinutes) {
        return Result.success(attackStateService.reapStale(taskId, staleMinutes));
    }
}