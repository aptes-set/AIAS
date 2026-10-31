package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.service.EngagementService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 内部接口：读取交战详情（供 AI 内核只读 ROE 等治理使用）。
 *
 * <p>只有带 X-Internal-Token 的 AI 服务可调；返回包含 roe/window/authorizationRef，
 * 不包含任何凭据明文。</p>
 */
@RestController
@RequestMapping("/api/internal/engagements")
@RequiredArgsConstructor
public class InternalEngagementController {

    private final EngagementService engagementService;

    @GetMapping("/{id}")
    public Result<Engagement> get(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @PathVariable Long id) {
        if (userId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        }
        return Result.success(engagementService.get(id, userId));
    }
}
