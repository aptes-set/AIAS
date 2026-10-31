package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.annotation.RequirePermission;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.ApprovalDecisionDTO;
import com.sentinel.sentinel_x.entity.ApprovalRequest;
import com.sentinel.sentinel_x.service.ApprovalService;
import com.sentinel.sentinel_x.service.UserAccountService;
import jakarta.validation.Valid;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.List;

/**
 * 审批 API（用户侧）：看待批、做决定。
 *
 * <p>创建审批由 ai-platform 通过 {@code /api/internal/approvals} 提交，
 * 不走这里（内部接口由 InternalTokenFilter 默认拒绝保护）。</p>
 */
@RestController
@RequestMapping("/api/approvals")
public class ApprovalController {

    private final ApprovalService approvalService;
    private final UserAccountService userAccountService;

    public ApprovalController(ApprovalService approvalService,
                              UserAccountService userAccountService) {
        this.approvalService = approvalService;
        this.userAccountService = userAccountService;
    }

    @GetMapping("/pending")
    @RequirePermission("approval:list")
    public Result<List<ApprovalRequest>> pending() {
        return Result.success(approvalService.listPending(currentUserId()));
    }

    @GetMapping
    @RequirePermission("approval:list")
    public Result<List<ApprovalRequest>> listByTask(@RequestParam Long taskId,
                                                    @RequestParam(required = false) String status) {
        return Result.success(approvalService.listByTask(taskId, currentUserId(), status));
    }

    @GetMapping("/{id}")
    @RequirePermission("approval:list")
    public Result<ApprovalRequest> get(@PathVariable Long id) {
        return Result.success(approvalService.get(id, currentUserId()));
    }

    @PostMapping("/{id}/decide")
    @RequirePermission("approval:decide")
    public Result<ApprovalRequest> decide(@PathVariable Long id,
                                          @Valid @RequestBody ApprovalDecisionDTO dto) {
        return Result.success(approvalService.decide(
                id, dto.getDecision(), dto.getReason(), dto.getScope(), currentUserId()));
    }

    @PostMapping("/{id}/consume")
    @RequirePermission("approval:decide")
    public Result<ApprovalRequest> consume(@PathVariable Long id) {
        return Result.success(approvalService.consume(id, currentUserId()));
    }

    private Long currentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || !authentication.isAuthenticated()) {
            throw new BusinessException(ErrorCode.TOKEN_INVALID, "未登录或token无效");
        }
        Long userId = userAccountService.getUserIdByUsername(authentication.getName());
        if (userId == null) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "当前用户不存在");
        }
        return userId;
    }
}
