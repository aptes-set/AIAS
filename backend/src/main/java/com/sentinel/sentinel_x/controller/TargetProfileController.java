package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TargetProfileDTO;
import com.sentinel.sentinel_x.entity.TargetProfile;
import com.sentinel.sentinel_x.service.TargetProfileService;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/target-profile")
@RequiredArgsConstructor
public class TargetProfileController {

    private final TargetProfileService targetProfileService;
    private final UserAccountService userAccountService;

    @PostMapping("/{taskId}")
    public Result<TargetProfile> upsert(@PathVariable Long taskId,
                                         @RequestBody TargetProfileDTO dto) {
        return Result.success(targetProfileService.upsert(taskId, uid(), dto));
    }

    @GetMapping("/{taskId}")
    public Result<TargetProfile> get(@PathVariable Long taskId) {
        return Result.success(targetProfileService.getByTaskId(taskId, uid()));
    }

    @GetMapping
    public Result<List<TargetProfile>> list() {
        return Result.success(targetProfileService.listByUser(uid()));
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}