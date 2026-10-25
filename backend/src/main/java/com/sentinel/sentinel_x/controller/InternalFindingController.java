package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.FindingCreateDTO;
import com.sentinel.sentinel_x.dto.FindingPatchDTO;
import com.sentinel.sentinel_x.dto.FindingTransitionDTO;
import com.sentinel.sentinel_x.entity.Finding;
import com.sentinel.sentinel_x.service.FindingService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/internal/finding")
@RequiredArgsConstructor
public class InternalFindingController {

    private final FindingService findingService;

    @PostMapping("/{taskId}")
    public Result<Finding> create(@PathVariable Long taskId,
                                   @RequestHeader(value = "X-User-Id", required = false) Long userId,
                                   @RequestBody FindingCreateDTO dto) {
        if (userId == null) throw new BusinessException(400, "X-User-Id 必填");
        return Result.success(findingService.create(taskId, userId, dto));
    }

    @GetMapping("/{taskId}")
    public Result<List<Finding>> list(@PathVariable Long taskId,
                                       @RequestParam(required = false) String severity,
                                       @RequestParam(required = false) String status,
                                       @RequestParam(required = false) String vulnType) {
        return Result.success(findingService.list(taskId, severity, status, vulnType));
    }

    @GetMapping("/{taskId}/{id}")
    public Result<Finding> get(@PathVariable Long taskId, @PathVariable Long id) {
        return Result.success(findingService.get(taskId, id));
    }

    @PatchMapping("/{taskId}/{id}")
    public Result<Finding> patch(@PathVariable Long taskId,
                                 @PathVariable Long id,
                                 @RequestBody FindingPatchDTO dto) {
        return Result.success(findingService.patch(taskId, id, dto));
    }

    @PostMapping("/{taskId}/{id}/transition")
    public Result<Finding> transition(@PathVariable Long taskId,
                                       @PathVariable Long id,
                                       @RequestBody FindingTransitionDTO dto) {
        return Result.success(findingService.transition(taskId, id, dto));
    }
}