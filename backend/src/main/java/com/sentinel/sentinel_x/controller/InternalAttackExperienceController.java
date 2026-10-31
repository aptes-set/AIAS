package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.AttackExperience;
import com.sentinel.sentinel_x.service.AttackExperienceService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 内部接口：攻击经验写入 / 召回（CP-3.7）。
 * 注意：新增 /api/internal/* 必须在 InternalTokenFilter.PROTECTED_PATHS 注册。
 */
@RestController
@RequestMapping("/api/internal/attack-experience")
@RequiredArgsConstructor
public class InternalAttackExperienceController {

    private final AttackExperienceService service;

    @PostMapping
    public Result<AttackExperience> record(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @RequestBody Map<String, Object> body) {
        if (userId == null) {
            throw new BusinessException(400, "X-User-Id 必填");
        }
        return Result.success(service.record(body, userId));
    }

    @GetMapping("/recall")
    public Result<List<AttackExperience>> recall(
            @RequestParam String patternId,
            @RequestParam(required = false) String techFingerprint,
            @RequestParam(defaultValue = "5") int limit) {
        return Result.success(service.recall(patternId, techFingerprint, limit));
    }

    @GetMapping("/score")
    public Result<Map<String, Object>> score(
            @RequestParam String patternId,
            @RequestParam(required = false) String techFingerprint) {
        return Result.success(service.score(patternId, techFingerprint));
    }
}
