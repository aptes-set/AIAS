package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TargetProfileDTO;
import com.sentinel.sentinel_x.entity.TargetProfile;
import com.sentinel.sentinel_x.service.TargetProfileService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/internal/target-profile")
@RequiredArgsConstructor
public class InternalTargetProfileController {

    private final TargetProfileService targetProfileService;

    @PostMapping("/{taskId}")
    public Result<TargetProfile> upsert(@PathVariable Long taskId,
                                         @RequestHeader(value = "X-User-Id", required = false) Long userId,
                                         @RequestBody TargetProfileDTO dto) {
        if (userId == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        return Result.success(targetProfileService.upsert(taskId, userId, dto));
    }

    @GetMapping("/{taskId}")
    public Result<TargetProfile> get(@PathVariable Long taskId,
                                      @RequestHeader(value = "X-User-Id", required = false) Long userId) {
        if (userId == null) throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        return Result.success(targetProfileService.getByTaskId(taskId, userId));
    }
}