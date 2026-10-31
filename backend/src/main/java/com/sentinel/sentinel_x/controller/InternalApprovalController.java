package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.ApprovalCreateDTO;
import com.sentinel.sentinel_x.dto.ApprovalDecisionDTO;
import com.sentinel.sentinel_x.entity.ApprovalRequest;
import com.sentinel.sentinel_x.service.ApprovalService;
import com.sentinel.sentinel_x.service.EngagementService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;

/**
 * 内部接口：ai-platform 侧提交审批、查询状态、判断范围（P1）。
 *
 * <p>由 {@code InternalTokenFilter} **default-deny** 保护（/api/internal/** 全路径），
 * 无需维护白名单。用户身份通过 {@code X-User-Id} 头传递，与 attack-experience 一致。</p>
 */
@RestController
@RequestMapping("/api/internal")
@RequiredArgsConstructor
public class InternalApprovalController {

    private final ApprovalService approvalService;
    private final EngagementService engagementService;

    /** 提交审批（内核 ApprovalPolicy 决定挂起时调用） */
    @PostMapping("/approvals")
    public Result<ApprovalRequest> create(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @Valid @RequestBody ApprovalCreateDTO dto) {
        Long owner = requireUser(userId, dto.getUserId());
        return Result.success(approvalService.create(dto, owner));
    }

    /** 查单条（编排器轮询用） */
    @GetMapping("/approvals/{id}")
    public Result<ApprovalRequest> get(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @PathVariable Long id) {
        return Result.success(approvalService.get(id, requireUser(userId, null)));
    }

    /** 某任务的全部审批（编排器恢复时用） */
    @GetMapping("/approvals")
    public Result<List<ApprovalRequest>> list(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @RequestParam Long taskId,
            @RequestParam(required = false) String status) {
        return Result.success(approvalService.listByTask(taskId, requireUser(userId, null), status));
    }

    /**
     * 内部决策（供"在 AI 会话里直接批准"的场景；正常流程走用户侧 /api/approvals）。
     */
    @PostMapping("/approvals/{id}/decide")
    public Result<ApprovalRequest> decide(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @PathVariable Long id,
            @Valid @RequestBody ApprovalDecisionDTO dto) {
        return Result.success(approvalService.decide(
                id, dto.getDecision(), dto.getReason(), dto.getScope(), requireUser(userId, null)));
    }

    /** 消费 once 审批（执行成功后由内核调用）。 */
    @PostMapping("/approvals/{id}/consume")
    public Result<ApprovalRequest> consume(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @PathVariable Long id) {
        return Result.success(approvalService.consume(id, requireUser(userId, null)));
    }

    /**
     * 范围判断：目标是否在交战范围内且未被排除。
     *
     * <p>内核 ScopePolicy 在每次调用工具前问一次；返回 {@code allowed=false} 时必须拒绝。</p>
     */
    @GetMapping("/engagements/{id}/allow")
    public Result<Boolean> allow(
            @RequestHeader(value = "X-User-Id", required = false) Long userId,
            @PathVariable Long id,
            @RequestParam String target) {
        return Result.success(engagementService.isTargetAllowed(id, requireUser(userId, null), target));
    }

    private Long requireUser(Long header, Long body) {
        Long userId = header != null ? header : body;
        if (userId == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "X-User-Id 必填");
        }
        return userId;
    }
}
